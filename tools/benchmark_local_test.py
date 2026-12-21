# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Local publication keeps complete observations distinct from CI replacement data."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

import benchmark_campaign as campaign
import benchmark_history as history
import benchmark_landscape as landscape
import benchmark_local as local
import benchmark_offline_store as offline


def batch_data():
    revision = dict(sha='a' * 40, date='2026-09-01T12:00:00Z', subject='Historical merge')
    allocation = dict(kind='workers', cpu_ids=None, required=False)
    tools = {name: dict(status='available', path='/' + name, sha256='b' * 64, version='1')
             for name in ('find', 'rg', 'fzf')}
    storage = dict(filesystem='host filesystem', memory_required=False, parent='/tmp')
    contract = dict(schema=1, series='macos-test', purpose='local-addition', replacement_target=None,
                    platform='macos', revisions=[revision], files=[10], cpus=[1, 3, 10], depth=40,
                    repetitions=3, retained=2, driver={'driver.py': 'c' * 64}, allocation=allocation,
                    storage=storage, environment=dict(machine='arm64', cpu_count=18, platform='Darwin', tools=tools))
    batch = dict(identity=campaign.identity(contract), contract=contract)
    sample = {metric: 1 for metric in campaign.compare.METRICS}
    sample.update(stderr='', exit_codes=[0])
    tasks = []
    for name, _, participants in campaign.compare.scenarios(Path('.'), [], {'xff': {'path': 'xff'}, **tools}):
        for cpu in contract['cpus']:
            for shape in ('broad', 'deep'):
                tasks.append(dict(name=name, files=10, input_files=10, cpus=cpu, dataset=shape,
                                  shape=f'{cpu}cpu/10/{shape}', expected_count=10, skips={},
                                  participants={tool: dict(pipeline=[[tool]], samples=[dict(sample) for _ in range(3)])
                                                for tool in participants}))
    report = dict(schema=1, tools={**tools, 'xff': dict(sha256='d' * 64)}, tasks=tasks,
                  contract=dict(file_counts=[10], cpu_counts=[1, 3, 10], depth=40, repetitions=3, retained=2,
                                batch=batch['identity'], runner_class='macos-test', estimator='mean-fastest',
                                machine='arm64', storage=storage, build_identity='{}', platform='Darwin',
                                cpu_count=18, affinity_by_cpu_count={'1': None, '3': None, '10': None}))
    record = dict(schema=1, kind='backfill', head=revision['sha'], revision=revision, batch=batch['identity'],
                  build=dict(sha256='d' * 64, revision=revision['sha'], configuration={}),
                  started_at='2026-10-01T12:00:00Z', completed_at='2026-10-01T13:00:00Z',
                  tool_comparisons=report,
                  **{key: contract[key] for key in ('purpose', 'platform', 'series', 'replacement_target', 'allocation')})
    return batch, record


def write_batch(root, batch, record):
    root.mkdir(parents=True, exist_ok=True)
    (root / 'batch.json').write_text(json.dumps(batch))
    (root / 'status.json').write_text(json.dumps({record['head']: {'status': 'complete'}}))
    path = root / 'reports' / record['head'] / 'benchmark-report-macos-arm64.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record))
    return path


def add_failed_revision(batch, root):
    revision = dict(sha='e' * 40, date='2026-09-02T12:00:00Z', subject='Historical build failure')
    batch['contract']['revisions'].append(revision)
    batch['identity'] = campaign.identity(batch['contract'])
    status = json.loads((root / 'status.json').read_text())
    status[revision['sha']] = {'status': 'build-failed'}
    (root / 'status.json').write_text(json.dumps(status))
    report_path = next(root.glob('reports/*/*.json'))
    record = json.loads(report_path.read_text())
    record['batch'] = batch['identity']
    record['tool_comparisons']['contract']['batch'] = batch['identity']
    report_path.write_text(json.dumps(record))
    (root / 'batch.json').write_text(json.dumps(batch))


class BenchmarkLocalTest(unittest.TestCase):
    def retain(self, root, incoming):
        local.retain(root, incoming)
        local.storage.expand(root, ('local/',))
        batch = offline.read(incoming / 'batch.json')
        return root / 'local' / batch['contract']['series'] / batch['identity']

    def test_legacy_import_stages_sqlite_without_creating_loose_published_inputs(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_batch(root / 'incoming', batch, record)
            package = local.retain(root / 'site', root / 'incoming')
            self.assertEqual(package.parent.name, 'imports')
            self.assertTrue((package / local.storage.MANIFEST).is_file())
            self.assertFalse((root / 'site/local').exists())

    def test_partial_batch_can_append_completion_without_replacing_existing_measurements(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incoming = root / 'incoming'
            original = write_batch(incoming, batch, record)
            add_failed_revision(batch, incoming)
            first = local.retain(root / 'site', incoming)
            local.storage.expand(root / 'site')
            value = json.loads(original.read_text())
            revision = batch['contract']['revisions'][-1]
            value.update(head=revision['sha'], revision=revision)
            value['build']['revision'] = revision['sha']
            path = incoming / 'reports' / revision['sha'] / original.name
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(value))
            status = json.loads((incoming / 'status.json').read_text())
            status[revision['sha']] = {'status': 'complete'}
            (incoming / 'status.json').write_text(json.dumps(status))
            second = local.retain(root / 'site', incoming)
            self.assertNotEqual(first, second)
            delta = local.storage.read_manifest(second)['offline_import']
            self.assertEqual([name.split('/')[-2] for name in delta if name.endswith('/report.json')],
                             [revision['sha']])
            local.storage.expand(root / 'site')
            destination = root / 'site/local' / batch['contract']['series'] / batch['identity']
            completed = local.benchmark_records.read(destination / 'status.json')
            self.assertEqual(sum(state['status'] == 'complete' for state in completed.values()), 2)
            self.assertEqual(local.benchmark_records.read(destination / record['head'] / 'report.json'),
                             json.loads(original.read_text()))

    def test_sqlite_preview_uses_shared_viewer_and_preserves_original_report(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incoming = root / 'incoming'
            path = write_batch(incoming, batch, record)
            payloads = {item.relative_to(incoming): item.read_bytes() for item in incoming.rglob('*.json')}
            offline.initialize(incoming)
            for name, payload in payloads.items():
                (incoming / name).unlink()
                offline.write_bytes(incoming / name, payload)
            original = offline.read_bytes(path)
            renderer = root / 'renderer'
            renderer.mkdir()
            for name in ('landscape.js', 'database-app.js', 'database-worker.js', 'database.css',
                         'sql-wasm.js', 'sql-wasm.wasm', 'zstd.wasm', 'database-NOTICES.txt'):
                (renderer / name).write_text('synthetic pinned renderer')
            site = root / 'preview'
            local.retain(site, incoming)
            manifest = local.preview(site, renderer)
            self.assertEqual(len(manifest['series']), 1)
            self.assertEqual(len(manifest['catalog']), 1)
            self.assertIn('database-app.js', (site / 'index.html').read_text())
            self.assertFalse(list(site.rglob('report.json')))
            self.assertFalse(list(site.glob('imports/*/database-manifest.json')))
            local.storage.expand(site)
            canonical = site / 'local' / record['series'] / batch['identity'] / record['head'] / 'report.json'
            self.assertEqual(canonical.read_bytes(), original)

    def test_sqlite_batch_imports_without_loose_uploads_and_rejects_changed_history(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incoming = root / 'incoming'
            legacy = write_batch(incoming, batch, record)
            payloads = {path.relative_to(incoming): path.read_bytes() for path in incoming.rglob('*.json')}
            offline.initialize(incoming)
            for name, payload in payloads.items():
                (incoming / name).unlink()
                offline.write_bytes(incoming / name, payload)
            destination = local.retain(root / 'site', incoming)
            self.assertEqual(destination.parent.name, 'imports')
            self.assertFalse(list(incoming.rglob('*.json')))
            self.assertFalse((root / 'site/local').exists())
            local.storage.expand(root / 'site')
            canonical = root / 'site/local' / batch['contract']['series'] / batch['identity']
            self.assertEqual(local.benchmark_records.read(canonical / record['head'] / 'report.json'), record)
            self.assertEqual(self.retain(root / 'site', incoming), canonical)
            changed = copy.deepcopy(record)
            changed['tool_comparisons']['tasks'][0]['participants']['xff']['samples'][0]['elapsed_seconds'] = 2
            offline.write(legacy, changed)
            with self.assertRaisesRegex(ValueError, 'existing local batch cannot change'):
                self.retain(root / 'site', incoming)

    def test_publish_completed_observations_with_unattempted_revisions(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incoming = root / 'incoming'
            write_batch(incoming, batch, record)
            add_failed_revision(batch, incoming)
            status_path = incoming / 'status.json'
            status = json.loads(status_path.read_text())
            del status['e' * 40]
            status_path.write_text(json.dumps(status))
            original_status = status_path.read_text()
            original_batch = (incoming / 'batch.json').read_text()
            destination = self.retain(root / 'site', incoming)
            self.assertEqual(json.loads((destination / 'batch.json').read_text()), batch)
            self.assertEqual(json.loads((destination / 'status.json').read_text()), status)
            self.assertEqual(json.loads((destination / record['head'] / 'report.json').read_text())['head'],
                             record['head'])
            self.assertFalse((destination / ('e' * 40) / 'report.json').exists())
            self.assertEqual(status_path.read_text(), original_status)
            self.assertEqual((incoming / 'batch.json').read_text(), original_batch)
            self.assertEqual(self.retain(root / 'site', incoming), destination)

    def test_reject_status_for_revision_outside_contract_before_writing(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incoming = root / 'incoming'
            write_batch(incoming, batch, record)
            status_path = incoming / 'status.json'
            status = json.loads(status_path.read_text())
            status['e' * 40] = {'status': 'complete'}
            status_path.write_text(json.dumps(status))
            with self.assertRaisesRegex(ValueError, 'status contains revision outside batch contract'):
                self.retain(root / 'site', incoming)
            self.assertFalse((root / 'site').exists())

    def test_reject_missing_completed_report_before_writing(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path = write_batch(root / 'incoming', batch, record)
            report_path.unlink()
            with self.assertRaisesRegex(ValueError, 'unexpected report set'):
                self.retain(root / 'site', root / 'incoming')
            self.assertFalse((root / 'site').exists())

    def test_publish_completed_observations_from_partially_failed_batch(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incoming = root / 'incoming'
            write_batch(incoming, batch, record)
            add_failed_revision(batch, incoming)
            destination = self.retain(root / 'site', incoming)
            self.assertEqual(json.loads((destination / record['head'] / 'report.json').read_text())['head'],
                             record['head'])
            self.assertFalse((destination / ('e' * 40) / 'report.json').exists())

    def test_publish_round_trip_and_homepage_series(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_batch(root / 'incoming', batch, record)
            destination = self.retain(root / 'site', root / 'incoming')
            self.assertEqual(json.loads((destination / record['head'] / 'report.json').read_text()), record)
            self.assertEqual(self.retain(root / 'site', root / 'incoming'), destination)
            index = history.render_site(root / 'site', [], 'owner/repo')
            self.assertIn('macos-test', index)
            self.assertNotIn('/actions/runs/0', index)
            (root / 'site/index.html').write_text(index)
            self.assertEqual(landscape.publish(root / 'site', '/* renderer */'), 1)
            index = (root / 'site/index.html').read_text()
            self.assertIn('Local / macos-test / arm64', index)
            self.assertIn('"local": true', index)
            payload = json.loads((destination / record['head'] / 'landscape.json').read_text())
            self.assertEqual(len(payload['allocation_pairs']), 3)
            self.assertEqual(campaign.benchmark_records.replacements(root / 'site'), {})

    def test_reject_incomplete_modified_or_misidentified_batches_before_writing(self):
        mutations = [lambda b, r: r['tool_comparisons']['tasks'].pop(),
                     lambda b, r: r.update(purpose='ci-replacement'),
                     lambda b, r: r.update(source={'id': 1}),
                     lambda b, r: r['build'].update(sha256='e' * 64),
                     lambda b, r: r['tool_comparisons']['contract'].update(cpu_counts=[1, 3]),
                     lambda b, r: b['contract'].update(series='../escape'),
                     lambda b, r: r['tool_comparisons']['tasks'][0]['participants']['xff']['samples'].pop()]
        for mutate in mutations:
            with self.subTest(mutate=mutate), tempfile.TemporaryDirectory() as temporary:
                batch, record = batch_data()
                mutate(batch, record)
                root = Path(temporary)
                write_batch(root / 'incoming', batch, record)
                with self.assertRaises(ValueError):
                    self.retain(root / 'site', root / 'incoming')
                self.assertFalse((root / 'site').exists())

    def test_retained_observations_are_immutable(self):
        batch, record = batch_data()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = write_batch(root / 'incoming', batch, record)
            destination = self.retain(root / 'site', root / 'incoming')
            changed = copy.deepcopy(record)
            changed['tool_comparisons']['tasks'][0]['participants']['xff']['samples'][0]['elapsed_seconds'] = 2
            path.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, 'existing local batch cannot change'):
                self.retain(root / 'site', root / 'incoming')
            self.assertEqual(json.loads((destination / record['head'] / 'report.json').read_text()), record)


if __name__ == '__main__':
    unittest.main()
