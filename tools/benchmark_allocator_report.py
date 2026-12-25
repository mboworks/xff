#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Render a complete allocator experiment in the SQLite benchmark viewer."""

import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import random
import sqlite3
import statistics

import benchmark_allocator as experiment
import benchmark_database as database
import benchmark_extended_report as extended
import benchmark_landscape as landscape
import benchmark_matrix as matrix


def validate(row, contract, case, orders):
    labels = list(contract['builds'])
    if row['case'] != case or set(row['commands']) != set(labels):
        raise ValueError('wrong allocator cell')
    arguments = set()
    for label, command in row['commands'].items():
        if command[0] != contract['builds'][label]['binary']:
            raise ValueError('unexpected binary')
        arguments.add(tuple(command[1:]))
    if len(arguments) != 1:
        raise ValueError('different workload arguments')
    expected = [(number, label) for number, order in enumerate(orders) for label in order]
    if [(s['round'], s['label']) for s in row['samples']] != expected:
        raise ValueError('missing, reordered or duplicate measurement')
    for sample in row['samples']:
        if (sample['phase'] != ('measured' if sample['round'] else 'warmup')
                or sample['exit_codes'] != [0] or sample['stderr_bytes']
                or sample['validated_records'] != row['expected_records']
                or not math.isfinite(sample['elapsed_seconds']) or sample['elapsed_seconds'] <= 0):
            raise ValueError('invalid allocator observation')


def read(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        meta = {key: json.loads(value) for key, value in db.execute('SELECT key,value FROM metadata')}
        cells = {name: json.loads(value) for name, value in db.execute('SELECT name,value FROM cells')}
    contract = meta['contract']
    for name, binary in contract['builds'].items():
        proof = binary.get('proof')
        if proof and (proof['source']['revision'] != contract['revision'] or proof['allocator'] != name
                      or proof['sha256'] != binary['sha256']):
            raise ValueError('allocator build proof mismatch')
    rng = random.Random(contract['seed'])
    cases = experiment.grid()
    rng.shuffle(cases)
    if ('after' not in meta or set(cells) != {case.key for case in cases}
            or contract['cases'] != [vars(case) for case in cases]):
        raise ValueError('incomplete allocator grid')
    labels = list(contract['builds'])
    if len({build['sha256'] for build in contract['builds'].values()}) != len(labels):
        raise ValueError('duplicate allocator binaries')
    for flag in ('--version', '--help'):
        expected = [(number, label) for number, order in enumerate(experiment.schedule(labels, 60, rng))
                    for label in order]
        if [(s['round'], s['label']) for s in meta['startup'] if s['flag'] == flag] != expected:
            raise ValueError('incomplete startup measurements')
    for case in cases:
        validate(cells[case.key], contract, vars(case), experiment.schedule(labels, contract['repetitions'], rng))
    return meta, cells


def comparison(meta, cells, candidate):
    contract = meta['contract']
    rows = []
    labels = {'system': 'xff-system', candidate: 'xff'}
    for _, row in sorted(cells.items()):
        rows.append(dict(row, commands={name: row['commands'][label] for label, name in labels.items()},
                         samples=[dict(s, label=labels[s['label']]) for s in row['samples'] if s['label'] in labels]))
    report = extended.as_report(rows, dict(contract, keep=contract['repetitions'],
                                          anchor=dict(pr=0, sha=contract['revision'])), 'traditional')
    if not contract['affinity']:
        report['contract']['affinity_by_cpu_count'] = {}
    report['contract'].update(estimator='median', machine=contract['machine'],
                              layouts=[dict(name='allocator', revision=1)])
    stats = {}
    for key, task in zip(sorted(cells), report['tasks'], strict=True):
        left, right = (task['participants'][label]['samples'] for label in ('xff', 'xff-system'))
        low, high = extended.paired_interval(left, right)

        def ratio(field):
            return statistics.median(s[field] for s in left) / statistics.median(s[field] for s in right)

        half = len(left) // 2
        halves = [statistics.geometric_mean(a['elapsed_seconds'] / b['elapsed_seconds']
                                             for a, b in zip(left[i:i + half], right[i:i + half], strict=True))
                  for i in (0, half)]
        stats[key] = dict(time_ratio=ratio('elapsed_seconds'), rss_ratio=ratio('peak_child_rss_bytes'),
                          halves=halves,
                          paired_ratio=statistics.geometric_mean(a['elapsed_seconds'] / b['elapsed_seconds']
                                                                 for a, b in zip(left, right, strict=True)),
                          paired_interval=[low, high])
    return report, stats


def summarize(meta, stats, candidate):
    def group(keys):
        values = [stats[k] for k in keys]
        return dict(cells=len(values), time_ratio=statistics.geometric_mean(v['time_ratio'] for v in values),
                    rss_ratio=statistics.geometric_mean(v['rss_ratio'] for v in values),
                    halves=[statistics.geometric_mean(v['halves'][i] for v in values) for i in (0, 1)],
                    faster=sum(v['paired_interval'][1] < 1 for v in values),
                    slower=sum(v['paired_interval'][0] > 1 for v in values))

    def startup(flag, label):
        return statistics.median(s['elapsed_seconds'] for s in meta['startup']
                                 if s['flag'] == flag and s['label'] == label and s['round'])

    builds = meta['contract']['builds']
    stripped_delta = (builds[candidate]['stripped_size'] - builds['system']['stripped_size']
                      if all('stripped_size' in item for item in builds.values()) else None)
    return dict(stripped_delta_bytes=stripped_delta, all=group(stats), large=group(k for k in stats if int(k.split('/')[2]) >= 10000),
                workers={n: group(k for k in stats if k.endswith('/' + str(n))) for n in (1, 3, 10)},
                tasks={name: group(k for k in stats if k.startswith(name + '/')) for name in experiment.suite.TASKS},
                startup_delta_ms={flag: 1000 * (startup(flag, candidate) - startup(flag, 'system'))
                                  for flag in ('--version', '--help')},
                binary_delta_bytes=meta['contract']['builds'][candidate]['size'] -
                meta['contract']['builds']['system']['size'])


def render(paths, output, renderer):
    output.mkdir(parents=True)
    root = output / 'benchmarks'
    catalog, summaries, reports = [], {}, []
    for path in paths:
        meta, cells = read(path)
        contract = meta['contract']
        for candidate, build in contract['builds'].items():
            if candidate == 'system':
                continue
            name = contract['platform'] + ' / ' + candidate + ' vs system'
            if name in summaries:
                raise ValueError('use separate output directories for repeated runs on the same platform')
            report, stats = comparison(meta, cells, candidate)
            summaries[name] = summarize(meta, stats, candidate)
            relative = f'experiments/{len(catalog)}/'
            directory = root / relative
            directory.mkdir(parents=True)
            wrapper = dict(kind='backfill', purpose='local-addition', series=name, head=contract['revision'],
                           tool_comparisons=report, evidence=meta, cells=cells, statistics=stats)
            (directory / 'report.json').write_text(database.encoded(wrapper))
            measured = meta['before']['utc']
            catalog.append(dict(platform=name, platform_name=contract['platform'], dataset_type='Allocator experiment',
                                commit=contract['revision'], measured=measured, date=measured, source='allocator',
                                source_label='Allocator experiments', local=True, label=candidate + ' vs system',
                                identity=contract['platform'], allocator_stats=stats, allocator_summary=summaries[name],
                                report=relative, figures=relative + 'landscape.json',
                                binary=dict(state='Not verified', sha256=build['sha256'],
                                            reason='Local allocator probe and hashes recorded. No retention check.')))
            reports.append(matrix.relative_results(report))
    order = landscape.common_task_order(reports)
    for entry in catalog:
        (root / entry['figures']).write_text(database.encoded(dict(task_order=order)))
    (root / 'catalog.json').write_text(database.encoded(catalog))
    database.publish(root, renderer, preview_exports=True, verification_report=output / 'verification.json')
    (output / 'summary.json').write_text(json.dumps(summaries, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('databases', nargs='+', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--renderer', required=True, type=Path)
    args = parser.parse_args()
    render(args.databases, args.output, args.renderer)
