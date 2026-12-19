#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Compare one to three frozen full release binaries on one native host."""

import argparse
import gzip
import json
from pathlib import Path
import platform
import random
import statistics
import subprocess

import benchmark_allocator as experiment
import benchmark_extended as suite
import benchmark_extended_ci as ci
import benchmark_extended_history as history
import benchmark_extended_storage as storage
import process_resources


def summarize(rows, startup, labels):
    """Weight each workload equally. Compare within a host and preserve both balanced halves."""
    by_label = {}
    for label in labels:
        medians = {}
        for row in rows:
            samples = [s for s in row['samples'] if s['label'] == label and s['round']]
            times = [s['elapsed_seconds'] for s in samples]
            half = len(times) // 2
            medians[suite.Case(**row['case'])] = dict(
                seconds=statistics.median(times), first=statistics.median(times[:half]),
                second=statistics.median(times[half:]),
                rss=statistics.median(s['peak_child_rss_bytes'] for s in samples))
        by_label[label] = medians

    def aggregate(label, cases):
        reference = by_label[labels[0]]
        return {field: statistics.geometric_mean(by_label[label][case][field] / reference[case][field]
                                                for case in cases)
                for field in ('seconds', 'first', 'second', 'rss')}

    cases = list(by_label[labels[0]])
    groups = {'all': cases, 'large': [case for case in cases if case.files >= 10000]}
    groups.update({task: [case for case in cases if case.name == task] for task in suite.TASKS})
    groups.update({f'workers-{n}': [case for case in cases if case.cpus == n] for n in sorted({case.cpus for case in cases})})
    return dict(
        reference=labels[0],
        cells=len(cases),
        startup_ms={label: {flag: 1000 * statistics.median(
            s['elapsed_seconds'] for s in startup if s['round'] and s['flag'] == flag and s['label'] == label)
                            for flag in ('--version', '--help')} for label in labels},
        wall_ms={label: {case.key: 1000 * values['seconds'] for case, values in data.items()}
                 for label, data in by_label.items()},
        ratios={label: {key: aggregate(label, group) for key, group in groups.items()}
                for label in labels[1:]})


def collect(paths, launcher, output, seed, hosted):
    binaries = {path.name: path.resolve(strict=True) for path in paths}
    if len(paths) != len(binaries) or not 1 <= len(binaries) <= 3:
        raise ValueError('supply one to three executables with distinct names')
    identities = {}
    for label, path in binaries.items():
        extras = subprocess.check_output([path, '--no-config', '--help=extras'], text=True)
        if not any('archive ' in line and '[built into this binary]' in line for line in extras.splitlines()):
            raise ValueError(f'{label} requires the full binary')
        identities[label] = dict(sha256=history.digest(path), size=path.stat().st_size)
    if len({item['sha256'] for item in identities.values()}) != len(paths):
        raise ValueError('duplicate binary')
    output.mkdir(parents=True, exist_ok=False)
    # CI uses the same logical CPU contract as the extended benchmark jobs.
    workers = (1, 3) if hosted else (1, 3, 10)
    sizes = (100, 1000, 10000) if hosted else (100, 1000, 10000, 50000)
    cases = [case for case in experiment.grid() if case.files in sizes and case.cpus in workers]
    rng = random.Random(seed)
    rng.shuffle(cases)
    with storage.fixture(output) as (fixture, receipt):
        contract = dict(affinity=ci.cpu_allocation(max(workers), ci=hosted), repetitions=12, seed=seed,
                        launcher=process_resources.launcher_identity(launcher), storage=receipt,
                        platform=platform.platform(), binaries=identities, recipe=suite.DENSE_RECIPE,
                        environment=dict(PATH='/usr/bin:/bin', HOME=str(fixture / 'home'), LC_ALL='C', TZ='UTC'))
        fixtures = suite.prepare(fixture, cases)
        startup = experiment.startup(binaries, contract, rng)
        rows = []
        with gzip.open(output / 'samples.jsonl.gz', 'xt') as stream:
            print(json.dumps(dict(contract=contract, fixtures=fixtures, startup=startup)), file=stream)
            for i, case in enumerate(cases, 1):
                row = experiment.measure(case, binaries, output, fixture, contract, rng)
                print(json.dumps(row), file=stream)
                rows.append(row)
                print(f'{i}/{len(cases)} {case.key}', flush=True)
    for label, path in binaries.items():
        if history.digest(path) != identities[label]['sha256']:
            raise ValueError(f'{label} changed during measurement')
    summary = summarize(rows, startup, list(binaries))
    summary.update(platform=contract['platform'], seed=seed, binaries=identities,
                   samples_sha256=history.digest(output / 'samples.jsonl.gz'))
    (output / 'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binaries', type=Path, nargs='+', help='reference first, then candidates')
    parser.add_argument('--launcher', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=20261218)
    parser.add_argument('--ci', action='store_true', help='use 1/3 workers and up to 10,000 files')
    args = parser.parse_args()
    collect(args.binaries, args.launcher.resolve(strict=True), args.output.resolve(), args.seed, args.ci)


if __name__ == '__main__':
    main()
