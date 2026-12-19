# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Release comparison weights and single-host reporting."""

from pathlib import Path
import unittest

import benchmark_extended as suite
import benchmark_release as release


class ReleaseBenchmarkTest(unittest.TestCase):
    def test_warmups_never_count_and_large_trees_are_separate(self):
        rows = []
        labels = ['portable', 'optimized']
        for task in suite.TASKS:
            for files, ratio in ((100, 2), (10000, .5)):
                samples = []
                for label, seconds in zip(labels, [1, ratio], strict=True):
                    for index in range(13):
                        samples.append(dict(label=label, round=index,
                                            elapsed_seconds=seconds if index else 100,
                                            peak_child_rss_bytes=4096))
                rows.append(dict(case=vars(suite.Case(task, 'deep', files, 1)), samples=samples))
        startup = [dict(label=label, flag=flag, round=index, elapsed_seconds=.001 if index else 1)
                   for label in labels for flag in ('--version', '--help') for index in range(2)]
        result = release.summarize(rows, startup, labels)
        ratios = result['ratios']['optimized']
        self.assertAlmostEqual(ratios['all']['seconds'], 1)
        self.assertAlmostEqual(ratios['large']['seconds'], .5)
        self.assertEqual(result['startup_ms']['portable']['--version'], 1)
        self.assertEqual(result['wall_ms']['optimized']['archive-tar/deep/100/1'], 2000)
        native = release.summarize(rows, startup, labels[:1])
        self.assertEqual(native['ratios'], {})
        self.assertEqual(native['cells'], 10)

    def test_same_basename_would_overwrite_a_participant(self):
        with self.assertRaisesRegex(ValueError, 'distinct names'):
            release.collect([Path(__file__)] * 2, None, None, 1, False)


if __name__ == '__main__':
    unittest.main()
