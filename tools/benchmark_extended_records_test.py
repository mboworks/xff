# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Reject incomplete, changed, incompatible or incorrectly attributed observations."""

import copy
import gzip
import json
import unittest
from unittest import mock

import benchmark_extended as suite
import benchmark_extended_records as records
from benchmark_extended_test_support import ExtendedFixture


class ExtendedOracleTest(unittest.TestCase):
    def test_alternating_ci_fixtures_keep_independent_complete_grids(self):
        records.oracle.cache_clear()
        self.addCleanup(records.oracle.cache_clear)
        roots = ('/linux/fixture', '/macos/fixture')
        # Simulate all real dense keys without generating millions of files in a unit test.
        with mock.patch.object(suite, 'expected', side_effect=lambda case, root: [str(root).encode()]) as expected:
            def grid(root):
                return [records.oracle(c.name, c.shape, c.files, root) for c in suite.cases(suite.DENSE_RECIPE)]

            linux, macos = map(grid, roots)
            self.assertNotEqual(linux, macos)
            unique = {(c.name, c.shape, c.files) for c in suite.cases(suite.DENSE_RECIPE)}
            self.assertEqual(expected.call_count, len(roots) * len(unique))
            self.assertEqual(grid(roots[0]), linux)
            self.assertEqual(grid(roots[1]), macos)
            self.assertEqual(expected.call_count, len(roots) * len(unique))


class BenchmarkExtendedRecordsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = ExtendedFixture()
        self.addCleanup(self.fixture.close)

    def test_portable_contract_and_platform_must_agree(self):
        for proof in self.fixture.builds.values():
            manifest = proof['manifest']
            manifest.update(profile='portable', target='linux-x86_64-v2-portable')
            manifest['command'].remove('--config=clang_release')
            manifest['command'].append('--config=linux_portable')
        with self.assertRaisesRegex(ValueError, 'profile'):
            self.fixture.record(comparison='parent')
        value = records.make_record(self.fixture.contract, self.fixture.revisions[0], self.fixture.rows(),
                                    self.fixture.builds, 'linux_portable', 'x86_64', 'portable', 'parent')
        wrapper = records.view_report(value, 'traditional')
        self.assertEqual(wrapper['tool_comparisons']['contract']['release_profile'], 'linux-x86_64-v2-portable')
        manifest['command'].remove('--config=linux_portable')
        self.assertFalse(records.production_command(manifest))

    def test_arm64_requires_native_machine_and_profile(self):
        for proof in self.fixture.builds.values():
            manifest = proof['manifest']
            manifest.update(profile='arm64', target='linux-arm64-portable')
            manifest['command'].remove('--config=clang_release')
            manifest['command'].append('--config=linux_arm64_portable')
        def make(machine):
            return records.make_record(self.fixture.contract, self.fixture.revisions[0], self.fixture.rows(),
                                       self.fixture.builds, 'linux_arm64', machine, 'linux_arm64', 'parent')
        with self.assertRaisesRegex(ValueError, 'ARM64'):
            make('x86_64')
        self.fixture.contract['platform'] = 'Linux-test-aarch64'
        wrapper = records.view_report(make('aarch64'), 'traditional')
        self.assertEqual(wrapper['platform'], 'linux_arm64')
        self.assertEqual(wrapper['tool_comparisons']['contract']['release_profile'], 'linux-arm64-portable')

    def test_local_arm64_can_compare_pre_release_revision_with_a_portable_anchor(self):
        earlier, anchor = self.fixture.revisions
        self.fixture.contract['platform'] = 'Linux-test-aarch64'
        anchor['date'] = '2026-12-20T00:00:00Z'
        manifest = self.fixture.builds[anchor['sha']]['manifest']
        manifest.update(profile='arm64', target='linux-arm64-portable')
        manifest['command'].remove('--config=clang_release')
        manifest['command'].append('--config=linux_arm64_portable')

        def make(origin='local'):
            return records.make_record(self.fixture.contract, earlier, self.fixture.rows(), self.fixture.builds,
                                       'linux_arm64', 'aarch64', 'local-arm', 'fixed-anchor', origin=origin)

        wrapper = records.view_report(make(), 'traditional')
        self.assertNotIn('release_profile', wrapper['tool_comparisons']['contract'])
        with self.assertRaisesRegex(ValueError, 'portable build evidence missing'):
            make('ci')
        earlier['date'] = '2026-12-19T23:42:08Z'
        with self.assertRaisesRegex(ValueError, 'portable build evidence missing'):
            make()

    def test_real_retained_bytes_bind_both_views_without_claiming_ci(self):
        value = self.fixture.record()
        records.validate(value)
        for view in ('traditional', 'anchor'):
            wrapper = records.view_report(value, view)
            self.assertEqual(records.benchmark_provenance.describe(wrapper)['state'], 'Verified against Retention')
            self.assertEqual(wrapper['source']['event'], 'local')
        directory = self.fixture.root / 'binaries' / value['revision']['sha']
        (directory / 'xff_full').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'frozen binary changed'):
            records.build_proof(directory, value['revision'])

    def test_versioned_grid_is_bound_and_unknown_or_reduced_contracts_are_rejected(self):
        self.fixture.contract['recipe'] = suite.DENSE_RECIPE
        value = self.fixture.record()
        records.validate(value)
        for mutate in (lambda r: r['contract'].update(recipe='invented'),
                       lambda r: r['contract']['cases'].pop()):
            changed = copy.deepcopy(value)
            mutate(changed)
            changed['identity'] = records.observation_identity(changed)
            with self.assertRaisesRegex(ValueError, 'workload contract changed'):
                records.validate(changed)

    def test_changed_rows_oracle_commands_environment_and_sampling_are_rejected(self):
        value = self.fixture.record()
        mutations = [lambda r: r['rows'].pop(),
                     lambda r: r['rows'][0]['samples'].pop(),
                     lambda r: r['rows'][0].update(expected_records=999),
                     lambda r: r['rows'][0]['environment'].update(TZ='wrong'),
                     lambda r: r['rows'][0]['commands']['xff'].append('--wrong'),
                     lambda r: r['rows'][0]['samples'][0].update(stdout_bytes=1),
                     lambda r: r['rows'][0]['samples'][0].update(exit_codes=[1]),
                     lambda r: r['contract'].update(keep=8),
                     lambda r: r['builds'][r['revision']['sha']]['link_arguments'].remove('-flto=thin')]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                changed = copy.deepcopy(value)
                mutate(changed)
                changed['identity'] = records.observation_identity(changed)
                with self.assertRaises(ValueError):
                    records.validate(changed)

    def test_parent_label_is_stable_and_concrete_parent_is_retained(self):
        value = self.fixture.record(origin='ci', comparison='parent')
        records.validate(value, self.fixture.source())
        view = records.view_report(value, 'anchor')
        self.assertEqual(set(view['tool_comparisons']['tasks'][0]['participants']), {'xff', 'xff-parent'})
        self.assertEqual(view['base'], self.fixture.revisions[-1]['sha'])

    def test_ci_requires_actual_run_attempt_repository_and_first_parent(self):
        value = self.fixture.record(origin='ci', comparison='parent')
        for change in ({'head_sha': 'f' * 40}, {'base_sha': 'f' * 40}, {'run_attempt': 2},
                       {'event': 'pull_request'}, {'repository': {'full_name': 'other/repo'}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                records.validate(value, dict(self.fixture.source(), **change))

    def test_idempotent_retention_preserves_original_proof_and_supports_packed_records(self):
        value = self.fixture.record()
        root = self.fixture.root / 'site'
        path = records.retain(root, value)
        before = path.read_bytes()
        repeated = self.fixture.record()
        self.assertEqual(repeated['identity'], value['identity'])
        records.retain(root, repeated)
        self.assertEqual(path.read_bytes(), before)
        path.with_suffix('.json.gz').write_bytes(gzip.compress(before, mtime=0))
        path.unlink()
        records.retain(root, repeated)
        self.assertEqual(records.read(path), json.loads(before))

    def test_complete_head_can_be_retained_from_failed_workflow(self):
        value = self.fixture.record(origin='ci', comparison='parent')
        path = records.retain(self.fixture.root / 'site', value, self.fixture.source())
        saved = records.read(path)
        self.assertEqual(saved['publication_source']['id'], 12)
        self.assertEqual(saved['origin'], 'ci')

    def test_ci_control_omission_requires_an_explicit_diagnostic_failure(self):
        value = self.fixture.record(origin='ci', comparison='parent')
        value['controls'] = []
        value['identity'] = records.observation_identity(value)
        with self.assertRaisesRegex(ValueError, 'explicit failure'):
            records.validate(value, self.fixture.source())
        value['control_error'] = 'synthetic control failure; complete head retained'
        value['identity'] = records.observation_identity(value)
        records.validate(value, self.fixture.source())


if __name__ == '__main__':
    unittest.main()
