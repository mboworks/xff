#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Paired release measurements for macOS and Linux. Run with PYTHONPATH=tools and the native launcher."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import itertools
import json
import math
from pathlib import Path
import platform
import random
import re
import statistics
import subprocess
import sys

import benchmark_allocator as allocator
import benchmark_extended as suite
import benchmark_extended_history as history
import benchmark_extended_storage as storage
import process_resources


MACOS = ('O2', 'O3')
MUSL_LINK = ('baseline-mimalloc', 'optimized-mimalloc')
LINUX_ARM64 = ('O2-system', 'O3-system', 'O2-mimalloc', 'O3-mimalloc')


def binaries(directory, labels):
    result = {}
    for flavor, label in itertools.product(('lean', 'full'), labels):
        name = f'{flavor}-{label}'
        binary = directory / name
        if labels != MACOS:
            sizes = subprocess.check_output(['size', '-A', binary], text=True)
            text = re.search(r'(?m)^\.text\s+(\d+)', sizes)
            probe = subprocess.run([binary, '--version'], env={'MIMALLOC_SHOW_STATS': '1'},
                                   check=True, capture_output=True)
            if (b'bin S' in probe.stderr) != label.endswith('-mimalloc'):
                raise ValueError(f'{name} allocator mismatch')
        else:
            sizes = subprocess.check_output(['size', '-m', binary], text=True)
            text = re.search(r'Section __text: (\d+)', sizes)
        result[name] = dict(sha256=history.digest(binary), bytes=binary.stat().st_size, text_bytes=int(text[1]))
    if len({entry['sha256'] for entry in result.values()}) != len(result):
        raise ValueError('all staged binaries must be distinct')
    return result


def hash_line(path, data):
    lines = data.count(b'\n')
    return f'{path}\t{hashlib.sha256(data).hexdigest()}\t{lines}'.encode()


def large_text(fixture, count):
    """Replace text payloads with 8 MiB of log lines. Preserve the match at EOF only."""
    root = fixture / 'native' / 'broad' / str(count)
    padding = b'x' * 223 + b'\nERROR service=api_12 status=200\n'
    if len(padding) != 256:
        raise ValueError('invalid padding length')
    expected = []
    for name, data, _ in suite.entries('broad', count):
        if not name.endswith('.txt'):
            continue
        payload = padding * ((2**23 - len(data)) // len(padding)) + data
        path = root / name
        path.write_bytes(payload)
        expected.append(hash_line(path, payload))
    return expected


def orders(labels, rng):
    """Reverse each random order so every pair alternates within a block."""
    yield rng.sample(labels, len(labels))
    for _ in range(3):
        order = rng.sample(labels, len(labels))
        yield order
        yield order[::-1]


def cell(task, case, fixture, programs, contract, rng, output, large_expected):
    commands = {}
    for label, program in programs.items():
        variants, cwd, sep = suite.commands(case, fixture, program, dict(find='find', rg='rg', tar='tar'))
        command = variants['xff']
        if task == 'hash-lines':
            if command[-3:] != ['-rxc', suite.PATTERN, '-print0']:
                raise ValueError('unexpected content search expression')
            command = command[:-3] + ['-printf', r'%p\t%{hash:sha256}\t%{lines}\0']
        commands[label] = command
    if task == 'hash-lines' and large_expected:
        expected = large_expected
    elif task == 'hash-lines':
        expected = [hash_line(cwd / name, data)
                    for name, data, _ in suite.entries(case.shape, case.files) if name.endswith('.txt')]
    else:
        expected = suite.expected(case, fixture)
    spec = dict(cwd=str(cwd), stdin=str(fixture / 'empty'), launcher=contract['launcher']['path'],
                cpus=case.cpus, affinity=contract['affinity'][:case.cpus], environment=contract['environment'])
    samples = []
    # Each batch uses one warmup and three shuffled orders paired with their reversals.
    sequence = orders(list(commands), rng)
    for number, order in enumerate(sequence):
        for label in order:
            sample = history.invoke(dict(spec, command=commands[label]), expected, sep, output / 'failed-output.gz')
            samples.append(dict(sample, label=label, round=number))
    return dict(task=task, shape=case.shape, files=case.files, workers=case.cpus, samples=samples,
                commands=commands, records=len(expected), oracle=hashlib.sha256(b'\0'.join(sorted(expected))).hexdigest())


def workloads(large_files):
    """Use the same native cases for both flavors, with TAR only on full."""
    cells = []
    for flavor, task, shape, workers in itertools.product(('lean', 'full'), (*suite.TASKS, 'hash-lines'),
                                                         ('broad', 'deep'), (1, 3)):
        if task == 'archive-tar' and flavor == 'lean':
            continue
        size = 300000 if task == 'archive-tar' else 120000
        if large_files:
            if shape != 'broad' or task not in ('content-regex', 'hash-lines'):
                continue
            size = 192
        case = suite.Case('content-regex' if task == 'hash-lines' else task, shape, size, workers)
        cells.append((flavor, task, case))
    return cells


def collect(args):
    if args.musl_link:
        if sys.platform != 'linux' or platform.machine() not in ('x86_64', 'aarch64'):
            raise ValueError('musl linking requires Linux x86-64 or ARM64')
        labels = MUSL_LINK
    elif sys.platform == 'darwin':
        labels = MACOS
    elif sys.platform == 'linux' and platform.machine() == 'aarch64':
        labels = LINUX_ARM64
    else:
        raise ValueError('collection requires macOS or Linux ARM64')
    directory = args.binaries.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    rng = random.Random(args.seed)
    cells = workloads(args.large_files)
    with storage.fixture(output) as (fixture, receipt):
        contract = dict(seed=args.seed, binaries=binaries(directory, labels), large_files=args.large_files,
                        launcher=process_resources.launcher_identity(args.launcher),
                        environment=dict(PATH='/usr/bin:/bin', HOME=str(fixture / 'home'), LC_ALL='C', TZ='UTC'),
                        storage=receipt, labels=labels, affinity=history.cpu_allocation(3), host=platform.platform())
        print('Preparing', len(cells), 'cells', flush=True)
        contract['fixtures'] = suite.prepare(fixture, [case for _, _, case in cells])
        large_expected = None
        if args.large_files:
            large_expected = large_text(fixture, cells[0][2].files)
            contract['fixtures'][0].pop('fixture_identity')
            contract['fixtures'][0]['text_bytes_per_file'] = 2**23
        programs = {name: {opt: directory / (name + '-' + opt) for opt in labels} for name in ('lean', 'full')}
        contract['startup'] = {
            name: allocator.startup(pair, contract, rng, repetitions=72 if labels == LINUX_ARM64 else 60)
            for name, pair in programs.items()
        }
        with gzip.open(output / 'samples.jsonl.gz', 'xt') as stream:
            print(json.dumps(contract), file=stream)
            for batch in (1, 2):
                rng.shuffle(cells)
                for i, (flavor, task, case) in enumerate(cells, 1):
                    start = datetime.now(timezone.utc).isoformat()
                    data = cell(task, case, fixture, programs[flavor], contract, rng, output, large_expected)
                    print(json.dumps(dict(data, batch=batch, flavor=flavor, start=start)), file=stream, flush=True)
                    times = [s['elapsed_seconds'] for s in data['samples'] if s['round']]
                    print(f"{batch} {i}/{len(cells)} {flavor} {task} {case.shape} {case.cpus} {statistics.median(times):.3f}s",
                          flush=True)
    if binaries(directory, labels) != contract['binaries']:
        raise ValueError('measured binaries changed')


def grid(rows, large_files, labels=MACOS):
    """Validate the full workload population before dropping warmups."""
    width = len(labels)
    cases = defaultdict(dict)
    for row in rows:
        key = tuple(row[k] for k in ('flavor', 'task', 'shape', 'workers', 'files'))
        batch = row['batch']
        if batch not in (1, 2) or batch in cases[key]:
            raise ValueError(f'unexpected batch for {key}')
        samples = row['samples']
        if len(samples) != 7 * width or any(s['exit_codes'] != [0] or s['stderr_bytes'] or
                                     s['validated_records'] != row['records'] for s in samples):
            raise ValueError(f'invalid observations for {key}')
        for number in range(7):
            group = samples[width * number:width * (number + 1)]
            if {s['label'] for s in group} != set(labels) or any(s['round'] != number for s in group):
                raise ValueError(f'incomplete round for {key}')
        order = [s['label'] for s in samples]
        for i in range(width, 7 * width, 2 * width):
            if order[i:i + width] != order[i + width:i + 2 * width][::-1]:
                raise ValueError('each block must alternate order')
        cases[key][batch] = {opt: [s for s in samples[width:] if s['label'] == opt] for opt in labels}
    expected = {(flavor, task, case.shape, case.cpus, case.files) for flavor, task, case in workloads(large_files)}
    if cases.keys() != expected:
        raise ValueError('incomplete workload grid')
    result = {}
    for key, batches in sorted(cases.items()):
        if set(batches) != {1, 2}:
            raise ValueError(f'incomplete batch for {key}')
        result[key] = {opt: batches[1][opt] + batches[2][opt] for opt in labels}
    return result


def median_pair(case, metric, start=0, stop=12):
    return [statistics.median(s[metric] for s in case[opt][start:stop]) for opt in case]


def aggregate(cases, metric, start=0, stop=12):
    return statistics.geometric_mean(b / a for a, b in (median_pair(c, metric, start, stop) for c in cases))


def interval(cases, metric, repeats=10000):
    """Resample adjacent AB/BA blocks within each batch and workload, holding workloads fixed."""
    rng = random.Random(20261219)
    sums = [0.0] * repeats
    for case in cases:
        a, b = [[s[metric] for s in case[opt]] for opt in case]
        for i in range(repeats):
            starts = [offset + 2 * rng.randrange(3) for offset in (0, 6) for _ in range(3)]
            indices = [index for start in starts for index in (start, start + 1)]
            sums[i] += math.log(statistics.median([b[k] for k in indices]) / statistics.median([a[k] for k in indices]))
    limits = statistics.quantiles(sums, n=40, method='inclusive')
    return [math.exp(x / len(cases)) for x in (limits[0], limits[-1])]


def report(cases, repeats=10000):
    result = {}
    for flavor in ('both', 'lean', 'full'):
        group = [v for key, v in cases.items() if flavor in ('both', key[0])]
        long_cases = [case for case in group if max(median_pair(case, 'elapsed_seconds')) >= 0.5]
        for kind, selected in [('all', group), ('long', long_cases)]:
            if not selected:
                continue
            row = {'count': len(selected)}
            for metric in ('elapsed_seconds', 'peak_child_rss_bytes', 'user_cpu_seconds', 'system_cpu_seconds'):
                row[metric] = aggregate(selected, metric)
                if kind == 'long' and metric in ('elapsed_seconds', 'peak_child_rss_bytes'):
                    row[metric + '_95'] = interval(selected, metric, repeats)
            row['batches'] = [aggregate(selected, 'elapsed_seconds', lo, lo + 6) for lo in (0, 6)]
            result[f'{flavor}-{kind}'] = row
    return result


def comparisons(cases, repeats=10000):
    """Change one factor at a time while holding the workloads and rounds fixed."""
    result = {}
    for i, j in ((0, 1), (2, 3), (0, 2), (1, 3)):
        reference, candidate = LINUX_ARM64[i], LINUX_ARM64[j]
        pair = {key: {name: data[name] for name in (reference, candidate)} for key, data in cases.items()}
        result[f'{candidate} vs {reference}'] = report(pair, repeats)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--summarize', type=Path, help='replay a samples.jsonl.gz file on any platform')
    parser.add_argument('--binaries', type=Path, help='lean- and full- binaries for each optimization label')
    parser.add_argument('--musl-link', action='store_true',
                        help='compare baseline-mimalloc and optimized-mimalloc on Linux x86-64 or ARM64')
    parser.add_argument('--launcher', type=Path, help='//tools:process_resources_native executable')
    parser.add_argument('--output', type=Path, help='new directory for samples and storage receipts')
    parser.add_argument('--large-files', action='store_true', help='use 96 text files of 8 MiB each')
    parser.add_argument('--seed', type=int, default=20261219)
    args = parser.parse_args()
    if args.summarize:
        with gzip.open(args.summarize, 'rt') as stream:
            contract = json.loads(next(stream))
            labels = tuple(contract.get('labels', MACOS))
            if labels not in (MACOS, LINUX_ARM64, MUSL_LINK):
                raise ValueError('unexpected optimization labels')
            cases = grid((json.loads(line) for line in stream), contract['large_files'], labels)
        print(json.dumps(comparisons(cases) if labels == LINUX_ARM64 else report(cases), indent=2, allow_nan=False))
    else:
        if not (args.binaries and args.launcher and args.output):
            parser.error('collection requires --binaries, --launcher and --output')
        collect(args)


if __name__ == '__main__':
    main()
