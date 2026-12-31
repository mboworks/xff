# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Check landscape coordinates and comparison semantics without a browser dependency."""

import copy
import itertools
import hashlib
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as element_tree

import benchmark_landscape as landscape


def report(cpus=(1, 4)):
    return {'contract': {'file_counts': [10, 100, 1000], 'cpu_counts': list(cpus),
                         'repetitions': 1, 'retained': 1, 'estimator': 'mean-fastest'},
            'tasks': [dict(dataset=tree, name=task, cpus=cpu, files=count, skips={},
                           participants={name: {'samples': [{'elapsed_seconds': elapsed}]}
                                         for name, elapsed in [('xff', 1), ('rg', reference)]})
                      for tree in ('broad', 'deep') for cpu in cpus
                      for count in (10, 100, 1000)
                      for task, reference in [('fast', 2), ('slow', 0.5)]]}


def hover_values(text):
    return {row.find('th').text: row.find('td').text
            for row in element_tree.fromstring(text).findall('./tbody/tr')}


def preview_report():
    data = report(cpus=(1, 3))
    data.update(schema=1, tools={}, baseline={'head': 'a' * 40, 'status': 'available', 'averages': {},
                                            'run': 1, 'attempt': 1, 'policy': 'mean of fastest 7/9 runs'})
    for task in data['tasks']:
        task.update(shape=f"{task['dataset']}/{task['cpus']}/{task['files']}", input_files=task['files'], expected_count=1)
        data['baseline']['averages'][landscape.matrix.task_key(task)] = {'xff': 0.5, 'rg': 1}
        for name, entry in task['participants'].items():
            entry['pipeline'] = [[name]]
            for sample in entry['samples']:
                elapsed = sample['elapsed_seconds']
                sample.update(dict.fromkeys(landscape.benchmark_preview.benchmark_compare.METRICS))
                sample.update(elapsed_seconds=elapsed, stderr='', exit_codes=[0])
    return data


class BenchmarkLandscapeTest(unittest.TestCase):
    def test_preview_preserves_the_proof_for_the_original_measurement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = preview_report()
            binary = b'original executable'
            data['tools']['xff'] = {'sha256': hashlib.sha256(binary).hexdigest()}
            original = dict(head='c' * 40, tool_comparisons=data)
            original['binary_verification'] = landscape.benchmark_provenance.verify_retention(
                original, io.BytesIO(binary), 'CI preview build')
            raw = json.dumps(original).encode()
            source = dict(id=42, run_attempt=1, head_sha='b' * 40, head_branch='feature', event='pull_request',
                          created_at='2026-10-03T00:00:00Z', repository={'id': 1}, head_repository={'id': 2})
            pull = dict(number=9, state='open', head=dict(sha='b' * 40, repo={'id': 2}), base=dict(repo={'id': 1}))
            merge = dict(sha=original['head'], parents=[{'sha': 'a' * 40}, {'sha': 'b' * 40}],
                         committer={'date': source['created_at']})
            folder = landscape.benchmark_preview.retain(root, raw, source, pull, merge, 'linux', source['created_at'])
            path = folder / 'report.json'
            record = json.loads(path.read_bytes())
            self.assertEqual(landscape.binary_evidence(path, record), landscape.benchmark_provenance.describe(original))
            self.assertEqual(record['base'], 'a' * 40)
            self.assertEqual((folder / 'artifact.json').read_bytes(), raw)

            for name, change in (
                    ('workflow', lambda r: r['source'].update(head_sha='d' * 40)),
                    ('event', lambda r: r['source'].update(event='push')),
                    ('merge', lambda r: r.update(head='d' * 40)),
                    ('base', lambda r: r.update(base='invalid')),
                    ('digest', lambda r: r.update(artifact_sha256='0' * 64)),
                    ('timing', lambda r: r['tool_comparisons']['tasks'][0]['participants']['xff']['samples'][0].update(
                        elapsed_seconds=2)),
                    ('proof', lambda r: r['binary_verification'].update(retention_reference='another archive')),
                    ('kind', lambda r: r.update(kind='other'))):
                with self.subTest(name=name):
                    changed = copy.deepcopy(record)
                    change(changed)
                    self.assertEqual(landscape.binary_evidence(path, changed)['state'], 'Not verified')

            # A base in the artifact itself cannot be discarded to make a proof match.
            with_base = json.dumps(dict(original, base='a' * 40)).encode()
            (folder / 'artifact.json').write_bytes(with_base)
            changed = dict(record, artifact_sha256=hashlib.sha256(with_base).hexdigest())
            self.assertEqual(landscape.binary_evidence(path, changed)['state'], 'Not verified')
            measured = dict(head=original['head'], base=record['base'], tool_comparisons=data)
            measured['binary_verification'] = landscape.benchmark_provenance.verify_retention(
                measured, io.BytesIO(binary), 'CI build with measured base')
            raw = json.dumps(measured).encode()
            (folder / 'artifact.json').write_bytes(raw)
            signed = dict(record, **measured, artifact_sha256=hashlib.sha256(raw).hexdigest())
            self.assertEqual(landscape.binary_evidence(path, signed)['state'], 'Verified against Retention')
            self.assertEqual(landscape.binary_evidence(path, dict(signed, base='d' * 40))['state'], 'Not verified')
            (folder / 'artifact.json').unlink()
            self.assertEqual(landscape.binary_evidence(path, record)['state'], 'Not verified')

    def test_binary_evidence_enriches_catalog_and_sidecars_preserve_raw_reports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('<h1>History</h1>')
            folder = root / 'runs/42/1/linux'
            folder.mkdir(parents=True)
            data = report()
            sha = hashlib.sha256(b'original executable').hexdigest()
            data['tools'] = {'xff': {'sha256': sha}}
            record = dict(head='a' * 40, tool_comparisons=data,
                          build={'revision': 'a' * 40, 'sha256': sha},
                          platform='linux', source=dict(id=42, run_attempt=1, head_sha='a' * 40,
                          head_branch='main', created_at='2026-10-09T12:00:00Z'))
            path = folder / 'report.json'
            path.write_text(json.dumps(record))
            original = path.read_bytes()
            (folder / 'index.html').write_text('<h1>Report</h1>')
            landscape.publish(root, '/* renderer */')
            catalog = json.loads((root / 'catalog.json').read_text())
            self.assertEqual(catalog[0]['binary']['state'], 'Consistent')
            proof = landscape.benchmark_provenance.verify_retention(record, io.BytesIO(b'original executable'), 'CI retained build')
            (folder / 'binary-verification.json').write_text(json.dumps(proof))
            landscape.publish_history(root, catalog)
            self.assertEqual(catalog[0]['binary']['state'], 'Verified against Retention')
            self.assertIn('Verified against Retention', (root / 'index.html').read_text())
            self.assertIn('data-binary-state', (root / 'index.html').read_text())
            self.assertEqual(path.read_bytes(), original)
            (folder / 'binary-verification.json').write_text('{}')
            landscape.publish_history(root, catalog)
            self.assertEqual(catalog[0]['binary']['state'], 'Not verified')

    def test_publisher_releases_diagnostics_after_verifying_the_full_measurement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'runs/42/1/linux/report.json'
            path.parent.mkdir(parents=True)
            executable = b'original executable'
            sha = hashlib.sha256(executable).hexdigest()
            data = report()
            data['contract'].update(retained=2, repetitions=3)
            data['tools'] = {'xff': {'sha256': sha}}
            for task in data['tasks']:
                for entry in task['participants'].values():
                    seconds = entry['samples'][0]['elapsed_seconds']
                    entry['samples'] = [dict(elapsed_seconds=seconds * factor, stderr='diagnostics', round=i)
                                        for i, factor in enumerate((4, 1, 2))]
            record = dict(head='a' * 40, platform='linux', tool_comparisons=data,
                          samples={'head': [dict(binary_sha256=sha)]},
                          source=dict(id=42, run_attempt=1, head_sha='a' * 40, head_branch='main',
                                      created_at='2026-10-09T12:00:00Z'))
            original = json.dumps(record)
            path.write_text(original)
            proof = landscape.benchmark_provenance.verify_retention(record, io.BytesIO(executable), 'retention')
            path.with_name('binary-verification.json').write_text(json.dumps(proof))
            projected = landscape.timing_record(record)
            self.assertNotIn('samples', projected)
            timing = projected['tool_comparisons']
            self.assertEqual(timing['tasks'][0]['participants']['xff']['samples'],
                             [{'elapsed_seconds': seconds} for seconds in (4, 1, 2)])
            self.assertEqual(landscape.matrix.relative_results(timing), landscape.matrix.relative_results(data))
            self.assertEqual(json.dumps(record), original)
            landscape.publish(root, None, database_orders={})
            entry, = json.loads((root / 'catalog.json').read_bytes())
            self.assertEqual(entry['binary']['state'], 'Verified against Retention')
            self.assertEqual(path.read_text(), original)

    def test_platform_details_remove_redundant_macos_architecture(self):
        self.assertEqual(landscape.platform_details('macOS-26.6-arm64-arm-64bit-Mach-O'), 'macOS 26.6 / arm64')
        self.assertEqual(landscape.platform_details('macOS-15.5-x86_64-i386-64bit'), 'macOS 15.5 / x86_64')
        self.assertEqual(landscape.platform_details('Linux-6.8-x86_64'), 'Linux-6.8-x86_64')
        self.assertEqual(landscape.platform_details('custom-platform'), 'custom-platform')

    def test_layout_details_distinguish_legacy_and_versioned_datasets(self):
        self.assertEqual(landscape.layout_details({}), 'broad/v1 + deep/v1')
        self.assertEqual(landscape.layout_details({'layouts': [
            {'name': 'broad', 'revision': 2}, {'name': 'deep', 'revision': 2},
        ]}), 'broad/v2 + deep/v2')

    def test_merged_version_uses_pr_label_from_version_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('<h1>History</h1>')
            folder = root / 'runs/1/1/linux'
            folder.mkdir(parents=True)
            sha = 'a' * 40
            (folder / 'report.json').write_text(json.dumps(dict(tool_comparisons=report(), platform='linux',
                head=sha, source=dict(id=1, run_attempt=1, head_branch='main', event='push',
                                     created_at='2026-09-01T00:00:00Z'))))
            (folder / 'index.html').write_text('<h1>Main</h1>')
            (root / 'version-links.json').write_text(json.dumps({sha: [
                {'label': 'PR #1143', 'href': 'https://github.com/owner/repo/pull/1143'}]}))
            landscape.publish(root, '/* renderer */')
            catalog = json.loads((root / 'catalog.json').read_text())
            self.assertEqual(catalog[0]['label'], 'PR #1143 / ' + sha[:10])

    def test_incremental_preview_publication_preserves_merged_pages_and_removes_stale_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('<h1>History</h1>')
            main = root / 'runs/1/1/linux'
            main.mkdir(parents=True)
            (main / 'report.json').write_text(json.dumps(dict(tool_comparisons=report(), platform='linux',
                head='a' * 40, source=dict(id=1, run_attempt=1, head_branch='main', event='push',
                                          created_at='2026-09-01T00:00:00Z'))))
            (main / 'index.html').write_text('<h1>Main</h1>')
            landscape.publish(root, '/* renderer */')
            before = {path.name: path.read_bytes() for path in main.iterdir()}
            preview = root / 'previews/952/2/1/linux'
            preview.mkdir(parents=True)
            (preview / 'report.json').write_text(json.dumps(dict(tool_comparisons=preview_report(), platform='linux',
                kind='pr-preview', pull_number=952, head='c' * 40, branch_head='b' * 40, base='a' * 40,
                source=dict(id=2, run_attempt=1, head_branch='feature', event='pull_request',
                            pull_requests=[{'number': 952}], created_at='2026-10-03T00:00:00Z'))))
            path = preview / 'report.json'
            self.assertEqual(landscape.publish(root, '/* renderer */', [path], True), 1)
            self.assertEqual({path.name: path.read_bytes() for path in main.iterdir()}, before)
            catalog = json.loads((root / 'catalog.json').read_text())
            self.assertEqual([item['source'] for item in catalog], ['merged', 'pr-952'])
            self.assertIn('PR #952 preview', (root / 'index.html').read_text())
            self.assertIn('tested merge', (preview / 'index.html').read_text())
            self.assertEqual(json.loads((preview / 'landscape.json').read_text())['overview']['status'], 'warning')
            landscape.publish(root, '/* renderer */', [], True)
            self.assertNotIn('pr-952', (root / 'catalog.json').read_text())
            self.assertTrue(path.exists())

    def test_archived_premerge_reports_are_not_current_pr_selections(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('<h1>History</h1>')
            archived = root / 'runs/1/1/linux'
            archived.mkdir(parents=True)
            (archived / 'report.json').write_text(json.dumps(dict(tool_comparisons=report(), platform='linux',
                head='a' * 40, source=dict(id=1, run_attempt=1, head_branch='old-pr', event='pull_request',
                                          pull_requests=[{'number': 900}], created_at='2026-09-01T00:00:00Z'))))
            (archived / 'index.html').write_text('<h1>Archived PR</h1>')
            self.assertEqual(landscape.publish(root, '/* renderer */', []), 1)
            self.assertEqual(json.loads((root / 'catalog.json').read_text()), [])
            self.assertIn('Comparison landscape', (archived / 'index.html').read_text())
            self.assertTrue((archived / 'report.json').exists())

    def test_normalized_timings_follow_cells_without_changing_relative_values(self):
        data = report(cpus=(1, 3, 10))
        timings = {
            landscape.benchmark_normalization.cell_key(task, 'rg'): {
                'status': 'available', 'factor': task['cpus'],
                'reference_mean_seconds': task['files'], 'xff_seconds': task['cpus'] * task['files'],
                'window': [{'commit': str(index) * 40, 'date': f'2026-10-0{index}T00:00:00Z'}
                           for index in range(1, 6)],
            } for task in data['tasks']}
        for mode in landscape.ORDER_LABELS:
            for metric in ('factor', 'percent'):
                original = landscape.figure(data, mode, metric)
                rendered = landscape.figure(data, mode, metric, normalization=timings)
                for before, surface in zip(original['data'], rendered['data']):
                    for field in ('x', 'y', 'z', 'text', 'surfacecolor'):
                        self.assertEqual(surface[field], before[field])
                    for row in surface['normalized_text']:
                        for text in row:
                            cells = hover_values(text)
                            self.assertIn('Reference-normalized XFF', cells)
                            self.assertEqual(cells['Reference window'], '5 measurements')
                            self.assertEqual(cells['Window start'], '2026-10-01')
                            self.assertEqual(cells['Window end'], '2026-10-05')
                            self.assertNotIn('1111111111', text)
        text = landscape.normalized_hover(landscape.hover_table([('Raw', '1 ms')]),
                                          {'status': 'unavailable', 'reason': '<missing>'})
        self.assertEqual(hover_values(text), {'Raw': '1 ms', 'Reference window': 'Unavailable: <missing>'})

    def test_three_worker_grid_labels_and_hover_use_actual_allocations(self):
        data = report(cpus=(1, 3))
        for order in landscape.ORDER_LABELS:
            for metric in ('percent', 'factor'):
                figure = landscape.figure(data, order, metric)
                self.assertEqual(figure['layout']['scene']['xaxis']['title']['text'],
                                 '1 worker \u2190 File count \u2192 3 workers')
                self.assertEqual([surface['name'] for surface in figure['data']],
                                 ['Broad / 1 worker', 'Deep / 1 worker',
                                  'Broad / 3 workers', 'Deep / 3 workers'])
                for surface in figure['data'][2:]:
                    self.assertTrue(all(hover_values(cell)['Allocation'] == '3 workers'
                                        for row in surface['text'] for cell in row))
        self.assertIn('right: 3 workers, small to large', landscape.render(data, '/* renderer */'))

    def test_landscape_rejects_missing_or_ambiguous_allocation_groups(self):
        for cpus in ((), (1,), (1, 1), (0, 3), (1, 3, 3)):
            with self.subTest(cpus=cpus), self.assertRaisesRegex(ValueError, 'allocation group'):
                landscape.figure(report(cpus=cpus))

    def test_local_grid_has_every_pair_with_matching_ticks_and_hover(self):
        data = report(cpus=(1, 3, 10))
        pairs = landscape.figures(data)['allocation_pairs']
        self.assertEqual([pair['value'] for pair in pairs], ['1/3', '1/10', '3/10'])
        for pair in pairs:
            left, right = map(int, pair['value'].split('/'))
            for mode in landscape.ORDER_LABELS:
                figure = pair['figures'][mode]['percent']
                title = figure['layout']['scene']['xaxis']['title']['text']
                self.assertIn(f'{left} worker', title)
                self.assertIn(f'{right} workers', title)
                for surface, cpu in zip(figure['data'], (left, left, right, right)):
                    self.assertTrue(all(hover_values(text)['Allocation'].startswith(f'{cpu} worker')
                                        for row in surface['text'] for text in row))
                    self.assertEqual(surface['x'], sorted(surface['x']))
        rendered = landscape.render(data, '')
        self.assertIn('id="allocations"', rendered)
        self.assertIn('Choose the worker pair below.', rendered)
        self.assertNotIn('right: 3 workers', rendered)

    def test_percent_ticks_and_colorbar_show_units(self):
        layout = landscape.figure(report())['layout']
        self.assertEqual(layout['scene']['yaxis']['ticksuffix'], '%')
        self.assertEqual(layout['coloraxis']['colorbar']['ticksuffix'], '%')

    def test_factor_view_preserves_order_colors_and_hover(self):
        for order in landscape.ORDER_LABELS:
            percent = landscape.figure(report(), order)
            factor = landscape.figure(report(), order, 'factor')
            for original, converted in zip(percent['data'], factor['data']):
                for key in ('x', 'z', 'text', 'surfacecolor'):
                    self.assertEqual(original[key], converted[key])
                for old, new in zip(original['y'], converted['y']):
                    for value, height in zip(old, new):
                        self.assertAlmostEqual(height, math.log10(2 if value > 0 else 0.5))
            axis = factor['layout']['scene']['yaxis']
            expected = [index * 0.1 for index in range(-4, 5)]
            self.assertEqual(axis['tickvals'], expected)
            self.assertEqual(axis['ticktext'], ['-0.4', '-0.3', '-0.2', '-0.1', '0',
                                                '+0.1', '+0.2', '+0.3', '+0.4'])
            self.assertEqual(axis['range'], [-0.4, 0.4])
            for left, right in zip(axis['tickvals'], axis['tickvals'][1:]):
                self.assertAlmostEqual(right - left, 0.1)
            bar = factor['layout']['coloraxis']['colorbar']
            for value, label in zip(bar['tickvals'], bar['ticktext']):
                self.assertAlmostEqual(value, 100 * (1 - 10 ** -float(label)))

    def test_factor_missing_measurements_stay_missing(self):
        data = report()
        data['tasks'].pop(0)
        surface = landscape.figure(data, metric='factor')['data'][0]
        self.assertIsNone(surface['y'][0][-1])
        self.assertIsNone(surface['surfacecolor'][0][-1])

    def test_rejects_unknown_metric(self):
        with self.assertRaisesRegex(ValueError, 'unknown comparison metric'):
            landscape.figure(report(), metric='invalid')

    def test_mirrored_axes_sign_and_neutral_color(self):
        chart = landscape.figure(report())
        self.assertEqual(len(chart['data']), 4)
        left, deep, right, _ = chart['data']
        self.assertEqual(left['x'][0], [-2.3, -1.3, -0.3])
        self.assertEqual(right['x'][0], [0.3, 1.3, 2.3])
        self.assertEqual(left['z'][0], [-1, -1, -1])
        self.assertEqual(deep['z'][0], [1, 1, 1])
        self.assertEqual(left['y'], [[50.0] * 3, [-100.0] * 3])
        self.assertEqual(left['surfacecolor'], left['y'])
        self.assertEqual(chart['layout']['coloraxis']['cmin'], -100)
        self.assertEqual(chart['layout']['coloraxis']['cmax'], 100)
        self.assertIn([0.5, '#3269b5'], chart['layout']['coloraxis']['colorscale'])

    def test_similarity_minimizes_adjacent_profile_difference(self):
        profiles = {'a': (70, -40), 'b': (60, 80), 'c': (-80, -70),
                    'd': (50, -30), 'e': (10, 20)}
        rows = [dict(task=name, reference='rg', dataset='broad', cpus=1, files=count,
                     xff_over_reference=1 - value / 100)
                for name, values in profiles.items() for count, value in zip((10, 100), values)]
        def cost(order):
            return sum(sum(abs(x - y) for x, y in zip(profiles[a], profiles[b])) / 2
                       for a, b in zip(order, order[1:]))
        actual = [pair[0] for pair in landscape.ordered_pairs(rows, 'similarity')]
        optimum = min(cost(order) for order in itertools.permutations(profiles))
        self.assertAlmostEqual(cost(actual), optimum)
        self.assertGreaterEqual(sum(profiles[actual[0]]), sum(profiles[actual[-1]]))
        self.assertEqual(landscape.ordered_pairs(rows, 'similarity'),
                         landscape.ordered_pairs(list(reversed(rows)), 'similarity'))
        average = [pair[0] for pair in landscape.ordered_pairs(rows, 'average')]
        self.assertEqual(average, sorted(profiles, key=lambda key: -sum(profiles[key])))

    def test_disjoint_profiles_fall_back_to_average(self):
        rows = [dict(task=name, reference='rg', dataset='broad', cpus=1, files=count,
                     xff_over_reference=ratio)
                for name, count, ratio in [('a', 10, 2), ('b', 100, 0.5)]]
        self.assertEqual(landscape.ordered_pairs(rows, 'similarity'), [('b', 'rg'), ('a', 'rg')])

    def test_common_similarity_uses_majority_revisions_and_symmetric_log_ratios(self):
        def rows(profiles):
            return [dict(task=name, reference='rg', dataset='broad', cpus=cpu, files=count,
                         xff_over_reference=10 ** -value)
                    for name, values in profiles.items() for cpu in (1, 3)
                    for count, value in zip((10, 100), values)]
        ordinary = rows({'a': (1, 0.9), 'b': (0.8, 0.7), 'c': (-0.5, -0.6), 'd': (-0.7, -0.8)})
        outlier = rows({'a': (-100, -100), 'b': (100, 100), 'c': (0, 0), 'd': (1, 1)})
        model = landscape.common_task_order([ordinary, ordinary, outlier])
        pairs = [tuple(pair) for pair in model['pairs']]
        self.assertEqual(pairs, [('a', 'rg'), ('b', 'rg'), ('c', 'rg'), ('d', 'rg')])
        self.assertEqual(model['revisions'], 3)
        self.assertEqual(model, landscape.common_task_order([list(reversed(outlier)), ordinary, ordinary]))
        self.assertEqual(landscape.common_task_order([])['pairs'], [])
        with self.assertRaisesRegex(ValueError, 'duplicate comparison cell'):
            landscape.common_task_order([[ordinary[0], ordinary[0]]])

    def test_shared_task_positions_survive_revision_cpu_scale_and_missing_tasks(self):
        data = report(cpus=(1, 3, 10))
        rows = landscape.matrix.relative_results(data)
        model = landscape.common_task_order([rows])
        # Include one absent historical task to prove slots remain gaps.
        model['pairs'].insert(1, ('missing', 'rg'))
        changed = json.loads(json.dumps(data))
        for task in changed['tasks']:
            task['participants']['xff']['samples'][0]['elapsed_seconds'] *= (4 if task['name'] == 'fast' else 0.1)
        plots = [landscape.figures(value, task_order=model) for value in (data, changed)]
        ticks = plots[0]['similarity']['percent']['layout']['scene']['zaxis']['ticktext']
        for value in plots:
            self.assertEqual(value['task_order'], model)
            for allocation in [value, *(pair['figures'] for pair in value['allocation_pairs'])]:
                for metric in ('percent', 'factor'):
                    figure = allocation['similarity'][metric]
                    self.assertEqual(figure['layout']['scene']['zaxis']['ticktext'], ticks)
                    self.assertEqual(figure['data'][0]['y'][1], [None, None, None])
                    labels = [label.strip() for label in ticks]
                    for surface in figure['data']:
                        for coordinates, hover in zip(surface['z'], surface['text']):
                            label = labels[figure['layout']['scene']['zaxis']['tickvals'].index(coordinates[0])]
                            for text in hover:
                                if text != 'Missing measurement':
                                    values = hover_values(text)
                                    self.assertEqual(label, values['Task'] + ' / ' + values['Reference tool'])

    def test_history_order_excludes_previews_and_duplicates_and_separates_series(self):
        def record(sha, platform='linux', attempt=1, preview=False):
            return dict(head=sha * 40, platform=platform, tool_comparisons=report(),
                        source=dict(id=1, run_attempt=attempt, created_at='2026-09-01T00:00:00Z',
                                    head_branch='main', event='pull_request' if preview else 'push'))
        initial = record('a')
        next_run = record('b')
        preview = record('c', preview=True)
        for task in preview['tool_comparisons']['tasks']:
            task['name'] = 'new-task' if task['name'] == 'fast' else task['name']
        incompatible = record('d')
        incompatible['tool_comparisons']['contract']['fixture_version'] = 9
        other_platform = record('e', platform='macos')
        records = [('initial', initial), ('rerun', record('a', attempt=2)), ('next', next_run),
                   ('preview', preview), ('incompatible', incompatible), ('mac', other_platform)]
        models = landscape.history_task_orders(records)
        self.assertEqual(models['initial'], models['next'])
        self.assertEqual(models['initial']['revisions'], 2)
        self.assertEqual(models['preview']['pairs'][:-1], models['initial']['pairs'])
        self.assertEqual(models['preview']['pairs'][-1], ('new-task', 'rg'))
        self.assertNotEqual(models['initial']['series'], models['incompatible']['series'])
        self.assertNotEqual(models['initial']['series'], models['mac']['series'])
        self.assertEqual(models, landscape.history_task_orders(list(reversed(records))))
        self.assertEqual(landscape.history_task_orders([('preview', preview)]), {})

    def test_common_order_handles_disjoint_single_and_large_task_sets(self):
        rows = [dict(task=f'task-{index:02}', reference='rg', dataset='broad', cpus=1, files=10,
                     xff_over_reference=10 ** (index / 10)) for index in range(17)]
        order = landscape.common_task_order([rows])['pairs']
        self.assertEqual(len(order), 17)
        self.assertEqual(set(order), {(row['task'], 'rg') for row in rows})
        self.assertEqual(order, landscape.common_task_order([list(reversed(rows))])['pairs'])
        disjoint = [dict(rows[0], files=10), dict(rows[1], files=100)]
        self.assertEqual(landscape.common_task_order([disjoint])['pairs'], [('task-00', 'rg'), ('task-01', 'rg')])
        self.assertEqual(landscape.common_task_order([[rows[0]]])['pairs'], [('task-00', 'rg')])

    def test_ordering_ignores_launcher_fingerprint_but_preserves_method_and_baseline_contracts(self):
        def record(sha, method='native pipeline v1'):
            data = report()
            data['contract']['resource_accounting'] = dict(sha256=sha, memory_method=method, wall_method='monotonic')
            return dict(platform='macos', tool_comparisons=data)
        a, b = record('a' * 64), record('b' * 64)
        self.assertEqual(landscape.series_order_key(a), landscape.series_order_key(b))
        self.assertNotEqual(landscape.series_order_key(a), landscape.series_order_key(record('a' * 64, 'different')))
        # Only the ordering key is relaxed; raw data and reference-window qualification stay strict.
        self.assertNotEqual(a['tool_comparisons']['contract'], b['tool_comparisons']['contract'])
        for value in (a, b):
            value['tool_comparisons']['contract'].update(storage={}, affinity_by_cpu_count={})
        self.assertNotEqual(landscape.benchmark_normalization.compatibility(a),
                            landscape.benchmark_normalization.compatibility(b))

    def test_colors_keep_blue_band_at_ten_percentage_points(self):
        extent, stops = landscape.comparison_colorscale(100)
        self.assertEqual(extent, 100)
        values = {round(position * 2 * extent - extent): color for position, color in stops}
        self.assertEqual(values[-10], '#24477b')
        self.assertEqual(values[10], '#24477b')
        self.assertEqual(values[-20], '#84202a')
        self.assertEqual(values[20], '#12572d')
        self.assertEqual(values[-100], '#ff3030')
        self.assertEqual(values[100], '#35ef69')
        limit, small = landscape.comparison_colorscale(3)
        self.assertEqual(limit, 20)
        self.assertEqual(len({position for position, _ in small}), len(small))
        self.assertEqual(small[0], [0.0, '#ff3030'])
        self.assertEqual(small[-1], [1.0, '#35ef69'])

    def test_axis_ticks_do_not_repeat_group_names(self):
        chart = landscape.figure(report())
        scene = chart['layout']['scene']
        self.assertEqual([label.strip() for label in scene['xaxis']['ticktext']],
                         ['1,000', '100', '10', '10', '100', '1,000'])
        self.assertEqual(scene['xaxis']['title']['text'], '1 worker \u2190 File count \u2192 4 workers')
        self.assertEqual(scene['zaxis']['title']['text'], 'Broad FS \u2190 Task \u2192 Deep FS')
        self.assertEqual(scene['xaxis']['ticks'], 'outside')
        self.assertEqual(scene['zaxis']['ticks'], 'outside')
        self.assertNotIn('tickangle', scene['xaxis'])
        self.assertNotIn('tickangle', scene['zaxis'])
        self.assertTrue(all('FS' not in label and 'Broad:' not in label and 'Deep:' not in label
                            for label in scene['zaxis']['ticktext']))

    def test_padding_preserves_automatic_tick_angles(self):
        scene = landscape.figure(report())['layout']['scene']
        for axis in ('xaxis', 'zaxis'):
            self.assertNotIn('tickangle', scene[axis])
            self.assertIn('monospace', scene[axis]['tickfont']['family'])
            self.assertEqual(len({len(text) for text in scene[axis]['ticktext']}), 1)
            self.assertTrue(all('.' not in text and '\u2800' not in text
                                for text in scene[axis]['ticktext']))
        self.assertTrue(all(text.startswith('\u00a0' * 3) for text in scene['xaxis']['ticktext']))
        self.assertTrue(all(text.endswith('\u00a0' * 3) for text in scene['zaxis']['ticktext']))
        self.assertNotIn('annotations', scene)

    def test_publication_precedes_tables_preserves_data_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / 'runs/123/1/linux'
            folder.mkdir(parents=True)
            data = folder / 'report.json'
            data.write_text(json.dumps({'tool_comparisons': report()}))
            original = data.read_bytes()
            page = folder / 'index.html'
            page.write_text('<html><head></head><body><h1>Benchmark</h1><table>Original</table></body></html>')
            legacy = root / 'runs/122/1'
            legacy.mkdir(parents=True)
            (legacy / 'report.json').write_text('{}')
            (legacy / 'index.html').write_text('Legacy untouched')
            self.assertEqual(landscape.publish(root, '/* plotting asset */'), 1)
            first = page.read_text()
            self.assertLess(first.index('Comparison landscape'), first.index('<table>'))
            self.assertIn('src="../../../../assets/three-landscape.js"', first)
            self.assertIn('<table>Original</table>', first)
            self.assertIn('<details id="landscape-panel" open>', first)
            self.assertLess(first.index('</details>'), first.index('<table>'))
            self.assertEqual(landscape.publish(root, '/* plotting asset */'), 1)
            self.assertEqual(first, page.read_text())
            self.assertEqual(data.read_bytes(), original)
            self.assertEqual((legacy / 'index.html').read_text(), 'Legacy untouched')
            self.assertEqual((root / 'assets/three-landscape.js').read_text(), '/* plotting asset */')

    def test_publication_shares_history_coordinates_with_embedded_and_preview_charts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'index.html').write_text('<h1>History</h1>')
            paths = []
            for run in (1, 2, 3):
                folder = root / 'runs' / str(run) / '1/linux'
                folder.mkdir(parents=True)
                data = report(cpus=(1, 3, 10))
                if run == 3:
                    for task in data['tasks']:
                        task['participants']['xff']['samples'][0]['elapsed_seconds'] *= (
                            4 if task['name'] == 'fast' else 0.1)
                source = dict(id=run, run_attempt=1, head_sha=str(run) * 40,
                              head_branch='main', event='push', created_at=f'2026-09-0{run}T00:00:00Z')
                path = folder / 'report.json'
                path.write_text(json.dumps(dict(tool_comparisons=data, platform='linux', source=source)))
                (folder / 'index.html').write_text('<h1>Report</h1>')
                paths.append(path)
            originals = [path.read_bytes() for path in paths]
            landscape.publish(root, '/* renderer */')
            payloads = [json.loads(path.with_name('landscape.json').read_text()) for path in paths]
            self.assertEqual(payloads[0]['task_order'], payloads[-1]['task_order'])
            self.assertEqual(payloads[0]['task_order']['revisions'], 3)
            for path, payload in zip(paths, payloads):
                embedded = path.with_name('index.html').read_text()
                self.assertIn('"task_order": ' + json.dumps(payload['task_order']), embedded)
                first = payloads[0]['similarity']['percent']['layout']['scene']['zaxis']['ticktext']
                self.assertEqual(payload['similarity']['percent']['layout']['scene']['zaxis']['ticktext'], first)
            self.assertEqual([path.read_bytes() for path in paths], originals)

    def test_history_selects_latest_attempt_per_commit_and_platform(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'index.html').write_text('<h1>History</h1><table>Retained history</table>')
            for run, attempt, platform, sha in [(1, 1, 'linux', 'a'), (1, 2, 'linux', 'a'),
                                                (2, 1, 'macos', 'a'), (3, 1, 'linux', 'b')]:
                folder = root / 'runs' / str(run) / str(attempt) / platform
                folder.mkdir(parents=True)
                source = dict(id=run, run_attempt=attempt, head_sha=sha * 40,
                              head_branch='main', created_at=f'2026-09-{run:02d}T12:00:00Z')
                data = dict(tool_comparisons=report(cpus=(1, 3) if platform == 'macos' else (1, 4)),
                            platform=platform, source=source)
                if platform == 'macos':
                    data.update(kind='backfill', purpose='ci-replacement', head=sha * 40,
                                revision={'date': source['created_at']}, completed_at='2026-10-02T12:00:00Z')
                (folder / 'report.json').write_text(json.dumps(data))
                (folder / 'index.html').write_text('<h1>Report</h1>')
            self.assertEqual(landscape.publish(root, '/* renderer */'), 4)
            first = (root / 'index.html').read_text()
            prefix = 'window.XffBenchmarkHistory(document.getElementById("benchmark-explorer"),'
            catalog = json.loads(first.split(prefix)[1].split(');</script>')[0])
            self.assertEqual([(row['platform'], row['run'], row['attempt']) for row in catalog],
                             [('linux', 1, 2), ('macos', 2, 1), ('linux', 3, 1)])
            self.assertLess(first.index('benchmark-explorer'), first.index('<table>'))
            for row in catalog:
                self.assertEqual(row['measurement_date'], '2026-10-02T12:00:00Z'
                                 if row['platform'] == 'macos' else None)
                payload = json.loads((root / row['figures']).read_text())
                self.assertEqual(set(payload), set(landscape.ORDER_LABELS) | {'overview', 'task_order'})
                expected = '3 workers' if row['platform'] == 'macos' else '4 workers'
                self.assertIn(expected, payload['similarity']['percent']['layout']['scene']['xaxis']['title']['text'])
                self.assertTrue((root / row['report'] / 'index.html').is_file())
            landscape.publish(root, '/* renderer */')
            self.assertEqual((root / 'index.html').read_text(), first)

    def test_local_history_selects_latest_measurement_when_batches_overlap(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'index.html').write_text('<h1>History</h1>')
            originals = {}
            # The last path has a later clock reading but finished an hour earlier.
            # Two batches tie in UTC, so the report path resolves the tie.
            for batch, measured in [('stale', '2026-10-02T01:00:00+02:00'),
                                    ('equal', '2026-10-02T02:00:00+02:00'),
                                    ('later', '2026-10-02T00:00:00Z')]:
                folder = root / 'local' / 'zen5' / batch / ('a' * 40)
                folder.mkdir(parents=True)
                comparison = report()
                comparison['contract'].update(machine='x86_64', platform='Linux-6.8-x86_64')
                data = dict(tool_comparisons=comparison, platform='linux', kind='backfill',
                            purpose='local-addition', series='zen5', head='a' * 40,
                            revision={'date': '2026-09-01T00:00:00Z'}, completed_at=measured)
                path = folder / 'report.json'
                path.write_text(json.dumps(data))
                originals[path] = path.read_bytes()
                (folder / 'index.html').write_text('<h1>Report</h1>')
            self.assertEqual(landscape.publish(root, '/* renderer */'), 3)
            prefix = 'window.XffBenchmarkHistory(document.getElementById("benchmark-explorer"),'
            page = (root / 'index.html').read_text()
            browser_catalog = json.loads(page.split(prefix)[1].split(');</script>')[0])
            self.assertEqual(len(browser_catalog), 1)
            self.assertIn('/later/', browser_catalog[0]['report'])
            self.assertEqual(browser_catalog[0]['measured'], '2026-10-02T00:00:00Z')
            for path, original in originals.items():
                self.assertEqual(path.read_bytes(), original)

    def test_local_history_keeps_layout_revisions_as_separate_platforms(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'index.html').write_text('<h1>History</h1>')
            for batch, layouts in [('legacy', []), ('versioned', [
                    {'name': 'broad', 'revision': 2}, {'name': 'deep', 'revision': 2},
            ])]:
                folder = root / 'local' / 'zen5' / batch / ('a' * 40)
                folder.mkdir(parents=True)
                comparison = report()
                comparison['contract'].update(machine='x86_64', platform='Linux-6.8-x86_64', layouts=layouts)
                data = dict(tool_comparisons=comparison, platform='linux', kind='backfill',
                            purpose='local-addition', series='zen5', head='a' * 40,
                            revision={'date': '2026-09-01T00:00:00Z'}, completed_at='2026-10-01T00:00:00Z')
                (folder / 'report.json').write_text(json.dumps(data))
                (folder / 'index.html').write_text('<h1>Report</h1>')
            self.assertEqual(landscape.publish(root, '/* renderer */'), 2)
            catalog = json.loads((root / 'catalog.json').read_text())
            self.assertEqual({row['platform'] for row in catalog}, {
                'Local / zen5 / x86_64 / broad/v1 + deep/v1',
                'Local / zen5 / x86_64 / broad/v2 + deep/v2',
            })

    def test_history_has_no_duplicate_chart_heading(self):
        for catalog in ([], [dict(label='Measured dataset')]):
            with self.subTest(catalog=catalog):
                text = landscape.history_panel(catalog)
                self.assertIn('<details id="benchmark-history-chart" open>', text)
                self.assertIn('<summary hidden>3D comparison chart</summary>', text)
                self.assertNotIn('3D comparison chart (show/hide)', text)
                self.assertNotIn('Comparison landscape history', text)

    def test_history_overview_can_be_omitted_for_separate_comparison_contracts(self):
        self.assertIn('data-overview', landscape.history_panel([]))
        text = landscape.history_panel([], include_overview=False)
        self.assertNotIn('data-overview', text)
        self.assertNotIn('Performance overview', text)
        self.assertIn('data-chart', text)
        self.assertIn('window.XffBenchmarkHistory', text)

    def test_history_fold_control_is_in_page_title_and_publication_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page = root / 'index.html'
            page.write_text('<h1>Benchmark history</h1><table>Retained history</table>')
            landscape.publish_history(root, [])
            first = page.read_text()
            title = first.split('<h1>', 1)[1].split('</h1>', 1)[0]
            self.assertIn('Benchmark history', title)
            self.assertIn('data-history-chart-toggle', title)
            self.assertIn('aria-controls="benchmark-history-chart"', title)
            self.assertIn('aria-expanded="true"', title)
            self.assertEqual(first.count('data-history-chart-toggle'), 1)
            self.assertTrue(first.endswith('<table>Retained history</table>'))
            landscape.publish_history(root, [])
            self.assertEqual(page.read_text(), first)

    def test_history_catalog_escapes_script_content_and_handles_empty_data(self):
        text = landscape.history_panel([dict(label='</script><script>alert(1)</script>')])
        self.assertNotIn('</script><script>alert', text)
        self.assertIn('type="range"', text)
        self.assertIn('aria-live="polite"', text)
        self.assertIn('<summary><strong>Version</strong></summary>', text)
        self.assertIn('data-version-previous', text)
        self.assertIn('data-version-next', text)
        controls = text.split('<div data-performance-controls', 1)[1].split('</div>', 1)[0]
        self.assertIn('Scale:', controls)
        self.assertIn('Range:', controls)
        self.assertIn('Out of range:', controls)
        self.assertIn(',[]);', landscape.history_panel([]))

    def test_hover_cells_match_ticks_after_every_reordering(self):
        for mode in landscape.ORDER_LABELS:
            with self.subTest(order=mode):
                chart = landscape.figure(report(), mode)
                scene = chart['layout']['scene']
                tasks = dict(zip(scene['zaxis']['tickvals'], scene['zaxis']['ticktext']))
                files = dict(zip(scene['xaxis']['tickvals'], scene['xaxis']['ticktext']))
                for surface in chart['data']:
                    # Plotly's surface pick uses [column,row]; template text lookup transposes it.
                    self.assertEqual(surface['hoverinfo'], 'text')
                    self.assertNotIn('hovertemplate', surface)
                    for row, values in enumerate(surface['text']):
                        for column, text in enumerate(values):
                            z = surface['z'][row][column]
                            task, reference = tasks[z].strip().rsplit(' / ', 1)
                            cells = hover_values(text)
                            self.assertEqual(cells['Task'], task)
                            self.assertEqual(cells['Reference tool'], reference)
                            count = files[surface['x'][row][column]].strip()
                            self.assertEqual(cells['File count'], count)
                            self.assertEqual(cells['Relative performance'], f'{surface["y"][row][column]:+.2f}%')
                            self.assertEqual(cells['Tree'], 'Deep' if z > 0 else 'Broad')

    def test_missing_observations_remain_holes(self):
        data = report()
        data['tasks'].pop(0)
        surface = landscape.figure(data)['data'][0]
        self.assertIsNone(surface['y'][0][-1])
        self.assertFalse(surface['connectgaps'])

    def test_rejects_duplicate_cells(self):
        data = report()
        data['tasks'].append(data['tasks'][0])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            landscape.figure(data)

    def test_absolute_table_is_collapsed_and_comparison_is_visible(self):
        text = landscape.render(report(), '// offline plotting bundle')
        start = text.index('<details><summary>Absolute measurements')
        end = text.index('</details>', start)
        self.assertGreater(text.index('<h3>xff/reference ratios'), end)
        self.assertIn('<details id="landscape-panel" open>', text)
        self.assertIn('</details><h2>Measurements</h2>', text)
        self.assertIn('chart.resize', text)
        self.assertIn('Scale: <select', text)
        self.assertIn('>Percentage</option>', text)
        self.assertIn('>Logarithmic</option>', text)
        self.assertNotIn('Time saved', text)
        self.assertIn('100 &times; (1 - xff time / reference time)', text)


if __name__ == '__main__':
    unittest.main()
