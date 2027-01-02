# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Measure coverage from the exact merged reports selected by the 3D viewer."""

from collections import Counter
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import tempfile

import benchmark_campaign as campaign
import benchmark_database_storage as storage
import benchmark_discovery as discovery
import benchmark_extended as extended
import benchmark_viewer
import benchmark_evidence as evidence
import benchmark_recovery_platforms as series


def coordinates():
    tools = {'xff': {'path': 'xff'}, 'find': {}, 'rg': {}, 'fzf': {}}
    core = {(name, reference, shape, files, cpus)
            for name, _, participants in campaign.compare.scenarios(Path('.'), [], tools) if 'xff' in participants
            for reference in participants if reference != 'xff'
            for shape in ('broad', 'deep') for files in campaign.FILE_COUNTS for cpus in (1, 3)}
    references = dict(zip(extended.TASKS, ('find', 'find', 'find', 'rg', 'tar'), strict=True))
    dense = {('extended / ' + case.name, references[case.name], case.shape, case.files, case.cpus)
             for case in extended.cases(extended.DENSE_RECIPE)}
    return {'core': core, 'extended': dense}


def complete(rows, expected):
    seen = Counter()
    for row in rows:
        if not all(type(row.get(key)) in (int, float) and math.isfinite(row[key]) and row[key] > 0
                   for key in ('xff_seconds', 'reference_seconds', 'xff_over_reference')):
            continue
        if not math.isclose(row['xff_seconds'] / row['reference_seconds'], row['xff_over_reference']):
            continue
        seen[tuple(row[key] for key in ('task', 'reference', 'dataset', 'files', 'cpus'))] += 1
    return {suite for suite, grid in expected.items() if all(seen[cell] == 1 for cell in grid)}


def read_series(path, navigation, platform, expected):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError('invalid benchmark SQLite database')
        typed = db.execute('PRAGMA user_version').fetchone()[0] in (benchmark_viewer.SCHEMA, *evidence.TYPED_SCHEMAS)
        db.row_factory = sqlite3.Row
        for entry in navigation:
            key = (entry['record_id'],)
            if typed:
                row = db.execute('SELECT id, revision AS [commit], source, platform, database_id AS [database], '
                                 'report_hash AS record_id, local, extended, platform_name '
                                 'FROM report WHERE report_hash=?', key).fetchone()
            else:
                row = db.execute('SELECT catalog,model FROM reports WHERE id=?', key).fetchone()
            if not row:
                raise ValueError('viewer selection references an absent SQLite report')
            if typed:
                catalog = dict(entry, **dict(row))
                cursor = db.execute('SELECT * FROM comparison WHERE report_id=?', (row['id'],))
                rows = (dict(values) for values in cursor)
            else:
                catalog = json.loads(row['catalog'])
                rows = json.loads(row['model'])['rows']
            if (any(catalog[k] != entry[k] for k in ('commit', 'source', 'platform', 'database', 'record_id'))
                    or catalog.get('local') or catalog['platform'] != platform + ' / ' + series.RUNNERS[platform][1]):
                raise ValueError('viewer selection does not match the published series')
            yield catalog, complete(rows, expected)


def read(platforms, *, history=None, url=None, cache=None):
    """Check the deployed generation, or a supplied snapshot, without expanding any report files."""
    expected = coordinates()
    with tempfile.TemporaryDirectory(prefix='xff-viewer-coverage-') as temporary:
        root = Path(temporary)
        if history is None:
            manifest = discovery.read_url(url, 32 * 1024 * 1024)
            (root / storage.MANIFEST).write_text(json.dumps(manifest))
        source = history or root
        manifest = storage.read_manifest(source, allow_viewer=True)
        if not manifest:
            raise ValueError('missing benchmark database manifest')
        for platform in platforms:
            label = 'CI / ' + platform + ' / ' + series.RUNNERS[platform][1]
            matches = [item for item in manifest['series'] if item['label'] == label]
            if len(matches) != 1:
                raise ValueError('expected exactly one benchmark database for ' + label)
            item = matches[0]
            if history is None:
                discovery.download_series(root, item, url, cache)
            path = root / 'viewer.sqlite'
            storage.unpack(source, item, path)
            navigation = [entry for entry in manifest['catalog']
                          if entry['database'] == item['id'] and entry['source'] == 'merged']
            if not navigation:
                raise ValueError('empty merged history for ' + label)
            yield from read_series(path, navigation, platform, expected)
