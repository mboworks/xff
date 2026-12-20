# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Test release optimization workload selection and paired estimates."""

import hashlib
from pathlib import Path
import random
import tempfile
import unittest

import benchmark_optimization as experiment


def fixture():
    rows = []
    for flavor, task, case in experiment.workloads(True):
        for batch in (1, 2):
            samples = []
            for number in range(7):
                for opt in (('O2', 'O3') if number % 2 else ('O3', 'O2')):
                    wall = 0.5 if flavor == 'full' else 0.1
                    ratio = 1 if opt == 'O2' else (0.9 if flavor == 'full' else 2)
                    samples.append(dict(label=opt, round=number, exit_codes=[0], stderr_bytes=0, validated_records=3,
                                        elapsed_seconds=wall * ratio if number else 50,
                                        user_cpu_seconds=0.1, system_cpu_seconds=0.2, peak_child_rss_bytes=4096))
            rows.append(dict(flavor=flavor, task=task, shape=case.shape, workers=case.cpus,
                             files=case.files, batch=batch, samples=samples, records=3))
    return rows


class OptimizationTest(unittest.TestCase):
    def test_grid_and_balanced_estimates(self):
        trees = experiment.workloads(False)
        self.assertEqual(len(trees), 44)
        self.assertTrue(all(task != 'archive-tar' or flavor == 'full' for flavor, task, _ in trees))
        cases = experiment.grid(fixture(), True)
        self.assertEqual(len(cases), 8)
        report = experiment.report(cases, repeats=100)
        self.assertEqual(report['both-long']['count'], 4)
        self.assertNotIn('lean-long', report)
        self.assertAlmostEqual(report['both-all']['elapsed_seconds'], (0.9 * 2)**0.5)
        self.assertAlmostEqual(report['both-long']['elapsed_seconds'], 0.9)
        for endpoint in report['both-long']['elapsed_seconds_95']:
            self.assertAlmostEqual(endpoint, 0.9)
        self.assertEqual(report['both-long']['peak_child_rss_bytes'], 1)

    def test_musl_link_uses_baseline_as_denominator_in_both_orders(self):
        rows = fixture()
        for row in rows:
            for sample in row['samples']:
                sample['label'] = experiment.MUSL_LINK[experiment.MACOS.index(sample['label'])]
        cases = experiment.grid(rows, True, experiment.MUSL_LINK)
        report = experiment.report(cases, repeats=100)
        self.assertAlmostEqual(report['both-long']['elapsed_seconds'], 0.9)
        self.assertAlmostEqual(report['lean-all']['elapsed_seconds'], 2)

    def test_arm_matrix_changes_one_factor_and_preserves_reversed_blocks(self):
        rows = fixture()
        rng = random.Random(123)
        for row in rows:
            sample = row['samples'][2]
            row['samples'] = []
            for number, order in enumerate(experiment.orders(experiment.LINUX_ARM64, rng)):
                for label in order:
                    wall = (1.2 if label.startswith('O3') else 1) * (0.8 if label.endswith('mimalloc') else 1)
                    row['samples'].append(dict(sample, label=label, elapsed_seconds=wall, round=number))
        cases = experiment.grid(rows, True, experiment.LINUX_ARM64)
        reports = experiment.comparisons(cases, repeats=100)
        self.assertEqual(len(reports), 4)
        for name, report in reports.items():
            expected = 1.2 if name.startswith('O3') and 'vs O2' in name else 0.8
            self.assertAlmostEqual(report['both-long']['elapsed_seconds'], expected)
        rows[0]['samples'][8:10] = reversed(rows[0]['samples'][8:10])
        with self.assertRaisesRegex(ValueError, 'alternate'):
            experiment.grid(rows, True, experiment.LINUX_ARM64)

    def test_incomplete_duplicate_unbalanced_and_failed_runs_are_rejected(self):
        rows = fixture()
        for invalid in (rows[:-1], rows[:-2], rows + rows[:1]):
            with self.assertRaises(ValueError):
                experiment.grid(invalid, True)
        rows[0]['samples'][4:6] = reversed(rows[0]['samples'][4:6])
        with self.assertRaisesRegex(ValueError, 'alternate'):
            experiment.grid(rows, True)
        rows = fixture()
        rows[0]['samples'][0]['exit_codes'] = [1]
        with self.assertRaisesRegex(ValueError, 'observations'):
            experiment.grid(rows, True)

    def test_large_fixture_independent_hash_and_line_count(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tree = root / 'native/broad/2'
            tree.mkdir(parents=True)
            expected = experiment.large_text(root, 2)
            text = tree / 'item_000000.txt'
            data = text.read_bytes()
            self.assertEqual(len(data), 8 * 1024 * 1024)
            self.assertEqual(data.count(b'status=503'), 1)
            self.assertEqual(expected, [f'{text}\t{hashlib.sha256(data).hexdigest()}\t{len(data.splitlines())}'.encode()])


if __name__ == '__main__':
    unittest.main()
