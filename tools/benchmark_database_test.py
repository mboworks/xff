# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Verify lossless database migration and repeatable retained-history imports."""

import json
from contextlib import closing
import argparse
import sqlite3
import subprocess
import unittest
from unittest import mock

import benchmark_database as database
import benchmark_database_storage as storage
import benchmark_extended_records as records
import benchmark_extended_site as site
import benchmark_extended as suite
import benchmark_extended_campaign as campaign
import benchmark_discovery as discovery
import io
import shutil
import benchmark_offline_store as offline
import benchmark_database_update as update
import benchmark_evidence as evidence
import benchmark_viewer as viewer
import benchmark_viewer_coverage as coverage
from benchmark_extended_test_support import ExtendedFixture


# The schema 3 tables replaced by schema 4. Keep this fixture independent
# of the current writer so an incompatible upgrade cannot pass a round trip.
_V3_TABLES = """
    CREATE TABLE attribute(
        section_id INTEGER REFERENCES section, position INTEGER, field TEXT, kind TEXT NOT NULL, value,
        PRIMARY KEY(section_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE sample(
        section_id INTEGER, trial_id INTEGER, position INTEGER, layout INTEGER NOT NULL,
        elapsed_seconds, first_stdout_seconds, user_cpu_seconds, system_cpu_seconds,
        peak_child_rss_bytes, sum_child_peak_rss_bytes, stdout_bytes, stderr_bytes,
        round, shard_index, phase TEXT, label TEXT, utc TEXT, output_id INTEGER REFERENCES output, validated_records,
        stderr TEXT, exit_code, child_rss_bytes, repetition, PRIMARY KEY(section_id,trial_id,position),
        FOREIGN KEY(section_id,trial_id) REFERENCES trial(section_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE pipeline_child(
        section_id INTEGER, trial_id INTEGER, sample_id INTEGER, position INTEGER,
        exit_code INTEGER, rss_bytes INTEGER, PRIMARY KEY(section_id,trial_id,sample_id,position),
        FOREIGN KEY(section_id,trial_id,sample_id) REFERENCES sample(section_id,trial_id,position)
    ) WITHOUT ROWID;
    CREATE VIEW observation AS SELECT * FROM sample;
"""


def previous_document(db):
    """One typed schema 3 sample with a host reading and two pipeline children."""
    sample = dict(round=1, elapsed_seconds=.25, utc='2026-12-31T23:59:59.999999+00:00',
                  phase='measured', label='xff', exit_codes=[0, 1], child_peak_rss_bytes=[40, 12])
    reading = 'MemTotal:  123 kB\n'
    rows = [dict(before=dict(meminfo=reading), samples=[sample])]
    raw = json.dumps(dict(rows=rows), separators=(',', ':')).encode() + b'\n'
    sha = storage.digest(raw)
    db.execute('PRAGMA user_version=3')
    db.execute("INSERT INTO section VALUES(1,'root',NULL),(2,'rows',?)",
               (storage.digest(json.dumps(rows, separators=(',', ':')).encode()),))
    db.execute("INSERT INTO documents VALUES(?,?,1,'compact',1,?)", (sha, len(raw), '\n'))
    db.execute('INSERT INTO document_section VALUES(?,2)', (sha,))
    db.execute("""INSERT INTO attribute VALUES(1,0,NULL,'map',1),(1,1,'rows','set',2),
               (2,0,NULL,'list',1),(2,1,NULL,'map',2),(2,2,'before','map',1),
               (2,3,'meminfo','value',?),(2,4,'samples','samples',0)""", (reading,))
    db.execute("INSERT INTO trial(section_id,position) VALUES(2,0)")
    db.executemany('INSERT INTO record_field VALUES(1,?,?)', enumerate(sample))
    db.execute("""INSERT INTO sample(section_id,trial_id,position,layout,elapsed_seconds,round,phase,label,
                  utc,exit_code,child_rss_bytes) VALUES(2,0,0,1,0.25,1,'measured','xff',?,0,40)""", (sample['utc'],))
    db.execute('INSERT INTO pipeline_child VALUES(2,0,0,1,1,12)')
    return raw


def comparisons(db, key):
    columns = ('dataset', 'task', 'cpus', 'files', 'reference', 'xff_seconds', 'reference_seconds',
               'xff_over_reference', 'difference_seconds', 'difference_percent', 'main_ratio',
               'normalized_change_percent')
    rows = db.execute('SELECT ' + ','.join(columns) + ' FROM comparison '
                      'WHERE report_id=(SELECT id FROM report WHERE report_hash=?) ORDER BY position', (key,))
    return [dict(zip(columns, row, strict=True)) for row in rows]


class BenchmarkDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.fixture = ExtendedFixture()
        self.addCleanup(self.fixture.close)
        self.root = self.fixture.root / "site"
        self.root.mkdir()
        (self.root / "index.html").write_text("<h1>Benchmark history</h1>")
        (self.root / "catalog.json").write_text("[]")
        self.original = records.retain(self.root, self.fixture.record())
        site.publish(self.root)
        self.renderer = self.fixture.root / "renderer"
        self.renderer.mkdir()
        for name in (
            "landscape.js",
            "database-app.js",
            "database-worker.js",
            "database.css",
            "sql-wasm.js",
            "sql-wasm.wasm",
            "zstd.wasm",
            "database-NOTICES.txt",
        ):
            (self.renderer / name).write_text("synthetic renderer fixture")

    def legacy_series(self, *, corrupt=False, schema=1):
        sha = 'a' * 40
        key, series = 'c' * 64, 'd' * 20
        entry = dict(platform='linux / x86_64', source='merged', date='2026-01-01', commit=sha,
                     record_id=key, database=series, local=False)
        row = dict(dataset='broad', task='files', cpus=1, files=10, reference='find',
                   xff_seconds=1.0, reference_seconds=2.0, xff_over_reference=.5,
                   difference_seconds=-1, difference_percent=-50, main_ratio=None,
                   normalized_change_percent=None)
        model = dict(rows=[row], counts=[10], cpus=[1], title='synthetic', order={}, normalization={},
                     allocations={'1': 'one CPU'})
        path = self.fixture.root / 'legacy.sqlite'
        name = 'runs/123/1/linux/report.json'
        with closing(sqlite3.connect(path)) as legacy, legacy:
            if schema == 3:
                with mock.patch.object(evidence.columns, '_TABLES', _V3_TABLES):
                    models = database.create_archive(legacy)
                raw = previous_document(legacy)
                identity = storage.digest(raw)
                database.dependencies(legacy, models.add(key, entry, model), [identity])
                models.finish()
            else:
                legacy.executescript("""
                    CREATE TABLE documents(id TEXT PRIMARY KEY,original_bytes INTEGER,payload BLOB);
                    CREATE TABLE files(path TEXT PRIMARY KEY,document TEXT);
                    CREATE TABLE paths(source TEXT,path TEXT,document TEXT);
                    CREATE TABLE reports(id TEXT PRIMARY KEY,catalog TEXT,model TEXT,documents TEXT);
                    CREATE TABLE aliases(id TEXT PRIMARY KEY,target TEXT);
                    CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT);
                """)
                raw = b'{"samples": [{"elapsed_seconds": 0.25, "round": 1}]}\n'
                identity = storage.digest(raw)
                legacy.execute('INSERT INTO documents VALUES(?,?,?)', (
                    identity, len(raw), storage.compress(raw.replace(b'0.25', b'0.50') if corrupt else raw)))
                legacy.execute('INSERT INTO reports VALUES(?,?,?,?)',
                               (key, json.dumps(entry), json.dumps(model), json.dumps([identity])))
            legacy.execute('INSERT INTO files VALUES(?,?)', (name, identity))
            legacy.execute("INSERT INTO paths VALUES('retained-benchmarks',?,?)", (name, identity))
            legacy.execute("INSERT INTO aliases VALUES('prior',?)", (key,))
            legacy.execute("INSERT INTO metadata VALUES('logical-source-paths-v1','1')")
        root = self.fixture.root / 'legacy'
        (root / 'data').mkdir(parents=True)
        packed = storage.compress(path.read_bytes())
        filename = 'data/' + series + '-' + storage.checksum(path)[:16] + '.sqlite.zst'
        (root / filename).write_bytes(packed)
        item = dict(file=filename, id=series, label='CI / linux / x86_64', sha256=storage.checksum(path),
                    expanded_bytes=path.stat().st_size, compressed_bytes=len(packed),
                    compressed_sha256=storage.digest(packed), documents=1, reports=1, paths=[name])
        manifest = dict(schema=schema, format='sqlite-zstd', catalog=[entry], aliases={'prior': key}, series=[item])
        (root / storage.MANIFEST).write_text(json.dumps(manifest))
        return root, path, name, raw, manifest

    def test_previous_archive_migrates_with_unchanged_viewer_proof_and_rollback(self):
        self.check_migration(1)

    def test_typed_archive_compacts_with_unchanged_viewer_proof_and_rollback(self):
        self.check_migration(3)

    def check_migration(self, schema):
        root, path, name, raw, old = self.legacy_series(schema=schema)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(evidence.Reader(db, storage.decompress).read(storage.digest(raw)), raw)
        before, after = (self.fixture.root / n for n in ('before.sqlite', 'after.sqlite'))
        viewer.project(path, before, old['series'][0], old['catalog'])
        builder = database.Builder(root, self.fixture.root / 'migration')
        builder.finish()
        current = storage.read_manifest(root)
        self.assertEqual(current['schema'], evidence.SCHEMA)
        self.assertEqual(current['catalog'], old['catalog'])
        self.assertEqual(current['aliases'], old['aliases'])
        series = current['series'][0]
        rollback = self.fixture.root / 'old.sqlite'
        storage.unpack(root, series['generations'][0], rollback)
        self.assertEqual(rollback.read_bytes(), path.read_bytes())
        new = self.fixture.root / 'upgraded.sqlite'
        storage.unpack(root, series, new)
        with closing(sqlite3.connect(new)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (evidence.SCHEMA,))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='reports'").fetchone())
            self.assertEqual(db.execute('SELECT document,elapsed_seconds FROM observation').fetchall(),
                             [(storage.digest(raw), .25)])
            self.assertEqual(db.execute('SELECT document FROM report_document').fetchall(), [(storage.digest(raw),)])
            if schema == 3:
                self.assertEqual(db.execute('SELECT typeof(utc) FROM sample_data').fetchone(), ('integer',))
                self.assertEqual(db.execute('SELECT phase,label FROM observation').fetchone(), ('measured', 'xff'))
                self.assertEqual(db.execute('SELECT rss_bytes FROM pipeline_child').fetchone(), (12,))
                self.assertEqual(db.execute('SELECT count(*) FROM diagnostic_block').fetchone(), (1,))
        viewer.project(new, after, series, current['catalog'])
        self.assertEqual(before.read_bytes(), after.read_bytes())
        expected = {'core': {('files', 'find', 'broad', 10, 1)}}
        for source in (path, new, after):
            decisions = coverage.read_series(source, old['catalog'], 'linux', expected)
            self.assertEqual([complete for _, complete in decisions], [{'core'}])
        storage.expand(root)
        self.assertEqual((root / name).read_bytes(), raw)

    def test_invalid_legacy_document_cannot_change_active_manifest_or_rollback(self):
        root, _, _, _, previous = self.legacy_series(corrupt=True)
        original = {p.name: p.read_bytes() for p in root.rglob('*') if p.is_file()}
        with self.assertRaisesRegex(ValueError, 'checksum changed'):
            database.Builder(root, self.fixture.root / 'migration')
        self.assertEqual(storage.read_manifest(root), previous)
        self.assertEqual({p.name: p.read_bytes() for p in root.rglob('*') if p.is_file()}, original)

    def test_typed_archive_version_must_match_manifest(self):
        root, _, _, _, previous = self.legacy_series(schema=3)
        previous['schema'] = evidence.SCHEMA
        (root / storage.MANIFEST).write_text(json.dumps(previous))
        with self.assertRaisesRegex(ValueError, 'version differs'):
            database.Builder(root, self.fixture.root / 'migration')
        self.assertEqual(storage.read_manifest(root), previous)

    def test_bad_migration_cannot_activate_a_new_manifest(self):
        root, path, _, _, previous = self.legacy_series(schema=3)
        builder = database.Builder(root, self.fixture.root / 'migration')
        builder.connections[previous['series'][0]['id']].execute("UPDATE diagnostic_block SET frame=x'00'")
        with self.assertRaisesRegex(ValueError, 'diagnostic'):
            builder.finish()
        self.assertEqual(storage.read_manifest(root), previous)
        recovered = self.fixture.root / 'recovered.sqlite'
        storage.unpack(root, previous['series'][0], recovered)
        self.assertEqual(recovered.read_bytes(), path.read_bytes())

    def test_typed_checkpoint_only_upgrades_on_successful_resume(self):
        root = self.fixture.root / 'checkpoint'
        with mock.patch.object(evidence.columns, '_TABLES', _V3_TABLES):
            path = offline.initialize(root)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE metadata SET key='offline-benchmark-v3'")
            raw = previous_document(db)
            db.execute("INSERT INTO files VALUES('report.json',?)", (storage.digest(raw),))
            db.execute("INSERT INTO events VALUES('attempts.jsonl',0,?)", (storage.digest(raw),))
        original = storage.checksum(path)
        report, events = root / 'report.json', root / 'attempts.jsonl'
        offline.initialize(root)
        self.assertEqual(offline.read_bytes(report), raw)
        self.assertEqual(offline.read_bytes(events), raw)
        self.assertEqual(storage.checksum(path), original)
        with mock.patch.object(evidence.Reader, 'read', side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            offline.append(events, dict(round=2, elapsed_seconds=.5))
        self.assertEqual(storage.checksum(path), original)
        offline.append(events, dict(round=2, elapsed_seconds=.5))
        self.assertEqual(offline.read_bytes(report), raw)
        self.assertEqual(offline.read_bytes(events), raw + b'{"round": 2, "elapsed_seconds": 0.5}\n')
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (evidence.SCHEMA,))
            self.assertEqual(db.execute('SELECT key FROM metadata').fetchall(),
                             [(f'offline-benchmark-v{evidence.SCHEMA}',)])
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_pending_offline_package_created_before_upgrade_is_still_ingested(self):
        self.check_pending_package(1)

    def test_pending_typed_offline_package_is_still_ingested(self):
        self.check_pending_package(3)

    def check_pending_package(self, schema):
        origin, original, name, raw, manifest = self.legacy_series(schema=schema)
        index = {name: storage.digest(raw)}
        key = storage.digest(json.dumps(index, sort_keys=True).encode())
        target = self.fixture.root / 'pending'
        package = target / 'imports' / key
        shutil.copytree(origin, package)
        manifest.update(offline_import=index, catalog=[])
        (package / storage.MANIFEST).write_text(json.dumps(manifest))
        old = storage.checksum(original)
        builder = database.Builder(target, self.fixture.root / 'from-legacy')
        builder.merge_inputs(target)
        builder.finish()
        self.assertEqual(storage.checksum(original), old)
        current = storage.read_manifest(target)
        self.assertEqual(current['series'][0]['documents'], 1)
        self.assertEqual(current['capabilities']['offline_sqlite_imports'], evidence.SCHEMA)
        storage.expand(target)
        self.assertEqual((target / name).read_bytes(), raw)

    def test_direct_refresh_matches_rendered_models_and_reuses_unchanged_measurements(self):
        first = database.publish(self.root, self.renderer)
        with mock.patch.object(database.landscape, 'figures', side_effect=AssertionError('chart rendered')), \
                mock.patch.object(database.landscape, 'render', side_effect=AssertionError('HTML rendered')), \
                mock.patch.object(database.overview, 'summarize', side_effect=AssertionError('model rebuilt')):
            direct = database.publish(self.root, self.renderer, pulls=[])
        self.assertEqual(first['catalog'], direct['catalog'])
        self.assertEqual(first['series'], direct['series'])
        revision = self.fixture.revisions[1]
        records.retain(self.root, records.make_record(
            self.fixture.contract, revision, self.fixture.rows(revision), self.fixture.builds,
            'linux', 'x86_64', 'synthetic-only', 'fixed-anchor'))
        with mock.patch.object(database.overview, 'summarize', wraps=database.overview.summarize) as summarize:
            latest = database.publish(self.root, self.renderer, pulls=[])
        self.assertEqual(summarize.call_count, 2)
        self.assertEqual(len(latest['catalog']), 4)
        sql = self.fixture.root / 'incremental.sqlite'
        storage.unpack(self.root, latest['series'][0], sql)
        with closing(sqlite3.connect(sql)) as db:
            orders = [row[0] for row in db.execute('SELECT order_revisions FROM report')]
        self.assertEqual(orders, [2] * 4)
        with mock.patch.object(database.landscape, 'publish', side_effect=AssertionError('history rebuilt')):
            again = database.publish(self.root, self.renderer, pulls=[])
        self.assertEqual(again['series'], latest['series'])
        self.assertEqual(again['catalog'], latest['catalog'])
        (self.root / 'version-links.json').write_text('{}')
        with mock.patch.object(database.landscape, 'publish', wraps=database.landscape.publish) as refresh:
            database.publish(self.root, self.renderer, pulls=[])
        refresh.assert_called_once()

    def test_refresh_repairs_a_previously_indexed_preview_after_the_pr_closes(self):
        view = records.view_report(self.fixture.record(origin='ci', comparison='parent'), 'traditional')
        original = dict(head=view['head'], tool_comparisons=view['tool_comparisons'])
        with open(view['revision']['binary'], 'rb') as executable:
            original['binary_verification'] = database.landscape.benchmark_provenance.verify_retention(
                original, executable, 'CI preview build')
        raw = json.dumps(original).encode()
        source = dict(id=42, run_attempt=1, head_sha='c' * 40, head_branch='feature', event='pull_request',
                      created_at='2026-11-09T00:00:00Z', pull_requests=[dict(number=9)])
        pull = dict(number=9, state='open', head=dict(sha=source['head_sha']))
        record = dict(original, kind='pr-preview', platform='linux', source=source, branch_head=source['head_sha'],
                      pull_number=9, base='b' * 40, completed_at=source['created_at'], artifact_sha256=storage.digest(raw))
        folder = self.root / 'previews/9/42/1/linux'
        folder.mkdir(parents=True)
        (folder / 'artifact.json').write_bytes(raw)
        (folder / 'report.json').write_text(json.dumps(record))

        def snapshot(manifest):
            entry = next(item for item in manifest['catalog'] if item['source'] == 'pr-9')
            series = next(item for item in manifest['series'] if item['id'] == entry['database'])
            path = self.fixture.root / 'preview.sqlite'
            storage.unpack(self.root, series, path)
            with closing(sqlite3.connect(path)) as db:
                state, = db.execute('SELECT state FROM binary').fetchone()
                return state, comparisons(db, entry['record_id'])

        # Simulate the old publisher, which included the merge base in the proof check.
        with mock.patch.object(database.preview, 'measurement_record', side_effect=lambda path, item: item):
            before = database.publish(self.root, self.renderer, pulls=[pull])
        state, rows = snapshot(before)
        self.assertEqual(state, 'Not verified')
        self.assertEqual(len(rows), len(self.fixture.cases))
        after = database.publish(self.root, self.renderer, pulls=[])
        self.assertEqual(snapshot(after), ('Verified against Retention', rows))
        self.assertEqual(before['catalog'], after['catalog'])
        self.assertEqual(database.publish(self.root, self.renderer, pulls=[])['series'], after['series'])
        storage.expand(self.root)
        self.assertEqual((folder / 'artifact.json').read_bytes(), raw)
        self.assertEqual(json.loads((folder / 'report.json').read_bytes()), record)

    def test_import_retains_exact_originals_sidecars_and_single_renderer(self):
        (self.root / "assets").mkdir(exist_ok=True)
        (self.root / "assets/plotly-landscape.js").write_text("obsolete benchmark renderer")
        original = self.original.read_bytes()
        sidecar = self.original.with_name("artifact.json")
        proof = b'{ "proof": "original retention bytes", "hash": "abc" }\n'
        sidecar.write_bytes(proof)
        manifest = database.publish(self.root, self.renderer)
        self.assertEqual(len(manifest["series"]), 1)
        self.assertEqual(len(manifest["catalog"]), 2)
        self.assertTrue(all(entry["cpu_capped"] for entry in manifest["catalog"]))
        self.assertEqual(list(self.root.rglob("report.json*")), [])
        self.assertEqual(list(self.root.rglob("page.html.gz")), [])
        self.assertEqual(list(self.root.rglob("landscape.json*")), [])
        self.assertEqual(list(self.root.rglob("index.html")), [self.root / "index.html"])
        self.assertIn("database-app.js", (self.root / "index.html").read_text())
        self.assertFalse((self.root / "assets/plotly-landscape.js").exists())
        storage.expand(self.root)
        self.assertEqual(self.original.read_bytes(), original)
        self.assertEqual(sidecar.read_bytes(), proof)

    def test_offline_database_documents_merge_directly_and_survive_republication(self):
        first = database.publish(self.root, self.renderer)
        revision = self.fixture.revisions[1]
        record = records.make_record(self.fixture.contract, revision, self.fixture.rows(revision),
                                     self.fixture.builds, 'linux', 'x86_64', 'synthetic-only', 'fixed-anchor')
        name = 'extended/observations/' + record['identity'] + '/report.json'
        original = (json.dumps(record, allow_nan=False) + '\n').encode()
        series, label = database.identity(record)
        package = offline.package(self.root, {name: original}, series, label)
        self.assertFalse((self.root / name).exists())
        site.publish(self.root)
        latest = database.publish(self.root, self.renderer)
        self.assertEqual(len(latest['catalog']), len(first['catalog']) + 2)
        self.assertFalse(package.exists())
        restored = self.fixture.root / 'offline-merged.sqlite'
        storage.unpack(self.root, latest['series'][0], restored)
        with closing(sqlite3.connect(restored)) as db:
            sha, = db.execute('SELECT document FROM files WHERE path=?', (name,)).fetchone()
            self.assertEqual(sha, storage.digest(original))
            self.assertEqual(evidence.Reader(db, storage.decompress).read(sha), original)
        offline.package(self.root, {name: original}, series, label)
        site.publish(self.root)
        repeated = database.publish(self.root, self.renderer)
        self.assertEqual(latest['series'][0]['sha256'], repeated['series'][0]['sha256'])

    def test_loss_of_prior_evidence_blocks_activation_and_preserves_current_database(self):
        sidecar = self.original.with_name('proof.json')
        sidecar.write_bytes(b'{"original-proof":true}\n')
        proof = storage.digest(sidecar.read_bytes())
        first = database.publish(self.root, self.renderer)
        before = (self.root / storage.MANIFEST).read_bytes()
        transport = {name: (self.root / name).read_bytes() for series in first['series']
                     for name in storage.transport_files(series)}
        original = database.Builder.enrich_evidence

        def lose_proof(builder):
            original(builder)
            for db in builder.connections.values():
                db.execute('DELETE FROM files WHERE document=?', (proof,))
                db.execute('DELETE FROM paths WHERE document=?', (proof,))
                db.execute('DELETE FROM documents WHERE id=?', (proof,))
            builder.changed.update(builder.connections)

        with mock.patch.object(database.Builder, 'enrich_evidence', lose_proof):
            with self.assertRaisesRegex(ValueError, 'lose original evidence'):
                database.publish(self.root, self.renderer)
        self.assertEqual((self.root / storage.MANIFEST).read_bytes(), before)
        self.assertEqual({name: (self.root / name).read_bytes() for name in transport}, transport)

    def test_older_backups_are_retained_until_updated_copy_is_published_and_cleanup_requested(self):
        database.publish(self.root, self.renderer)
        for generation in range(3):
            storage.expand(self.root)
            self.original.with_name('proof.json').write_text(json.dumps({'generation': generation}))
            latest = database.publish(self.root, self.renderer, defer_cleanup=True)
        self.assertGreater(len(list((self.root / 'data').glob('*.sqlite.zst'))), 2)
        self.assertEqual(len(latest['series'][0]['generations']), 1)
        update.prune(self.root)
        self.assertEqual(len(list((self.root / 'data').glob('*.sqlite.zst'))), 2)
        previous = latest['series'][0]['generations'][0]
        storage.unpack(self.root, previous, self.fixture.root / 'rollback.sqlite')

    def test_invalid_backup_stops_before_an_updated_copy_is_created(self):
        first = database.publish(self.root, self.renderer)
        before = (self.root / storage.MANIFEST).read_bytes()
        original = update.shutil.copyfile

        def corrupt(source, target):
            original(source, target)
            if str(target).endswith('.sqlite.zst'):
                target.write_bytes(b'corrupted backup')

        with mock.patch.object(update.shutil, 'copyfile', corrupt):
            with self.assertRaisesRegex(ValueError, 'backup copy differs'):
                database.publish(self.root, self.renderer)
        self.assertEqual((self.root / storage.MANIFEST).read_bytes(), before)
        storage.unpack(self.root, first['series'][0], self.fixture.root / 'unchanged.sqlite')

    def test_verification_receipt_requires_matching_remote_commit_before_backup_cleanup(self):
        report = self.fixture.root / 'verification.json'
        database.publish(self.root, self.renderer, defer_cleanup=True, verification_report=report)
        receipt = json.loads(report.read_text())
        self.assertEqual(receipt['status'], 'PASS')
        self.assertEqual(receipt['backup']['status'], 'PASS')
        with mock.patch.object(subprocess, 'check_output', side_effect=['a' * 40, 'b' * 40 + '\tref\n']):
            with self.assertRaisesRegex(ValueError, 'does not match'):
                update.verify_pushed(self.root, report)
        self.assertEqual(json.loads(report.read_text())['status'], 'PASS')
        with mock.patch.object(subprocess, 'check_output', side_effect=['a' * 40, 'a' * 40 + '\tref\n']):
            update.verify_pushed(self.root, report)
        self.assertEqual(json.loads(report.read_text())['status'], 'PUBLISHED_VERIFIED')

    def test_transport_checksum_failure_prevents_database_opening(self):
        manifest = database.publish(self.root, self.renderer)
        invalid = dict(manifest['series'][0], compressed_sha256='0' * 64)
        with self.assertRaisesRegex(ValueError, 'transport checksum'):
            storage.unpack(self.root, invalid, self.fixture.root / 'should-not-open.sqlite')

    def test_large_retained_series_survives_update_rollback_and_viewer_projection(self):
        # Scale the in-memory limit down to just below the actual fixture size.
        initial = database.publish(self.root, self.renderer)['series'][0]
        limit = initial['expanded_bytes'] - 1
        self.assertLess(initial['compressed_bytes'], limit)
        with mock.patch.object(storage, 'MAX_DATABASE', limit):
            storage.expand(self.root)
            self.original.with_name('extra-proof.json').write_text('{"additional":"evidence"}')
            current = database.publish(self.root, self.renderer)['series'][0]
            self.assertGreater(current['expanded_bytes'], limit)
            self.assertEqual(current['generations'][0]['sha256'], initial['sha256'])
            rollback = self.fixture.root / 'previous.sqlite'
            storage.unpack(self.root, current['generations'][0], rollback)
            self.assertEqual(storage.checksum(rollback), initial['sha256'])
            self.assertLess(self.stage(self.root)['series'][0]['expanded_bytes'], limit)

    def test_only_retained_evidence_gets_the_larger_expanded_limit(self):
        source = self.fixture.root / 'large.sqlite'
        source.write_bytes(b'x' * 4096)
        packed = self.root / 'test.zst'
        target = self.fixture.root / 'working-copy.sqlite'
        target.write_bytes(b'preserve this')
        with (mock.patch.object(storage, 'MAX_DATABASE', 1024),
              mock.patch.object(storage, 'MAX_RETAINED_DATABASE', 4096)):
            with self.assertRaisesRegex(ValueError, 'expanded size'):
                storage.pack(source, packed)
            with self.assertRaisesRegex(ValueError, 'expanded size'):
                storage.write_viewer(self.root, source, {})
            storage.pack(source, packed, archive=True)
            with self.assertRaisesRegex(ValueError, 'expanded size'):
                storage.decompress(packed.read_bytes(), limit=storage.MAX_DATABASE)
            series = dict(id='f' * 20, file=packed.name, sha256=storage.checksum(source),
                          compressed_bytes=packed.stat().st_size, expanded_bytes=4096)
            manifest = dict(schema=storage.ARCHIVE_SCHEMA, format='sqlite-zstd', series=[series])
            path = self.root / storage.MANIFEST
            for schema in (3, storage.ARCHIVE_SCHEMA):
                retained = dict(manifest, schema=schema)
                path.write_text(json.dumps(retained))
                self.assertEqual(storage.read_manifest(self.root), retained)
            for invalid in (dict(manifest, offline_import={}), dict(manifest, offline_import={}, schema=3),
                            dict(manifest, schema=1),
                            dict(manifest, schema=viewer.SCHEMA),
                            dict(manifest, series=[dict(series, compressed_bytes=1025)]),
                            dict(manifest, series=[dict(series, expanded_bytes=4097)])):
                path.write_text(json.dumps(invalid))
                with self.assertRaisesRegex(ValueError, 'invalid'):
                    storage.read_manifest(self.root, allow_viewer=True)
            source.write_bytes(b'x' * 4097)
            with self.assertRaisesRegex(ValueError, 'expanded size'):
                storage.pack(source, packed, archive=True)
            with self.assertRaisesRegex(ValueError, 'expanded size'):
                storage.unpack(self.root, dict(series, expanded_bytes=4097), target)
            self.assertEqual(target.read_bytes(), b'preserve this')

    def test_archive_packing_still_limits_compressed_bytes(self):
        source = self.fixture.root / 'incompressible.sqlite'
        source.write_bytes(bytes(range(256)))
        with mock.patch.object(storage, 'MAX_DATABASE', 64):
            with self.assertRaisesRegex(ValueError, 'compressed size'):
                storage.pack(source, self.root / 'test.zst', archive=True)

    def test_corrupt_stream_cannot_replace_an_existing_working_copy(self):
        original = b'measurement' * 200
        packed = storage.compress(original)
        target = self.fixture.root / 'working-copy.sqlite'
        target.write_bytes(b'preserve this')
        source = self.fixture.root / 'source.zst'
        for invalid in (packed[:-1], packed + packed):
            with self.subTest(compressed_bytes=len(invalid)):
                source.write_bytes(invalid)
                item = dict(file=source.name, sha256=storage.digest(original), expanded_bytes=len(original),
                            compressed_bytes=len(invalid), compressed_sha256=storage.digest(invalid))
                with self.assertRaisesRegex(ValueError, 'benchmark database'):
                    storage.unpack(self.fixture.root, item, target)
                self.assertEqual(target.read_bytes(), b'preserve this')

    def test_released_scratch_inputs_restore_after_failure_and_new_inputs_are_preserved(self):
        database.publish(self.root, self.renderer)
        storage.expand(self.root)
        original = self.original.read_bytes()
        pending = self.original.with_name('new-proof.json')
        pending.write_bytes(b'{"new":"not in the current database"}\n')
        backup = update.Backup(self.root, self.fixture.root / 'scratch-backup')
        self.assertGreater(backup.discard_restored(self.root), 0)
        self.assertFalse(self.original.exists())
        self.assertEqual(pending.read_bytes(), b'{"new":"not in the current database"}\n')
        storage.expand(self.root)
        self.assertEqual(self.original.read_bytes(), original)

    def test_standalone_reader_restores_requested_original_without_an_explicit_expand(self):
        original = self.original.read_bytes()
        database.publish(self.root, self.renderer)
        self.assertFalse(self.original.exists())
        self.assertEqual(records.read(self.original), json.loads(original))
        self.assertEqual(self.original.read_bytes(), original)

    def test_changed_active_measurement_is_rejected_even_when_old_bytes_are_retained(self):
        database.publish(self.root, self.renderer)
        before = (self.root / storage.MANIFEST).read_bytes()
        archive = database.Builder.archive_inputs

        def alter_measurement(builder, root):
            original = records.read(self.original)
            original['rows'][0]['samples'][0]['elapsed_seconds'] *= 2
            self.original.write_text(json.dumps(original, allow_nan=False) + '\n')
            archive(builder, root)

        with mock.patch.object(database.Builder, 'archive_inputs', alter_measurement):
            with self.assertRaisesRegex(ValueError, 'alter an existing measurement'):
                database.publish(self.root, self.renderer)
        self.assertEqual((self.root / storage.MANIFEST).read_bytes(), before)

    def test_partial_local_completion_merges_and_keeps_both_original_checkpoints(self):
        first = database.publish(self.root, self.renderer)
        series = first['series'][0]
        name = 'local/host/' + 'b' * 64 + '/status.json'
        checkpoints = [json.dumps({'a' * 40: {'status': 'complete'}, 'c' * 40: {'status': 'build-failed'}}).encode(),
                       json.dumps({'a' * 40: {'status': 'build-failed'}, 'c' * 40: {'status': 'complete'}}).encode()]
        for value in checkpoints:
            offline.package(self.root, {name: value}, series['id'], series['label'])
            site.publish(self.root)
            latest = database.publish(self.root, self.renderer)
        sql = self.fixture.root / 'completion.sqlite'
        storage.unpack(self.root, latest['series'][0], sql)
        with closing(sqlite3.connect(sql)) as db:
            preserved = {sha for (sha,) in db.execute('SELECT document FROM paths WHERE path=?', (name,))}
            self.assertTrue({storage.digest(value) for value in checkpoints} <= preserved)
        storage.expand(self.root)
        completed = records.read(self.root / name)
        self.assertEqual({state['status'] for state in completed.values()}, {'complete'})

    def test_duplicate_views_share_canonical_document_and_query_rows(self):
        manifest = database.publish(self.root, self.renderer)
        destination = self.fixture.root / "read.sqlite"
        storage.unpack(self.root, manifest["series"][0], destination)
        with closing(sqlite3.connect(destination)) as db:
            documents = db.execute('SELECT document FROM report_document ORDER BY report_id,position').fetchall()
            canonical = storage.digest(evidence.Reader(db, storage.decompress).read(documents[0][0]))
            self.assertEqual(documents, [(canonical,), (canonical,)])
            self.assertEqual(
                db.execute("SELECT count(*) FROM documents WHERE id=?", (canonical,)).fetchone(), (1,)
            )
            models = [comparisons(db, key) for key, in db.execute('SELECT report_hash FROM report')]
        self.assertEqual({len(rows) for rows in models}, {len(self.fixture.cases)})
        self.assertEqual({row["files"] for rows in models for row in rows}, {3, 6})
        self.assertEqual({row["xff_over_reference"] for rows in models for row in rows}, {0.5, 2})

    def test_repeated_import_is_stable_and_next_generation_keeps_only_one_previous(self):
        first = database.publish(self.root, self.renderer)
        second = database.publish(self.root, self.renderer)
        self.assertEqual(first["series"][0]["sha256"], second["series"][0]["sha256"])
        for number in range(3):
            storage.expand(self.root)
            sidecar = self.original.with_name("artifact.json")
            sidecar.write_text(json.dumps({"generation": number}))
            latest = database.publish(self.root, self.renderer)
        self.assertEqual(len(latest["series"][0]["generations"]), 1)
        self.assertEqual(len(list((self.root / "data").glob("*.sqlite.zst"))), 2)
        storage.expand(self.root)
        self.assertEqual(json.loads(sidecar.read_text()), {"generation": 2})

    def test_failed_integrity_check_preserves_retained_files(self):
        manifest = database.publish(self.root, self.renderer)
        path = self.root / manifest["series"][0]["file"]
        path.write_bytes(storage.compress(b"damaged SQLite bytes"))
        with self.assertRaisesRegex(ValueError, "manifest"):
            storage.expand(self.root)
        self.assertTrue(path.exists())
        self.assertFalse(self.original.exists())

    def test_appended_revision_preserves_previous_measurements_and_original_documents(self):
        first = database.publish(self.root, self.renderer)
        before = self.fixture.root / "before-update.sqlite"
        storage.unpack(self.root, first["series"][0], before)
        with closing(sqlite3.connect(before)) as db:
            documents = db.execute("SELECT * FROM documents ORDER BY id").fetchall()
            models = {
                key: comparisons(db, key) for key, in db.execute('SELECT report_hash FROM report')
            }
        storage.expand(self.root)
        revision = self.fixture.revisions[1]
        incoming = records.make_record(
            self.fixture.contract,
            revision,
            self.fixture.rows(revision),
            self.fixture.builds,
            "linux",
            "x86_64",
            "synthetic-only",
            "fixed-anchor",
        )
        records.retain(self.root, incoming)
        site.publish(self.root)
        latest = database.publish(self.root, self.renderer)
        self.assertEqual(len(latest["catalog"]), len(first["catalog"]) + 2)
        after = self.fixture.root / "after-update.sqlite"
        storage.unpack(self.root, latest["series"][0], after)
        with closing(sqlite3.connect(after)) as db:
            for old in documents:
                self.assertEqual(
                    db.execute("SELECT * FROM documents WHERE id=?", (old[0],)).fetchone(), old
                )
            for key, rows in models.items():
                self.assertEqual(
                    comparisons(db, key),
                    rows,
                )
        self.assertEqual(latest["series"][0]["generations"][0]["sha256"], first["series"][0]["sha256"])
        repeated = database.publish(self.root, self.renderer)
        self.assertEqual(repeated["series"][0]["sha256"], latest["series"][0]["sha256"])

    def test_report_task_order_survives_import_and_reimport(self):
        revision = self.fixture.revisions[1]
        records.retain(
            self.root,
            records.make_record(
                self.fixture.contract,
                revision,
                self.fixture.rows(revision),
                self.fixture.builds,
                "linux",
                "x86_64",
                "synthetic-only",
                "fixed-anchor",
            ),
        )
        site.publish(self.root)
        entry = json.loads((self.root / "catalog.json").read_text())[0]
        chart = self.root / entry["figures"]
        plots = json.loads(chart.read_text())
        plots["task_order"]["pairs"].reverse()
        plots["task_order"]["revisions"] = 123
        chart.write_text(json.dumps(plots))
        expected = plots["task_order"]
        first = database.publish(self.root, self.renderer)
        destination = self.fixture.root / "task-order.sqlite"
        storage.unpack(self.root, first["series"][0], destination)
        with closing(sqlite3.connect(destination)) as db:
            series = viewer.Series(db, existing=True)
            matching = [series.order(row) for row, in db.execute(
                'SELECT id FROM report WHERE revision=? AND platform=?', (entry['commit'], entry['platform']))]
        self.assertEqual(matching, [expected])
        second = database.publish(self.root, self.renderer)
        self.assertEqual(
            [s["sha256"] for s in first["series"]],
            [s["sha256"] for s in second["series"]],
        )

    def test_local_remeasurement_wins_even_when_its_batch_sorts_first(self):
        root = self.fixture.root / "repeated-local"
        root.mkdir()
        wrapper = records.view_report(self.fixture.record(), "traditional")
        catalog, originals = [], []
        # The earlier measurement sorts last by both path and wall clock.
        for batch, measured in (("a", "2026-10-01T12:00:00Z"), ("f", "2026-10-01T13:00:00+02:00")):
            folder = root / "local" / wrapper["series"] / (batch * 64) / wrapper["head"]
            folder.mkdir(parents=True)
            path = folder.relative_to(root).as_posix() + "/"
            raw = json.dumps(dict(wrapper, completed_at=measured)).encode()
            (folder / "report.json").write_bytes(raw)
            originals.append(raw)
            catalog.append(dict(platform="Local / host", source="merged", local=True, commit=wrapper["head"],
                                date=wrapper["revision"]["date"], measured=measured, label="Local",
                                report=path, figures=path + "landscape.json"))
        (root / "catalog.json").write_text(json.dumps(catalog))
        # Restore an archive whose publisher pointed the newer URL at the older report.
        with mock.patch.object(database.records, "local_preference", side_effect=lambda stamp, path: path):
            stale = database.publish(root, self.renderer)
        older = stale["catalog"][0]["record_id"]
        newer, = stale["aliases"]
        self.assertEqual(stale["aliases"], {newer: older})
        for entries in (catalog, list(reversed(catalog))):
            storage.expand(root)
            (root / "catalog.json").write_text(json.dumps(entries))
            latest = database.publish(root, self.renderer)
            self.assertEqual([row["record_id"] for row in latest["catalog"]], [newer])
            self.assertEqual(latest["aliases"], {older: newer})
            destination = self.fixture.root / "local.sqlite"
            storage.unpack(root, latest["series"][0], destination)
            with closing(sqlite3.connect(destination)) as db:
                self.assertEqual(db.execute("SELECT id,target FROM aliases").fetchall(), [(older, newer)])
                self.assertEqual(db.execute("SELECT document FROM report_document WHERE position=0").fetchall(),
                                 [(database.digest(originals[0]),)])
                reader = evidence.Reader(db, storage.decompress)
                for raw in originals:
                    self.assertEqual(reader.read(database.digest(raw)), raw)

    def test_later_extended_results_preserve_core_measurements_and_old_report_link(self):
        root = self.fixture.root / "partial-ci"
        root.mkdir()
        wrapper = records.view_report(self.fixture.record(origin="ci", comparison="parent"), "traditional")
        core = root / "runs/1/1/linux/report.json"
        core.parent.mkdir(parents=True)
        original = json.dumps(wrapper).encode()
        core.write_bytes(original)
        entry = dict(
            platform="linux / x86_64", source="merged", commit=wrapper["head"],
            date=self.fixture.revisions[0]["date"], label="Synthetic core",
            report="runs/1/1/linux/", figures="runs/1/1/linux/landscape.json",
        )
        (root / "catalog.json").write_text(json.dumps([entry]))
        first = database.publish(root, self.renderer)
        old_id = first["catalog"][0]["record_id"]
        storage.expand(root)
        extended = root / "extended/views/series" / wrapper["head"] / "report.json"
        extended.parent.mkdir(parents=True)
        extended.write_text(json.dumps(wrapper))
        extra = dict(entry, extended=True, platform="CI / linux / extended",
                     report=extended.parent.relative_to(root).as_posix() + "/")
        components = [(extra, extended, wrapper, {})]
        catalog = database.history.publish(root, [entry], components)
        # The database publisher releases sample details early. Identities and
        # binary proofs must still describe the complete source wrappers.
        self.assertEqual(database.history.publish(root, [entry], components, database_orders={}), catalog)
        (root / "catalog.json").write_text(json.dumps(catalog))
        latest = database.publish(root, self.renderer)
        self.assertEqual(len(latest["catalog"]), 1)
        new_id = latest["catalog"][0]["record_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(latest["aliases"][old_id], new_id)
        destination = self.fixture.root / "combined-update.sqlite"
        storage.unpack(root, latest["series"][0], destination)
        with closing(sqlite3.connect(destination)) as db:
            rows = comparisons(db, new_id)
            core_rows = [
                {key: value for key, value in row.items() if key != "workload"}
                for row in rows if not row["task"].startswith("extended / ")
            ]
            self.assertEqual(core_rows, database.matrix.relative_results(wrapper["tool_comparisons"]))
            sha = database.digest(original)
            self.assertEqual(evidence.Reader(db, storage.decompress).read(sha), original)
        repeated = database.publish(root, self.renderer)
        self.assertEqual(repeated["aliases"], latest["aliases"])
        self.assertEqual(repeated["series"][0]["sha256"], latest["series"][0]["sha256"])

    def test_new_upload_takes_precedence_over_retained_database(self):
        database.publish(self.root, self.renderer)
        self.original.parent.mkdir(parents=True, exist_ok=True)
        self.original.write_text('{"new":"upload"}')
        storage.expand(self.root)
        self.assertEqual(self.original.read_text(), '{"new":"upload"}')

    def test_unsafe_manifest_paths_are_rejected(self):
        manifest = database.publish(self.root, self.renderer)
        manifest["series"][0]["file"] = "../outside.sqlite.zst"
        (self.root / storage.MANIFEST).write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "unsafe"):
            storage.expand(self.root)

    def test_selected_local_dataset_download_restores_and_checks_database_json(self):
        manifest = database.publish(self.root, self.renderer)
        catalog = json.loads((self.root / "datasets.json").read_text())
        args = argparse.Namespace(
            root=self.fixture.root,
            catalog_url="https://example.invalid/benchmarks/datasets.json",
            dataset_catalog=catalog,
            dataset_selection={"same_machine": True, "dataset": catalog["datasets"][0]},
        )

        def download(url, timeout):
            response = mock.MagicMock()
            response.__enter__.return_value = response
            response.geturl.return_value = url
            response.read.side_effect = io.BytesIO(
                (self.root / manifest["series"][0]["file"]).read_bytes()
            ).read
            return response

        with mock.patch.object(discovery, "read_url", return_value=manifest), mock.patch.object(
            discovery.urllib.request, "urlopen", side_effect=download
        ):
            discovery.download_observations(args, self.fixture.root / "download")
            with mock.patch.object(discovery.urllib.request, "urlopen", side_effect=AssertionError("redownload")):
                discovery.download_observations(args, self.fixture.root / "resumed")
            cached, = (args.root / "production").glob("*.sqlite.zst")
            cached.write_bytes(b"interrupted")
            discovery.download_observations(args, self.fixture.root / "recovered")
            self.assertEqual(storage.digest(cached.read_bytes()), manifest["series"][0]["compressed_sha256"])
        for observation in catalog["datasets"][0]["observations"]:
            restored = json.loads((self.fixture.root / "download" / observation["report"]).read_text())
            self.assertEqual(discovery.datasets.identity(restored), observation["report_identity"])

    def test_parent_source_reuses_the_selected_ci_observation_and_preserves_merged_history(self):
        self.fixture.contract["recipe"] = suite.DENSE_RECIPE
        record = self.fixture.record(origin="ci", comparison="parent")
        path = records.retain(self.root, record, self.fixture.source())
        site.publish(self.root)
        expected = storage.digest(path.read_bytes())
        first = database.publish(self.root, self.renderer)
        ci = [row for row in first["catalog"] if not row.get("local")]
        self.assertCountEqual([row["source"] for row in ci], ["parent", "merged"])
        merged, parent = sorted(ci, key=lambda row: row["source"])
        self.assertEqual(parent["database"], merged["database"])
        self.assertEqual(parent["platform"], merged["platform"])
        self.assertEqual(parent["commit"], merged["commit"])
        self.assertNotEqual(parent["record_id"], merged["record_id"])
        series = next(item for item in first["series"] if item["id"] == parent["database"])
        sql = self.fixture.root / "paired.sqlite"
        storage.unpack(self.root, series, sql)
        with closing(sqlite3.connect(sql)) as db:
            for entry in ci:
                db.row_factory = sqlite3.Row
                item = db.execute('SELECT * FROM report WHERE report_hash=?', (entry['record_id'],)).fetchone()
                documents = [r[0] for r in db.execute(
                    'SELECT document FROM report_document WHERE report_id=? ORDER BY position', (item['id'],))]
                rows = comparisons(db, entry['record_id'])
                self.assertEqual(documents, [expected])
                self.assertEqual(len(rows), len(self.fixture.cases))
                if entry == parent:
                    self.assertEqual(item["parent_sha256"], record["contract"]["anchor"]["binary_sha256"])
                    self.assertIn(record["contract"]["anchor"]["sha"][:12], item["comparison_role"])
                    self.assertFalse(db.execute('SELECT 1 FROM normalization WHERE report_id=?',
                                                (item['id'],)).fetchone())
                    self.assertEqual({row["reference"] for row in rows}, {"xff-parent"})
                    self.assertEqual({row["xff_over_reference"] for row in rows}, {2})
                else:
                    self.assertEqual({row["xff_over_reference"] for row in rows}, {0.5})
        updated = database.publish(self.root, self.renderer, pulls=[])
        self.assertEqual(first["catalog"], updated["catalog"])

    def test_complete_ci_checkpoint_survives_database_publication(self):
        self.fixture.contract["recipe"] = suite.DENSE_RECIPE
        record = self.fixture.record(origin="ci", comparison="parent")
        path = records.retain(self.root, record, self.fixture.source())
        site.publish(self.root)
        expected = campaign.checkpoints(self.root, records)
        self.assertEqual(expected, {("linux", self.fixture.revisions[0]["sha"])})
        database.publish(self.root, self.renderer)
        self.assertFalse(path.exists())
        self.assertEqual(campaign.checkpoints(self.root, records), expected)

    def stage(self, root):
        storage.stage_deployment(root, renderer=self.renderer, repository='mboworks/xff', revision='c' * 40)
        return storage.read_manifest(root, allow_viewer=True)

    def test_deployment_omits_previous_generations_without_losing_retained_rollback(self):
        database.publish(self.root, self.renderer)
        storage.expand(self.root)
        self.original.with_name("artifact.json").write_text('{"new":"generation"}')
        manifest = database.publish(self.root, self.renderer)
        previous = manifest["series"][0]["generations"][0]["file"]
        public = self.fixture.root / "public"
        shutil.copytree(self.root, public)
        original = (self.root / storage.MANIFEST).read_bytes()
        (public / 'assets/database-worker.js').write_text('outdated renderer')
        viewer = self.stage(public)
        self.assertEqual((public / 'assets/database-worker.js').read_bytes(),
                         (self.renderer / 'database-worker.js').read_bytes())
        self.assertTrue((self.root / previous).is_file())
        self.assertEqual((self.root / storage.MANIFEST).read_bytes(), original)
        self.assertEqual(viewer['retained']['sha256'], storage.digest(original))
        self.assertFalse((public / previous).exists())
        self.assertEqual(viewer['catalog'], manifest['catalog'])
        self.assertEqual(viewer['legacy_paths'], manifest['legacy_paths'])
        self.assertEqual(viewer['aliases'], manifest['aliases'])
        for series in manifest['series']:
            self.assertFalse((public / series['file']).exists())
        with self.assertRaisesRegex(ValueError, 'unsupported benchmark database manifest'):
            storage.expand(public)
        storage.expand(self.root)
        self.assertEqual(json.loads(self.original.read_text())['kind'], 'extended-production')

    def test_pages_uses_typed_comparisons_and_no_evidence_or_json_models(self):
        manifest = database.publish(self.root, self.renderer)
        public = self.fixture.root / 'public'
        shutil.copytree(self.root, public)
        viewer = self.stage(public)
        self.assertEqual(viewer['schema'], 2)
        self.assertNotIn('paths', viewer['series'][0])
        self.assertNotIn('generations', viewer['series'][0])
        source = self.fixture.root / 'source.sqlite'
        target = self.fixture.root / 'target.sqlite'
        storage.unpack(self.root, manifest['series'][0], source)
        storage.unpack(public, viewer['series'][0], target)
        with closing(sqlite3.connect(source)) as archive, closing(sqlite3.connect(target)) as db:
            db.row_factory = sqlite3.Row
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            self.assertFalse(tables.intersection(('documents', 'reports', 'files', 'paths')))
            for table in tables:
                for column in db.execute('PRAGMA table_info("' + table + '")'):
                    self.assertIn(column['type'], ('TEXT', 'INTEGER', 'REAL'))
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
            for table in tables:
                self.assertEqual(archive.execute('SELECT * FROM ' + table).fetchall(),
                                 [tuple(row) for row in db.execute('SELECT * FROM ' + table)])
            for key, in archive.execute('SELECT report_hash FROM report'):
                self.assertEqual(comparisons(archive, key), comparisons(db, key))

    def test_split_retained_series_becomes_one_verified_viewer_file(self):
        with mock.patch.object(storage, "PART_BYTES", 1024):
            manifest = database.publish(self.root, self.renderer)
        series = manifest["series"][0]
        self.assertGreater(len(series["chunks"]), 1)
        self.assertTrue(all(chunk["bytes"] <= 1024 for chunk in series["chunks"]))
        self.assertFalse((self.root / series["file"]).exists())
        storage.expand(self.root)
        self.assertEqual(json.loads(self.original.read_text())["kind"], "extended-production")
        public = self.fixture.root / "transport-public"
        shutil.copytree(self.root, public)
        projected = self.stage(public)['series'][0]
        self.assertEqual(storage.digest((public / projected['file']).read_bytes()), projected['compressed_sha256'])
        self.assertFalse(any((public / chunk["file"]).exists() for chunk in series["chunks"]))
        chunk = self.root / series['chunks'][-1]['file']
        chunk.write_bytes(b'damaged')
        with self.assertRaisesRegex(ValueError, 'transport part identity'):
            self.stage(self.root)
        self.assertEqual(storage.read_manifest(self.root), manifest)

    def test_split_local_preview_offers_checked_originals_only_in_the_private_tree(self):
        original = self.original.read_bytes()
        with mock.patch.object(storage, 'PART_BYTES', 1024):
            manifest = database.publish(self.root, self.renderer, preview_exports=True)
        series, = manifest['series']
        self.assertGreater(len(series['chunks']), 1)
        preview = series['preview']
        self.assertTrue(preview['downloads'])
        self.assertFalse(preview.get('chunks'))
        self.assertTrue(preview['file'].startswith('downloads/'))
        name = storage.digest(original)
        self.assertEqual(storage.decompress((self.root / 'downloads' / (name + '.zst')).read_bytes()), original)
        target = self.fixture.root / 'preview.sqlite'
        storage.unpack(self.root, preview, target)
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (viewer.SCHEMA,))
            self.assertEqual(db.execute('SELECT original_bytes FROM documents WHERE id=?', (name,)).fetchone(),
                             (len(original),))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='sample'").fetchone())
        public = self.stage(self.root)
        self.assertNotIn('preview', public['series'][0])
        self.assertFalse(list((self.root / 'downloads').rglob('*')))

    def test_pages_discovery_reads_only_the_pinned_retained_series_and_checks_chunks(self):
        with mock.patch.object(storage, 'PART_BYTES', 2048):
            manifest = database.publish(self.root, self.renderer)
        public = self.fixture.root / 'public'
        shutil.copytree(self.root, public)
        viewer = self.stage(public)
        catalog = json.loads((public / 'datasets.json').read_text())
        self.assertEqual(catalog['storage']['retained'], viewer['retained'])
        args = argparse.Namespace(root=self.fixture.root, catalog_url='https://example.invalid/benchmarks/datasets.json',
                                  dataset_catalog=catalog,
                                  dataset_selection={'same_machine': True, 'dataset': catalog['datasets'][0]})
        prefix = 'https://raw.githubusercontent.com/mboworks/xff/' + 'c' * 40 + '/benchmarks/'
        chunks = manifest['series'][0]['chunks']
        fetched = []

        def download(url, timeout):
            self.assertTrue(url.startswith(prefix))
            name = url.removeprefix(prefix)
            fetched.append(name)
            response = mock.MagicMock()
            response.__enter__.return_value = response
            response.geturl.return_value = url
            response.read.side_effect = io.BytesIO((self.root / name).read_bytes()).read
            return response

        with mock.patch.object(discovery.urllib.request, 'urlopen', side_effect=download):
            discovery.download_observations(args, self.fixture.root / 'recovered')
            self.assertEqual(fetched, [storage.MANIFEST, *(c['file'] for c in chunks)])
            fetched.clear()
            discovery.download_observations(args, self.fixture.root / 'cached')
            self.assertEqual(fetched, [storage.MANIFEST])
            args.root = self.fixture.root / 'fresh'
            (self.root / chunks[0]['file']).write_bytes(b'broken')
            with self.assertRaisesRegex(ValueError, 'transport differs'):
                discovery.download_observations(args, self.fixture.root / 'broken')
            self.assertFalse(list((args.root / 'production').glob('*.sqlite.zst')))
            (self.root / storage.MANIFEST).write_text('{}')
            with self.assertRaisesRegex(ValueError, 'manifest differs'):
                discovery.download_observations(args, self.fixture.root / 'stale')
            catalog['storage']['retained']['repository'] = '../unexpected'
            with self.assertRaisesRegex(ValueError, 'invalid retained benchmark snapshot'):
                discovery.download_observations(args, self.fixture.root / 'unsafe')

    def test_recovery_sees_the_same_merged_reports_from_archive_and_viewer(self):
        self.fixture.contract['recipe'] = suite.DENSE_RECIPE
        records.retain(self.root, self.fixture.record(origin='ci', comparison='parent'), self.fixture.source())
        site.publish(self.root)
        database.publish(self.root, self.renderer)
        public = self.fixture.root / 'public'
        shutil.copytree(self.root, public)
        self.stage(public)

        def decisions(root):
            return [(entry['commit'], entry['platform_name'], bool(entry.get('extended')), complete)
                    for entry, complete in coverage.read(['linux'], history=root)]

        before = decisions(self.root)
        self.assertTrue(before)
        self.assertEqual(decisions(public), before)

    def test_deployment_omits_working_inputs_and_preserves_pending_upload_on_branch(self):
        manifest = database.publish(self.root, self.renderer)
        storage.expand(self.root)
        revision = self.fixture.revisions[1]
        pending = records.retain(self.root, records.make_record(
            self.fixture.contract, revision, self.fixture.rows(revision), self.fixture.builds,
            "linux", "x86_64", "synthetic-only", "fixed-anchor"))
        original = pending.read_bytes()
        legacy = self.root / "old-report/index.html"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("obsolete report")
        (self.root / "assets/plotly-landscape.js").write_text("obsolete renderer")
        public = self.fixture.root / "working-input-public"
        shutil.copytree(self.root, public)
        viewer = self.stage(public)
        expected = {storage.MANIFEST, "index.html", "catalog.json", "datasets.json"}
        expected.update("assets/" + name for name in storage.VIEWER_ASSETS)
        expected.update(series["file"] for series in viewer["series"])
        self.assertEqual({path.relative_to(public).as_posix() for path in public.rglob("*")
                          if path.is_file()}, expected)
        self.assertEqual(pending.read_bytes(), original)
        self.assertTrue(legacy.is_file())
        self.assertEqual(viewer["storage"]["files"], len(expected))
        # A later publisher still finds the unmodified incoming observation.
        site.publish(self.root)
        latest = database.publish(self.root, self.renderer)
        self.assertEqual(len(latest["catalog"]), len(manifest["catalog"]) + 2)
        storage.expand(self.root)
        self.assertEqual(pending.read_bytes(), original)

    def test_deployment_preserves_legacy_tree_until_database_migration_exists(self):
        before = {path.relative_to(self.root): path.read_bytes()
                  for path in self.root.rglob("*") if path.is_file()}
        self.stage(self.root)
        after = {path.relative_to(self.root): path.read_bytes()
                 for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
