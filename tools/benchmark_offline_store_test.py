# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Offline checkpoints remain durable, exact and discoverable without loose reports."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

import benchmark_offline_store as store
import benchmark_database_storage as storage


class BenchmarkOfflineStoreTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        store.initialize(self.root)

    def legacy_collection(self):
        root = self.root / 'legacy'
        root.mkdir()
        report = root / 'report.json'
        event = root / 'samples.jsonl'
        raw = b'{"state": "previous"}\n'
        line = b'{"round": 0, "elapsed_seconds": 0.25}\n'
        sha = storage.digest(raw)
        with closing(sqlite3.connect(root / store.NAME)) as db, db:
            db.executescript("""
                CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT) WITHOUT ROWID;
                INSERT INTO metadata VALUES('offline-benchmark-v1','1');
                CREATE TABLE documents(id TEXT PRIMARY KEY,original_bytes INTEGER,payload BLOB) WITHOUT ROWID;
                CREATE TABLE files(path TEXT PRIMARY KEY,document TEXT) WITHOUT ROWID;
                CREATE TABLE paths(source TEXT,path TEXT,document TEXT,
                    PRIMARY KEY(source,path,document)) WITHOUT ROWID;
                CREATE TABLE events(path TEXT,sequence INTEGER,payload BLOB,
                    PRIMARY KEY(path,sequence)) WITHOUT ROWID;
            """)
            db.execute('INSERT INTO documents VALUES(?,?,?)', (sha, len(raw), storage.compress(raw)))
            db.execute('INSERT INTO files VALUES(?,?)', (report.name, sha))
            db.execute("INSERT INTO paths VALUES('offline-collection',?,?)", (report.name, sha))
            db.execute('INSERT INTO events VALUES(?,0,?)', (event.name, line))
        return root, report, event, raw, line

    def test_upload_leaves_active_legacy_collection_alone_and_resume_converts_prior_events(self):
        root, report, event, raw, line = self.legacy_collection()
        before = storage.checksum(root / store.NAME)
        store.initialize(root)
        self.assertEqual(store.read_bytes(report), raw)
        self.assertEqual(store.read_bytes(event), line)
        store.package(self.root / 'site', {report.name: store.read_bytes(report)}, 'c' * 20, 'Local / host')
        self.assertEqual(storage.checksum(root / store.NAME), before)
        store.append(event, dict(round=1, elapsed_seconds=.5))
        self.assertEqual(store.read_bytes(report), raw)
        self.assertEqual(store.read_bytes(event), line + b'{"round": 1, "elapsed_seconds": 0.5}\n')
        with closing(sqlite3.connect(root / store.NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (storage.ARCHIVE_SCHEMA,))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name LIKE 'previous_%'").fetchone())
            self.assertEqual(db.execute('SELECT elapsed_seconds FROM sample ORDER BY round').fetchall(),
                             [(.25,), (.5,)])

    def test_interrupted_legacy_resume_rolls_back_schema_and_new_checkpoint(self):
        root, report, event, raw, line = self.legacy_collection()
        with mock.patch.object(store.evidence.Reader, 'read', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                store.write(report, dict(state='interrupted'))
        self.assertEqual(store.read_bytes(report), raw)
        self.assertEqual(store.read_bytes(event), line)
        with closing(sqlite3.connect(root / store.NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (0,))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='sample'").fetchone())

    def test_interrupted_completion_rolls_back_report_and_status_together(self):
        status = self.root / 'status.json'
        report = self.root / 'reports/head/report.json'
        store.write(status, {'older': {'status': 'complete'}})
        complete = {'older': {'status': 'complete'}, 'head': {'status': 'complete'}}
        store_document = store._store

        def interrupt(db, name, value):
            store_document(db, name, value)
            if name == 'status.json':
                raise KeyboardInterrupt

        with mock.patch.object(store, '_store', side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            store.complete(report, {'sample': 1}, status, complete)
        self.assertFalse(store.exists(report))
        self.assertEqual(store.read(status), {'older': {'status': 'complete'}})
        store.complete(report, {'sample': 2}, status, complete)
        self.assertEqual(store.read(report), {'sample': 2})
        self.assertEqual(store.read(status), complete)

    def test_raw_document_bytes_and_every_prior_version_survive_updates(self):
        path = self.root / 'reports/revision/report.json'
        original = b'{ "raw": [1.125, 2.25], "proof": "abc" }\n'
        store.write_bytes(path, original)
        self.assertEqual(store.read_bytes(path), original)
        self.assertFalse(path.exists())
        store.write(path, {'raw': [3.5], 'proof': 'def'})
        self.assertEqual(store.read(path), {'raw': [3.5], 'proof': 'def'})
        with closing(sqlite3.connect(self.root / store.NAME)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM documents').fetchone(), (2,))
            self.assertEqual(db.execute('SELECT count(*) FROM paths').fetchone(), (2,))
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])

    def test_checked_samples_are_committed_before_completion_and_survive_reopening(self):
        path = self.root / 'cells/revision/case/attempts/1/samples.jsonl'
        for round_number in range(3):
            store.append(path, {'round': round_number, 'elapsed_seconds': .25})
        self.assertTrue(store.exists(path))
        self.assertFalse(path.exists())
        samples = [json.loads(line) for line in store.read_bytes(path).splitlines()]
        self.assertEqual([sample['round'] for sample in samples], [0, 1, 2])
        self.assertFalse(store.exists(self.root / 'cells/revision/case/complete.json'))

    def test_failed_document_write_does_not_replace_committed_checkpoint(self):
        path = self.root / 'status.json'
        store.write(path, {'state': 'complete'})
        with mock.patch.object(store.evidence.Writer, 'add', side_effect=ValueError('synthetic interruption')):
            with self.assertRaisesRegex(ValueError, 'interruption'):
                store.write(path, {'state': 'changed'})
        self.assertEqual(store.read(path), {'state': 'complete'})

    def test_corrupt_document_is_rejected(self):
        path = self.root / 'status.json'
        store.write(path, {'state': 'complete'})
        with closing(sqlite3.connect(self.root / store.NAME)) as db, db:
            db.execute("UPDATE attribute_data SET value='changed' "
                       "WHERE tag IN (SELECT id FROM attribute_tag WHERE field='state')")
        with self.assertRaisesRegex(ValueError, 'checksum'):
            store.read(path)

    def test_inventory_discovers_database_batches_without_materializing_json(self):
        root = self.root / 'batches/identity'
        store.initialize(root)
        store.write(root / 'batch.json', {'identity': 'saved'})
        store.write(root / 'reports/revision/report.json', {'samples': [1]})
        self.assertEqual(store.glob(self.root / 'batches', '*/batch.json'), [root / 'batch.json'])
        self.assertEqual(store.glob(root / 'reports/revision', '*.json'), [root / 'reports/revision/report.json'])
        self.assertFalse(list(root.rglob('*.json')))

    def test_one_database_can_hold_multiple_automatic_batches(self):
        for identity in ('first', 'second'):
            path = self.root / 'batches' / identity / 'batch.json'
            store.write(path, {'identity': identity})
        expected = [self.root / 'batches' / identity / 'batch.json' for identity in ('first', 'second')]
        self.assertEqual(store.glob(self.root, 'batches/*/batch.json'), expected)
        self.assertEqual(list(self.root.rglob('*.sqlite')), [self.root / store.NAME])

    def test_collection_paths_with_spaces_and_uri_punctuation_work(self):
        root = self.root / 'collection #1 ?%'
        store.initialize(root)
        path = root / 'batch.json'
        store.write(path, {'identity': 'saved'})
        self.assertTrue(store.exists(path))
        self.assertEqual(store.read(path), {'identity': 'saved'})
        self.assertEqual(store.glob(root, '*.json'), [path])

    def test_legacy_json_and_packed_json_remain_readable(self):
        import gzip
        legacy = self.root / 'legacy.json'
        legacy.write_text('{"legacy":true}')
        self.assertEqual(store.read(legacy), {'legacy': True})
        legacy.with_suffix('.json.gz').write_bytes(gzip.compress(legacy.read_bytes()))
        legacy.unlink()
        self.assertEqual(store.read(legacy), {'legacy': True})
        self.assertEqual(store.glob(self.root, 'legacy*.json'), [legacy])

    def test_local_completion_merge_is_monotonic_and_independent_of_package_order(self):
        name = 'local/host/' + 'b' * 64 + '/status.json'
        first = json.dumps({'a' * 40: {'status': 'complete'}, 'c' * 40: {'status': 'build-failed'}}).encode()
        second = json.dumps({'a' * 40: {'status': 'build-failed'}, 'c' * 40: {'status': 'complete'}}).encode()
        merged = storage.merge_progress(name, first, second)
        self.assertEqual(merged, storage.merge_progress(name, second, first))
        self.assertEqual(merged, storage.merge_progress(name, merged, first))
        self.assertEqual({state['status'] for state in json.loads(merged).values()}, {'complete'})
        self.assertIsNone(storage.merge_progress(name.replace('status.json', 'report.json'), first, second))

    def test_package_restores_original_bytes_and_is_idempotent(self):
        root = self.root / 'site'
        payloads = {'local/host/batch/batch.json': b'{ "identity": "original" }\n',
                    'local/host/batch/revision/report.json': b'{"samples":[1.25,2.5]}\n'}
        package = store.package(root, payloads, 'a' * 20, 'Local / host')
        self.assertEqual(store.package(root, payloads, 'a' * 20, 'Local / host'), package)
        self.assertFalse((root / 'local').exists())
        storage.expand(root)
        for name, value in payloads.items():
            self.assertEqual((root / name).read_bytes(), value)

    def test_conflicting_packages_are_rejected_without_replacing_first_observation(self):
        root = self.root / 'site'
        name = 'local/host/batch/revision/report.json'
        store.package(root, {name: b'{"sample":1}'}, 'a' * 20, 'Local / host')
        storage.expand(root)
        store.package(root, {name: b'{"sample":2}'}, 'a' * 20, 'Local / host')
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            storage.expand(root)
        self.assertEqual((root / name).read_bytes(), b'{"sample":1}')


if __name__ == '__main__':
    unittest.main()
