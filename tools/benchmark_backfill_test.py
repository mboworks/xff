# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""A fixed host series builds before measuring and resumes without mixing contracts."""

import argparse
import contextlib
import copy
from datetime import datetime
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import benchmark_backfill as backfill


class BenchmarkBackfillTest(unittest.TestCase):
    def test_only_build_sidecars_bypass_a_shared_offline_database(self):
        import benchmark_offline_store as offline
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'binaries'
            offline.initialize(root)
            report = root / 'batch' / 'report.json'
            backfill.write_json(report, {'measurement': 1})
            self.assertFalse(report.exists())
            self.assertEqual(offline.read(report), {'measurement': 1})
            sidecar = root / 'batch' / 'binaries' / ('a' * 40) / 'build.json'
            sidecar.parent.mkdir(parents=True)
            backfill.write_json(sidecar, {'sha256': 'binary'})
            self.assertEqual(json.loads(sidecar.read_text()), {'sha256': 'binary'})

    def test_resource_launcher_is_frozen_in_the_environment_and_hash_drift_stops_resume(self):
        identity = {'path': '/native-launcher', 'sha256': 'a' * 64,
                    'memory_method': 'native fork/wait4 v1', 'wall_method': 'native boundary included'}
        with mock.patch.object(backfill.compare, 'tool_info', return_value={'status': 'available'}), \
                mock.patch.object(backfill.process_resources, 'launcher_identity', return_value=identity) as launcher:
            expected = backfill.environment(Path('/native-launcher'))
        launcher.assert_called_once_with(Path('/native-launcher'))
        self.assertEqual(expected['resource_launcher'], identity)
        changed = copy.deepcopy(expected)
        changed['resource_launcher']['sha256'] = 'b' * 64
        with mock.patch.object(backfill, 'environment', return_value=changed) as environment:
            with self.assertRaisesRegex(ValueError, r'resource_launcher.sha256'):
                backfill.check_environment(expected)
        environment.assert_called_once_with('/native-launcher')

    def test_progress_uses_local_time_at_emission_and_revision_position(self):
        output = io.StringIO()
        with mock.patch.object(backfill, 'datetime') as clock, contextlib.redirect_stderr(output):
            clock.now.side_effect = [datetime(2026, 10, 2, 20, 57, 13), datetime(2026, 10, 2, 20, 57, 14)]
            backfill.log_progress('Scale 8/39', 10, 17)
            backfill.log_progress('Complete', 10, 17)
            self.assertEqual(clock.now.call_args_list, [mock.call(), mock.call()])
        self.assertEqual(output.getvalue().splitlines(), [
            '20261002 205713 10/17 Scale 8/39', '20261002 205714 10/17 Complete'])

    def test_nested_run_progress_keeps_workers_and_files_before_run_details(self):
        output = io.StringIO()
        with mock.patch.object(backfill, 'datetime') as clock, contextlib.redirect_stderr(output):
            clock.now.return_value = datetime(2026, 10, 4, 13, 1, 36)
            progress = backfill.compare.MeasurementProgress(
                write=lambda message: backfill.log_progress(message, 5, 9))
            progress('Workers: 1 Files: 100,000 Run: 5/10; broad/fuzzy-list-hdn; fzf; sample: 4/9', force=True)
        self.assertEqual(output.getvalue().splitlines(), [
            '20261004 130136 5/9 Workers: 1 Files: 100,000 Run: 5/10; broad/fuzzy-list-hdn; fzf; sample: 4/9'])

    def args(self, root):
        return argparse.Namespace(repo=root, output=root / 'results', series='test-mac',
                                  purpose='local-addition', history_platform=None,
                                  revision=['main'], revisions_file=None, history_root=None,
                                  files=[10], cpus=[1, 3, 10], depth=4, repetitions=3, keep=2,
                                  require_cpu_affinity=False, fixture_parent=root,
                                  require_memory=False, disk_cache=None, build_library_path=None)

    def batch(self):
        return {'identity': 'batch', 'contract': {
            'series': 'test-mac', 'environment': {'host': 'same'},
            'platform': 'macos', 'purpose': 'local-addition', 'replacement_target': None,
            'allocation': {'kind': 'workers', 'cpu_ids': None, 'required': False},
            'revisions': [{'sha': 'a' * 40, 'subject': '<first>'}, {'sha': 'b' * 40, 'subject': 'second'}],
            'files': [10], 'cpus': [1, 3, 10], 'depth': 4, 'repetitions': 3, 'retained': 2,
            'storage': {'parent': '/tmp', 'memory_required': False}, 'require_cpu_affinity': False}}

    def report(self):
        return {'schema': 1, 'tools': {'xff': {'sha256': 'binary'}}, 'contract': {}, 'tasks': []}

    def test_revisions_are_resolved_deduplicated_and_sorted_by_commit_date(self):
        def git(repo, *args):
            if args[0] == 'rev-parse':
                return {'main^{commit}': 'b' * 40, 'older^{commit}': 'a' * 40}[args[-1]]
            if args[2] == '--format=%cI':
                return '2026-10-02T00:00:00+00:00' if args[-1][0] == 'b' else '2026-10-01T00:00:00+00:00'
            return 'subject'
        with mock.patch.object(backfill, 'git', side_effect=git):
            selected = backfill.revisions(Path('/repo'), ['main', 'older', 'main'])
        self.assertEqual([item['sha'] for item in selected], ['a' * 40, 'b' * 40])
        with self.assertRaisesRegex(ValueError, 'select revisions'):
            backfill.revisions(Path('/repo'), [])

    def test_history_selection_uses_only_the_requested_platform(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for platform in ('macos', 'linux', 'linux_portable', 'linux_arm64'):
                folder = root / 'runs/1/1' / platform
                folder.mkdir(parents=True)
                (folder / 'report.json').write_text(json.dumps({
                    'head': platform, 'platform': platform, 'tool_comparisons': {
                        'contract': {'platform': 'macOS' if platform == 'macos' else 'Linux'}}}))
            for platform in ('macos', 'linux', 'linux_portable', 'linux_arm64'):
                with self.subTest(platform=platform), mock.patch.object(
                        backfill, 'git', side_effect=['a' * 40, '2026-10-01T00:00:00+00:00', 'subject']) as git:
                    self.assertEqual(len(backfill.revisions(root, [], root, platform)), 1)
                    self.assertEqual(git.call_args_list[0].args[-1], platform + '^{commit}')

    def test_release_campaign_freezes_native_profile_without_relaxing_local_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = self.args(root)
            args.series = 'github-ci-linux_arm64'
            with self.assertRaisesRegex(ValueError, 'series'):
                backfill.make_contract(args)
            args.purpose = 'ci-replacement'
            args.campaign_platform = 'linux_arm64'
            revision = dict(sha='a' * 40, date='2026-12-20T01:00:00Z')
            with mock.patch.object(backfill, 'revisions', return_value=[revision]), \
                    mock.patch.object(backfill, 'environment', return_value={'machine': 'aarch64'}), \
                    mock.patch.object(backfill, 'driver_identity', return_value={'driver': 'same'}), \
                    mock.patch.object(backfill, 'allocation_policy', return_value={'required': True}), \
                    mock.patch.object(backfill.compare, 'fixture_storage', return_value={'parent': '/tmp'}), \
                    mock.patch.object(backfill.shutil, 'which', return_value='/usr/bin/true'), \
                    mock.patch.object(backfill.subprocess, 'check_output', return_value='bazel 9'):
                contract = backfill.make_contract(args, campaign='campaign-digest')
            self.assertEqual(contract['platform'], 'linux_arm64')
            self.assertEqual(contract['replacement_target'], args.series)
            self.assertEqual(contract['build']['profile'], 'arm64')
            self.assertEqual(contract['build']['config'], 'linux_arm64_portable')
            self.assertEqual(contract['build']['startup_flags'], ['--nosystem_rc', '--nohome_rc'])

    def test_hosted_checkout_fetches_historical_files_missing_from_filtered_driver(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source, driver, checkout = root / 'source', root / 'driver', root / 'checkout'
            source.mkdir()
            backfill.git(source, 'init', '-b', 'main')
            for key, value in (('user.name', 'Test'), ('user.email', 'test@example.invalid'),
                               ('commit.gpgsign', 'false'), ('core.hooksPath', '/dev/null'),
                               ('core.excludesFile', '/dev/null'), ('uploadpack.allowFilter', 'true'),
                               ('uploadpack.allowAnySHA1InWant', 'true')):
                backfill.git(source, 'config', key, value)
            for version in ('historical', 'driver'):
                (source / 'source.txt').write_text(version)
                backfill.git(source, 'add', 'source.txt')
                backfill.git(source, 'commit', '-m', version)
            backfill.git(root, 'clone', '--filter=blob:none', source.as_uri(), str(driver))
            revision = backfill.git(driver, 'rev-parse', 'HEAD^')
            blob = backfill.git(source, 'rev-parse', revision + ':source.txt')
            missing = backfill.git(driver, 'rev-list', '--objects', '--missing=print', 'HEAD')
            self.assertIn('?' + blob, missing.splitlines())
            backfill.checkout_revision(driver, checkout, revision, hosted=True)
            self.assertEqual(backfill.checkout_identity(checkout, revision)['tree'],
                             backfill.git(source, 'rev-parse', revision + '^{tree}'))
            self.assertEqual((checkout / 'source.txt').read_text(), 'historical')
            self.assertEqual((driver / 'source.txt').read_text(), 'driver')

    def test_plan_is_immutable_and_changed_host_or_grid_refuses_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = self.args(root)
            revisions = [dict(item, date='2026-12-20T00:00:00Z') for item in self.batch()['contract']['revisions']]
            with mock.patch.object(backfill, 'revisions', return_value=revisions), \
                    mock.patch.object(backfill, 'host_platform', return_value='linux'), \
                    mock.patch.object(backfill, 'environment', return_value={'host': 'one', 'machine': 'x86_64'}) as environment, \
                    mock.patch.object(backfill, 'driver_identity', return_value={'driver': 'same'}), \
                    mock.patch.object(backfill, 'allocation_policy', return_value=self.batch()['contract']['allocation']), \
                    mock.patch.object(backfill.compare, 'fixture_storage', return_value={'parent': '/tmp'}), \
                    mock.patch.object(backfill.shutil, 'which', return_value='/usr/bin/true'), \
                    mock.patch.object(backfill.subprocess, 'check_output', return_value='bazel version'):
                first = backfill.prepare(args)
                self.assertEqual(first['contract']['purpose'], 'local-addition')
                self.assertIsNone(first['contract']['replacement_target'])
                self.assertEqual(first['contract']['cpus'], [1, 3, 10])
                self.assertEqual(first['contract']['build']['config'], 'linux_optimized')
                self.assertEqual(first['contract']['build']['profile'], 'optimized')
                self.assertEqual(first, backfill.prepare(args))
                environment.return_value['host'] = 'two'
                with self.assertRaisesRegex(ValueError, r'environment.host'):
                    backfill.prepare(args)
                environment.return_value['host'] = 'one'
                args.cpus = [1, 8]
                with self.assertRaisesRegex(ValueError, 'cpus'):
                    backfill.prepare(args)

                # A single offline campaign can include both sides of the transition.
                revisions[0]['date'] = '2026-12-18T00:00:00Z'
                mixed = backfill.make_contract(args)
                self.assertIsNone(backfill.release_profile(mixed, revisions[0]['sha']))
                self.assertEqual(backfill.release_profile(mixed, revisions[1]['sha']), 'optimized')

    def test_invalid_plan_never_builds_or_measures(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.args(Path(directory))
            for field, value in (('series', '../bad'), ('files', [0]), ('cpus', [1, 1]), ('keep', 4)):
                invalid = copy.copy(args)
                setattr(invalid, field, value)
                with self.subTest(field=field), self.assertRaises(ValueError):
                    backfill.prepare(invalid)
            with mock.patch.object(backfill.compare, 'cpu_allocation', side_effect=ValueError('undersized')), \
                    mock.patch.object(backfill, 'revisions') as revisions:
                with self.assertRaisesRegex(ValueError, 'undersized'):
                    backfill.prepare(args)
                revisions.assert_not_called()
            args.cpus = None
            with self.assertRaisesRegex(ValueError, 'explicit --cpus'):
                backfill.prepare(args)

    def test_ci_replacement_requires_hosted_matching_allocations_and_linux_storage(self):
        args = self.args(Path('/unused'))
        args.purpose = 'ci-replacement'
        with mock.patch.object(backfill, 'host_platform', return_value='macos'), \
                mock.patch.object(backfill.compare, 'cpu_allocation', return_value=None), \
                mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'GitHub-hosted'):
                backfill.allocation_policy(args, [1, 3])
        for platform, cpus in (('macos', [1, 3]), ('linux', [1, 3])):
            with self.subTest(platform=platform), mock.patch.object(backfill, 'host_platform', return_value=platform), \
                    mock.patch.object(backfill.compare, 'cpu_allocation', return_value=None if platform == 'macos' else [0, 1, 2]), \
                    mock.patch.dict(os.environ, {'GITHUB_ACTIONS': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted'}):
                args.require_memory = platform == 'linux'
                policy = backfill.allocation_policy(args, cpus)
                self.assertEqual(policy['kind'], 'workers' if platform == 'macos' else 'logical-cpus')
                self.assertEqual(policy['required'], platform == 'linux')
                with self.assertRaisesRegex(ValueError, 'requires allocations'):
                    backfill.allocation_policy(args, [1, 8])
                if platform == 'linux':
                    args.require_memory = False
                    with self.assertRaisesRegex(ValueError, 'memory-backed'):
                        backfill.allocation_policy(args, cpus)

    def test_physical_core_selection_respects_affinity_packages_and_smt(self):
        with tempfile.TemporaryDirectory() as directory:
            topology = Path(directory)
            for cpu, package, core in ((0, 0, 0), (1, 0, 1), (4, 0, 0), (5, 0, 1), (8, 1, 0)):
                path = topology / f'cpu{cpu}/topology'
                path.mkdir(parents=True)
                (path / 'physical_package_id').write_text(str(package))
                (path / 'core_id').write_text(str(core))
            self.assertEqual(backfill.physical_cpus({0, 1, 4, 5, 8}, topology), [0, 1, 8])
            self.assertEqual(backfill.physical_cpus({4, 5, 8}, topology), [4, 5, 8])
            with self.assertRaisesRegex(ValueError, 'cannot identify physical core'):
                backfill.physical_cpus({9}, topology)
            (topology / 'cpu8/topology/core_id').write_text('-1')
            with self.assertRaisesRegex(ValueError, 'unknown physical topology'):
                backfill.physical_cpus({8}, topology)

    def test_local_linux_cannot_use_smt_siblings_to_satisfy_core_count(self):
        args = self.args(Path('/unused'))
        with mock.patch.object(backfill, 'host_platform', return_value='linux'), \
                mock.patch.object(backfill.compare, 'cpu_allocation') as allocation, \
                mock.patch.object(backfill.os, 'sched_getaffinity', return_value=set(range(8)), create=True), \
                mock.patch.object(backfill, 'physical_cpus', return_value=[0, 2, 4, 6]):
            policy = backfill.allocation_policy(args, [1, 4])
            allocation.assert_called_once_with(4, True)
            self.assertEqual(policy, {'kind': 'physical-cores', 'cpu_ids': [0, 2, 4, 6], 'required': True})
            with self.assertRaisesRegex(ValueError, 'only 4 available'):
                backfill.allocation_policy(args, [1, 6])

    def test_pinning_restores_the_original_mask_on_failure(self):
        with mock.patch.object(backfill.os, 'sched_getaffinity', side_effect=[{0, 1, 2, 3}, {0, 2}], create=True), \
                mock.patch.object(backfill.os, 'sched_setaffinity', create=True) as pin:
            with self.assertRaisesRegex(ValueError, 'measurement failed'):
                with backfill.pinned_cpus([0, 2]):
                    pin.assert_called_once_with(0, [0, 2])
                    raise ValueError('measurement failed')
            self.assertEqual(pin.call_args_list[-1], mock.call(0, {0, 1, 2, 3}))

    @unittest.skipUnless(sys.platform == 'linux', 'Linux affinity required')
    def test_child_inherits_physical_core_mask(self):
        original = os.sched_getaffinity(0)
        cores = backfill.physical_cpus(original)[:2]
        self.assertTrue(cores)
        with backfill.pinned_cpus(cores):
            actual = json.loads(subprocess.check_output(
                [sys.executable, '-c', 'import json,os; print(json.dumps(sorted(os.sched_getaffinity(0))))'], text=True))
            self.assertEqual(actual, cores)
        self.assertEqual(os.sched_getaffinity(0), original)

    def test_automatic_collection_interruption_keeps_newest_revision_and_resumes_only_the_gap(self):
        with tempfile.TemporaryDirectory() as directory:
            args, batch = self.args(Path(directory)), self.batch()
            backfill.offline.initialize(args.output)
            first, second = [rev['sha'] for rev in reversed(batch['contract']['revisions'])]
            args.pending = [first, second]
            calls = []

            def build(repo, output, revision, contract, cache):
                calls.append(revision['sha'])
                return Path('/binary'), {'sha256': 'binary', 'configuration': {'compiler': 'revision'}}

            def measure(*unused, **kwargs):
                calls.append('measure')
                if len(calls) == 4:
                    raise KeyboardInterrupt
                return self.report()

            with mock.patch.object(backfill, 'build', side_effect=build), \
                    mock.patch.object(backfill, 'verify_binary'), \
                    mock.patch.object(backfill, 'retained_identity', return_value={}), \
                    mock.patch.object(backfill, 'check_environment'), \
                    mock.patch.object(backfill.compare, 'collect_scales', side_effect=measure), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(KeyboardInterrupt):
                    backfill.run(args, batch)
                self.assertEqual(calls, [first, 'measure', second, 'measure'])
                self.assertEqual(list(backfill.offline.read(args.output / 'status.json')), [first])
                self.assertEqual(len(backfill.offline.glob(args.output, 'reports/*/*.json')), 1)
                args.pending = [second]
                self.assertEqual(backfill.run(args, batch), 0)
                self.assertEqual(calls[4:], [second, 'measure'])
                self.assertEqual(len(backfill.offline.glob(args.output, 'reports/*/*.json')), 2)

    def test_build_phase_precedes_all_measurements_and_completed_reports_are_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            args, batch = self.args(Path(directory)), self.batch()
            args.output.mkdir()
            calls = []
            output = io.StringIO()
            def build(repo, output, revision, contract, cache):
                calls.append('build-' + revision['sha'][0])
                return Path('/binary'), {'sha256': 'binary', 'configuration': {'compiler': 'revision'}}
            def measure(*args, **kwargs):
                calls.append('measure')
                self.assertEqual(kwargs['cpu_counts'], [1, 3, 10])
                kwargs['progress']('Nested fixture progress', force=True)
                return self.report()
            with mock.patch.object(backfill, 'build', side_effect=build), \
                    mock.patch.object(backfill, 'verify_binary'), \
                    mock.patch.object(backfill, 'retained_identity', return_value={}), \
                    mock.patch.object(backfill, 'check_environment'), \
                    mock.patch.object(backfill.compare, 'collect_scales', side_effect=measure) as collect, \
                    mock.patch.object(backfill.compare, 'render_document', return_value='<h1>Report</h1>'), \
                    contextlib.redirect_stderr(output):
                self.assertEqual(backfill.run(args, batch), 0)
                self.assertEqual(calls, ['build-a', 'build-b', 'measure', 'measure'])
                collect.reset_mock()
                self.assertEqual(backfill.run(args, batch), 0)
                collect.assert_not_called()
            lines = output.getvalue().splitlines()
            for line in lines:
                self.assertRegex(line, r'^\d{8} \d{6} [12]/2 ')
            self.assertEqual([line.split(' ', 2)[2] for line in lines if 'Nested fixture progress' in line],
                             ['1/2 Nested fixture progress', '2/2 Nested fixture progress'])
            self.assertEqual(sum('Reuse completed report:' in line for line in lines), 2)
            status = json.loads((args.output / 'status.json').read_text())
            self.assertTrue(all(entry['status'] == 'complete' for entry in status.values()))
            self.assertIn('&lt;first&gt;', (args.output / 'index.html').read_text())
            records = sorted(args.output.glob('reports/*/*.json'))
            self.assertEqual(len(records), 2)
            self.assertEqual(json.loads(records[0].read_text())['batch'], batch['identity'])
            self.assertEqual(records[0].with_suffix('.html').read_text(), '<h1>Report</h1>')

    def test_failed_revision_does_not_prevent_later_measurements(self):
        for failure in ('build', 'measure'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                args, batch = self.args(Path(directory)), self.batch()
                args.output.mkdir()
                success = (Path('/binary'), {'sha256': 'binary', 'configuration': {}})
                build = [subprocess.CalledProcessError(1, ['bazel']), success] if failure == 'build' else [success, success]
                measurements = [ValueError('unsupported old flag'), self.report()] if failure == 'measure' else [self.report()]
                with mock.patch.object(backfill, 'build', side_effect=build), \
                        mock.patch.object(backfill, 'verify_binary'), \
                        mock.patch.object(backfill, 'retained_identity', return_value={}), \
                        mock.patch.object(backfill, 'check_environment'), \
                        mock.patch.object(backfill.compare, 'collect_scales', side_effect=measurements), \
                        mock.patch.object(backfill.compare, 'render_document', return_value='report'):
                    self.assertEqual(backfill.run(args, batch), 1)
                status = json.loads((args.output / 'status.json').read_text())
                self.assertEqual(status['b' * 40]['status'], 'complete')
                self.assertNotEqual(status['a' * 40]['status'], 'complete')

    def test_build_failure_reports_log_error_and_retry_guidance(self):
        with tempfile.TemporaryDirectory() as directory:
            args, batch = self.args(Path(directory)), self.batch()
            args.output.mkdir()
            log = args.output / 'binaries' / ('a' * 40) / 'build.log'
            log.parent.mkdir(parents=True)
            log.write_text('noise\nld.lld: error: missing libicu\n')
            success = (Path('/binary'), {'sha256': 'binary', 'configuration': {}})
            output = io.StringIO()
            with mock.patch.object(backfill, 'build', side_effect=[subprocess.CalledProcessError(1, ['bazel']), success]), \
                    mock.patch.object(backfill, 'verify_binary'), \
                    mock.patch.object(backfill, 'retained_identity', return_value={}), \
                    mock.patch.object(backfill, 'check_environment'), \
                    mock.patch.object(backfill.compare, 'collect_scales', return_value=self.report()), \
                    mock.patch.object(backfill.compare, 'render_document', return_value='report'), \
                    contextlib.redirect_stderr(output):
                self.assertEqual(backfill.run(args, batch), 1)
            status = json.loads((args.output / 'status.json').read_text())
            self.assertEqual(status['a' * 40]['error'], 'ld.lld: error: missing libicu')
            self.assertEqual(status['a' * 40]['log'], 'binaries/' + 'a' * 40 + '/build.log')
            self.assertIn('repeat the identical backfill command to retry', output.getvalue())

    def test_host_drift_stops_the_entire_batch(self):
        with mock.patch.object(backfill, 'environment', return_value={'host': 'other'}):
            with self.assertRaisesRegex(ValueError, 'environment changed: host'):
                backfill.check_environment({'host': 'same'})
        with tempfile.TemporaryDirectory() as directory:
            args = self.args(Path(directory))
            args.output.mkdir()
            with mock.patch.object(backfill, 'check_environment', side_effect=ValueError('changed')), \
                    mock.patch.object(backfill, 'build') as build:
                with self.assertRaisesRegex(ValueError, 'changed'):
                    backfill.run(args, self.batch())
                build.assert_not_called()

    def test_saved_binary_hash_must_match(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            revision = {'sha': 'a' * 40}
            folder = output / 'binaries' / revision['sha']
            folder.mkdir(parents=True)
            (folder / 'xff').write_text('binary')
            (folder / 'build.json').write_text(json.dumps({'sha256': 'wrong', 'revision': revision['sha']}))
            with self.assertRaisesRegex(ValueError, 'binary changed'):
                backfill.build(output, output, revision, {}, None)

    def test_binary_drift_between_build_and_measurement_stops_the_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            args, batch = self.args(Path(directory)), self.batch()
            args.output.mkdir()
            binary = args.output / 'xff'
            binary.write_text('correct binary')
            original_hash = backfill.compare.digest(binary)
            def build(repo, output, revision, contract, cache):
                if revision['sha'][0] == 'b':
                    binary.write_text('replaced binary')
                return binary, {'revision': revision['sha'], 'sha256': original_hash, 'configuration': {}}
            with mock.patch.object(backfill, 'build', side_effect=build), \
                    mock.patch.object(backfill, 'check_environment'), \
                    mock.patch.object(backfill.compare, 'collect_scales') as measure:
                with self.assertRaisesRegex(ValueError, 'binary changed'):
                    backfill.run(args, batch)
                measure.assert_not_called()

    def test_report_binary_must_match_the_expected_build(self):
        with tempfile.TemporaryDirectory() as directory:
            args, batch = self.args(Path(directory)), self.batch()
            batch['contract']['revisions'] = batch['contract']['revisions'][:1]
            args.output.mkdir()
            binary = args.output / 'xff'
            binary.write_text('correct binary')
            identity = {'revision': 'a' * 40, 'sha256': backfill.compare.digest(binary), 'configuration': {}}
            with mock.patch.object(backfill, 'build', return_value=(binary, identity)), \
                    mock.patch.object(backfill, 'check_environment'), \
                    mock.patch.object(backfill.compare, 'collect_scales', return_value=self.report()):
                self.assertEqual(backfill.run(args, batch), 1)
            self.assertFalse(list(args.output.glob('reports/*/*.json')))
            status = json.loads((args.output / 'status.json').read_text())
            self.assertIn('measured binary does not match build', status['a' * 40]['error'])

    def test_checkout_identity_rejects_wrong_head_changed_sources_and_local_rc(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            sha = 'a' * 40
            with mock.patch.object(backfill, 'git', return_value='b' * 40):
                with self.assertRaisesRegex(ValueError, 'does not match revision'):
                    backfill.checkout_identity(checkout, sha)
            with mock.patch.object(backfill, 'git', side_effect=[sha, ' M xff/engine/walk.cc']):
                with self.assertRaisesRegex(ValueError, 'changed sources'):
                    backfill.checkout_identity(checkout, sha)
            (checkout / '.bazelrc.user').write_text('build --compilation_mode=dbg')
            with mock.patch.object(backfill, 'git', side_effect=[sha, '']):
                with self.assertRaisesRegex(ValueError, 'unrecorded .bazelrc.user'):
                    backfill.checkout_identity(checkout, sha)
            (checkout / '.bazelrc.user').unlink()
            with mock.patch.object(backfill, 'git', side_effect=[sha, '', 'tree']):
                self.assertEqual(backfill.checkout_identity(checkout, sha),
                                 {'revision': sha, 'tree': 'tree', 'clean': True})

    def test_build_resolves_configured_artifact_and_copies_before_checkout_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            revision = {'sha': 'a' * 40}
            checkout = root / 'checkout'
            artifact = checkout / 'bazel-out/custom/bin/xff'
            artifact.parent.mkdir(parents=True)
            artifact.write_text('correct executable')
            stale = checkout / 'bazel-bin/xff/cli/xff'
            stale.parent.mkdir(parents=True)
            stale.write_text('stale executable')
            (checkout / '.bazelrc').write_text('common:clang_release --config=release')
            contract = {'build': {'bazel': '/bazel', 'startup_flags': ['--nosystem_rc', '--nohome_rc']}}
            with mock.patch.object(backfill.subprocess, 'run') as run, \
                    mock.patch.object(backfill, 'checkout_identity', return_value={'revision': revision['sha'], 'tree': 'tree', 'clean': True}) as source, \
                    mock.patch.object(backfill, 'build_logged') as build_logged, \
                    mock.patch.object(backfill.subprocess, 'check_output', return_value='bazel-out/custom/bin/xff\n') as query:
                binary, saved = backfill.build(root, root, revision, contract, None)
                run.assert_called_once_with(['git', '-C', str(checkout), 'checkout', '--detach', revision['sha']], check=True)
                self.assertEqual(source.call_count, 2)
                self.assertEqual(binary.read_text(), 'correct executable')
                self.assertEqual(saved['artifact'], 'bazel-out/custom/bin/xff')
                self.assertEqual(saved['source']['tree'], 'tree')
                self.assertEqual(saved['sha256'], backfill.compare.digest(artifact))
                self.assertEqual(build_logged.call_args.args[0][:4],
                                 ['/bazel', '--nosystem_rc', '--nohome_rc', 'build'])
                self.assertEqual(query.call_args.args[0][:4],
                                 ['/bazel', '--nosystem_rc', '--nohome_rc', 'cquery'])
                binary_again, saved_again = backfill.build(root, root, revision, contract, None)
                self.assertEqual((binary_again, saved_again), (binary, saved))
                self.assertEqual(build_logged.call_count, 1)

    def test_core_backfill_copies_lean_bytes_and_keeps_full_binary_evidence_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            revision = {'sha': 'a' * 40}
            source = dict(clean=True, revision=revision['sha'], tree='d' * 40)
            contract = dict(platform='linux_arm64', purpose='ci-replacement',
                            build=dict(profile='arm64', bazel='/bazel', startup_flags=['--nosystem_rc', '--nohome_rc']))
            def stage(checkout, folder, identity, profile, *, bazel, options, script):
                self.assertEqual((identity, profile), (source, 'arm64'))
                self.assertEqual(bazel, ['/bazel', '--nosystem_rc', '--nohome_rc'])
                self.assertEqual(options, ())
                self.assertIsNone(script)
                (folder / 'xff').write_bytes(b'lean')
                (folder / 'xff_full').write_bytes(b'full release pair sibling')
            def verify(folder, identity, profile):
                return dict(lean_sha256=backfill.compare.digest(folder / 'xff'), target='linux-arm64-portable',
                            sha256=backfill.compare.digest(folder / 'xff_full'), bytes=25,
                            command=['bazel', 'build'], configuration={}, unstripped_sha256='b' * 64)
            with mock.patch.object(backfill.subprocess, 'run'), \
                    mock.patch.object(backfill, 'checkout_identity', return_value=source), \
                    mock.patch.object(backfill.pair, 'freeze', side_effect=stage), \
                    mock.patch.object(backfill.pair, 'verify', side_effect=verify):
                binary, saved = backfill.build(root, root / 'output', revision, contract, None)
            self.assertEqual(binary.read_bytes(), b'lean')
            self.assertEqual(saved['bytes'], 4)
            self.assertEqual(saved['sha256'], backfill.compare.digest(binary))
            self.assertNotEqual(saved['sha256'], saved['full_sha256'])
            self.assertNotIn('unstripped_sha256', saved)

    def test_local_pair_runs_the_checked_out_builder_with_isolated_bazel_and_measures_staged_bytes(self):
        self.check_isolated_release_build('local-addition')

    def test_ci_pair_applies_the_frozen_startup_flags_to_build_and_queries(self):
        self.check_isolated_release_build('ci-replacement')

    def check_isolated_release_build(self, purpose):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkout = root / 'checkout'
            (checkout / 'tools').mkdir(parents=True)
            revision = dict(sha='a' * 40, date='2026-12-20T01:00:00Z')
            source = dict(clean=True, revision=revision['sha'], tree='d' * 40)
            bazel = root / "batch's bazel"
            bazel.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> calls\n')
            bazel.chmod(0o755)
            script = checkout / 'tools/build_release.sh'
            script.write_text("""#!/bin/sh
set -eu
test "$1" = optimized
test "$2" = 0.0.0
mkdir "$3/dist"
bazel build //xff/cli:xff
bazel cquery //xff/cli:xff
bazel aquery //xff/cli:xff_full
printf raw > raw
printf lean > "$3/dist/xff-linux-x86_64-v3-optimized"
printf full > "$3/dist/xff_full-linux-x86_64-v3-optimized"
printf '%s\\n' linux-x86_64-v3-optimized raw bazel build --config=linux_optimized --config=xff_full \\
  //xff/cli:xff //xff/cli:xff_full > "$3/build.args"
echo '{"actions":[{"mnemonic":"CppLink","arguments":["-flto=thin","-o","raw"]}]}' > "$3/link-actions.json"
""")
            script.chmod(0o755)
            startup = ['--nosystem_rc', '--nohome_rc']
            contract = dict(platform='linux', purpose=purpose, environment=dict(machine='x86_64'),
                            build=dict(bazel=str(bazel), startup_flags=startup, library_path='/libs here',
                                       config='linux_optimized', profile='optimized'))
            cache = root / 'disk cache'
            with (mock.patch.object(backfill.subprocess, 'run'),
                  mock.patch.object(backfill, 'checkout_identity', return_value=source),
                  mock.patch.object(backfill.pair.build, 'clean_source', return_value=source)):
                binary, saved = backfill.build(root, root, revision, contract, cache)
            self.assertEqual(binary.read_bytes(), b'lean')
            self.assertEqual(saved['target'], 'linux-x86_64-v3-optimized')
            self.assertEqual((binary.parent / 'release/xff_full').read_bytes(), b'full')
            options = (['--disk_cache=' + str(cache.resolve()), '--action_env=LD_LIBRARY_PATH=/libs here']
                       if purpose == 'local-addition' else [])
            calls = (checkout / 'calls').read_text().splitlines()
            self.assertEqual(calls, [*startup, 'build', '//xff/cli:xff', *options,
                                     *startup, 'cquery', '//xff/cli:xff', *options,
                                     *startup, 'aquery', '//xff/cli:xff_full', *options])
            self.assertEqual(saved['command'][:4], [str(bazel), *startup, 'build'])
            self.assertEqual(saved['command'][saved['command'].index('//xff/cli:xff_full') + 1:], options)
            self.assertEqual(backfill.build(root, root, revision, contract, cache), (binary, saved))
            saved.pop('profile')
            (binary.parent / 'build.json').write_text(json.dumps(saved))
            with self.assertRaisesRegex(ValueError, 'release profile'):
                backfill.build(root, root, revision, contract, cache)

    def test_native_build_output_is_visible_and_logged_on_failure(self):
        output, log = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(output):
            with self.assertRaises(subprocess.CalledProcessError):
                backfill.build_logged([sys.executable, '-c', 'print("compiler diagnostic"); raise SystemExit(1)'], Path.cwd(), log)
        self.assertEqual(output.getvalue(), 'compiler diagnostic\n')
        self.assertEqual(log.getvalue(), output.getvalue())


if __name__ == '__main__':
    unittest.main()
