# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Check release training, profile isolation and output validation without invoking a compiler."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import release_pgo as pgo
import release_smoke as smoke


class ReleaseTrainingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.raw = self.root / 'run.profraw'
        self.tool = self.root / 'xff'
        self.case = pgo.Workload('files', 1, ['-print0'], self.root, [b'a', b'b'])
        self.output = self.root / 'training.profdata'

    def test_flat_fixture(self):
        cases = list(pgo.flat_workloads(self.root, count=16))
        for jobs in (1, 3):
            selected = [task for task in cases if task.jobs == jobs]
            self.assertEqual(len(selected), 7)
            self.assertEqual({task.name for task in selected},
                             {'flat-all', 'flat-txt', 'mime-layer', 'mime-field', 'mime-glob'})
            for case in selected:
                self.assertIn(f'--jobs={jobs}', case.args)
                self.assertIn('--no-config', case.args)
                self.assertEqual(len(case.expected), 16 if case.name == 'flat-all' else 8)
                for row in case.expected:
                    name = os.fsdecode(row.split(b'\t')[0])
                    self.assertTrue((case.directory / name).is_file())
                    if case.name == 'mime-field':
                        self.assertTrue(row.endswith(b'\ttext/plain'))

    def test_checks_program_and_records_before_accepting_profile(self):
        for exit_code, err, data, profile, message in [
                (1, b'', b'a\0b\0', b'x', 'command failed'),
                (0, b'warn', b'a\0b\0', b'x', 'command failed'),
                (0, b'', b'a\0b', b'x', 'separator'),
                (0, b'', b'a\0a\0', b'x', 'oracle'),
                (0, b'', b'a\0b\0', None, 'no profile'),
                (0, b'', b'a\0b\0', b'', 'no profile')]:
            self.raw.unlink(missing_ok=True)

            def invoke(args, **kwargs):
                if profile is not None:
                    Path(kwargs['env']['LLVM_PROFILE_FILE']).write_bytes(profile)
                return subprocess.CompletedProcess(args, exit_code, data, err)

            with (self.subTest(message=message, profile=profile),
                  mock.patch.object(pgo.subprocess, 'run', side_effect=invoke),
                  self.assertRaisesRegex(ValueError, message)):
                pgo.run(self.tool, self.case, self.raw)

    def test_never_reuses_previous_profiles(self):
        self.raw.write_bytes(b'old')
        self.output.write_bytes(b'old')
        with self.assertRaisesRegex(ValueError, 'reuse'):
            pgo.run(self.tool, self.case, self.raw)
        with self.assertRaisesRegex(ValueError, 'fresh'):
            pgo.train({}, Path('llvm-profdata'), self.output)

    def test_train_both_tools_in_one_fresh_profile(self):
        full = self.root / 'xff_full'
        self.tool.write_bytes(b'lean')
        full.write_bytes(b'full')
        binaries = {'xff': self.tool, 'xff_full': full}
        archive = pgo.Workload('archive-tar', 3, ['-print'], self.root, [b'c'], b'\n')
        merger = self.root / 'profdata'
        profiles = []

        def invoke(args, **kwargs):
            if args[0] == merger:
                if args[1] == 'merge':
                    self.assertEqual(args[2:6], ['--failure-mode', 'any', '-o', self.output])
                    self.assertEqual(args[6:], profiles)
                    self.assertEqual([p.read_bytes() for p in profiles], [b'lean', b'full', b'full'])
                    self.output.write_bytes(b'joined')
                return subprocess.CompletedProcess(args, 0, 'LLVM version 23', '')
            profile = Path(kwargs['env']['LLVM_PROFILE_FILE'])
            self.assertNotIn(profile, profiles)
            profiles.append(profile)
            profile.write_bytes(args[0].read_bytes())
            result = b'b\0a\0' if args[1] == '-print0' else b'c\n'
            return subprocess.CompletedProcess(args, 0, result, b'')

        with (mock.patch.object(pgo, 'workloads', return_value=[self.case, archive]),
              mock.patch.object(pgo.subprocess, 'run', side_effect=invoke),
              mock.patch.object(os, 'sched_getaffinity', return_value={3, 5, 7, 9}, create=True),
              mock.patch.object(os, 'sched_setaffinity', create=True) as affinity):
            receipt = pgo.train(binaries, merger, self.output)
        self.assertEqual(affinity.call_args_list,
                         [mock.call(0, [3]), mock.call(0, [3, 5, 7]), mock.call(0, {3, 5, 7, 9})])
        self.assertEqual(receipt['commands'], {'xff': {'files': 1}, 'xff_full': {'files': 1, 'archive-tar': 1}})
        self.assertEqual(receipt['profile_sha256'], pgo.digest(self.output))
        self.assertTrue(all(not p.exists() for p in profiles))

    def test_training_failure_restores_affinity_and_skips_merge(self):
        with (mock.patch.object(pgo, 'workloads', return_value=[self.case]),
              mock.patch.object(pgo, 'run', side_effect=ValueError('wrong records')),
              mock.patch.object(pgo.subprocess, 'run') as merge,
              mock.patch.object(os, 'sched_getaffinity', return_value={1, 7}, create=True),
              mock.patch.object(os, 'sched_setaffinity', create=True) as affinity,
              self.assertRaisesRegex(ValueError, 'wrong records')):
            pgo.train({'xff': self.tool}, Path('llvm-profdata'), self.output)
        affinity.assert_called_with(0, {1, 7})
        merge.assert_not_called()
        self.assertFalse(self.output.exists())


class ReleaseSectionsTest(unittest.TestCase):
    header = 'Machine: Advanced Micro Devices X86-64\nELF64 little endian\n'
    optimized = header + 'INTERP\n(NEEDED) [libc.so.6]\nGLIBC_2.39\n.text.hot .text.unlikely .text.split\n'
    portable = header + 'GNU_STACK 0x0 0x0 0x0 0x0 0x800000\n'

    def check_elf(self, profile, elf):
        with mock.patch.object(smoke.subprocess, 'check_output', return_value=elf) as inspect:
            smoke.check_linux_linkage('binary', profile)
            self.assertIn('S', inspect.call_args.args[0][1])

    def test_only_optimized_binaries_require_all_three_sections(self):
        self.check_elf('optimized', self.optimized)
        self.check_elf('portable', self.portable)
        self.check_elf('arm64', self.portable.replace('Advanced Micro Devices X86-64', 'AArch64'))
        for section in ('.text.hot', '.text.unlikely', '.text.split'):
            with self.subTest(section=section), self.assertRaisesRegex(RuntimeError, 'missing'):
                self.check_elf('optimized', self.optimized.replace(section, section + '.other'))

    def test_instrumented_binaries_fail_even_with_the_expected_text_sections(self):
        for profile, elf in [('optimized', self.optimized), ('portable', self.portable)]:
            with self.subTest(profile=profile), self.assertRaisesRegex(RuntimeError, 'profiling counters'):
                self.check_elf(profile, elf + '__llvm_prf_cnts\n')


if __name__ == '__main__':
    unittest.main()
