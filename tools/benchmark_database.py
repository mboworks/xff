# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Publish shared benchmark reports and immutable SQLite aggregates per dataseries."""

import argparse
from collections import defaultdict
from contextlib import closing
import gzip
import hashlib
import json
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "tools"))
import benchmark_extended_site as extended_site
import benchmark_history_views as history
import benchmark_landscape as landscape
import benchmark_matrix as matrix
import benchmark_overview as overview
import benchmark_preview as preview
import benchmark_records as records
import site_storage
import benchmark_database_storage as storage
import benchmark_database_update as update
import benchmark_evidence as evidence
import benchmark_viewer as viewer


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def original_bytes(path):
    return path.read_bytes() if path.exists() else gzip.decompress(path.with_suffix(".json.gz").read_bytes())


def identity(wrapper, entry=None, path=None):
    if wrapper.get("kind") == "extended-production":
        if wrapper["origin"] == "ci":
            parts = ["CI", wrapper["platform"], wrapper["machine"]]
        else:
            parts = [
                "Local",
                wrapper["series"],
                wrapper["platform"],
                wrapper["machine"],
                wrapper["contract"]["recipe"],
            ]
    elif entry and entry.get("source") == "parent":
        parts = ["CI", wrapper["platform"], wrapper["tool_comparisons"]["contract"]["machine"]]
    elif entry and entry.get("extended"):
        parts = [
            "Local",
            wrapper["series"],
            wrapper["platform"],
            wrapper["tool_comparisons"]["contract"].get("machine", ""),
            wrapper["tool_comparisons"]["contract"].get("suite", ""),
        ]
    elif (entry and entry.get("local")) or records.is_local(wrapper):
        contract = wrapper.get("tool_comparisons", {}).get("contract", {})
        parts = [
            "Local",
            wrapper.get("series", (entry or {}).get("platform_name", "local")),
            contract.get("machine", ""),
            landscape.layout_details(contract),
        ]
    else:
        contract = wrapper.get("tool_comparisons", {}).get("contract", {})
        platform = (entry or {}).get("platform", "").split(" / ")[0] or records.platform_key(wrapper)
        if not platform and path:
            platform = next((part for part in path.parts if part in ("linux", "linux_portable", "linux_arm64", "macos")), "legacy")
        machine = (
            wrapper.get("machine")
            or contract.get("machine")
            or ("arm64" if platform == "macos" else "x86_64")
        )
        parts = ["CI", platform, machine]
    return digest(encoded(parts).encode())[:20], " / ".join(parts)


def dependencies(db, report, documents):
    db.execute('DELETE FROM report_document WHERE report_id=?', (report,))
    db.executemany('INSERT INTO report_document VALUES(?,?,?)',
                   ((report, i, sha) for i, sha in enumerate(dict.fromkeys(documents))))


def create_archive(db):
    evidence.initialize(db)
    series = viewer.Series(db)
    db.execute(f'PRAGMA user_version={evidence.SCHEMA}')
    db.executescript("""
        CREATE TABLE aliases(id TEXT PRIMARY KEY,target TEXT) WITHOUT ROWID;
        CREATE TABLE report_document(
            report_id INTEGER REFERENCES report, position INTEGER, document TEXT NOT NULL REFERENCES documents,
            PRIMARY KEY(report_id,position)
        ) WITHOUT ROWID;
    """)
    return series


def migrate(legacy, db, writer, series):
    """Translate a verified backup in a separate file. Leave the old aggregate untouched."""
    legacy.execute('PRAGMA trusted_schema=OFF')
    reader = evidence.Reader(legacy, storage.decompress)
    for sha, in legacy.execute('SELECT id FROM documents ORDER BY id'):
        writer.add(reader.read(sha), sha)
    for table, count in (('files', 2), ('paths', 3), ('aliases', 2), ('metadata', 2)):
        db.executemany(f"INSERT INTO {table} VALUES({','.join('?' * count)})", legacy.execute(f'SELECT * FROM {table}'))
    for key, catalog, model, original in legacy.execute('SELECT id,catalog,model,documents FROM reports ORDER BY id'):
        report = series.add(key, json.loads(catalog), json.loads(model))
        dependencies(db, report, json.loads(original))
    db.commit()


class Builder:
    def __init__(self, output, state):
        self.output, self.state = output, state
        output.mkdir(parents=True, exist_ok=True)
        state.mkdir(parents=True, exist_ok=True)
        self.backup = update.Backup(output, state / 'backup')
        self.previous = self.backup.manifest or {}
        self.refresh_key = None
        self.connections, self.labels, self.changed = {}, {}, set()
        self.writers, self.models = {}, {}
        self.navigation = {
            (r["platform"], r.get("source", "merged"), r["commit"]): r
            for r in self.previous.get("catalog", [])
        }
        self.source_revisions = []
        self.doc_count = 0
        self.raw_index = defaultdict(list)
        self.local_ranks = {}
        self.owners = {}
        self.legacy = dict(self.previous.get("legacy_paths", {}))
        self.orders = dict(self.previous.get("task_orders", {}))
        self.legacy_raw = []
        try:
            for item in self.previous.get("series", []):
                self.db(item["id"], item["label"])
        except BaseException:
            for db in self.connections.values():
                db.close()
            raise
        if self.previous and not self.orders:
            for series, db in self.connections.items():
                for row, platform in db.execute('SELECT id,platform FROM report'):
                    if platform not in self.orders:
                        self.orders[platform] = self.models[series].order(row)

    def db(self, series, label):
        self.labels[series] = label
        if series not in self.connections:
            path = self.state / (series + ".sqlite")
            old = next((item for item in self.previous.get("series", []) if item["id"] == series), None)
            legacy = self.state / (series + '-legacy.sqlite')
            if old:
                self.backup.working_copy(old, legacy if self.previous['schema'] == 1 else path)
            db = sqlite3.connect(path)
            self.connections[series] = db
            db.execute('PRAGMA trusted_schema=OFF')
            if old and self.previous['schema'] in evidence.TYPED_SCHEMAS:
                if db.execute('PRAGMA user_version').fetchone() != (self.previous['schema'],):
                    raise ValueError('benchmark archive version differs from manifest')
                if self.previous['schema'] == evidence.PREVIOUS_SCHEMA:
                    print('Compacting verified observations for ' + label, flush=True)
                    with db:
                        db.execute('BEGIN IMMEDIATE')
                        evidence.upgrade(db)
                    # Release the old tables' pages before opening the next
                    # working copy and expanding inputs for the refresh.
                    db.execute('VACUUM')
                    self.changed.add(series)
                self.models[series] = viewer.Series(db, existing=True)
            else:
                self.models[series] = create_archive(db)
                self.changed.add(series)
            self.writers[series] = evidence.Writer(db)
            if legacy.exists():
                print('Migrating verified observations for ' + label, flush=True)
                with closing(sqlite3.connect(legacy.resolve().as_uri() + '?mode=ro', uri=True)) as source:
                    migrate(source, db, self.writers[series], self.models[series])
                legacy.unlink()
        return self.connections[series]

    def document(self, series, label, root, path):
        data = original_bytes(path)
        sha = digest(data)
        db = self.db(series, label)
        if self.writers[series].add(data, sha):
            self.changed.add(series)
            self.doc_count += 1
        db.execute(
            "INSERT OR IGNORE INTO paths VALUES(?,?,?)",
            ("retained-benchmarks", path.relative_to(root).as_posix(), sha),
        )
        self.owners[path.relative_to(root).as_posix()] = series
        return sha

    def merge_inputs(self, root):
        """Copy verified offline documents directly into their per-series aggregate."""
        self.imports = storage.import_roots(root)
        for package in self.imports:
            manifest = storage.read_manifest(package)
            for item in manifest['series']:
                source = self.state / ('import-' + package.name + '.sqlite')
                storage.unpack(package, item, source)
                with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as incoming:
                    incoming.execute('PRAGMA trusted_schema=OFF')
                    if incoming.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                        raise ValueError('offline import SQLite integrity failure')
                    indexes = dict(incoming.execute('SELECT path,document FROM files'))
                    if indexes != manifest['offline_import'] or any(
                            not incoming.execute('SELECT 1 FROM documents WHERE id=?', (sha,)).fetchone()
                            for sha in indexes.values()):
                        raise ValueError('offline import file index changed')
                    target = self.db(item['id'], item['label'])
                    reader = evidence.Reader(incoming, storage.decompress)
                    writer = self.writers[item['id']]
                    for sha, in incoming.execute('SELECT id FROM documents'):
                        if writer.add(reader.read(sha), sha):
                            self.changed.add(item['id'])
                    for path, sha in indexes.items():
                        storage.relative(path)
                        previous = target.execute('SELECT document FROM files WHERE path=?', (path,)).fetchone()
                        selected = sha
                        if previous is not None and previous != (sha,):
                            before = evidence.Reader(target, storage.decompress).read(previous[0])
                            merged = storage.merge_progress(path, before, reader.read(sha))
                            if merged is None:
                                raise ValueError('offline import conflicts with retained input: ' + path)
                            selected = digest(merged)
                            derived_document = writer.add(merged, selected)
                            if previous != (selected,):
                                target.execute('INSERT OR REPLACE INTO files VALUES(?,?)', (path, selected))
                            derived_path = target.execute('INSERT OR IGNORE INTO paths VALUES(?,?,?)',
                                           ('retained-benchmarks', path, selected)).rowcount
                            if derived_document or derived_path or previous != (selected,):
                                self.changed.add(item['id'])
                        added_file = target.execute('INSERT OR IGNORE INTO files VALUES(?,?)', (path, sha)).rowcount
                        added_path = target.execute('INSERT OR IGNORE INTO paths VALUES(?,?,?)',
                                                    ('retained-benchmarks', path, sha)).rowcount
                        self.owners[path] = item['id']
                        if added_file or added_path:
                            self.changed.add(item['id'])
                    target.commit()
                source.unlink()

        if self.backup.manifest is None:
            for name in self.backup.legacy:
                if name.startswith('local/') and name.endswith('/status.json') and name in self.owners:
                    series = self.owners[name]
                    self.document(series, self.labels[series], self.backup.directory, self.backup.directory / name)

    def source(self, root, database_orders=None):
        started = time.monotonic()
        qualification = root.parent.parent / "qualification.json"
        try:
            revision = subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
            ).strip()
        except subprocess.CalledProcessError:
            revision = "unversioned input directory"
        if qualification.exists():
            revision = json.loads(qualification.read_text())["publication_base"]
        self.source_revisions.append({"root": str(root), "revision": revision})
        for path in sorted(root.glob("extended/observations/*/report.json*")):
            if path.name not in ("report.json", "report.json.gz"):
                continue
            canonical = path.with_suffix("") if path.suffix == ".gz" else path
            raw = records.read(canonical)
            self.raw_index[identity(raw)[0], raw["revision"]["sha"], raw["series"]].append((root, canonical))
        catalog = records.read(root / "catalog.json")
        # Numeric models depend on the original component bytes and the code
        # interpreting them. Normalization, order, links and proofs refresh separately.
        recipe = digest(encoded([sys.version, digest(Path(__file__).read_bytes()),
                                 *[digest(Path(module.__file__).read_bytes())
                                   for module in (matrix, overview, history, records)]]).encode())
        reused = 0
        orders = dict(self.orders)
        found_orders = set()
        for entry in reversed(sorted(catalog, key=lambda e: e.get("date", ""))):
            if entry.get("source") == "parent" or entry["platform"] in found_orders:
                continue
            if database_orders is not None:
                orders[entry["platform"]] = database_orders[entry["figures"]] or {}
                found_orders.add(entry["platform"])
                continue
            chart = root / entry["figures"]
            if records.exists(chart):
                data = site_storage.unpacked(records.read(chart))
                orders[entry["platform"]] = data.get("task_order", {})
                found_orders.add(entry["platform"])
        self.orders.update(orders)
        for index, entry in enumerate(catalog, 1):
            path = root / entry["report"] / "report.json"
            payload = original_bytes(path)
            wrapper = json.loads(payload)
            inputs = [recipe, digest(payload)]
            series, label = identity(wrapper, entry, path)
            self.owners[path.relative_to(root).as_posix()] = series
            documents = (
                []
                if wrapper.get("kind") == "ci-history-view" or entry.get("extended")
                else [self.document(series, label, root, path)]
            )
            norm_path = path.with_name("normalization.json")
            normalization = records.read(norm_path) if records.exists(norm_path) else {}
            if wrapper.get("kind") == "ci-history-view":
                components = []
                for part in wrapper["observations"]:
                    dependency = root / part["report"]
                    payload = original_bytes(dependency)
                    inputs.append(digest(payload))
                    sub = json.loads(payload)
                    if not part["report"].startswith("extended/views/"):
                        documents.append(self.document(series, label, root, dependency))
                    components.append(
                        dict(
                            name=part["name"],
                            namespace="extended / " if part["name"] == "Extended workloads" else "",
                            observation=part,
                            report=sub["tool_comparisons"],
                        )
                    )
                    for source_root, raw_path in self.raw_index.get(
                        (series, entry["commit"], sub.get("series")), []
                    ):
                        documents.append(self.document(series, label, source_root, raw_path))
                counts = sorted({n for p in components for n in p["report"]["contract"]["file_counts"]})
                cpus = sorted({n for p in components for n in p["report"]["contract"]["cpu_counts"]})
                report = history.presentation(components, dict(file_counts=counts, cpu_counts=cpus))
            elif entry.get("source") == "parent":
                report = wrapper["tool_comparisons"]
                documents.append(self.document(series, label, root, root / storage.relative(entry["observation"])))
                # The reference is a different binary at every merge.
                normalization = {}
            else:
                report = wrapper["tool_comparisons"]
                for source_root, raw_path in self.raw_index.get(
                    (series, entry["commit"], wrapper.get("series")), []
                ):
                    documents.append(self.document(series, label, source_root, raw_path))
            key = digest(
                encoded(
                    [entry["platform"], entry.get("source", "merged"), entry["commit"], entry["report"]]
                ).encode()
            )
            db = self.db(series, label)
            models = self.models[series]
            old = db.execute('SELECT id,title FROM report WHERE report_hash=?', (key,)).fetchone()
            order = models.order(old[0]) if old else orders.get(entry["platform"], {})
            if entry.get("source") == "parent":
                order = {}
            if database_orders is not None:
                order = database_orders[entry["figures"]] or order
            else:
                chart = root / entry["figures"]
                if records.exists(chart):
                    order = site_storage.unpacked(records.read(chart)).get("task_order", order)
            cache_key = "model-inputs:" + key
            fingerprint = digest(encoded(inputs).encode())
            cached = db.execute("SELECT value FROM metadata WHERE key=?", (cache_key,)).fetchone()
            reuse = None
            if old and cached == (fingerprint,):
                reuse = old[0]
                model = dict(title=old[1], normalization=normalization, order=order)
                reused += 1
            else:
                rows = matrix.relative_results(report)
                if not rows:
                    continue
                contract = report["contract"]
                model = dict(
                    rows=rows,
                    normalization=normalization,
                    order=order,
                    overview=overview.summarize(report),
                    counts=contract["file_counts"],
                    cpus=contract["cpu_counts"],
                    allocations={
                        str(cpu): matrix.allocation_label(report, cpu) for cpu in contract["cpu_counts"]
                    },
                    title=matrix.platform_title(report),
                )
                db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", (cache_key, fingerprint))
                self.changed.add(series)
            item = dict(
                entry,
                database=series,
                cpu_capped=records.cpu_capped(report),
                record_id=key,
                figures="database:" + key,
                report="?series=" + series + "&report=" + key + "#report",
            )
            # Changing an older baseline or a proof must not recompute measured rows.
            view_key = 'view-inputs:' + key
            view = digest(encoded([item, normalization, order, documents]).encode())
            previous = db.execute('SELECT value FROM metadata WHERE key=?', (view_key,)).fetchone()
            if reuse is None or previous != (view,):
                if old and reuse is None:
                    db.execute('DELETE FROM report_document WHERE report_id=?', (old[0],))
                    models.remove(old[0])
                report_id = models.add(key, item, model, reuse=reuse)
                dependencies(db, report_id, documents)
                db.execute('INSERT OR REPLACE INTO metadata VALUES(?,?)', (view_key, view))
                self.changed.add(series)
            nav = {
                k: item[k]
                for k in (
                    "platform",
                    "source",
                    "source_label",
                    "commit",
                    "date",
                    "label",
                    "local",
                    "cpu_capped",
                    "database",
                    "record_id",
                    "figures",
                    "report",
                )
                if k in item
            }
            version = (entry["platform"], entry.get("source", "merged"), entry["commit"])
            # Archive every batch, but select the same measurement as normalization
            # and task ordering. Catalog traversal follows batch hashes, not time.
            if entry.get("local"):
                rank = records.local_preference(entry["measured"], entry["report"])
                if version not in self.local_ranks or rank > self.local_ranks[version]:
                    self.local_ranks[version] = rank
                    self.navigation[version] = nav
            else:
                self.navigation[version] = nav
            self.legacy[entry["report"]] = key
            if not entry.get("local") and entry.get("source", "merged") == "merged":
                for link in entry.get("links", []):
                    if link.get("label", "").startswith("PR #"):
                        reference = "pr/" + link["label"][4:] + "/"
                        self.legacy.setdefault(reference, key)
                    elif link.get("label", "").startswith("Release "):
                        reference = "tag/" + link["label"][8:].removeprefix("v") + "/"
                        self.legacy.setdefault(reference, key)
            if index % 50 == 0:
                for connection in self.connections.values():
                    connection.commit()
                print(f"{root.name}: imported {index}/{len(catalog)} selectable reports", flush=True)
        print(f"Reused {reused}/{len(catalog)} numeric models", flush=True)
        # Keep superseded raw observations too, independently of viewer selection.
        archived = 0
        for packed in sorted({*root.rglob("report.json"), *root.rglob("report.json.gz")}):
            relative = packed.relative_to(root)
            if relative.parts[:2] in (("extended", "views"), ("history", "ci")):
                continue
            path = packed.with_suffix("") if packed.suffix == ".gz" else packed
            value = records.read(path)
            series, label = identity(value, path=relative)
            commit = (
                value.get("head")
                or value.get("revision", {}).get("sha")
                or value.get("source", {}).get("head_sha")
            )
            self.legacy_raw.append((path.parent.relative_to(root).as_posix() + "/", series, commit))
            document = self.document(series, label, root, path)
            if value.get('kind') == 'pr-preview' and value.get('binary_verification'):
                self.refresh_preview_evidence(series, document, path, value)
            archived += 1
        for db in self.connections.values():
            db.commit()
        print(
            f"Imported {len(catalog)} selections and {archived} retained raw reports in {time.monotonic()-started:.1f}s",
            flush=True,
        )

    def refresh_preview_evidence(self, series, document, path, record):
        """Closed or superseded PRs can still have an indexed report outside the current selection."""
        db = self.connections[series]
        pending = db.execute("""
            SELECT b.report_id, b.sha256 FROM report_document d
            JOIN report r ON r.id=d.report_id JOIN binary b ON b.report_id=r.id
            WHERE d.document=? AND r.source=? AND r.revision=? AND b.position=0 AND b.state='Not verified'
        """, (document, f"pr-{record.get('pull_number')}", record.get('head'))).fetchall()
        if not pending:
            return
        proof = landscape.binary_evidence(path, record)
        for report, sha in pending:
            if proof['state'] == 'Verified against Retention' and proof['sha256'] == sha:
                db.execute("""
                    UPDATE binary SET state=:state, reason=:reason,
                        retention_reference=:retention_reference, verified_at=:verified_at
                    WHERE report_id=:report AND position=0
                """, dict(proof, report=report))
                self.changed.add(series)

    def enrich_evidence(self):
        for path, series, commit in self.legacy_raw:
            selected = [
                item
                for item in self.navigation.values()
                if item["database"] == series and item["commit"] == commit
            ]
            selected.sort(key=lambda item: item.get("source", "merged") != "merged")
            if selected:
                self.legacy[path] = selected[0]["record_id"]

    @staticmethod
    def input_files(root):
        for path in sorted(root.rglob("*")):
            if (
                not path.is_file()
                or path.name == storage.MANIFEST
                or path.relative_to(root).parts[0] in ("data", "imports")
            ):
                continue
            if not (path.name.endswith(".json") or path.name.endswith(".json.gz")) or path.name.startswith(
                "landscape.json"
            ):
                continue
            canonical = path.with_suffix("") if path.suffix == ".gz" else path
            relative = canonical.relative_to(root).as_posix()
            if relative in ("catalog.json", "datasets.json"):
                continue
            yield relative, canonical

    def refresh(self, root, pulls, repository):
        previews = preview.selected(root, pulls)
        # Invalidate on changes to any benchmark helper, including validation
        # rules. The expanded inventory is checked against the verified backup.
        code = [(p.name, digest(p.read_bytes())) for p in sorted(HERE.glob("benchmark*.py"))
                if not p.name.endswith("_test.py")]
        selection = [p.relative_to(root).as_posix() for p in previews]

        def key():
            catalog = (root / "catalog.json").read_bytes()
            datasets = json.loads((root / "datasets.json").read_bytes())
            datasets.pop("storage", None)
            return digest(encoded([sys.version, code, repository, selection, digest(catalog), datasets]).encode())

        if (self.previous.get("refresh_key") and not storage.import_roots(root)
                and (root / "catalog.json").is_file() and (root / "datasets.json").is_file()
                and self.previous["refresh_key"] == key()):
            # Reconciliation checkpoints are archived even when no models change.
            current = {name: digest(original_bytes(path)) for name, path in self.input_files(root)
                       if not name.startswith("reconciliation/")}
            expected = {name: sha for name, sha in self.backup.restorable.items()
                        if not name.startswith("reconciliation/")}
            if current == expected:
                self.refresh_key = self.previous["refresh_key"]
                for series, db in self.connections.items():
                    for (path,) in db.execute("SELECT path FROM files"):
                        self.owners[path] = series
                print("Unchanged benchmark inputs, reusing verified models", flush=True)
                return
        orders = {}
        landscape.publish(root, None, previews, repository=repository, database_orders=orders)
        print("Prepared core catalog and normalization", flush=True)
        extended_site.publish(root, repository, database_orders=orders)
        print("Prepared extended and combined history", flush=True)
        self.source(root, orders)
        self.refresh_key = key()

    def archive_inputs(self, root):
        """Keep all machine-readable inputs, including raw samples and proof sidecars."""
        parents = {}
        for path, series in self.owners.items():
            parent = Path(path).parent
            while parent != Path("."):
                parents.setdefault(parent.as_posix(), series)
                parent = parent.parent
        fallback = next(iter(self.connections))
        for relative, canonical in self.input_files(root):
            parent = canonical.relative_to(root).parent
            series = self.owners.get(relative)
            while series is None and parent != Path("."):
                series = parents.get(parent.as_posix())
                parent = parent.parent
            series = series or fallback
            sha = self.document(series, self.labels[series], root, canonical)
            db = self.connections[series]
            before = db.execute("SELECT document FROM files WHERE path=?", (relative,)).fetchone()
            if before != (sha,):
                db.execute("INSERT OR REPLACE INTO files VALUES(?,?)", (relative, sha))
                self.changed.add(series)
        for db in self.connections.values():
            db.commit()

    def finish(self):
        series_meta = {s["id"]: s for s in self.previous.get("series", [])}
        for series, db in self.connections.items():
            # Comparison models are disposable read models. Retain every original
            # observation, but keep just the selected model for each viewer key.
            for row, report_id, platform, source, revision in db.execute(
                    'SELECT id,report_hash,platform,source,revision FROM report').fetchall():
                active = self.navigation.get((platform, source, revision))
                if active and active["record_id"] != report_id:
                    db.execute("INSERT OR REPLACE INTO aliases VALUES(?,?)", (report_id, active["record_id"]))
                    db.execute('DELETE FROM report_document WHERE report_id=?', (row,))
                    self.models[series].remove(row)
                    db.execute('DELETE FROM metadata WHERE key IN (?,?)',
                               ('model-inputs:' + report_id, 'view-inputs:' + report_id))
                    self.changed.add(series)
            # A previously hidden measurement can now win. Remove its old
            # redirect before publishing the reverse link to the active report.
            if db.execute("DELETE FROM aliases WHERE id IN (SELECT report_hash FROM report)").rowcount:
                self.changed.add(series)
            db.commit()
            old = series_meta.get(series)
            if old and series not in self.changed and old["file"].endswith(".sqlite.zst"):
                db.close()
                continue
            self.models[series].finish()
            evidence.compact(db)
            db.commit()
            document_count, original = db.execute(
                "SELECT count(*),coalesce(sum(original_bytes),0) FROM documents"
            ).fetchone()
            report_count = db.execute("SELECT count(*) FROM report").fetchone()[0]
            db.execute("VACUUM")
            db.close()
            source = self.state / (series + ".sqlite")
            db_hash = storage.checksum(source)
            filename = series + "-" + db_hash[:16] + ".sqlite.zst"
            destination = self.output / "data" / filename
            destination.parent.mkdir(exist_ok=True)
            started = time.monotonic()
            if not destination.exists():
                packed = destination.with_suffix(destination.suffix + ".tmp")
                storage.pack(source, packed, archive=True)
                packed.replace(destination)
            generations = (
                (
                    [
                        {
                            k: old[k]
                            for k in (
                                "file",
                                "sha256",
                                "expanded_bytes",
                                "compressed_bytes",
                                "compressed_sha256",
                                "chunks",
                            )
                            if k in old
                        }
                    ]
                    + old.get("generations", [])
                )[:1]
                if old
                else []
            )
            series_meta[series] = dict(
                id=series,
                label=self.labels[series],
                file="data/" + filename,
                sha256=db_hash,
                expanded_bytes=source.stat().st_size,
                compressed_bytes=destination.stat().st_size,
                original_bytes=original,
                documents=document_count,
                reports=report_count,
                generations=generations,
            )
            print(
                f"{self.labels[series]}: {report_count} reports, {document_count} original inputs; "
                f"{source.stat().st_size/1e6:.1f} MB expanded / {destination.stat().st_size/1e6:.1f} MB zstd "
                f"({time.monotonic()-started:.1f}s)",
                flush=True,
            )
        for series in series_meta.values():
            for generation in [series, *series.get("generations", [])]:
                storage.retain_transport(self.output, generation)
        active_ids = {item["record_id"] for item in self.navigation.values()}
        aliases = {key: value for key, value in self.previous.get("aliases", {}).items() if key not in active_ids}
        for series in series_meta:
            with closing(sqlite3.connect(self.state / (series + ".sqlite"))) as db:
                aliases.update(db.execute("SELECT id,target FROM aliases").fetchall())
                series_meta[series]["paths"] = [
                    row[0] for row in db.execute("SELECT path FROM files ORDER BY path")
                ]
        sources = self.source_revisions or self.previous.get("sources", [])
        for source in sources:
            qualification = Path(source["root"]).parent.parent / "qualification.json"
            if qualification.exists():
                source["revision"] = json.loads(qualification.read_text())["publication_base"]
        manifest = dict(
            schema=evidence.SCHEMA,
            format="sqlite-zstd",
            capabilities={"offline_sqlite_imports": evidence.SCHEMA},
            sources=sources,
            aliases=aliases,
            series=list(series_meta.values()),
            catalog=sorted(self.navigation.values(), key=lambda e: e["date"]),
            legacy_paths=self.legacy,
            task_orders=self.orders,
        )
        if self.refresh_key:
            manifest["refresh_key"] = self.refresh_key
        manifest["storage"] = dict(
            current_database_bytes=sum(s["compressed_bytes"] for s in series_meta.values()),
            previous_database_bytes=sum(
                g["compressed_bytes"] for s in series_meta.values() for g in s.get("generations", [])
            ),
            files=sum(p.is_file() for p in self.output.rglob("*")),
        )
        # The old aggregates remain intact until the independently updated copy
        # passes transport, SQLite, original-byte and historical-association checks.
        self.verification = self.backup.verify(self.output, manifest, self.state)
        # Expose the new manifest only after every referenced immutable file exists.
        temporary = self.output / (storage.MANIFEST + ".tmp")
        temporary.write_text(encoded(manifest) + "\n")
        temporary.replace(self.output / storage.MANIFEST)
        panel = landscape.history_panel([], include_overview=True)
        panel = panel[: panel.index('<script src="assets/three-landscape.js">')]
        page = (
            """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>XFF benchmark history</title><link rel="icon" href="data:,"><link rel="stylesheet" href="assets/database.css"></head><body>
<div id="database-loading" role="status" aria-live="polite"><div class="loading-card"><span class="loading-spinner" aria-hidden="true"></span><div><strong data-loading-stage>Loading benchmark history\u2026</strong><div data-loading-label></div></div></div></div>
<header><div><span class="eyebrow">XFF \u00b7 REAL MEASUREMENTS</span><h1>Benchmark history</h1>
<p>Compare XFF with traditional tools or choose Same-job parent for paired merge measurements.</p></div>
<details id="storage"><summary>Storage &amp; loading <span id="storage-summary"></span></summary><div id="storage-body"></div></details></header>
<main>"""
            + panel
            + """<section id="report"><h2>Measurement report</h2><p id="report-status">Select a measured version to view its comparisons.</p>
<div id="report-actions"></div><div id="report-table"></div></section></main>
<script src="assets/three-landscape.js"></script><script type="module" src="assets/database-app.js"></script></body></html>"""
        )
        (self.output / "index.html").write_text(page)
        print(
            f'Current aggregates: {sum(s["compressed_bytes"] for s in series_meta.values())/1e6:.1f} MB; '
            f'{len(series_meta)} database series; {len(manifest["catalog"])} selectable reports',
            flush=True,
        )


def preview_downloads(root, manifest):
    """Opt-in downloads for a standalone preview served by a static HTTP server."""
    directory = root / 'downloads'
    directory.mkdir(exist_ok=True)
    for series in manifest['series']:
        with tempfile.TemporaryDirectory(prefix='xff-preview-') as temporary:
            path = Path(temporary) / 'series.sqlite'
            storage.unpack(root, series, path)
            # Use the same small viewer as Pages even when the local archive
            # spans multiple Git transport parts. Only add the download index.
            target = Path(temporary) / 'preview.sqlite'
            viewer.project(path, target, series, manifest['catalog'])
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db, \
                    closing(sqlite3.connect(target)) as index, index:
                db.execute('PRAGMA trusted_schema=OFF')
                index.executescript("""
                    CREATE TABLE files(path TEXT PRIMARY KEY,document TEXT) WITHOUT ROWID;
                    CREATE TABLE documents(id TEXT PRIMARY KEY,original_bytes INTEGER) WITHOUT ROWID;
                    CREATE TABLE report_document(report_id INTEGER,position INTEGER,document TEXT,
                        PRIMARY KEY(report_id,position)) WITHOUT ROWID;
                """)
                index.executemany('INSERT INTO files VALUES(?,?)', db.execute('SELECT path,document FROM files'))
                index.executemany('INSERT INTO report_document VALUES(?,?,?)',
                                  db.execute('SELECT report_id,position,document FROM report_document'))
                reader = evidence.Reader(db, storage.decompress)
                for sha, in db.execute('SELECT document FROM files UNION SELECT document FROM report_document'):
                    raw = reader.read(sha)
                    index.execute('INSERT INTO documents VALUES(?,?)', (sha, len(raw)))
                    (directory / (sha + '.zst')).write_bytes(storage.compress(raw))
            series['preview'] = storage.write_viewer(root, target, series, folder='downloads')
            series['preview']['downloads'] = True


def publish(root, renderer, *, defer_cleanup=False, verification_report=None, pulls=None,
            repository="mboworks/xff", preview_exports=False):
    assets = storage.renderer_assets(renderer)
    if verification_report is not None:
        verification_report = verification_report.resolve()
        if verification_report.is_relative_to(root.resolve()):
            raise ValueError('verification report must be outside the public benchmark tree')
        verification_report.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xff-database-build-") as temporary:
        builder = Builder(root, Path(temporary))
        if verification_report is not None:
            backup = json.loads((builder.backup.directory / 'backup-verification.json').read_text())
            verification_report.write_text(encoded(dict(status='BACKUP_VERIFIED', backup=backup)) + '\n')
        try:
            storage.expand(root)
            builder.merge_inputs(root)
            if pulls is None:
                builder.source(root)
            else:
                builder.refresh(root, pulls, repository)
            builder.archive_inputs(root)
            builder.enrich_evidence()
            builder.backup.discard_restored(root)
            builder.finish()
            if verification_report is not None:
                receipt = dict(builder.verification, backup=backup)
                verification_report.write_text(encoded(receipt) + '\n')
        finally:
            for db in builder.connections.values():
                db.close()
    datasets_path = root / "datasets.json"
    if datasets_path.exists():
        datasets = json.loads(datasets_path.read_text())
        datasets["storage"] = {"format": "sqlite-zstd", "manifest": storage.MANIFEST}
        datasets_path.write_text(encoded(datasets) + "\n")
    # Derived per-report HTML/figures have one shared replacement. JSON inputs
    # have been imported and are recoverable through the verified file index.
    for path in list(root.rglob("*")):
        if (
            not path.is_file()
            or "data" == path.relative_to(root).parts[0]
            or "assets" == path.relative_to(root).parts[0]
        ):
            continue
        if path == root / "index.html" or path.name in (storage.MANIFEST, "catalog.json", "datasets.json"):
            continue
        if path.suffix == ".html" or path.name.endswith((".html.gz", ".json", ".json.gz")):
            path.unlink()
    import shutil

    # Every benchmark page now uses the shared Three.js renderer. The older
    # Plotly bundle has no remaining benchmark HTML consumers.
    (root / "assets/plotly-landscape.js").unlink(missing_ok=True)
    storage.install_renderer(root, assets)
    manifest = storage.read_manifest(root)
    if preview_exports:
        preview_downloads(root, manifest)
    manifest["storage"]["files"] = sum(path.is_file() for path in root.rglob("*"))
    (root / storage.MANIFEST).write_text(encoded(manifest) + "\n")
    for package in builder.imports:
        shutil.rmtree(package)
    if not defer_cleanup:
        update.prune(root)
    manifest = storage.read_manifest(root)
    manifest["storage"]["files"] = sum(path.is_file() for path in root.rglob("*"))
    (root / storage.MANIFEST).write_text(encoded(manifest) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--renderer-dir", type=Path, default=HERE / "benchmark_web/dist")
    parser.add_argument("--defer-cleanup", action="store_true",
                        help="Keep older backup files until the new retained commit is verified remotely")
    parser.add_argument("--verification-report", type=Path, help="Write backup and update verification evidence outside the public tree")
    parser.add_argument("--refresh-pulls", type=Path, help="Build SQLite models directly using current PR metadata")
    parser.add_argument("--repository", default="mboworks/xff")
    args = parser.parse_args()
    pulls = json.loads(args.refresh_pulls.read_text()) if args.refresh_pulls else None
    if pulls and isinstance(pulls[0], list):
        pulls = [pull for page in pulls for pull in page]
    publish(args.root.resolve(), args.renderer_dir.resolve(), defer_cleanup=args.defer_cleanup,
            verification_report=args.verification_report, pulls=pulls, repository=args.repository)


if __name__ == "__main__":
    main()
