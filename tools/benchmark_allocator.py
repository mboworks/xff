#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Paired, same-revision CLI allocator experiments on memory-backed trees."""

import argparse
from contextlib import closing
from dataclasses import asdict
import hashlib
import itertools
import json
from pathlib import Path
import platform
import random
import sqlite3
import subprocess
import sys
import tempfile

import benchmark_extended as suite
import benchmark_extended_build as build
import benchmark_extended_history as history
import benchmark_extended_storage as storage
import process_resources


def grid():
    return [suite.Case(*args) for args in itertools.product(
        suite.TASKS, ('broad', 'deep'), suite.FILE_COUNTS, (1, 3, 10))]


def schedule(labels, repetitions, rng):
    orders = list(itertools.permutations(labels))
    if repetitions < 12 or repetitions % len(orders):
        raise ValueError('use at least 12 rounds in complete permutation blocks')
    yield rng.choice(orders)  # One discarded warmup for every participant.
    for _ in range(repetitions // len(orders)):
        rng.shuffle(orders)
        yield from orders


def identify(name, binary):
    symbols = subprocess.check_output(['nm', str(binary)], text=True)
    probe = subprocess.run([str(binary), '--version'], env={'MIMALLOC_SHOW_STATS': '1'},
                           capture_output=True, check=True)
    mi = b'bin S' in probe.stderr
    tc = 'tcmalloc_internal' in symbols and ' T malloc\n' in symbols
    if (mi, tc) != (name == 'mimalloc', name == 'tcmalloc'):
        raise ValueError(f'{binary}: allocator identity mismatch for {name}')
    with tempfile.TemporaryDirectory() as temp:
        stripped = Path(temp) / 'stripped'
        subprocess.run(['strip', '-o', str(stripped), str(binary)], check=True)
        stripped_size = stripped.stat().st_size
    return dict(stripped_size=stripped_size, binary=str(binary), sha256=history.digest(binary), size=binary.stat().st_size,
                probe=probe.stderr.decode(), version=probe.stdout.decode())


def measure(case, binaries, root, fixture, contract, rng):
    commands = {}
    tools = dict(find='find', rg='rg', tar='tar')
    for label, binary in binaries.items():
        variants, cwd, separator = suite.commands(case, fixture, binary, tools)
        commands[label] = variants['xff']
    wanted = suite.expected(case, fixture)
    samples = []
    spec = dict(cwd=str(cwd), stdin=str(fixture / 'empty'), launcher=contract['launcher']['path'],
                cpus=case.cpus, affinity=contract['affinity'][:case.cpus], environment=contract['environment'])
    for number, order in enumerate(schedule(commands, contract['repetitions'], rng)):
        for label in order:
            sample = history.invoke(dict(spec, command=commands[label]), wanted, separator, root / 'failed-output.gz')
            samples.append(dict(sample, label=label, round=number, phase='measured' if number else 'warmup'))
    return dict(case=asdict(case), cwd=str(cwd), commands=commands, samples=samples,
                expected_records=len(wanted), expected_sha256=hashlib.sha256(b'\0'.join(sorted(wanted))).hexdigest())


def startup(binaries, contract, rng, repetitions=60):
    rows = []
    for flag in ('--version', '--help'):
        expected = None
        for number, order in enumerate(schedule(binaries, repetitions, rng)):
            for label in order:
                sample = process_resources.measure_pipeline(
                    [[str(binaries[label]), flag]], launcher=contract['launcher']['path'],
                    environment=contract['environment'])
                output = sample.pop('output')
                if expected is None:
                    expected = output
                if not output or expected != output or sample['exit_codes'] != [0] or sample['stderr_bytes']:
                    raise ValueError(f'{label} {flag} failed startup verification')
                rows.append(dict(sample, label=label, round=number, flag=flag))
    return rows


def collect(args):
    root = args.output.resolve()
    checkout = args.checkout.resolve()
    if root.is_relative_to(checkout) or (root / 'allocator.sqlite').exists():
        raise ValueError('use a new output directory outside the source checkout')
    process_resources.resolve_launcher(args.launcher)
    revision = build.git(checkout, 'rev-parse', 'HEAD')
    labels = ['system', 'mimalloc'] + (['tcmalloc'] if sys.platform == 'linux' else [])
    next(schedule(labels, args.rounds, random.Random(args.seed)))
    builds, binaries = {}, {}
    for label in labels:
        directory = root / 'builds' / label
        proof = build.freeze_build(checkout, directory, revision, args.disk_cache, allocator=label)
        binary = directory / 'xff_full'
        info = identify(label, binary)
        if proof['sha256'] != info['sha256']:
            raise ValueError('allocator build changed during verification')
        builds[label] = dict(info, proof=proof)
        binaries[label] = binary
    if len({build['sha256'] for build in builds.values()}) != len(labels):
        raise ValueError('allocator binaries must be distinct')
    cases = grid()
    rng = random.Random(args.seed)
    rng.shuffle(cases)
    affinity = history.cpu_allocation(10)
    with closing(sqlite3.connect(root / 'allocator.sqlite')) as db, storage.fixture(root) as (fixture, receipt):
        db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT)')
        db.execute('CREATE TABLE cells(name TEXT PRIMARY KEY, value TEXT)')

        def save(key, value):
            with db:
                db.execute('INSERT INTO metadata VALUES (?,?)', (key, json.dumps(value, allow_nan=False)))

        contract = dict(revision=revision, builds=builds, launcher=process_resources.launcher_identity(args.launcher),
                        seed=args.seed, platform=platform.platform(), machine=platform.machine(), storage=receipt,
                        affinity=affinity, repetitions=args.rounds, cases=list(map(asdict, cases)),
                        environment=dict(PATH='/usr/bin:/bin', HOME=str(fixture / 'home'), LC_ALL='C', TZ='UTC'),
                        recipe='allocator-' + suite.DENSE_RECIPE)
        save('contract', contract)
        save('fixtures', suite.prepare(fixture, cases))
        save('before', history.host_context())
        save('startup', startup(binaries, contract, rng))
        for index, case in enumerate(cases, 1):
            row = measure(case, binaries, root, fixture, contract, rng)
            with db:
                db.execute('INSERT INTO cells VALUES (?,?)', (case.key, json.dumps(row, allow_nan=False)))
            print(f'{index}/{len(cases)} {case.key}', flush=True)
        for name, path in binaries.items():
            if history.digest(path) != builds[name]['sha256']:
                raise ValueError(f'{name} changed during measurement')
        save('after', history.host_context())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--checkout', type=Path, default=Path.cwd())
    parser.add_argument('--launcher', type=Path, required=True)
    parser.add_argument('--disk-cache', type=Path, default=Path.home() / '.cache/bazel-disk')
    parser.add_argument('--rounds', type=int, default=12)
    parser.add_argument('--seed', type=int, default=20261218)
    collect(parser.parse_args())


if __name__ == '__main__':
    main()
