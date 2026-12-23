# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Complete case ownership and strict shard aggregation."""
import copy
import gzip
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

import benchmark_shards as shards
from test_paths import repository_file


def records(cpus=(1, 4), count=3, partition='balanced', repetitions=9, keep=7, *, adaptive=False,
            host_cpu_count=3):
    plan = shards.make_plan([10, 100], cpus, count, task_names=['files', 'content'],
                            partition=partition, repetitions=repetitions, keep=keep, adaptive=adaptive)
    rounds = repetitions // count if partition == 'samples' else 1
    result = []
    for index in range(count):
        tasks = []
        for files, cpu, dataset in shards.assigned_fixtures(plan, index):
            for name in plan['task_names']:
                tasks.append(dict(files=files, cpus=cpu, dataset=dataset, name=name,
                                  input_files=files, expected_count=files, expected_sha256='same-oracle',
                                  fixture_identity=f'{dataset}/{files}',
                                  shape=f'{cpu}cpu/{files}/{dataset}', participants={
                                      'xff': {'pipeline': [['xff', '--jobs=' + str(cpu), '.']],
                                              'cwd': f'/tmp/shard-{index}/{dataset}', 'stdin': f'/tmp/shard-{index}/empty',
                                              'samples': [{'elapsed_seconds': index * rounds + number + 1}
                                                          for number in range(rounds)]}}, skips={}))
        result.append({'head': 'same-head', 'tool_comparisons': {
            'schema': 1, 'tools': {'xff': {'sha256': 'same-binary'}}, 'tasks': tasks, 'host_id': f'host-{index}',
                         'contract': {'file_counts': [10, 100], 'cpu_counts': list(cpus), 'cpu_count': host_cpu_count,
                                      'repetitions': rounds, 'retained': rounds,
                         'estimator': 'mean-fastest',
                         'storage': {'parent': '/tmp', 'filesystem': 'host'},
                         'affinity_by_cpu_count': {str(cpu): list(range(cpu)) for cpu in cpus},
                         'shard': {'index': index, 'plan': plan}}}})
    result[0]['base'] = 'paired-base'
    return result


class BenchmarkShardsTest(unittest.TestCase):
    def test_optional_candidates_override_skipped_ancestor_status(self):
        for path, prefix in (('main.yml', 'benchmark-'), ('benchmarks.yml', '')):
            workflow = repository_file('.github/workflows/' + path).read_text()
            for stage, selector in (('fourth', 'initial'), ('fifth', 'fourth')):
                for platform in ('linux', 'macos'):
                    with self.subTest(workflow=path, stage=stage, platform=platform):
                        job = workflow.split(f'  {prefix}measure-{stage}-{platform}:', 1)[1]
                        condition = job.split('    if:', 1)[1].split('    runs-on:', 1)[0]
                        # Explicit status handling permits requested candidates after a skipped
                        # optional sibling, while cancellation must still stop new measurements.
                        self.assertIn('!cancelled()', condition)
                        self.assertIn(f"needs.{prefix}select-{selector}.result == 'success'", condition)
                        self.assertIn(f"outputs.{platform}_{stage} == 'true'", condition)

    def test_both_workflows_decide_again_before_scheduling_fifth_candidates(self):
        for path, prefix, aggregate in (('main.yml', 'benchmark-', 'benchmark-aggregate'),
                                        ('benchmarks.yml', '', 'aggregate')):
            with self.subTest(workflow=path):
                workflow = repository_file('.github/workflows/' + path).read_text()
                self.assertIn(f'  {prefix}select-fourth:', workflow)
                decision = re.split(r'\n  (?=\S)',
                                    workflow.split(f'  {prefix}select-fourth:', 1)[1], maxsplit=1)[0]
                self.assertIn(f'{prefix}select-initial', decision)
                for platform in ('linux', 'macos'):
                    self.assertIn(f'{prefix}measure-fourth-{platform}', decision)
                    self.assertIn(f'{platform}_fifth: ${{{{ steps.decision.outputs.{platform}_fifth }}}}',
                                  decision)
                self.assertIn('--decision-stage=fourth', decision)
                self.assertIn('tee -a "${GITHUB_OUTPUT}"', decision)
                needs = workflow.split(f'  {aggregate}:', 1)[1].split('    if:', 1)[0]
                self.assertIn(f'{prefix}select-fourth', needs)

    def test_two_pairs_of_runner_environments_require_the_fifth_candidate(self):
        for platform, cpu_count in (('linux', 4), ('macos', 3)):
            with self.subTest(platform=platform):
                values = records(count=5, partition='samples', repetitions=15, keep=15,
                                 adaptive=True, host_cpu_count=cpu_count)
                for index, record in enumerate(values):
                    record['tool_comparisons']['contract']['platform'] = (
                        'environment-a' if index % 2 == 0 else 'environment-b')
                candidates = {platform: dict(enumerate(values[:4]))}
                self.assertTrue(shards.adaptive_decisions(candidates, 'fourth')[platform])
                with self.assertRaisesRegex(ValueError, 'no three-shard compatible'):
                    shards.select_adaptive_reports(candidates, platform)
                candidates[platform][4] = values[4]
                selected = shards.select_adaptive_reports(candidates, platform)
                self.assertEqual([r['tool_comparisons']['contract']['shard']['index'] for r in selected],
                                 [0, 2, 4])

    def os_candidates(self):
        values = records(count=5, partition='samples', repetitions=15, keep=15, adaptive=True)
        for index, record in enumerate(values):
            report = record['tool_comparisons']
            release = 'macOS-26.6.2-arm64-Mach-O' if index in (0, 3) else 'macOS-26.7.2-arm64-Mach-O'
            report['contract']['platform'] = release
            report['tools']['find'] = dict(status='available', path='/usr/bin/find',
                                           version='BSD find; ' + release, sha256=release)
        values[4]['tool_comparisons']['contract']['cpu_count'] = 5
        return values

    def test_os_fallback_waits_for_five_and_preserves_provenance(self):
        values = self.os_candidates()
        candidates = {'macos': dict(enumerate(values[:4]))}
        self.assertTrue(shards.adaptive_decisions(candidates, 'fourth')['macos'])
        with self.assertRaisesRegex(ValueError, 'no three-shard compatible'):
            shards.select_adaptive_reports(candidates, 'macos')
        candidates['macos'][4] = values[4]
        selected = shards.select_adaptive_reports(candidates, 'macos')
        self.assertEqual(len(selected), 3)
        original = copy.deepcopy(values)
        merged = shards.merge_reports(selected, allow_sample_subset=True)
        report = merged['tool_comparisons']
        self.assertEqual(len(report['contract']['os_version_fallback']), 2)
        self.assertEqual(len(report['tools']['find']['variants']), 2)
        self.assertNotIn('sha256', report['tools']['find'])
        self.assertEqual(len(merged['measurement_shards']), 3)
        self.assertEqual(report['contract']['repetitions'], 9)
        self.assertEqual(values, original)
        with self.assertRaisesRegex(ValueError, 'missing shard reports'):
            shards.merge_reports(selected)

    def test_linux_os_fallback_preserves_reference_tool_identity(self):
        values = self.os_candidates()
        for index, value in enumerate(values):
            report = value['tool_comparisons']
            report['contract']['platform'] = (
                'Linux-6.11.0-x86_64-with-glibc2.39' if index in (0, 3)
                else 'Linux-6.14.0-x86_64-with-glibc2.39')
            report['tools']['find'] = dict(status='available', sha256='same-gnu-find', version='GNU find 4.10')
        selected = shards.select_adaptive_reports({'linux': dict(enumerate(values))}, 'linux')
        merged = shards.merge_reports(selected, allow_sample_subset=True)
        self.assertEqual(merged['tool_comparisons']['tools']['find']['sha256'], 'same-gnu-find')
        self.assertIn('OS-version fallback', shards.benchmark_matrix.sampling_text(merged['tool_comparisons']))

    def test_exact_os_quorum_wins_over_larger_fallback_group(self):
        values = self.os_candidates()
        values[4]['tool_comparisons']['contract']['cpu_count'] = 3
        selected = shards.select_adaptive_reports({'macos': dict(enumerate(values))}, 'macos')
        self.assertEqual([value['tool_comparisons']['contract']['shard']['index'] for value in selected],
                         [1, 2, 4])
        self.assertNotIn('os_version_fallback', shards.merge_reports(
            selected, allow_sample_subset=True)['tool_comparisons']['contract'])

    def test_os_fallback_keeps_binary_architecture_and_tool_checks(self):
        for change in ('xff', 'rg', 'architecture', 'same-os-find'):
            with self.subTest(change=change):
                values = self.os_candidates()
                for index in (1, 2):
                    report = values[index]['tool_comparisons']
                    if change in ('xff', 'rg'):
                        report['tools'][change] = dict(sha256='different')
                    elif change == 'architecture':
                        report['contract']['platform'] = report['contract']['platform'].replace('arm64', 'x86_64')
                    else:
                        values[0]['tool_comparisons']['tools']['find']['sha256'] = 'unexpected'
                with self.assertRaisesRegex(ValueError, 'no three-shard compatible'):
                    shards.select_adaptive_reports({'macos': dict(enumerate(values))}, 'macos')

    def native_records(self):
        inputs = records(partition='samples')
        for index, record in enumerate(inputs):
            report = record['tool_comparisons']
            report['resource_launcher'] = dict(
                path=f'/host-{index}/native-launcher', sha256='a' * 64,
                memory_method=shards.process_resources.MEMORY_METHOD,
                wall_method=shards.process_resources.WALL_METHOD)
            report['contract']['resource_accounting'] = {
                key: value for key, value in report['resource_launcher'].items() if key != 'path'}
        return inputs

    def test_native_shards_retain_each_host_launcher_path_without_splitting_the_method(self):
        inputs = self.native_records()
        result = shards.merge_reports(inputs)
        self.assertEqual([shard['resource_launcher']['path'] for shard in result['measurement_shards']],
                         [f'/host-{index}/native-launcher' for index in range(3)])
        self.assertEqual(inputs, self.native_records())

    def test_each_native_shard_must_match_its_frozen_accounting_contract(self):
        for change in (
                lambda report: report.pop('resource_launcher'),
                lambda report: report['resource_launcher'].update(sha256='b' * 64),
                lambda report: report['contract']['resource_accounting'].update(memory_method='different'),
                lambda report: report['resource_launcher'].update(path='')):
            inputs = self.native_records()
            change(inputs[1]['tool_comparisons'])
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'resource accounting|resource launcher'):
                shards.merge_reports(inputs)

    def test_sample_shards_each_own_the_entire_matrix(self):
        plan = shards.make_plan([10, 100, 1000], [1, 3], 3, task_names=['files'], partition='samples')
        expected = {(files, cpu, shape) for files in (10, 100, 1000) for cpu in (1, 3) for shape in ('broad', 'deep')}
        for index in range(3):
            self.assertEqual(shards.assigned_fixtures(plan, index), expected)
        self.assertEqual(len({shard['estimated_cost'] for shard in plan['shards']}), 1)
        self.assertEqual(shards.sample_policy(plan), (3, 9, 7))

    def test_pool_raw_rounds_then_select_fastest_globally(self):
        for repetitions, keep, mean in ((9, 7, 4), (3, 2, 1.5)):
            with self.subTest(repetitions=repetitions):
                inputs = records(cpus=(1, 3), partition='samples', repetitions=repetitions, keep=keep)
                original = copy.deepcopy(inputs)
                result = shards.merge_reports(inputs)
                self.assertEqual(inputs, original)
                report = result['tool_comparisons']
                self.assertEqual(len(report['tasks']), 16)
                self.assertEqual(report['contract']['repetitions'], repetitions)
                self.assertEqual(report['contract']['retained'], keep)
                self.assertNotIn('host_id', report)
                self.assertEqual([shard['host_id'] for shard in result['measurement_shards']], ['host-0', 'host-1', 'host-2'])
                for task in report['tasks']:
                    entry = task['participants']['xff']
                    self.assertEqual(len(entry['samples']), repetitions)
                    self.assertEqual({sample['shard_index'] for sample in entry['samples']}, {0, 1, 2})
                    self.assertEqual([sample['elapsed_seconds'] for sample in entry['samples']], list(range(1, repetitions + 1)))
                    self.assertEqual(shards.benchmark_matrix.elapsed_mean(report, entry), mean)
                    self.assertEqual([source['cwd'] for source in entry['sources']],
                                     [f"/tmp/shard-{index}/{task['dataset']}" for index in range(3)])
                self.assertIn('Raw samples are pooled', shards.benchmark_matrix.render_markdown(report))
                self.assertIn('Raw samples are pooled', shards.benchmark_matrix.render_html(report))
                self.assertEqual(shards.merge_reports(list(reversed(inputs))), result)

    def test_sample_shards_reject_missing_changed_or_prefiltered_observations(self):
        def participant(value):
            return value[1]['tool_comparisons']['tasks'][0]['participants']['xff']
        for change, message in (
                (lambda value: value.pop(), 'missing shard'),
                (lambda value: value.__setitem__(1, copy.deepcopy(value[0])), 'duplicate shard'),
                (lambda value: value[1]['tool_comparisons']['tasks'].pop(), 'task set'),
                (lambda value: value[1]['tool_comparisons']['tasks'].append(copy.deepcopy(value[1]['tool_comparisons']['tasks'][0])), 'duplicate'),
                (lambda value: participant(value)['samples'].pop(), 'missing tool comparison samples'),
                (lambda value: participant(value)['samples'][0].update(elapsed_seconds=float('nan')), 'finite'),
                (lambda value: participant(value)['pipeline'][0].append('--changed'), 'command'),
                (lambda value: participant(value).update(stdin='/tmp/shard-1/unexpected.paths'), 'command'),
                (lambda value: value[1]['tool_comparisons']['tasks'][0].update(fixture_identity='other'), 'task identity'),
                (lambda value: value[1]['tool_comparisons']['tasks'][0]['participants'].pop('xff'), 'participants'),
                (lambda value: value[1]['tool_comparisons'].pop('host_id'), 'host identity'),
                (lambda value: value[1]['tool_comparisons']['contract'].update(cpu_count=5), 'contract.cpu_count'),
                (lambda value: value[1]['tool_comparisons']['tools']['xff'].update(sha256='other'), 'tools'),
                (lambda value: [record['tool_comparisons']['contract'].update(retained=2) for record in value], 'retain every')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                value = records(partition='samples')
                change(value)
                shards.merge_reports(value)

    def test_main_baseline_is_attached_after_pooling_pr_samples(self):
        previous = shards.merge_reports(records(partition='samples'))
        previous['source'] = {'id': 42, 'created_at': '2026-10-03', 'run_attempt': 1,
                              'event': 'push', 'head_branch': 'main'}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'runs' / '42' / '1' / 'linux' / 'report.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(previous))
            current = shards.merge_reports(records(partition='samples', repetitions=3, keep=2), root)
        baseline = current['tool_comparisons']['baseline']
        self.assertEqual(baseline['status'], 'available')
        self.assertEqual(baseline['policy'], 'mean of fastest 7/9 runs')
        self.assertEqual(baseline['averages']['broad/files/1/10']['xff'], 4)
        self.assertEqual(shards.benchmark_matrix.policy(current['tool_comparisons']), 'mean of fastest 2/3 runs')

    def test_main_aggregation_cli_uses_eligible_merged_baseline(self):
        inputs = records(cpus=(1, 3), partition='samples')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            incoming = root / 'shards'
            for index, record in enumerate(inputs):
                folder = incoming / str(index)
                folder.mkdir(parents=True)
                (folder / 'benchmark-shard.json').write_text(json.dumps(record))
            previous = shards.merge_reports(inputs)
            previous.update(head='older-merge', source={'id': 42, 'created_at': '2026-10-03',
                            'run_attempt': 1, 'event': 'push', 'head_branch': 'main'})
            path = root / 'runs/42/1/linux/report.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(previous))
            revisions = root / 'eligible.txt'
            revisions.write_text('older-merge\n')
            output = root / 'merged.json'
            with mock.patch('sys.argv', ['benchmark_shards.py', '--merge-directory', str(incoming),
                                         '--output', str(output), '--baseline-root', str(root),
                                         '--baseline-revisions', str(revisions)]):
                shards.main()
            result = json.loads(output.read_text())['tool_comparisons']
            self.assertEqual(result['baseline']['head'], 'older-merge')
            self.assertEqual(result['baseline']['policy'], 'mean of fastest 7/9 runs')
            self.assertEqual(result['baseline']['averages']['broad/files/1/10']['xff'], 4)

    def test_sample_plan_rejects_incomplete_grids_and_unequal_rounds(self):
        for repetitions, keep in ((8, 7), (0, 0), (3, 4), (9, 0)):
            with self.subTest(repetitions=repetitions, keep=keep), self.assertRaisesRegex(ValueError, 'sample shards'):
                shards.make_plan([10], [1, 3], 3, task_names=['files'], partition='samples', repetitions=repetitions, keep=keep)
        for change in ('missing', 'duplicate', 'partition'):
            with self.subTest(change=change):
                plan = records(partition='samples')[0]['tool_comparisons']['contract']['shard']['plan']
                if change == 'missing':
                    plan['shards'][1]['fixtures'].pop()
                elif change == 'duplicate':
                    plan['shards'][1]['fixtures'][0] = copy.deepcopy(plan['shards'][1]['fixtures'][1])
                else:
                    plan['partition'] = 'unknown'
                with self.assertRaises(ValueError):
                    shards.assigned_fixtures(plan, 0)

    def test_portable_candidates_vote_separately_from_default_linux(self):
        values = records(count=5, partition='samples', repetitions=15, keep=15, adaptive=True)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for platform, count in [('linux', 3), ('linux_portable', 2), ('linux_arm64', 3)]:
                for index in range(count):
                    path = root / f'benchmark-shard-{platform}-{index}'
                    path.mkdir()
                    (path / 'benchmark-shard.json').write_text(json.dumps(values[index]))
            candidates = shards.adaptive_candidate_records(root)
            decisions = shards.adaptive_decisions(candidates, 'initial')
            self.assertFalse(decisions['linux'])
            self.assertTrue(decisions['linux_portable'])
            self.assertFalse(decisions['linux_arm64'])

    def test_adaptive_candidates_stop_at_agreement_and_escalate_only_when_needed(self):
        def candidates(counts):
            result = {'linux': {}, 'macos': {}}
            for index, cpu_count in enumerate(counts):
                record = records(count=5, partition='samples', repetitions=15, keep=15,
                                 adaptive=True, host_cpu_count=cpu_count)[index]
                result['linux'][index] = record
            return result

        self.assertFalse(shards.adaptive_decisions(candidates([3, 3, 3]), 'initial')['linux'])
        self.assertTrue(shards.adaptive_decisions(candidates([3, 5, 3]), 'initial')['linux'])
        self.assertFalse(shards.adaptive_decisions(candidates([3, 5, 3, 3]), 'fourth')['linux'])
        self.assertTrue(shards.adaptive_decisions(candidates([3, 5, 3, 5]), 'fourth')['linux'])

    def test_adaptive_candidates_with_different_contracts_request_replacements(self):
        values = records(count=5, partition='samples', repetitions=15, keep=15, adaptive=True,
                         host_cpu_count=3)
        values[1]['tool_comparisons']['tools']['fzf'] = {'version': '0.74.5', 'sha256': 'different-fzf'}
        candidates = {'linux': {index: values[index] for index in range(3)}, 'macos': {}}

        self.assertTrue(shards.adaptive_decisions(candidates, 'initial')['linux'])

        candidates['linux'][3] = records(count=5, partition='samples', repetitions=15, keep=15,
                                         adaptive=True, host_cpu_count=3)[3]
        self.assertFalse(shards.adaptive_decisions(candidates, 'fourth')['linux'])
        selected = shards.select_adaptive_reports(candidates, 'linux')
        self.assertEqual([record['tool_comparisons']['contract']['shard']['index'] for record in selected],
                         [0, 2, 3])

    def test_adaptive_merge_pools_only_three_matching_candidates(self):
        values = records(count=5, partition='samples', repetitions=15, keep=15, adaptive=True,
                         host_cpu_count=3)
        selected = [values[index] for index in (0, 2, 4)]
        result = shards.merge_reports(selected, allow_sample_subset=True)
        report = result['tool_comparisons']
        self.assertEqual(report['contract']['repetitions'], 9)
        self.assertEqual(report['contract']['retained'], 7)
        self.assertEqual(report['sample_shards'], {'count': 3, 'repetitions': 3})
        self.assertEqual([shard['index'] for shard in result['measurement_shards']], [0, 2, 4])
        for task in report['tasks']:
            entry = task['participants']['xff']
            self.assertEqual({sample['shard_index'] for sample in entry['samples']}, {0, 2, 4})
            self.assertEqual(len(shards.benchmark_matrix.selected_samples(report, entry)), 7)

    def test_adaptive_selection_requires_a_three_candidate_majority(self):
        candidates = records(count=5, partition='samples', repetitions=15, keep=15, adaptive=True,
                             host_cpu_count=3)
        by_platform = {'linux': {0: candidates[0], 1: candidates[1]}, 'macos': {}}
        with self.assertRaisesRegex(ValueError, 'no three-shard compatible CPU-count agreement'):
            shards.select_adaptive_reports(by_platform, 'linux')
        by_platform['linux'][2] = records(count=5, partition='samples', repetitions=15, keep=15,
                                          adaptive=True, host_cpu_count=5)[2]
        by_platform['linux'][3] = records(count=5, partition='samples', repetitions=15, keep=15,
                                          adaptive=True, host_cpu_count=3)[3]
        by_platform['linux'][4] = records(count=5, partition='samples', repetitions=15, keep=15,
                                          adaptive=True, host_cpu_count=5)[4]
        by_platform['linux'][1]['tool_comparisons']['tools']['xff']['sha256'] = 'different-binary'
        # A matching CPU count cannot hide a different binary when it leaves no compatible quorum.
        with self.assertRaisesRegex(ValueError, 'no three-shard compatible CPU-count agreement'):
            shards.merge_reports(shards.select_adaptive_reports(by_platform, 'linux'), allow_sample_subset=True)

    def test_every_fixture_has_one_owner(self):
        plan = shards.make_plan([10, 20, 50, 100], [1, 4], 3, task_names=['files'])
        owned = [shards.assigned_fixtures(plan, index) for index in range(3)]
        self.assertEqual(sum(map(len, owned)), 16)
        self.assertEqual(len(set.union(*owned)), 16)
        self.assertTrue(all(owned))
        self.assertEqual(plan, shards.make_plan([10, 20, 50, 100], [1, 4], 3, task_names=['files']))

    def test_measured_costs_inform_assignment(self):
        reference = records()[0]['tool_comparisons']
        plan = shards.make_plan([10, 100], [1, 4], 3, reference)
        self.assertEqual(plan['task_names'], ['content', 'files'])
        self.assertTrue(all(shard['estimated_cost'] > 0 for shard in plan['shards']))

    def test_merge_retains_all_cases_and_provenance(self):
        inputs = records()
        original = copy.deepcopy(inputs)
        result = shards.merge_reports(list(reversed(inputs)))
        self.assertEqual(result['base'], 'paired-base')
        self.assertEqual(len(result['tool_comparisons']['tasks']), 16)
        self.assertEqual(len(result['measurement_shards']), 3)
        self.assertNotIn('shard', result['tool_comparisons']['contract'])
        self.assertEqual(inputs, original)
        self.assertEqual(result['tool_comparisons']['relative_results'], [])
        self.assertEqual(result['tool_comparisons']['alarm']['cells'], [])

    def test_missing_duplicate_and_incompatible_inputs_fail(self):
        cases = []
        value = records()
        value[1]['tool_comparisons']['baseline'] = {}
        cases.append(value)
        value = records()
        value.pop()
        cases.append(value)
        value = records()
        value[1] = copy.deepcopy(value[0])
        cases.append(value)
        value = records()
        value[1]['head'] = 'different'
        cases.append(value)
        value = records()
        value[1]['tool_comparisons']['tools']['xff']['sha256'] = 'other'
        cases.append(value)
        value = records()
        value[1]['tool_comparisons']['tasks'].pop()
        cases.append(value)
        value = records()
        for record in value:
            record['tool_comparisons']['tasks'] = [task for task in record['tool_comparisons']['tasks'] if task['name'] == 'files']
        cases.append(value)
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                shards.merge_reports(value)

    def test_macos_cpu_capacity_mismatch_identifies_field_and_shard(self):
        inputs = records()
        for index, record in enumerate(inputs):
            record['tool_comparisons']['contract'].update(
                cpu_count=5 if index == 0 else 3, affinity_by_cpu_count={'1': None, '4': None})
        with self.assertRaisesRegex(ValueError, r'incompatible shard 1: contract\.cpu_count: expected 5, got 3'):
            shards.merge_reports(inputs)

    def test_linux_shards_must_pin_every_measured_allocation(self):
        for mask in (None, [], [2], [1, 2, 2]):
            inputs = records(cpus=(1, 3), count=1)
            inputs[0]['platform'] = 'linux_arm64'
            inputs[0]['tool_comparisons']['contract']['affinity_by_cpu_count']['3'] = mask
            with self.subTest(mask=mask), self.assertRaisesRegex(ValueError, 'Linux shard CPU affinity'):
                shards.merge_reports(inputs)

    def test_single_host_three_worker_grid_retains_every_case(self):
        inputs = records(cpus=(1, 3), count=1)
        inputs[0]['tool_comparisons']['contract'].update(
            cpu_count=3, affinity_by_cpu_count={'1': None, '3': None})
        result = shards.merge_reports(inputs)
        self.assertEqual(len(result['tool_comparisons']['tasks']), 16)
        self.assertEqual(result['tool_comparisons']['contract']['cpu_counts'], [1, 3])
        self.assertEqual(len(result['measurement_shards']), 1)

    def test_merge_directory_accepts_flat_and_per_artifact_downloads(self):
        for count, nested in ((1, False), (1, True), (3, True)):
            with self.subTest(count=count, nested=nested), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                incoming = root / 'shards'
                inputs = records(cpus=(1, 3), count=count)
                for index, record in enumerate(inputs):
                    folder = incoming / f'artifact-{index}' if nested else incoming
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / 'benchmark-shard.json').write_text(json.dumps(record))
                # Other JSON artifacts are not measurement shards.
                (incoming / 'metadata.json').write_text('{}')
                output = root / 'merged.json'
                with mock.patch('sys.argv', ['benchmark_shards.py', '--merge-directory', str(incoming),
                                             '--output', str(output)]):
                    shards.main()
                self.assertEqual(json.loads(output.read_text()), shards.merge_reports(inputs))

    def test_merge_directory_rejects_missing_and_duplicate_shards_without_output(self):
        for failure in ('empty', 'missing', 'duplicate'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                inputs = [] if failure == 'empty' else records(cpus=(1, 3), count=3)
                if failure == 'missing':
                    inputs.pop()
                elif failure == 'duplicate':
                    inputs[1] = copy.deepcopy(inputs[0])
                for index, record in enumerate(inputs):
                    folder = root / f'artifact-{index}'
                    folder.mkdir()
                    (folder / 'benchmark-shard.json').write_text(json.dumps(record))
                output = root / 'merged.json'
                with mock.patch('sys.argv', ['benchmark_shards.py', '--merge-directory', str(root),
                                             '--output', str(output)]), self.assertRaises(ValueError):
                    shards.main()
                self.assertFalse(output.exists())

    def test_identity_diagnostic_includes_nested_and_missing_fields(self):
        self.assertEqual(shards.identity_difference({'tools': {'rg': {'sha256': 'old'}}},
                                                    {'tools': {'rg': {'sha256': 'new'}}}),
                         "tools.rg.sha256: expected 'old', got 'new'")
        self.assertEqual(shards.identity_difference({'cpu_count': None}, {}),
                         'cpu_count: missing (expected None)')
        self.assertEqual(shards.identity_difference({}, {'cpu_count': 3}),
                         'cpu_count: unexpected value 3')

    def test_contract_affinity_and_task_mismatches_fail(self):
        for change, message in (
                (lambda value: value[1]['tool_comparisons']['contract'].update(repetitions=2), 'contract'),
                (lambda value: value[1]['tool_comparisons']['contract']['affinity_by_cpu_count'].update({'1': [1]}), 'affinity'),
                (lambda value: value[1]['tool_comparisons']['tasks'].append(
                    copy.deepcopy(value[1]['tool_comparisons']['tasks'][0])), 'duplicate'),
                (lambda value: value[1]['tool_comparisons']['tasks'][0].update(name='unexpected'), 'task set')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                inputs = records()
                change(inputs)
                shards.merge_reports(inputs)
        with self.assertRaisesRegex(ValueError, 'no shard'):
            shards.merge_reports([])

    def test_reference_uses_latest_main_measurement_for_this_architecture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for run, machine, branch in ((1, 'arm64', 'main'), (2, 'x86_64', 'main'),
                                         (3, 'arm64', 'main'), (4, 'arm64', 'feature')):
                destination = root / 'runs' / str(run) / '1' / 'macos'
                destination.mkdir(parents=True)
                (destination / 'report.json').write_text(json.dumps({
                    'source': {'id': run, 'created_at': str(run), 'event': 'push', 'head_branch': branch},
                    'tool_comparisons': {'contract': {'machine': machine}, 'marker': run}}))
            packed = root / 'runs/3/1/macos/report.json'
            packed.with_suffix('.json.gz').write_bytes(gzip.compress(packed.read_bytes()))
            packed.unlink()
            self.assertEqual(shards.latest_reference(root, 'arm64')['marker'], 3)
            self.assertIsNone(shards.latest_reference(root, 'other'))

    def test_invalid_plan_fails(self):
        for counts, cpus, count in (([], [1], 1), ([0], [1], 1), ([1, 1], [1], 1), ([1], [1], 9)):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                shards.make_plan(counts, cpus, count, task_names=['files'])
        plan = records()[0]['tool_comparisons']['contract']['shard']['plan']
        plan['shards'][0]['fixtures'].pop()
        with self.assertRaisesRegex(ValueError, 'fixture plan'):
            shards.assigned_fixtures(plan, 0)


if __name__ == '__main__':
    unittest.main()
