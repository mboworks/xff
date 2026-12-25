# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Allocator identity, balanced trials and candidate-over-system chart semantics."""

from argparse import Namespace
from collections import Counter
from contextlib import nullcontext
import itertools
from pathlib import Path
import random
import tempfile
import unittest
from unittest import mock

import benchmark_allocator as experiment
import benchmark_allocator_report as report
import benchmark_extended_build as build
import benchmark_matrix as matrix


class AllocatorTest(unittest.TestCase):
    def test_full_grid_and_balanced_order(self):
        cases = experiment.grid()
        self.assertEqual(len({case.key for case in cases}), 390)
        self.assertEqual({case.cpus for case in cases}, {1, 3, 10})
        for count in (2, 3):
            orders = list(experiment.schedule(range(count), 12, random.Random(0)))
            self.assertEqual(len(orders), 13)
            for block in (orders[1:7], orders[7:]):
                self.assertEqual(Counter(block), {p: 3 if count == 2 else 1 for p in itertools.permutations(range(count))})
        with self.assertRaises(ValueError):
            list(experiment.schedule(range(3), 13, random.Random(0)))

    def test_build_cannot_reuse_another_allocator(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'build.json').write_text('{"allocator":"system"}')
            with self.assertRaisesRegex(ValueError, 'allocator mismatch'):
                build.freeze_build(root, root, 'revision', root, allocator='mimalloc')

    def test_faster_candidate_positive_height_and_unchanged_baseline(self):
        labels = ['system', 'mimalloc', 'tcmalloc']
        case = experiment.grid()[0]
        orders = list(experiment.schedule(labels, 12, random.Random(0)))
        contract = dict(revision='0' * 40, cases=[vars(case)], recipe='test', platform='linux',
                        machine='x86_64', repetitions=12, affinity=[0],
                        builds={name: dict(binary=name) for name in labels})
        row = dict(case=vars(case), commands={label: [label, '.'] for label in labels},
                   cwd='/fixture', expected_records=1, expected_sha256='a' * 64, samples=[])
        for number, order in enumerate(orders):
            for label in order:
                seconds = dict(system=1, mimalloc=.75, tcmalloc=2)[label]
                row['samples'].append(dict(label=label, round=number, phase='measured' if number else 'warmup',
                                           exit_codes=[0], stderr_bytes=0, validated_records=1,
                                           elapsed_seconds=seconds if number else 999, peak_child_rss_bytes=100))
        experiment_meta = dict(contract=contract)
        report.validate(row, contract, vars(case), orders)
        for label, ratio in [('mimalloc', .75), ('tcmalloc', 2)]:
            model, stats = report.comparison(experiment_meta, {case.key: row}, label)
            result, = matrix.relative_results(model)
            self.assertEqual(result['reference'], 'xff-system')
            self.assertEqual(result['xff_over_reference'], ratio)
            self.assertEqual(stats[case.key]['paired_interval'], [ratio, ratio])
            self.assertEqual(model['contract']['cpu_counts'], [1])
        row['commands']['mimalloc'].append('--jobs=3')
        with self.assertRaisesRegex(ValueError, 'different workload'):
            report.validate(row, contract, vars(case), orders)
        row['commands']['mimalloc'].pop()
        row['samples'].pop()
        with self.assertRaisesRegex(ValueError, 'missing'):
            report.validate(row, contract, vars(case), orders)

    def test_collect_and_read_require_every_cell(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = Namespace(output=root / 'run', checkout=root / 'source', launcher=root / 'launcher',
                             disk_cache=root, seed=5, rounds=12)
            args.launcher.touch(mode=0o755)
            cases = [experiment.suite.Case('files-exact', 'deep', 10, 1)]

            def freeze(checkout, directory, revision, cache, *, allocator):
                directory.mkdir(parents=True)
                path = directory / 'xff_full'
                path.write_text(allocator)
                return dict(allocator=allocator, sha256=build.digest(path), source=dict(revision=revision))

            def identify(label, binary):
                return dict(binary=str(binary), sha256=build.digest(binary))

            def sample(spec, wanted, separator, failure):
                return dict(validated_records=len(wanted), elapsed_seconds=1, exit_codes=[0], stderr_bytes=0)

            with mock.patch.object(experiment, 'grid', return_value=cases), \
                    mock.patch.object(build, 'git', return_value='a' * 40), \
                    mock.patch.object(build, 'freeze_build', side_effect=freeze), \
                    mock.patch.object(experiment, 'identify', side_effect=identify), \
                    mock.patch.object(experiment.storage, 'fixture', return_value=nullcontext((root / 'fixture', {}))), \
                    mock.patch.object(experiment.history, 'host_context', return_value={}), \
                    mock.patch.object(experiment.history, 'cpu_allocation', return_value=[]), \
                    mock.patch.object(experiment.history, 'invoke', side_effect=sample), \
                    mock.patch.object(experiment.process_resources, 'measure_pipeline',
                                      side_effect=lambda *a, **kw: dict(output=b'xff', exit_codes=[0], stderr_bytes=0)):
                experiment.collect(args)
                meta, rows = report.read(args.output / 'allocator.sqlite')
                self.assertEqual(set(rows), {cases[0].key})
                self.assertEqual(meta['contract']['revision'], 'a' * 40)
            with self.assertRaisesRegex(ValueError, 'incomplete allocator grid'):
                report.read(args.output / 'allocator.sqlite')


if __name__ == '__main__':
    unittest.main()
