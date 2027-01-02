# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Project an immutable benchmark series into the tables used by the 3D viewer."""

from contextlib import closing
import json
import sqlite3

import benchmark_evidence as evidence


SCHEMA = 2

# Store inputs to the ratios once. The coverage planner and the browser query
# the same view. Position, including repeated cells, is part of the measurement.
_TABLES = """
    PRAGMA foreign_keys=ON;
    CREATE TABLE report(
        id INTEGER PRIMARY KEY, report_hash TEXT NOT NULL UNIQUE, database_id TEXT NOT NULL, revision TEXT NOT NULL,
        date TEXT NOT NULL, source TEXT NOT NULL, platform TEXT NOT NULL,
        local INTEGER NOT NULL, extended INTEGER NOT NULL,
        label TEXT, source_label TEXT, platform_name TEXT, platform_details TEXT, dataset_type TEXT,
        identity TEXT, measurement_date TEXT, measured TEXT, comparison_role TEXT, parent_sha256 TEXT,
        run INTEGER, attempt INTEGER, cpu_capped INTEGER, title TEXT, order_recipe TEXT, order_revisions INTEGER
    );
    CREATE TABLE dimension(
        id INTEGER PRIMARY KEY, dataset TEXT NOT NULL, task TEXT NOT NULL, cpus INTEGER NOT NULL,
        files INTEGER NOT NULL, reference TEXT NOT NULL
    );
    CREATE TABLE workload(
        id INTEGER PRIMARY KEY, name TEXT, recipe TEXT, target TEXT, sha256 TEXT,
        sampling TEXT, platform TEXT, measured TEXT, allocation TEXT
    );
    CREATE TABLE measurement(
        report_id INTEGER REFERENCES report, position INTEGER, cell INTEGER NOT NULL REFERENCES dimension,
        xff_seconds REAL NOT NULL, reference_seconds REAL NOT NULL CHECK(reference_seconds > 0),
        main_ratio REAL, workload_id INTEGER REFERENCES workload,
        PRIMARY KEY(report_id,position)
    ) WITHOUT ROWID;
    CREATE VIEW comparison AS
        SELECT m.report_id, m.position, d.dataset, d.task, d.cpus, d.files, d.reference,
               m.xff_seconds, m.reference_seconds, m.xff_seconds/m.reference_seconds AS xff_over_reference,
               m.xff_seconds-m.reference_seconds AS difference_seconds,
               (m.xff_seconds/m.reference_seconds-1)*100 AS difference_percent, m.main_ratio,
               (m.xff_seconds/m.reference_seconds/m.main_ratio-1)*100 AS normalized_change_percent, m.workload_id
          FROM measurement m JOIN dimension d ON m.cell=d.id;

    CREATE TABLE baseline(id INTEGER PRIMARY KEY, revision TEXT NOT NULL, date TEXT, origin TEXT);
    CREATE TABLE baseline_window(id INTEGER PRIMARY KEY);
    CREATE TABLE window_member(
        window_id INTEGER REFERENCES baseline_window, position INTEGER, baseline_id INTEGER REFERENCES baseline,
        PRIMARY KEY(window_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE normalization(
        report_id INTEGER REFERENCES report, cell INTEGER REFERENCES dimension, status TEXT NOT NULL,
        factor REAL, reference_mean_seconds REAL, xff_seconds REAL, window_id INTEGER REFERENCES baseline_window,
        reason TEXT, PRIMARY KEY(report_id,cell)
    ) WITHOUT ROWID;

    CREATE TABLE cpu(
        report_id INTEGER REFERENCES report, position INTEGER, count INTEGER, allocation TEXT,
        PRIMARY KEY(report_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE file_count(
        report_id INTEGER REFERENCES report, position INTEGER, count INTEGER,
        PRIMARY KEY(report_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE task_order(
        report_id INTEGER REFERENCES report, position INTEGER, task TEXT, reference TEXT,
        PRIMARY KEY(report_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE summary(
        report_id INTEGER PRIMARY KEY REFERENCES report, status TEXT, warning_count INTEGER,
        threshold_percent REAL, total_comparisons INTEGER, unmatched_comparisons INTEGER,
        comparisons INTEGER, faster INTEGER, slower INTEGER, within_threshold INTEGER,
        change_percent REAL, head TEXT, run INTEGER, attempt INTEGER, policy TEXT
    );
    CREATE TABLE regression(
        report_id INTEGER REFERENCES report, position INTEGER, task TEXT, dataset TEXT, cpus INTEGER,
        files INTEGER, reference TEXT, normalized_change_percent REAL, PRIMARY KEY(report_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE binary(
        report_id INTEGER REFERENCES report, position INTEGER, name TEXT, state TEXT, sha256 TEXT,
        reason TEXT, retention_reference TEXT, verified_at TEXT, PRIMARY KEY(report_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE link(
        report_id INTEGER REFERENCES report, position INTEGER, label TEXT, href TEXT,
        PRIMARY KEY(report_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE allocator(
        report_id INTEGER REFERENCES report, cell TEXT, paired_ratio REAL, low REAL, high REAL, rss_ratio REAL,
        PRIMARY KEY(report_id,cell)
    ) WITHOUT ROWID;
    CREATE TABLE allocator_summary(
        report_id INTEGER REFERENCES report, scope TEXT, cells INTEGER, time_ratio REAL, rss_ratio REAL,
        faster INTEGER, slower INTEGER, PRIMARY KEY(report_id,scope)
    ) WITHOUT ROWID;
"""

_AXES = ('dataset', 'task', 'cpus', 'files', 'reference')
_METRICS = ('xff_seconds', 'reference_seconds', 'xff_over_reference', 'difference_seconds',
            'difference_percent', 'main_ratio', 'normalized_change_percent')


def fields(record, names):
    return tuple(record.get(name) for name in names.split())


class Series:
    """Share dimensions, workloads and overlapping reference windows across revisions."""

    def __init__(self, db, *, existing=False):
        self.db = db
        if not existing:
            db.executescript(_TABLES)
            db.execute(f"PRAGMA user_version={SCHEMA}")
        else:
            db.execute('PRAGMA foreign_keys=ON')
        self.dimensions = {tuple(row): key for key, *row in db.execute('SELECT * FROM dimension')}
        self.workloads = {tuple(row): key for key, *row in db.execute('SELECT * FROM workload')}
        self.baselines = {tuple(row): key for key, *row in db.execute('SELECT * FROM baseline')}
        windows = {key: [] for key, in db.execute('SELECT id FROM baseline_window')}
        for key, member in db.execute('SELECT window_id,baseline_id FROM window_member ORDER BY window_id,position'):
            windows[key].append(member)
        self.windows = {tuple(members): key for key, members in windows.items()}

    def order(self, report):
        recipe, revisions = self.db.execute(
            'SELECT order_recipe,order_revisions FROM report WHERE id=?', (report,)).fetchone()
        pairs = [list(row) for row in self.db.execute(
            'SELECT task,reference FROM task_order WHERE report_id=? ORDER BY position', (report,))]
        if recipe is None and revisions is None and not pairs:
            return {}
        return dict(recipe=recipe, revisions=revisions, pairs=pairs)

    def remove(self, report, *, keep_measurements=False):
        tables = ['task_order', 'normalization', 'binary', 'link', 'allocator', 'allocator_summary']
        if not keep_measurements:
            tables.extend(('measurement', 'cpu', 'file_count', 'summary', 'regression'))
        for table in tables:
            self.db.execute(f'DELETE FROM {table} WHERE report_id=?', (report,))
        if not keep_measurements:
            self.db.execute('DELETE FROM report WHERE id=?', (report,))

    def finish(self):
        """Discard only dictionary entries left behind by replaced display rows."""
        self.db.execute('DELETE FROM workload WHERE id NOT IN '
                        '(SELECT workload_id FROM measurement WHERE workload_id IS NOT NULL)')
        self.db.execute('DELETE FROM dimension WHERE id NOT IN '
                        '(SELECT cell FROM measurement UNION SELECT cell FROM normalization)')
        self.db.execute('DELETE FROM window_member WHERE window_id NOT IN '
                        '(SELECT window_id FROM normalization WHERE window_id IS NOT NULL)')
        self.db.execute('DELETE FROM baseline_window WHERE id NOT IN '
                        '(SELECT window_id FROM normalization WHERE window_id IS NOT NULL)')
        self.db.execute('DELETE FROM baseline WHERE id NOT IN (SELECT baseline_id FROM window_member)')

    def dimension(self, key):
        if key not in self.dimensions:
            self.dimensions[key] = self.db.execute(
                'INSERT INTO dimension VALUES(NULL,?,?,?,?,?)', key).lastrowid
        return self.dimensions[key]

    def workload(self, row):
        if 'workload' not in row:
            return None
        key = fields(row['workload'], 'name recipe target sha256 sampling platform measured allocation')
        if key not in self.workloads:
            self.workloads[key] = self.db.execute(
                'INSERT INTO workload VALUES(NULL,?,?,?,?,?,?,?,?)', key).lastrowid
        return self.workloads[key]

    def window(self, entries):
        if entries is None:
            return None
        members = []
        for entry in entries:
            key = (entry['commit'], entry['date'], entry.get('report'))
            if key not in self.baselines:
                self.baselines[key] = self.db.execute('INSERT INTO baseline VALUES(NULL,?,?,?)', key).lastrowid
            members.append(self.baselines[key])
        key = tuple(members)
        if key not in self.windows:
            window = self.db.execute('INSERT INTO baseline_window DEFAULT VALUES').lastrowid
            self.db.executemany('INSERT INTO window_member VALUES(?,?,?)',
                                ((window, i, member) for i, member in enumerate(members)))
            self.windows[key] = window
        return self.windows[key]

    def add(self, key, catalog, model, *, reuse=None):
        if reuse is not None:
            self.remove(reuse, keep_measurements=True)
        order = model.get('order') or {}
        header = dict.fromkeys(('label', 'source_label', 'platform_name', 'platform_details', 'dataset_type',
                                'identity', 'measurement_date', 'measured', 'comparison_role', 'parent_sha256',
                                'run', 'attempt', 'cpu_capped'))
        header.update(catalog)
        header.update(id=reuse, key=key, revision=catalog['commit'], source=catalog.get('source', 'merged'),
                      local=bool(catalog.get('local')), extended=bool(catalog.get('extended')), title=model['title'],
                      order_recipe=order.get('recipe'), order_revisions=order.get('revisions'))
        report = self.db.execute("""
            INSERT OR REPLACE INTO report VALUES(:id, :key, :database, :revision, :date, :source, :platform, :local, :extended,
                :label, :source_label, :platform_name, :platform_details, :dataset_type, :identity, :measurement_date,
                :measured, :comparison_role, :parent_sha256, :run, :attempt, :cpu_capped, :title,
                :order_recipe, :order_revisions)
        """, header).lastrowid
        self.db.executemany('INSERT INTO task_order VALUES(?,?,?,?)',
                            ((report, i, *pair) for i, pair in enumerate(order.get('pairs', []))))
        self.db.executemany('INSERT INTO normalization VALUES(?,?,?,?,?,?,?,?)', (
            (report, self.dimension(tuple(json.loads(label))), value['status'], value.get('factor'),
             value.get('reference_mean_seconds'), value.get('xff_seconds'), self.window(value.get('window')),
             value.get('reason')) for label, value in model['normalization'].items()))
        self.details(report, catalog)
        if reuse is not None:
            return report
        self.db.executemany('INSERT INTO cpu VALUES(?,?,?,?)',
                            ((report, i, cpu, model['allocations'][str(cpu)]) for i, cpu in enumerate(model['cpus'])))
        self.db.executemany('INSERT INTO file_count VALUES(?,?,?)',
                            ((report, i, n) for i, n in enumerate(model['counts'])))
        self.db.executemany('INSERT INTO measurement VALUES(?,?,?,?,?,?,?)', (
            (report, i, self.dimension(tuple(row[k] for k in _AXES)), row['xff_seconds'], row['reference_seconds'],
             row['main_ratio'], self.workload(row)) for i, row in enumerate(model['rows'])))
        self.summary(report, model.get('overview') or {})
        # Refuse to publish if a past report used different ratio semantics.
        actual = self.db.execute('SELECT ' + ','.join(_AXES + _METRICS) +
                                 ' FROM comparison WHERE report_id=? ORDER BY position', (report,))
        for row, values in zip(model['rows'], actual, strict=True):
            if tuple(row[k] for k in _AXES + _METRICS) != values:
                raise ValueError('viewer comparison differs from retained report ' + key)
        return report

    def details(self, report, catalog):
        binary = catalog.get('binary')
        if binary:
            self.db.executemany('INSERT INTO binary VALUES(?,?,?,?,?,?,?,?)', (
                (report, i, *fields(item, 'name state sha256 reason retention_reference verified_at'))
                for i, item in enumerate([binary, *binary.get('binaries', [])])))
        self.db.executemany('INSERT INTO link VALUES(?,?,?,?)', (
            (report, i, link['label'], link['href']) for i, link in enumerate(catalog.get('links', []))))
        self.db.executemany('INSERT INTO allocator VALUES(?,?,?,?,?,?)', (
            (report, cell, value['paired_ratio'], *value['paired_interval'], value['rss_ratio'])
            for cell, value in catalog.get('allocator_stats', {}).items()))
        if 'allocator_summary' in catalog:
            for scope in ('all', 'large'):
                value = catalog['allocator_summary'][scope]
                self.db.execute('INSERT INTO allocator_summary VALUES(?,?,?,?,?,?,?)',
                                (report, scope, *fields(value, 'cells time_ratio rss_ratio faster slower')))

    def summary(self, report, summary):
        self.db.execute('INSERT INTO summary VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (
            report, summary.get('status', 'unavailable'),
            *fields(summary, 'warning_count threshold_percent total_comparisons unmatched_comparisons'),
            *fields(summary.get('all') or {}, 'comparisons faster slower within_threshold change_percent'),
            *fields(summary.get('baseline') or {}, 'head run attempt policy')))
        self.db.executemany('INSERT INTO regression VALUES(?,?,?,?,?,?,?,?)', (
            (report, i, *fields(item, 'task dataset cpus files reference normalized_change_percent'))
            for i, item in enumerate(summary.get('largest_regressions', []))))


def copy_tables(archive, db, entries):
    """Copy only the trusted viewer schema, never source DDL or evidence."""
    for key, series, platform, source, revision, local in archive.execute(
            'SELECT report_hash,database_id,platform,source,revision,local FROM report'):
        entry = entries.pop(key, None)
        if not entry or (series, platform, source, revision, local) != (
                entry['database'], entry['platform'], entry.get('source', 'merged'),
                entry['commit'], bool(entry.get('local'))):
            raise ValueError('viewer report does not match navigation catalog')
    # The fresh destination defines the allowlist and foreign-key order.
    tables = db.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY rowid").fetchall()
    for (table,) in tables:
        columns = [row[1] for row in db.execute(f'PRAGMA table_info({table})')]
        rows = archive.execute(f"SELECT {','.join(columns)} FROM {table}")
        db.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(columns))})", rows)


def project(source, destination, series, navigation):
    """Read only active models. Original documents stay on the retained branch."""
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as archive, \
            closing(sqlite3.connect(destination)) as db:
        archive.execute('PRAGMA trusted_schema=OFF')
        writer = Series(db)
        entries = {e['record_id']: e for e in navigation if e['database'] == series['id']}
        if archive.execute('PRAGMA user_version').fetchone()[0] in evidence.TYPED_SCHEMAS:
            copy_tables(archive, db, entries)
        else:
            for key, raw_catalog, raw_model in archive.execute('SELECT id,catalog,model FROM reports ORDER BY id'):
                catalog = json.loads(raw_catalog)
                entry = entries.pop(key, None)
                if (not entry or any(entry.get(k) != catalog.get(k) for k in
                                     ('database', 'record_id', 'platform', 'source', 'commit', 'local'))):
                    raise ValueError('viewer report does not match navigation catalog')
                writer.add(key, catalog, json.loads(raw_model))
        if entries or db.execute('SELECT count(*) FROM report').fetchone()[0] != series['reports']:
            raise ValueError('viewer series is missing retained reports')
        db.commit()
        if (db.execute('PRAGMA foreign_key_check').fetchone() or
                db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]):
            raise ValueError('invalid projected viewer database')
        db.execute('VACUUM')
