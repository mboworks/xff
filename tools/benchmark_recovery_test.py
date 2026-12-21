# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0

import base64
import io
import json
import subprocess
import unittest
from unittest import mock
import zipfile

import benchmark_recovery as recovery

SHA = 'a' * 40
OTHER = 'b' * 40


class FakeGitHub:
    repository = 'owner/repo'

    def __init__(self):
        self.pulls = [{'number': 7, 'merged_at': '2026-10-01T12:00:00Z', 'merge_commit_sha': SHA,
                       'base': {'ref': 'main'}}]
        self.runs = []
        self.campaigns = []
        self.artifacts = {}
        self.archives = {}
        self.entries = []

    def request(self, path, raw=False):
        if path.startswith('contents/'):
            return {'encoding': 'base64', 'content': base64.b64encode(json.dumps(self.entries).encode()).decode()}
        return self.archives[path]

    def pages(self, path, key=None):
        if path.startswith('pulls?'):
            return self.pulls
        if 'benchmark_backfill.yml' in path:
            return self.campaigns
        if 'benchmarks.yml' in path:
            return self.runs
        return self.artifacts[path]


class BenchmarkRecoveryTest(unittest.TestCase):
    def test_viewer_coordinates_require_unique_points_and_positive_timings_independently(self):
        expected = recovery.viewer.coordinates()
        self.assertEqual({name: len(rows) for name, rows in expected.items()}, {'core': 468, 'extended': 260})
        rows = [dict(task=t, reference=r, dataset=d, files=f, cpus=c, xff_seconds=2, reference_seconds=1,
                     xff_over_reference=2) for points in expected.values() for t, r, d, f, c in points]
        self.assertEqual(recovery.viewer.complete(rows, expected), {'core', 'extended'})
        self.assertEqual(recovery.viewer.complete(rows[468:], expected), {'extended'})
        self.assertEqual(recovery.viewer.complete(rows[:-1] + [rows[-2]], expected), {'core'})
        rows[0]['xff_seconds'] = float('nan')
        self.assertEqual(recovery.viewer.complete(rows, expected), {'extended'})
        rows[-1]['xff_over_reference'] = 0.5
        self.assertEqual(recovery.viewer.complete(rows, expected), set())

    def test_linux_selection_preserves_other_grid_and_excludes_macos_and_portable(self):
        api = FakeGitHub()
        api.pulls[0]['merged_at'] = '2026-12-20T18:00:00Z'
        linux = dict(source='merged', commit=SHA, platform_name='linux / x86_64')
        arm = dict(linux, platform_name='linux_arm64 / aarch64')
        with mock.patch.object(recovery.viewer, 'read', return_value=[(linux, {'extended'}), (arm, {'core'})]), \
                mock.patch.object(recovery, 'extended_checkpoints', return_value={(SHA, 'linux_arm64')}):
            options = dict(platforms=recovery.SELECTIONS['linux_native'], snapshot={})
            rows = recovery.inventory(api, '2026-09-19', **options)
            self.assertEqual(rows[0]['missing'], ['linux'])
            rows = recovery.inventory(api, '2026-09-19', **options, suite='extended')
            self.assertEqual(rows[0]['missing'], ['linux_arm64'])
            self.assertEqual(rows[0]['state'], 'awaiting publication')

    def test_linux_only_extended_dispatch_honors_platform_and_active_guard(self):
        api = FakeGitHub()
        with mock.patch.object(recovery.benchmark_preview_ci, 'GitHub', return_value=api), \
                mock.patch.object(recovery, 'inventory', return_value=[{'state': 'needs backfill'}]), \
                mock.patch.object(api, 'pages', return_value=[]) as runs, \
                mock.patch.object(recovery.subprocess, 'run') as run, \
                mock.patch('sys.argv', ['benchmark_recovery', '--repository', 'mboworks/xff', '--suite', 'extended',
                                        '--platform', 'linux_native', '--dispatch-next']):
            recovery.main()
            run.assert_called_once_with(['gh', 'workflow', 'run', 'benchmark_extended_backfill.yml', '--repo',
                                         'owner/repo', '--ref', 'main', '-f', 'platform=linux_native',
                                         '-f', 'batch_size=4'], check=True)
            runs.return_value = [{'status': 'queued'}]
            with self.assertRaisesRegex(ValueError, 'already active'):
                recovery.main()
            run.assert_called_once()

    def test_pr_missing_one_platform_is_reported(self):
        api = FakeGitHub()
        api.entries = [{'source': 'merged', 'commit': SHA, 'platform_name': 'linux / x86_64'}]
        self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['missing'], ['macos'])

    def test_newest_first_includes_missing_and_partial_merges_without_using_pr_number_order(self):
        api = FakeGitHub()
        api.pulls.append(dict(api.pulls[0], number=5, merged_at='2026-10-02T12:00:00Z', merge_commit_sha=OTHER))
        api.entries = [{'source': 'merged', 'commit': OTHER, 'platform_name': 'linux / x86_64'}]
        rows = recovery.inventory(api, '2026-09-19')
        self.assertEqual([(r['pr'], r['missing']) for r in rows], [(5, ['macos']), (7, ['linux', 'macos'])])

    def test_merged_release_series_start_independently_and_keep_their_own_credit(self):
        api = FakeGitHub()
        api.entries = [{'source': 'merged', 'commit': SHA, 'platform_name': p}
                       for p in ('linux / x86_64', 'macos / arm64')]
        api.pulls[0]['merged_at'] = '2026-12-19T14:23:31Z'
        self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['missing'], ['linux_portable'])
        api.pulls[0]['merged_at'] = '2026-12-19T23:42:09Z'
        api.entries.append(dict(api.entries[0], platform_name='linux_portable / x86_64'))
        self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['missing'], ['linux_arm64'])
        api.entries.append(dict(api.entries[0], platform_name='linux_arm64 / aarch64'))
        self.assertEqual(recovery.inventory(api, '2026-09-19'), [])

    def test_extended_views_do_not_hide_missing_core_history(self):
        api = FakeGitHub()
        api.entries = [{'source': 'merged', 'commit': SHA, 'platform_name': 'linux / x86_64', 'extended': True},
                       {'source': 'merged', 'commit': SHA, 'platform_name': 'macos / arm64', 'local': True}]
        self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['missing'], ['linux', 'macos'])

    def test_composed_view_needs_a_core_report_for_the_same_platform(self):
        api = FakeGitHub()
        linux = {'source': 'merged', 'commit': SHA, 'platform_name': 'linux / x86_64'}
        macos = dict(linux, platform_name='macos / arm64')
        api.entries = [dict(linux, ci_history_view=True, core_entry=None),
                       dict(macos, ci_history_view=True, core_entry=macos)]
        self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['missing'], ['linux'])
        api.entries[0]['core_entry'] = linux
        self.assertEqual(recovery.inventory(api, '2026-09-19'), [])

    def test_active_run_and_available_reports_are_not_backfilled(self):
        api = FakeGitHub()
        api.runs = [{'id': 1, 'head_sha': SHA, 'event': 'push', 'status': 'in_progress', 'conclusion': None}]
        self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['state'], 'measuring')
        api.runs[0].update(status='completed', conclusion='failure', run_started_at='2026-10-01T12:00:00Z')
        api.artifacts['actions/runs/1/artifacts'] = [
            {'id': index, 'name': f'benchmark-report-{platform}-arch',
             'created_at': '2026-10-01T13:00:00Z', 'expired': False}
            for index, platform in enumerate(recovery.PLATFORMS, 10)]
        for artifact, platform in zip(api.artifacts['actions/runs/1/artifacts'], recovery.PLATFORMS):
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, 'w') as output:
                output.writestr(artifact['name'] + '.json', json.dumps(
                    {'platform': platform, 'head': SHA, 'tool_comparisons': {'synthetic-only': True}}))
            api.archives[f"actions/artifacts/{artifact['id']}/zip"] = archive.getvalue()
        with mock.patch.object(recovery.benchmark_history, 'retain') as retain:
            self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['state'], 'awaiting publication')
            self.assertEqual(retain.call_count, 2)
        with mock.patch.object(recovery.benchmark_history, 'retain', side_effect=ValueError('incomplete report')):
            self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['state'], 'needs backfill')

    def test_failed_job_retry_preserves_successful_core_reports_under_the_original_attempt(self):
        api = FakeGitHub()
        first = dict(id=42, run_attempt=1, head_sha=SHA, event='push', status='completed',
                     run_started_at='2026-10-01T12:00:00Z')
        api.runs = [dict(first, run_attempt=2, run_started_at='2026-10-01T14:00:00Z')]
        api.archives['actions/runs/42/attempts/1'] = first
        api.artifacts['actions/runs/42/artifacts'] = [
            dict(name='benchmark-report-linux-x86_64', created_at='2026-10-01T13:00:00Z'),
            dict(name='benchmark-report-macos-arm64', created_at='2026-10-01T15:00:00Z')]
        with mock.patch.object(recovery, 'report_available', return_value=True) as report:
            row, = recovery.inventory(api, '2026-09-19')
        self.assertEqual(row['state'], 'awaiting publication')
        self.assertEqual([(call.args[1]['run_attempt'], call.args[3]) for call in report.call_args_list],
                         [(1, 'linux'), (2, 'macos')])

    def test_interrupted_extended_batch_skips_logs_and_preserves_other_jobs(self):
        api = FakeGitHub()
        run = dict(id=42, run_attempt=1)
        items = [dict(name=f'benchmark-extended-backfill-report-{platform}-{SHA}-1', id=index)
                 for index, platform in enumerate(('linux', 'linux_arm64', 'macos'), 1)]
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            archive.writestr('runtime/runtime-receipt.json', '{}')
        api.archives['actions/artifacts/1/zip'] = output.getvalue()
        wanted = {(SHA, 'linux'), (SHA, 'linux_arm64')}
        original = recovery.reconcile.retain_extended_artifact
        visited = []

        def retain(api, root, source, item, platform):
            visited.append(platform)
            if platform == 'linux':
                return original(api, root, source, item, platform)
            return True

        with mock.patch.object(recovery.reconcile, 'retain_extended_artifact', side_effect=retain), \
                mock.patch.object(api, 'pages', side_effect=[[run], items]), \
                mock.patch.object(recovery.reconcile.benchmark_extended_campaign, 'checkpoints',
                                  return_value={('linux_arm64', SHA)}):
            self.assertEqual(recovery.extended_checkpoints(api, [], wanted), {(SHA, 'linux_arm64')})
        self.assertEqual(visited, ['linux', 'linux_arm64'])

    def test_api_observation_timeout_never_becomes_a_request_to_repeat_measurements(self):
        api = FakeGitHub()
        with mock.patch.object(api, 'request', side_effect=subprocess.TimeoutExpired('gh', 120)), \
                self.assertRaises(subprocess.TimeoutExpired):
            recovery.report_available(api, {'id': 1, 'head_sha': SHA}, {'id': 2}, 'linux')

    def test_retained_completed_campaign_is_not_dispatched_again(self):
        api = FakeGitHub()
        api.campaigns = [{'id': 2, 'head_sha': OTHER, 'run_attempt': 2}]
        jobs = [{'id': platform + '-' + SHA, 'revision': {'sha': SHA}, 'platform': platform, 'arch': 'arch'}
                for platform in recovery.PLATFORMS]
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as output:
            output.writestr('campaign.json', json.dumps({'jobs': jobs, 'source_head': OTHER}))
        api.archives['actions/artifacts/3/zip'] = archive.getvalue()
        api.artifacts['actions/runs/2/artifacts'] = [{'id': 3, 'name': 'benchmark-backfill-plan'}]
        for index, job in enumerate(jobs, 4):
            api.artifacts['actions/runs/2/artifacts'].append({'id': index, 'name': 'benchmark-backfill-' + job['id']})
            artifact = io.BytesIO()
            with zipfile.ZipFile(artifact, 'w') as output:
                source = dict(id=2, run_attempt=1, head_sha=OTHER)
                output.writestr('batch.json', json.dumps({'contract': {'collection': source}}))
                output.writestr('status.json', json.dumps({SHA: {'status': 'complete'}}))
                output.writestr(f"reports/{SHA}/benchmark-report-{job['platform']}-arch.json", '{}')
            api.archives[f'actions/artifacts/{index}/zip'] = artifact.getvalue()
        # A filename and complete status alone do not qualify the empty reports.
        self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['state'], 'needs backfill')
        with mock.patch.object(recovery.campaign, 'validate_plan'), \
                mock.patch.object(recovery.campaign, 'validate_report') as validate:
            self.assertEqual(recovery.inventory(api, '2026-09-19')[0]['state'], 'awaiting publication')
            self.assertEqual(validate.call_count, 2)
            validate.side_effect = [None, ValueError('incomplete grid')]
            row = recovery.inventory(api, '2026-09-19')[0]
            self.assertEqual(row['state'], 'needs backfill')
            self.assertEqual(row['available_artifacts'], ['linux'])

    def test_dispatch_refuses_active_campaign(self):
        api = FakeGitHub()
        with mock.patch.object(recovery.benchmark_preview_ci, 'GitHub', return_value=api), \
                mock.patch.object(recovery, 'inventory', return_value=[{'state': 'needs backfill'}]), \
                mock.patch.object(api, 'pages', return_value=[{'status': 'queued'}]), \
                mock.patch.object(recovery.subprocess, 'run') as run, \
                mock.patch('sys.argv', ['benchmark_recovery', '--repository', 'owner/repo', '--dispatch-next']):
            with self.assertRaisesRegex(ValueError, 'already active'):
                recovery.main()
            run.assert_not_called()

    def test_dispatch_uses_the_targeted_main_workflow(self):
        api = FakeGitHub()
        selected = {'state': 'needs backfill', 'pr': 7, 'commit': SHA, 'missing': ['linux']}
        with mock.patch.object(recovery.benchmark_preview_ci, 'GitHub', return_value=api), \
                mock.patch.object(recovery, 'inventory', return_value=[selected]), \
                mock.patch.object(api, 'pages', return_value=[]), \
                mock.patch.object(recovery.subprocess, 'run') as run, \
                mock.patch('sys.argv', ['benchmark_recovery', '--repository', 'owner/repo', '--dispatch-next']):
            recovery.main()
            run.assert_called_once_with(['gh', 'workflow', 'run', 'benchmark_backfill.yml', '--repo',
                                         'owner/repo', '--ref', 'main', '-f', 'revisions=' + SHA,
                                         '-f', 'platforms=linux'], check=True)

    def test_dispatch_batches_equal_gaps_without_repeating_successful_or_available_platforms(self):
        api = FakeGitHub()
        rows = [{'state': 'needs backfill', 'pr': 7, 'commit': SHA, 'missing': ['linux', 'macos'],
                 'available_artifacts': ['macos']},
                {'state': 'needs backfill', 'pr': 8, 'commit': 'c' * 40, 'missing': ['linux', 'macos']},
                {'state': 'needs backfill', 'pr': 9, 'commit': OTHER, 'missing': ['linux']}]
        with mock.patch.object(recovery.benchmark_preview_ci, 'GitHub', return_value=api), \
                mock.patch.object(recovery, 'inventory', return_value=rows), \
                mock.patch.object(api, 'pages', return_value=[]), \
                mock.patch.object(recovery.subprocess, 'run') as run, \
                mock.patch('sys.argv', ['benchmark_recovery', '--repository', 'owner/repo', '--dispatch-next']):
            recovery.main()
            run.assert_called_once_with(['gh', 'workflow', 'run', 'benchmark_backfill.yml', '--repo',
                                         'owner/repo', '--ref', 'main', '-f', 'revisions=' + SHA + ',' + OTHER,
                                         '-f', 'platforms=linux'], check=True)


if __name__ == '__main__':
    unittest.main()
