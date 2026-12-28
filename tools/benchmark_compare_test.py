# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Verify equivalent populations and process accounting without performance thresholds."""

import base64
import copy
import contextlib
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import sys
import signal
import subprocess
import tempfile
import unittest
from unittest import mock

import benchmark_compare as compare

BINARY = None


class BenchmarkCompareTest(unittest.TestCase):
    def invoke(self, commands, content=b''):
        with tempfile.NamedTemporaryFile() as source:
            source.write(content)
            source.flush()
            return compare.invoke({'pipeline': commands, 'stdin': source.name, 'environment': dict(os.environ),
                                   'cpus': 1, 'cpu_affinity': compare.cpu_allocation(1)},
                                  [sys.executable, compare.__file__])

    def test_pipeline_accounts_for_both_children(self):
        commands = [[sys.executable, '-c', "import sys; a=bytearray(4000000); sys.stdout.buffer.write(b'item\\0')"],
                    [sys.executable, '-c', 'import sys; a=bytearray(8000000); sys.stdout.buffer.write(sys.stdin.buffer.read())']]
        sample = self.invoke(commands)
        compare.validate_output(sample, [b'item'], commands)
        self.assertEqual(sample['exit_codes'], [0, 0])
        self.assertIsNone(sample['peak_child_rss_bytes'])
        self.assertGreater(sample['sum_child_peak_rss_bytes'], 0)
        self.assertGreater(sample['user_cpu_seconds'], 0)
        self.assertLessEqual(sample['first_stdout_seconds'], sample['elapsed_seconds'])

    def test_single_process_stdin_and_no_output_latency(self):
        command = [[sys.executable, '-c', 'import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())']]
        sample = self.invoke(command, b'path with space\nnewline\0')
        compare.validate_output(sample, [b'path with space\nnewline'], command)
        self.assertEqual(sample['peak_child_rss_bytes'], sample['sum_child_peak_rss_bytes'])
        sample = self.invoke(command)
        compare.validate_output(sample, [], command)
        self.assertIsNone(sample['first_stdout_seconds'])

    def test_oracle_rejects_duplicates_missing_rows_and_bad_delimiters(self):
        for output in (b'a\0a\0', b'b\0', b'a'):
            with self.subTest(output=output), self.assertRaises(ValueError):
                compare.validate_output({'output': base64.b64encode(output).decode(), 'exit_codes': [0], 'stderr': ''},
                                        [b'a'], [['xff']])

    def test_no_match_status_is_accepted_only_for_search_tools(self):
        for tool in ('rg', 'fzf'):
            compare.validate_output({'output': '', 'exit_codes': [1], 'stderr': ''}, [], [[tool]])
        for tool, code, stderr in (('find', 1, ''), ('rg', 2, ''), ('fzf', 0, 'warning')):
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                compare.validate_output({'output': '', 'exit_codes': [code], 'stderr': stderr}, [], [[tool]])

    def test_missing_tools_are_reported_or_required(self):
        self.assertEqual(compare.tool_info('fzf', None)['status'], 'unavailable')
        with mock.patch.object(compare, 'tool_info', return_value={'status': 'unavailable'}):
            with self.assertRaisesRegex(ValueError, 'required'):
                compare.collect(Path('/unused'), require_tools=True)

    def test_pipeline_failure_is_not_a_successful_empty_measurement(self):
        command = [[sys.executable, '-c', 'raise SystemExit(7)'],
                   [sys.executable, '-c', 'import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())']]
        with self.assertRaisesRegex(ValueError, 'failed comparison'):
            compare.validate_output(self.invoke(command), [], command)

    def test_timeout_terminates_the_whole_worker_group(self):
        child = mock.Mock(pid=12345)
        child.communicate.side_effect = [subprocess.TimeoutExpired("worker", 60), (b"", b"")]
        with mock.patch.object(compare.subprocess, "Popen", return_value=child), mock.patch.object(compare.os, "killpg") as kill:
            with self.assertRaisesRegex(ValueError, "60 seconds"):
                compare.invoke({}, ["worker"])
            kill.assert_called_once_with(12345, signal.SIGKILL)

    def test_configured_timeout_is_applied_and_reported(self):
        child = mock.Mock(pid=12345)
        child.communicate.side_effect = [subprocess.TimeoutExpired('worker', 300), (b'', b'')]
        with mock.patch.object(compare.subprocess, 'Popen', return_value=child), \
                mock.patch.object(compare.os, 'killpg') as kill:
            with self.assertRaisesRegex(ValueError, '300 seconds'):
                compare.invoke({'command_timeout_seconds': 300}, ['worker'])
            self.assertEqual(child.communicate.call_args_list[0].kwargs, {'timeout': 300})
            kill.assert_called_once_with(12345, signal.SIGKILL)

    def test_manifest_and_task_populations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'root'
            rows = compare.fixture(root, 12, 3)
            tasks = {name: (expected, commands) for name, expected, commands in
                     compare.scenarios(root, rows, {name: {'path': name} for name in ('xff', 'find', 'rg', 'fzf')})}
            self.assertEqual(len(tasks['files'][0]), 12)
            self.assertEqual(tasks['files-safe'][0], tasks['files'][0])
            self.assertIn('--safe', tasks['files-safe'][1]['xff'][0])
            self.assertEqual(len(tasks['name-txt'][0]), 5)
            self.assertEqual(len(tasks['content-needle'][0]), 4)
            self.assertEqual(tasks['content-absent_marker'][0], [])
            self.assertEqual(tasks['fuzzy-discovery-itm'][0], tasks['fuzzy-list-itm'][0])
            self.assertEqual(tasks['fuzzy-list-zzzz'][0], [])
            self.assertNotIn(b'./file-link', tasks['files'][0])

    @unittest.skipUnless(hasattr(os, 'sched_getaffinity'), 'Linux affinity required')
    def test_pipeline_and_threads_share_one_cpu_mask_without_job_flags(self):
        allowed = sorted(os.sched_getaffinity(0))
        probe = """import os, sys, threading
sys.stdout.buffer.write(sys.stdin.buffer.read())
def report():
    sys.stdout.buffer.write(str(sorted(os.sched_getaffinity(0))).encode() + b'\\0')
report()
thread = threading.Thread(target=report)
thread.start()
thread.join()
"""
        pipeline = [[sys.executable, '-c', probe]] * 2
        for count in sorted({1, min(3, len(allowed))}):
            with self.subTest(cpus=count):
                mask = allowed[-count:]
                sample = compare.invoke({'pipeline': pipeline, 'stdin': os.devnull, 'environment': dict(os.environ),
                                         'cpus': count, 'cpu_affinity': mask}, [sys.executable, compare.__file__])
                compare.validate_output(sample, [str(mask).encode()] * 4, pipeline)

    def test_cpu_allocations_and_worker_settings(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'root'
            rows = compare.fixture(root, 4, 2)
            tasks = {name: commands for name, _, commands in
                     compare.scenarios(root, rows, {name: {'path': name} for name in ('xff', 'find', 'rg', 'fzf')}, cpus=4)}
            self.assertIn('--jobs=4', tasks['files']['xff'][0])
            self.assertIn('--threads=4', tasks['files']['rg'][0])
        with mock.patch.object(compare.os, 'sched_getaffinity', return_value={2, 3}, create=True):
            with self.assertRaisesRegex(ValueError, 'only 2 available'):
                compare.collect(Path('/xff'), cpus=4)
        def report(binary, files, depth, repetitions, **kwargs):
            kwargs['progress']('Fixture ready', force=True)
            return {"tools": {}, "contract": {"files": files, "cpu_affinity": list(range(kwargs['cpus']))},
                    "tasks": [{"shape": "broad", "name": "files"}]}
        messages = []
        with mock.patch.object(compare, 'collect', side_effect=report), \
                mock.patch.object(compare.os, 'sched_getaffinity', return_value=set(range(4)), create=True):
            result = compare.collect_scales(Path('/xff'), [10], progress=compare.MeasurementProgress(write=messages.append))
        self.assertEqual([task['shape'] for task in result['tasks']], ['1cpu/10/broad', '4cpu/10/broad'])
        self.assertEqual(result['contract']['affinity_by_cpu_count'], {'1': [0], '4': [0, 1, 2, 3]})
        self.assertEqual(messages, [
            'Workers: 1 Files: 10 Scale: 1/2', 'Fixture ready', 'Workers: 1 Files: 10 Completed scale: 1/2',
            'Workers: 4 Files: 10 Scale: 2/2', 'Fixture ready', 'Workers: 4 Files: 10 Completed scale: 2/2'])

    def test_unpinned_runner_capacity_is_enforced_before_any_measurement(self):
        with mock.patch.object(compare.os, 'sched_getaffinity', None, create=True), \
                mock.patch.object(compare.os, 'cpu_count', return_value=3), \
                mock.patch.object(compare, 'collect') as collect:
            self.assertIsNone(compare.cpu_allocation(3))
            with self.assertRaisesRegex(ValueError, 'requested 4 CPUs, only 3 available'):
                compare.collect_scales(Path('/xff'), [10], cpu_counts=[1, 4])
            collect.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'affinity enforcement requires Linux'):
                compare.cpu_allocation(1, require_cpu_affinity=True)

    def test_cpu_capacity_rejects_unknown_empty_and_invalid_allocations(self):
        with mock.patch.object(compare.os, 'sched_getaffinity', None, create=True):
            for capacity in (None, 0):
                with self.subTest(capacity=capacity), mock.patch.object(compare.os, 'cpu_count', return_value=capacity):
                    with self.assertRaisesRegex(ValueError, 'cannot determine'):
                        compare.cpu_allocation(1)
        with mock.patch.object(compare.os, 'sched_getaffinity', return_value=set(), create=True):
            with self.assertRaisesRegex(ValueError, 'cannot determine'):
                compare.cpu_allocation(1)
        with self.assertRaisesRegex(ValueError, 'positive'):
            compare.cpu_allocation(0)

    def test_cpu_affinity_uses_allowed_mask_not_host_count(self):
        with mock.patch.object(compare.os, 'sched_getaffinity', return_value={2, 4, 6, 8}, create=True), \
                mock.patch.object(compare.os, 'cpu_count', return_value=18):
            self.assertEqual(compare.cpu_allocation(4, True), [2, 4, 6, 8])
            with self.assertRaisesRegex(ValueError, 'only 4 available'):
                compare.cpu_allocation(5)

    def test_runner_preflight_needs_no_binary_and_reports_allocation_policy(self):
        for affinity, maximum, policy in ((None, 3, 'worker counts; no CPU pinning'),
                                         ({2, 4, 6, 8}, 4, 'CPU affinity [2, 4, 6, 8]')):
            output = io.StringIO()
            getter = mock.Mock(return_value=affinity) if affinity is not None else None
            with self.subTest(affinity=affinity), \
                    mock.patch.object(compare.os, 'sched_getaffinity', getter, create=True), \
                    mock.patch.object(compare.os, 'cpu_count', return_value=3), \
                    mock.patch.object(sys, 'argv', ['benchmark_compare', '--check-runner', '--cpus=1', f'--cpus={maximum}']), \
                    mock.patch.object(compare, 'collect_scales') as collect, contextlib.redirect_stdout(output):
                compare.main()
                collect.assert_not_called()
                self.assertIn(policy, output.getvalue())
        for counts, message in (([1, 4], 'only 3 available'), ([0], 'positive'), ([1, 1], 'unique')):
            output = io.StringIO()
            with self.subTest(counts=counts), \
                    mock.patch.object(compare.os, 'sched_getaffinity', None, create=True), \
                    mock.patch.object(compare.os, 'cpu_count', return_value=3), \
                    mock.patch.object(sys, 'argv', ['benchmark_compare', '--check-runner'] + [f'--cpus={n}' for n in counts]), \
                    contextlib.redirect_stderr(output), self.assertRaises(SystemExit) as error:
                compare.main()
            self.assertEqual(error.exception.code, 2)
            self.assertIn(message, output.getvalue())

    def test_memory_storage_requires_verified_tmpfs(self):
        with tempfile.TemporaryDirectory() as temporary:
            with mock.patch.object(compare.sys, 'platform', 'linux'), mock.patch.object(compare.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess([], 0, 'tmpfs\n', '')
                self.assertEqual(compare.fixture_storage(temporary, True)['filesystem'], 'tmpfs')
                run.return_value = subprocess.CompletedProcess([], 0, 'ext4\n', '')
                with self.assertRaisesRegex(ValueError, 'verified Linux tmpfs'):
                    compare.fixture_storage(temporary, True)
                self.assertEqual(compare.fixture_storage(temporary)['filesystem'], 'ext4')
            with mock.patch.object(compare.sys, 'platform', 'darwin'):
                with self.assertRaisesRegex(ValueError, 'verified Linux tmpfs'):
                    compare.fixture_storage(temporary, True)
            with self.assertRaisesRegex(ValueError, 'existing directory'):
                compare.fixture_storage(Path(temporary) / 'missing')

    def test_scales_keep_populations_separate_and_detect_changed_tools(self):
        def report(binary, files, depth, repetitions, **kwargs):
            return {"tools": {"xff": {"sha256": "same"}}, "contract": {"files": files},
                    "tasks": [{"shape": "broad", "name": "files", "input_files": files + 1}]}
        with mock.patch.object(compare, 'collect', side_effect=report):
            result = compare.collect_scales(Path('/xff'), [10, 100], depth=2, cpu_counts=(1,))
        self.assertEqual(result['contract']['file_counts'], [10, 100])
        with mock.patch.object(compare, 'collect', side_effect=report) as collector:
            compare.collect_scales(Path('/xff'), [10, 100], cpu_counts=(1,))
        self.assertEqual([call.args[2] for call in collector.call_args_list], [10, 40])
        self.assertEqual([task['shape'] for task in result['tasks']], ['1cpu/10/broad', '1cpu/100/broad'])
        self.assertEqual([task['input_files'] for task in result['tasks']], [11, 101])
        first, second = report(None, 10, 2, 1), report(None, 100, 2, 1)
        second['tools']['xff']['sha256'] = 'changed'
        with mock.patch.object(compare, 'collect', side_effect=[first, second]):
            with self.assertRaisesRegex(ValueError, 'identity changed'):
                compare.collect_scales(Path('/xff'), [10, 100], depth=2, cpu_counts=(1,))
        first, second = report(None, 10, 2, 1), report(None, 100, 2, 1)
        first['contract']['cpu_affinity'] = [2]
        second['contract']['cpu_affinity'] = [4]
        with mock.patch.object(compare, 'collect', side_effect=[first, second]):
            with self.assertRaisesRegex(ValueError, 'CPU affinity changed'):
                compare.collect_scales(Path('/xff'), [10, 100], depth=2, cpu_counts=(1,))
        first, second = report(None, 10, 2, 1), report(None, 100, 2, 1)
        first['resource_launcher'] = {'sha256': 'a' * 64}
        second['resource_launcher'] = {'sha256': 'b' * 64}
        with mock.patch.object(compare, 'collect', side_effect=[first, second]):
            with self.assertRaisesRegex(ValueError, 'resource launcher changed'):
                compare.collect_scales(Path('/xff'), [10, 100], depth=2, cpu_counts=(1,))
        for counts in ([], [0], [10, 10]):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                compare.collect_scales(Path('/xff'), counts, depth=2)

    def test_default_grid_stops_at_ten_thousand(self):
        data = {'tasks': [], 'contract': {}}
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'report.json'
            with mock.patch.object(sys, 'argv', ['compare', '--binary=/xff', f'--report={output}']), \
                    mock.patch.object(compare, 'collect_scales', return_value=data) as collect, \
                    mock.patch.object(compare.benchmark_matrix, 'regressions', return_value=[]), \
                    mock.patch.object(compare.benchmark_matrix, 'relative_results', return_value=[]):
                compare.main()
            self.assertEqual(collect.call_args.args[1], [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000])

    def test_cli_alarm_records_warning_without_failure(self):
        data = {'contract': {'repetitions': 3, 'retained': 2, 'estimator': 'mean-fastest'},
                'tasks': [{'dataset': 'broad', 'name': 'files', 'files': 10, 'cpus': 1,
                           'participants': {'xff': {'samples': [{'elapsed_seconds': value} for value in (2, 3, 100)]},
                                            'find': {'samples': [{'elapsed_seconds': 1} for _ in range(3)]}}}]}
        def attach(report, root):
            report['baseline'] = {'status': 'available', 'averages': {'broad/files/1/10': {'xff': 1, 'find': 1}}}
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'report.json'
            argv = ['compare', '--binary=/xff', f'--report={output}', f'--baseline-root={temporary}',
                    '--files=10', '--cpus=1', '--repetitions=3', '--keep=2']
            console = io.StringIO()
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(compare, 'collect_scales', return_value=data), \
                    mock.patch.object(compare.benchmark_matrix, 'attach_baseline', side_effect=attach), \
                    contextlib.redirect_stdout(console):
                compare.main()
            record = json.loads(output.read_text())
        self.assertIn('::warning title=Benchmark performance::', console.getvalue())
        self.assertFalse(record['tool_comparisons']['alarm']['blocking'])
        self.assertEqual(record['tool_comparisons']['alarm']['threshold_percent'], 15)
        self.assertEqual(len(record['tool_comparisons']['alarm']['cells']), 1)

    def test_progress_throttles_fast_runs_but_keeps_scale_boundaries(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output), mock.patch.object(compare.time, 'monotonic',
                                                                  side_effect=[0, 1, 4.9, 5, 5.1]):
            progress = compare.MeasurementProgress()
            progress('Scale 1/10', force=True)
            progress('fast run 1')
            progress('fast run 2')
            progress('Run 9/12')
            progress('Completed scale 1/10', force=True)
        self.assertEqual(output.getvalue().splitlines(), ['Scale 1/10', 'Run 9/12', 'Completed scale 1/10'])

    def test_fixture_identity_is_reused_across_tasks(self):
        with mock.patch.object(compare, 'tool_info', return_value={'status': 'unavailable', 'path': '/unused'}), \
                mock.patch.object(compare.benchmark_fixture, 'identity',
                                  wraps=compare.benchmark_fixture.identity) as identity:
            result = compare.collect(Path('/unused'), files=2, depth=1, repetitions=1)
        self.assertEqual(identity.call_count, 2)
        for shape in ('broad', 'deep'):
            tasks = [task for task in result['tasks'] if task['dataset'] == shape]
            self.assertGreater(len(tasks), 1)
            expected = compare.benchmark_fixture.identity(compare.fixture_entries(2, 0 if shape == 'broad' else 1))
            self.assertEqual({task['fixture_identity'] for task in tasks}, {expected})

    def test_prepared_layouts_are_reused_in_layout_worker_file_order(self):
        messages = []
        with mock.patch.object(compare, 'tool_info', return_value={'status': 'unavailable', 'path': '/unused'}):
            result = compare.collect_scales(Path('/unused'), [10, 20], depth=2, repetitions=1, keep=1,
                                            cpu_counts=(1, 3), layouts=('broad/v2', 'deep/v2'),
                                            progress=compare.MeasurementProgress(write=messages.append))
        coordinates = []
        for task in result['tasks']:
            coordinate = task['dataset'], task['cpus'], task['files']
            if not coordinates or coordinates[-1] != coordinate:
                coordinates.append(coordinate)
            self.assertEqual(task['layout']['revision'], 2)
            self.assertEqual(task['fixture_identity'], task['anchor_sha256'])
        self.assertEqual(coordinates, [('broad', 1, 10), ('broad', 1, 20), ('broad', 3, 10),
                                       ('broad', 3, 20), ('deep', 1, 10), ('deep', 1, 20),
                                       ('deep', 3, 10), ('deep', 3, 20)])
        self.assertEqual(result['contract']['fixture_version'], 3)
        self.assertEqual(result['contract']['collection_order'], 'layout, worker count, file count')
        self.assertEqual([layout['name'] for layout in result['contract']['layouts']], ['broad', 'deep'])

    def test_deep_layout_io_fits_macos_path_limit_without_changing_measurement_paths(self):
        # Exercise the same depth as the standard 100k tree with only 98 files.
        layout = replace(compare.benchmark_layouts.LAYOUTS['deep/v2'], files_per_directory=1)
        fixture = compare.benchmark_fixture
        cwd = Path.cwd()
        with (mock.patch.dict(compare.benchmark_layouts.LAYOUTS, {'deep/v2': layout}),
              mock.patch.object(compare, 'tool_info', return_value={'status': 'unavailable', 'path': '/unused'}),
              mock.patch.object(fixture, 'materialize', wraps=fixture.materialize) as populate,
              mock.patch.object(fixture, 'tree_identity', wraps=fixture.tree_identity) as verify,
              mock.patch.object(compare, 'scenarios', wraps=compare.scenarios) as scenarios):
            result = compare.collect_scales(Path('/unused'), [98], depth=2, repetitions=1, keep=1,
                                            cpu_counts=(1,), layouts=('deep/v2',))
        self.assertEqual(Path.cwd(), cwd)
        root, rows, *_ = scenarios.call_args.args
        self.assertTrue(root.is_absolute())
        self.assertEqual(len(rows), 98)
        self.assertTrue(all(path.is_relative_to(root) for path, _ in rows))
        self.assertGreaterEqual(max(len(os.fsencode(path)) for path, _ in rows), 1024)
        entries = populate.call_args.args[1]
        for operation in (populate, verify):
            prefix = operation.call_args.args[0]
            self.assertLess(max(len(os.fsencode(prefix / entry.name)) for entry in entries), 1024)
        self.assertEqual(result['tasks'][0]['expected_count'], 98)
        self.assertFalse(root.exists())

    def test_prepared_layout_restores_directory_and_cleans_up_after_io_failure(self):
        cwd = Path.cwd()
        for operation in ('materialize', 'tree_identity'):
            with (self.subTest(operation=operation), tempfile.TemporaryDirectory() as parent,
                  mock.patch.object(compare, 'tool_info', return_value={'status': 'unavailable', 'path': '/unused'}),
                  mock.patch.object(compare.benchmark_fixture, operation, side_effect=OSError('fixture I/O'))):
                with self.assertRaisesRegex(OSError, 'fixture I/O'):
                    compare.collect_scales(Path('/unused'), [10], repetitions=1, cpu_counts=(1,),
                                           layouts=('deep/v2',), fixture_parent=parent)
                self.assertEqual(Path.cwd(), cwd)
                self.assertEqual(list(Path(parent).iterdir()), [])

    def test_warmup_is_discarded_and_tools_are_interleaved(self):
        calls = []
        def invoke(spec, worker):
            self.assertEqual(spec['cpus'], 1)
            self.assertEqual(spec['cpu_affinity'], compare.cpu_allocation(1))
            calls.append(spec['pipeline'][0][0])
            return {'sequence': len(calls)}
        commands = {'xff': [['xff']], 'find': [['find']], 'rg': [['rg']]}
        progress = io.StringIO()
        with mock.patch.object(compare, 'tool_info', side_effect=lambda name, path: {
                'status': 'available', 'path': name, 'sha256': 'fixed'}), \
                mock.patch.object(compare, 'digest', return_value='fixed'), \
                mock.patch.object(compare, 'scenarios', return_value=[('files', set(), commands)]), \
                mock.patch.object(compare, 'invoke', side_effect=invoke), \
                mock.patch.object(compare, 'validate_output') as validate, contextlib.redirect_stderr(progress):
            result = compare.collect(Path('/xff'), files=1, depth=1, repetitions=3, keep=2,
                                     progress=lambda message: print(message, file=sys.stderr))
        self.assertEqual(calls[:12], ['xff', 'find', 'rg', 'find', 'rg', 'xff',
                                     'rg', 'xff', 'find', 'xff', 'find', 'rg'])
        self.assertEqual(calls[12:15], ['find', 'rg', 'xff'])
        self.assertEqual(validate.call_count, 24)
        self.assertIn('Workers: 1 Files: 1 Run: 1/12; broad/files; xff; warm-up', progress.getvalue())
        self.assertIn('Workers: 1 Files: 1 Run: 12/12;', progress.getvalue())
        self.assertIn('Workers: 1 Files: 1 Completed: 12/12; deep/files', progress.getvalue())
        self.assertIn('Workers: 1 Files: 1 Run: 4/12; broad/files; find; sample: 1/3', progress.getvalue())
        self.assertEqual(result['contract']['warmup_rounds'], 1)
        first = result['tasks'][0]['participants']
        self.assertEqual([s['sequence'] for s in first['xff']['samples']], [6, 8, 10])
        self.assertTrue(all(len(entry['samples']) == 3 for entry in first.values()))

    def test_sharded_collection_preserves_complete_fixture_results(self):
        if BINARY is None:
            self.skipTest('Bazel supplies xff executable')
        tool_names = {'xff': {'path': str(BINARY)}, 'find': {}, 'rg': {}, 'fzf': {}}
        names = [name for name, _, _ in compare.scenarios(Path('.'), [], tool_names)]
        for partition in ('balanced', 'samples'):
            with self.subTest(partition=partition):
                plan = compare.benchmark_shards.make_plan([2, 4], [1], 3, task_names=names,
                                                         partition=partition, repetitions=3, keep=2)
                with mock.patch.object(compare.shutil, 'which', return_value=None):
                    records = [{'head': 'same-source', 'tool_comparisons': compare.collect_scales(
                        BINARY, [2, 4], depth=2, repetitions=1, keep=1, cpu_counts=[1],
                        shard_plan=plan, shard_index=index)} for index in range(3)]
                combined = compare.benchmark_shards.merge_reports(records)['tool_comparisons']
                self.assertEqual(len(combined['tasks']), 4 * len(names))
                if partition == 'balanced':
                    self.assertEqual({task['shard_index'] for task in combined['tasks']}, {0, 1, 2})
                else:
                    self.assertEqual(combined['contract']['repetitions'], 3)
                    self.assertEqual(combined['contract']['retained'], 2)
                self.assertIn('Tool comparisons', compare.render(combined))

    def test_sample_shard_cli_plan_and_collection_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'plan.json'
            with mock.patch('sys.argv', ['benchmark_shards.py', '--plan', '--partition=samples', '--files=10',
                                         '--cpus=1', '--cpus=3', '--count=3', '--repetitions=3', '--keep=2',
                                         '--output', str(output)]):
                compare.benchmark_shards.main()
            plan = json.loads(output.read_text())
        calls = []
        def collect(binary, files, depth, repetitions, **kwargs):
            calls.append((kwargs['cpus'], kwargs['round_offset'], kwargs['shapes']))
            return {'tools': {}, 'contract': {'files': files}, 'tasks': []}
        with mock.patch.object(compare, 'collect', side_effect=collect), mock.patch.object(compare, 'cpu_allocation'):
            for index in range(3):
                compare.collect_scales(Path('/unused'), [10], repetitions=1, keep=1, cpu_counts=[1, 3],
                                       shard_plan=plan, shard_index=index)
            for repetitions, keep in ((3, 2), (2, 1)):
                with self.subTest(repetitions=repetitions), self.assertRaisesRegex(ValueError, 'every planned round'):
                    compare.collect_scales(Path('/unused'), [10], repetitions=repetitions, keep=keep, cpu_counts=[1, 3],
                                           shard_plan=plan)
        self.assertEqual(calls, [(cpu, index, ['broad', 'deep']) for index in range(3) for cpu in (1, 3)])

    def test_custom_manifest_with_binary_and_links_matches_real_xff(self):
        if BINARY is None:
            self.skipTest("Bazel supplies xff executable")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'fixture.manifest'
            path.write_text('a.txt=:needle beta\nb.bin=b:AG5lZWRsZQD/\nempty-dir/\nlink=l:a.txt\nloop=l:loop\n')
            fixtures = compare.benchmark_fixture.mapping([f'custom:2={path}'])
            with mock.patch.object(compare.shutil, 'which', return_value=None):
                result = compare.collect_scales(BINARY, [2], depth=1, repetitions=1, keep=1,
                                                cpu_counts=(1,), fixtures=fixtures)
        self.assertEqual(len(result['tasks']), 11)
        self.assertTrue(all('binary fixture' in task['skips']['xff'] for task in result['tasks']
                            if task['name'].startswith('content-')))
        self.assertTrue(all(task['input_files'] == 2 for task in result['tasks']))
        self.assertEqual(result['contract']['invocation']['fixtures'][0]['dataset'], 'custom')
        self.assertIn('1cpu/2/custom', result['tasks'][0]['shape'])
        self.assertIn('mean of fastest 1/1', compare.render(result))
        document = compare.render_document(result)
        self.assertIn('<!doctype html>', document)
        self.assertIn('<title>xff benchmarks - ', document)
        self.assertIn('<h1>xff benchmarks - ', document)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'measurements.json'
            output = Path(directory) / 'measurements.html'
            source.write_text(json.dumps({'tool_comparisons': result}))
            original = source.read_bytes()
            with mock.patch.object(sys, 'argv', ['benchmark_compare', '--render-only',
                                                '--report', str(source), '--html', str(output)]), \
                    mock.patch.object(compare, 'collect_scales', side_effect=AssertionError('must not measure')):
                compare.main()
            self.assertEqual(output.read_text(), document)
            self.assertEqual(source.read_bytes(), original)


    def test_actual_xff_matches_independent_oracle(self):
        if BINARY is None:
            self.skipTest("Bazel supplies xff executable")
        # Other tools are host-dependent; always verify xff, and explicitly report their skips.
        with mock.patch.object(compare.shutil, 'which', return_value=None):
            result = compare.collect(BINARY, files=4, depth=2, repetitions=1)
        self.assertEqual(len(result['tasks']), 22)
        self.assertTrue(all(task['skips'] for task in result['tasks'] if task['name'] != 'files-safe'))
        self.assertTrue(all(not task['skips'] for task in result['tasks'] if task['name'] == 'files-safe'))
        page = compare.render(result)
        self.assertEqual(result['contract']['resource_accounting'],
                         {key: value for key, value in result['resource_launcher'].items() if key != 'path'})
        self.assertIn('Tool comparisons', page)
        self.assertIn('Input files/s', page)
        self.assertIn('Skipped:', page)
        self.assertIn('Native resource accounting:', page)
        self.assertIn(result['resource_launcher']['memory_method'], page)
        self.assertIn(result['resource_launcher']['wall_method'], page)
        self.assertIn('Launcher SHA-256: ' + result['resource_launcher']['sha256'], page)
        legacy = copy.deepcopy(result)
        del legacy['resource_launcher']
        del legacy['contract']['resource_accounting']
        legacy_page = compare.render(legacy)
        self.assertIn('Legacy Python-launcher RSS can include its pre-exec footprint', legacy_page)
        self.assertNotIn('Native resource accounting:', legacy_page)
        escaped = copy.deepcopy(result)
        untrusted_method = '<script>accounting</script>'
        escaped['resource_launcher']['memory_method'] = untrusted_method
        escaped['contract']['resource_accounting']['memory_method'] = untrusted_method
        escaped_page = compare.render(escaped)
        self.assertIn('&lt;script&gt;accounting&lt;/script&gt;', escaped_page)
        self.assertNotIn(untrusted_method, escaped_page)
        broken = copy.deepcopy(result)
        broken['tasks'][0]['participants']['xff']['samples'] = []
        with self.assertRaisesRegex(ValueError, 'missing'):
            compare.render(broken)
        broken = copy.deepcopy(result)
        broken['resource_launcher']['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'accounting contract'):
            compare.render(broken)
        broken = copy.deepcopy(result)
        broken['tasks'][0]['participants']['xff']['samples'][0]['sum_child_peak_rss_bytes'] += 1
        with self.assertRaisesRegex(ValueError, 'aggregate memory'):
            compare.render(broken)


if __name__ == '__main__':
    if len(sys.argv) > 1 and not sys.argv[1].startswith('-'):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
