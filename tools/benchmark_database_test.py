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
import benchmark_viewer_coverage as coverage
from benchmark_extended_test_support import ExtendedFixture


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
            orders = [json.loads(row[0])['order']['revisions'] for row in db.execute('SELECT model FROM reports')]
        self.assertEqual(orders, [2] * 4)
        with mock.patch.object(database.landscape, 'publish', side_effect=AssertionError('history rebuilt')):
            again = database.publish(self.root, self.renderer, pulls=[])
        self.assertEqual(again['series'], latest['series'])
        self.assertEqual(again['catalog'], latest['catalog'])
        (self.root / 'version-links.json').write_text('{}')
        with mock.patch.object(database.landscape, 'publish', wraps=database.landscape.publish) as refresh:
            database.publish(self.root, self.renderer, pulls=[])
        refresh.assert_called_once()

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
            row = db.execute('SELECT documents.id,original_bytes,payload FROM files JOIN documents '
                             'ON document=documents.id WHERE path=?', (name,)).fetchone()
            self.assertEqual(row[0], storage.digest(original))
            self.assertEqual(storage.decompress(row[2], row[1]), original)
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
            documents = [json.loads(row[0]) for row in db.execute("SELECT documents FROM reports")]
            canonical = storage.digest(
                storage.decompress(
                    db.execute("SELECT payload FROM documents WHERE id=?", (documents[0][0],)).fetchone()[0]
                )
            )
            self.assertEqual(documents, [[canonical], [canonical]])
            self.assertEqual(
                db.execute("SELECT count(*) FROM documents WHERE id=?", (canonical,)).fetchone(), (1,)
            )
            models = [json.loads(row[0]) for row in db.execute("SELECT model FROM reports")]
        self.assertEqual({len(model["rows"]) for model in models}, {len(self.fixture.cases)})
        self.assertEqual({row["files"] for model in models for row in model["rows"]}, {3, 6})
        self.assertEqual({row["xff_over_reference"] for model in models for row in model["rows"]}, {0.5, 2})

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
                key: json.loads(model)["rows"]
                for key, model in db.execute("SELECT id,model FROM reports")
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
                    json.loads(db.execute("SELECT model FROM reports WHERE id=?", (key,)).fetchone()[0])["rows"],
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
            matching = [
                json.loads(model)["order"]
                for catalog, model in db.execute("SELECT catalog,model FROM reports")
                if json.loads(catalog)["commit"] == entry["commit"]
                and json.loads(catalog)["platform"] == entry["platform"]
            ]
        self.assertEqual(matching, [expected])
        second = database.publish(self.root, self.renderer)
        self.assertEqual(
            [s["sha256"] for s in first["series"]],
            [s["sha256"] for s in second["series"]],
        )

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
        catalog = database.history.publish(root, [entry], [(extra, extended, wrapper, {})])
        (root / "catalog.json").write_text(json.dumps(catalog))
        latest = database.publish(root, self.renderer)
        self.assertEqual(len(latest["catalog"]), 1)
        new_id = latest["catalog"][0]["record_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(latest["aliases"][old_id], new_id)
        destination = self.fixture.root / "combined-update.sqlite"
        storage.unpack(root, latest["series"][0], destination)
        with closing(sqlite3.connect(destination)) as db:
            rows = json.loads(db.execute("SELECT model FROM reports WHERE id=?", (new_id,)).fetchone()[0])["rows"]
            core_rows = [
                {key: value for key, value in row.items() if key != "workload"}
                for row in rows if not row["task"].startswith("extended / ")
            ]
            self.assertEqual(core_rows, database.matrix.relative_results(wrapper["tool_comparisons"]))
            sha = database.digest(original)
            payload = db.execute("SELECT payload FROM documents WHERE id=?", (sha,)).fetchone()[0]
            self.assertEqual(storage.decompress(payload), original)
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
                values = db.execute("SELECT catalog,model,documents FROM reports WHERE id=?",
                                    (entry["record_id"],)).fetchone()
                item, model, documents = map(json.loads, values)
                self.assertEqual(documents, [expected])
                self.assertEqual(len(model["rows"]), len(self.fixture.cases))
                if entry == parent:
                    self.assertEqual(item["parent_sha256"], record["contract"]["anchor"]["binary_sha256"])
                    self.assertIn(record["contract"]["anchor"]["sha"][:12], item["comparison_role"])
                    self.assertEqual(model["normalization"], {})
                    self.assertEqual({row["reference"] for row in model["rows"]}, {"xff-parent"})
                    self.assertEqual({row["xff_over_reference"] for row in model["rows"]}, {2})
                else:
                    self.assertEqual({row["xff_over_reference"] for row in model["rows"]}, {0.5})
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
            for key, raw in archive.execute('SELECT id,model FROM reports'):
                report_id, = db.execute('SELECT id FROM report WHERE report_hash=?', (key,)).fetchone()
                model = json.loads(raw)
                rows = db.execute('SELECT * FROM comparison WHERE report_id=? ORDER BY position', (report_id,))
                for entry, row in zip(model['rows'], rows, strict=True):
                    self.assertEqual({k: row[k] for k in entry if k != 'workload'},
                                     {k: v for k, v in entry.items() if k != 'workload'})
                self.assertEqual(db.execute('SELECT count(*) FROM normalization WHERE report_id=?',
                                            (report_id,)).fetchone()[0], len(model['normalization']))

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
