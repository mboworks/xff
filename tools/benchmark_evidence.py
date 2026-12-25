# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Relational observations with byte-exact export of the original inputs."""

from functools import lru_cache
from itertools import zip_longest
import hashlib
import json
import re


SCHEMA = 3

# An observation can be shared by a preview artifact and its retained wrapper.
# Keep the input identity separate from the sample sets it references. Numeric
# columns with no affinity preserve the distinction between 0, 0.0 and -0.0.
_TABLES = """
    PRAGMA page_size=16384;
    CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY,document TEXT) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS paths(source TEXT,path TEXT,document TEXT,
        PRIMARY KEY(source,path,document)) WITHOUT ROWID;
    CREATE TABLE documents(
        id TEXT PRIMARY KEY, original_bytes INTEGER NOT NULL, root INTEGER NOT NULL REFERENCES section,
        style TEXT NOT NULL, ascii_only INTEGER NOT NULL, ending TEXT NOT NULL
    ) WITHOUT ROWID;
    CREATE TABLE whitespace(
        document TEXT, start INTEGER, stop INTEGER NOT NULL, spacing TEXT NOT NULL,
        PRIMARY KEY(document,start)
    ) WITHOUT ROWID;
    CREATE TABLE section(id INTEGER PRIMARY KEY, role TEXT NOT NULL, sha256 TEXT, UNIQUE(role,sha256));
    CREATE TABLE document_section(
        document TEXT REFERENCES documents, section_id INTEGER REFERENCES section, PRIMARY KEY(document,section_id)
    ) WITHOUT ROWID;
    CREATE TABLE attribute(
        section_id INTEGER REFERENCES section, position INTEGER, field TEXT, kind TEXT NOT NULL, value,
        PRIMARY KEY(section_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE coordinate(
        id INTEGER PRIMARY KEY, dataset TEXT, task TEXT, cpus INTEGER, files INTEGER, reference TEXT,
        UNIQUE(dataset,task,cpus,files,reference)
    );
    CREATE TABLE invocation(id INTEGER PRIMARY KEY REFERENCES section, cwd TEXT, stdin TEXT);
    CREATE TABLE output(id INTEGER PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL);
    CREATE TABLE argument(
        pipeline_id INTEGER REFERENCES section, stage INTEGER, position INTEGER, argument TEXT NOT NULL,
        PRIMARY KEY(pipeline_id,stage,position)
    ) WITHOUT ROWID;
    CREATE TABLE trial(
        section_id INTEGER, position INTEGER, dataset TEXT, task TEXT, cpus INTEGER, files INTEGER,
        tool TEXT, invocation_id INTEGER REFERENCES invocation, pipeline_id INTEGER REFERENCES section,
        role TEXT, parent_trial INTEGER,
        PRIMARY KEY(section_id,position), FOREIGN KEY(section_id) REFERENCES section,
        FOREIGN KEY(section_id,parent_trial) REFERENCES trial(section_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE recorded_result(
        section_id INTEGER, position INTEGER, layout INTEGER NOT NULL, cell INTEGER NOT NULL REFERENCES coordinate,
        xff_seconds, reference_seconds, xff_over_reference, difference_seconds, difference_percent,
        main_ratio, normalized_change_percent, PRIMARY KEY(section_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE recorded_baseline(
        section_id INTEGER, position INTEGER, layout INTEGER NOT NULL, cell INTEGER NOT NULL REFERENCES coordinate,
        status TEXT, factor, reference_mean_seconds, xff_seconds, window_id INTEGER REFERENCES section, reason TEXT,
        PRIMARY KEY(section_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE record_field(
        layout INTEGER, position INTEGER, name TEXT NOT NULL, PRIMARY KEY(layout,position)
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
    CREATE VIEW observation AS
        SELECT d.document, coalesce(t.role,b.role) AS role, t.dataset, t.task, t.cpus, t.files,
               coalesce(t.tool,s.label) AS tool, t.invocation_id, t.pipeline_id, t.parent_trial,
               o.sha256 AS stdout_sha256, s.*
          FROM document_section d JOIN trial t USING(section_id)
          JOIN section b ON b.id=t.section_id
          JOIN sample s ON s.section_id=t.section_id AND s.trial_id=t.position LEFT JOIN output o ON o.id=s.output_id;
"""

_AXES = ('dataset', 'task', 'cpus', 'files', 'reference')
_RESULT = ('xff_seconds', 'reference_seconds', 'xff_over_reference', 'difference_seconds',
           'difference_percent', 'main_ratio', 'normalized_change_percent')
_BASELINE = ('status', 'factor', 'reference_mean_seconds', 'xff_seconds', 'window', 'reason')
_SAMPLE = ('elapsed_seconds', 'first_stdout_seconds', 'user_cpu_seconds', 'system_cpu_seconds',
           'peak_child_rss_bytes', 'sum_child_peak_rss_bytes', 'stdout_bytes', 'stderr_bytes',
           'round', 'shard_index', 'phase', 'label', 'utc', 'stdout_sha256', 'validated_records',
           'stderr', 'exit_code', 'child_rss_bytes', 'repetition')
_KNOWN = frozenset(_SAMPLE).union(('exit_codes', 'child_peak_rss_bytes'))
_RESULT_KEYS = frozenset(_AXES + _RESULT)
_BASELINE_KEYS = frozenset(_BASELINE)
_COLUMNS = {name: i for i, name in enumerate(_SAMPLE)}
_CODE, _RSS, _OUTPUT = (_COLUMNS[key] for key in ('exit_code', 'child_rss_bytes', 'stdout_sha256'))
_STYLES = {'pretty': {'indent': 2}, 'regular': {}, 'compact': {'separators': (',', ':')}}
_TOKENS = re.compile(rb'"(?:[^"\\]|\\.)*"|[^\s"\[\]{},:]+|[\[\]{},:]')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def render(value, style, ascii_only):
    return json.dumps(value, ensure_ascii=ascii_only, allow_nan=False, **_STYLES[style]).encode()


def formatting(data, value):
    """Retain only whitespace differences, never tokens or a serialized fallback."""
    original = data.rstrip(b' \t\r\n')
    ending = data[len(original):].decode('ascii')
    ascii_only = data.isascii()
    style = 'pretty' if b'\n' in original[:180] else 'regular' if b'": ' in original[:180] else 'compact'
    standard = render(value, style, ascii_only)
    gaps = []
    if original != standard:
        a = b = 0
        for left, right in zip(_TOKENS.finditer(standard), _TOKENS.finditer(original), strict=True):
            if left.group() != right.group():
                raise ValueError('benchmark input cannot be reproduced exactly')
            gap = original[b:right.start()]
            if standard[a:left.start()] != gap:
                gaps.append((a, left.start(), gap.decode('ascii')))
            a, b = left.end(), right.end()
    return style, ascii_only, ending, gaps


def initialize(db):
    # executescript would commit a pending offline checkpoint upgrade.
    for statement in _TABLES.split(';'):
        if statement.strip():
            db.execute(statement)
    db.execute(f'PRAGMA user_version={SCHEMA}')


def layouts(db):
    result = {}
    for layout, name in db.execute('SELECT layout,name FROM record_field ORDER BY layout,position'):
        result.setdefault(layout, []).append(name)
    return {k: tuple(v) for k, v in result.items()}


def coordinates(item):
    return (item.get('dataset', item.get('shape')), item.get('name', item.get('scenario')),
            item.get('cpus'), item.get('files'))


class Writer:
    """Write each source atomically in the caller's transaction."""

    def __init__(self, db):
        self.db = db
        self.shapes = {v: k for k, v in layouts(db).items()}
        self.labels = {}
        self.sections = {}
        self.outputs = {}

    def add(self, data, sha=None):
        sha = sha or digest(data)
        if self.db.execute('SELECT 1 FROM documents WHERE id=?', (sha,)).fetchone():
            return False
        value = json.loads(data)
        style, ascii_only, ending, gaps = formatting(data, value)
        self.blocks = set()
        root = self.section('root', value)
        self.db.execute('INSERT INTO documents VALUES(?,?,?,?,?,?)',
                        (sha, len(data), root, style, ascii_only, ending))
        self.db.executemany('INSERT INTO whitespace VALUES(?,?,?,?)', ((sha, *g) for g in gaps))
        self.db.executemany('INSERT INTO document_section VALUES(?,?)',
                            ((sha, block) for block in sorted(self.blocks)))
        return True

    def section(self, role, value):
        fingerprint = None
        if role != 'root':
            fingerprint = digest(render(value, 'compact', True))
            key = role, fingerprint
            if key not in self.sections:
                old = self.db.execute('SELECT id FROM section WHERE role=? AND sha256=?', key).fetchone()
                if old:
                    self.sections[key] = old[0]
            if key in self.sections:
                return self.sections[key]
        block = self.db.execute('INSERT INTO section VALUES(NULL,?,?)', (role, fingerprint)).lastrowid
        if fingerprint:
            self.sections[role, fingerprint] = block
        if role == 'invocation':
            self.db.execute('INSERT INTO invocation VALUES(?,?,?)', (block, value.get('cwd'), value.get('stdin')))
        if role == 'pipeline':
            self.db.executemany('INSERT INTO argument VALUES(?,?,?,?)', (
                (block, i, j, arg) for i, command in enumerate(value) for j, arg in enumerate(command)))
            return block
        Section(self, block).store(value)
        return block

    def coordinate(self, axes):
        if axes not in self.labels:
            self.db.execute('INSERT OR IGNORE INTO coordinate VALUES(NULL,?,?,?,?,?)', axes)
            self.labels[axes] = self.db.execute(
                'SELECT id FROM coordinate WHERE dataset=? AND task=? AND cpus=? AND files=? AND reference=?',
                axes).fetchone()[0]
        return self.labels[axes]

    def output(self, sha):
        if sha not in self.outputs:
            self.db.execute('INSERT OR IGNORE INTO output VALUES(NULL,?)', (sha,))
            self.outputs[sha] = self.db.execute('SELECT id FROM output WHERE sha256=?', (sha,)).fetchone()[0]
        return self.outputs[sha]

    def layout(self, names):
        if names not in self.shapes:
            number = len(self.shapes) + 1
            self.shapes[names] = number
            self.db.executemany('INSERT INTO record_field VALUES(?,?,?)',
                                ((number, i, key) for i, key in enumerate(names)))
        return self.shapes[names]


class Section:
    """Batch the rows of one document, measurement set or shared descriptor."""

    def __init__(self, writer, block):
        self.writer, self.block = writer, block
        self.attributes, self.trials, self.samples, self.children = [], [], [], []
        self.results, self.baselines = [], []

    def store(self, value):
        self.visit(None, value)
        db = self.writer.db
        db.executemany('INSERT INTO attribute VALUES(?,?,?,?,?)', self.attributes)
        db.executemany('INSERT INTO trial VALUES(?,?,?,?,?,?,?,?,?,?,?)', self.trials)
        db.executemany('INSERT INTO sample VALUES(' + ','.join('?' * (4 + len(_SAMPLE))) + ')', self.samples)
        db.executemany('INSERT INTO pipeline_child VALUES(?,?,?,?,?,?)', self.children)
        db.executemany('INSERT INTO recorded_result VALUES(?,?,?,?,?,?,?,?,?,?,?)', self.results)
        db.executemany('INSERT INTO recorded_baseline VALUES(?,?,?,?,?,?,?,?,?,?)', self.baselines)

    def attribute(self, field, kind, value):
        self.attributes.append((self.block, len(self.attributes), field, kind, value))

    def visit(self, field, value, case=None, tool=None):
        # Only the ancillary, open-ended parts (proofs, contracts, environment,
        # etc.) use ordered attributes. Frequent descriptors are shared across
        # revisions. A slot in a descriptor retains its original field position.
        if isinstance(value, list):
            if field in ('tasks', 'rows', 'controls') and value:
                block = self.writer.section(field, value)
                self.writer.blocks.add(block)
                self.attribute(field, 'set', block)
            elif value and field in ('samples', 'measurements') and all(
                    isinstance(item, dict) and 'elapsed_seconds' in item for item in value):
                if field == 'samples':
                    self.trial(field, value, case or value[0], tool)
                else:
                    # One resource report spans multiple workloads and shapes.
                    # Each row carries its own coordinates and repetition.
                    self.attribute(field, 'list', len(value))
                    fixture = case or {}
                    for item in value:
                        axes = dict(item, files=item.get('files', fixture.get('files_per_root')),
                                    cpus=item.get('cpus', fixture.get('jobs')))
                        self.trial(None, [item], axes, tool, single=True, role=field)
            elif field == 'relative_results' and value and all(
                    isinstance(item, dict) and item.keys() == _RESULT_KEYS for item in value):
                self.attribute(field, 'results', len(value))
                for item in value:
                    cell = self.writer.coordinate(tuple(item[k] for k in _AXES))
                    self.results.append((self.block, len(self.results), self.writer.layout(tuple(item)),
                                         cell, *(item[k] for k in _RESULT)))
            elif value and field == 'window':
                self.attribute(field, 'shared', self.writer.section('window', value))
            else:
                self.attribute(field, 'list', len(value))
                for item in value:
                    self.visit(None, item, case, tool)
        elif isinstance(value, dict):
            if 'participants' in value and isinstance(value['participants'], dict):
                profile = self.writer.section('task', dict(value, participants=None))
                self.attribute(field, 'task', profile)
                self.visit('participants', value['participants'], value)
            elif 'pipeline' in value and value.get('samples') and all(
                    isinstance(item, dict) and 'elapsed_seconds' in item for item in value['samples']):
                command = self.writer.section('invocation', dict(value, pipeline=None, samples=None))
                pipeline = self.writer.section('pipeline', value['pipeline'])
                self.attribute(field, 'invocation', command)
                self.attribute('pipeline', 'pipeline', pipeline)
                self.trial('samples', value['samples'], case or {}, field, command, pipeline)
            elif field in ('anchor', 'revision', 'environment', 'resource_launcher') and value:
                self.attribute(field, 'shared', self.writer.section(field, value))
            elif field is None and 'elapsed_seconds' in value and 'round' in value:
                self.trial(field, [value], case or {}, tool, single=True)
            else:
                self.attribute(field, 'map', len(value))
                for name, child in value.items():
                    if name.startswith('["') and isinstance(child, dict) and 'status' in child:
                        axes = json.loads(name)
                        if len(axes) == 5 and json.dumps(axes) == name and child.keys() <= _BASELINE_KEYS:
                            window = child.get('window')
                            if window is not None:
                                window = self.writer.section('window', window)
                            self.baselines.append((self.block, len(self.baselines), self.writer.layout(tuple(child)),
                                                   self.writer.coordinate(tuple(axes)), child['status'],
                                                   child.get('factor'), child.get('reference_mean_seconds'),
                                                   child.get('xff_seconds'), window, child.get('reason')))
                            self.attribute(None, 'baseline', len(self.baselines) - 1)
                            continue
                    context = value.get('fixture') if name == 'measurements' else value.get('case') or case
                    self.visit(name, child, context, name if field == 'samples' else tool)
        elif field == 'build_identity' and isinstance(value, str) and value.startswith('{'):
            # Historical collectors embedded a sorted file -> hash mapping
            # inside a contract string. Share the parsed configuration too.
            build = json.loads(value)
            for style in _STYLES:
                if render(build, style, True).decode() == value:
                    self.attribute(field, 'build-' + style, self.writer.section('build', build))
                    break
            else:
                raise ValueError('unsupported build identity format')
        elif isinstance(value, bool):
            self.attribute(field, 'bool', int(value))
        elif isinstance(value, int) and not -(1 << 63) <= value < (1 << 63):
            self.attribute(field, 'integer', str(value))
        else:
            self.attribute(field, 'value', value)

    def trial(self, field, values, case, tool, command=None, pipeline=None, *, single=False,
              role=None, parent=None):
        trial = len(self.trials)
        self.attribute(field, 'event' if single else 'samples', trial)
        self.writer.blocks.add(self.block)
        self.trials.append((self.block, trial, *coordinates(case), tool, command, pipeline, role, parent))
        for i, sample in enumerate(values):
            names = tuple(sample)
            layout = self.writer.layout(names)
            codes = sample.get('exit_codes', ())
            rss = sample.get('child_peak_rss_bytes', ())
            if len(rss) > 1 or len(codes) > 1:
                for j, (code, peak) in enumerate(zip_longest(codes[1:], rss[1:]), 1):
                    self.children.append((self.block, trial, i, j, code, peak))
            row = [sample.get(k) for k in _SAMPLE]
            if sample.get('stdout_sha256') is not None:
                row[_OUTPUT] = self.writer.output(sample['stdout_sha256'])
            if codes:
                row[_CODE] = codes[0]
            if rss:
                row[_RSS] = rss[0]
            self.samples.append((self.block, trial, i, layout, *row))
            for name in names:
                if (name == 'logical_read_run' and isinstance(sample[name], dict)
                        and 'elapsed_seconds' in sample[name]):
                    # The logical VFS counter runs a separate executable. Link
                    # it to the timed trial without pooling their durations.
                    self.trial(name, [sample[name]], case, tool, single=True, role=name, parent=trial)
                elif name not in _KNOWN:
                    self.visit(name, sample[name])


class Reader:
    """Reconstruct a requested input and verify its original size and SHA-256."""

    def __init__(self, db, decompress):
        self.db, self.decompress = db, decompress
        version, = db.execute('PRAGMA user_version').fetchone()
        if version not in (0, SCHEMA):
            raise ValueError('unsupported benchmark evidence version')
        self.legacy = version == 0
        if not self.legacy:
            self.shapes = layouts(db)
            self.shared = lru_cache(maxsize=8192)(self.section)
            self.commands = lru_cache(maxsize=8192)(self.pipeline)
            self.outputs = lru_cache(maxsize=8192)(self.output)
            self.coordinates = {key: axes for key, *axes in db.execute('SELECT * FROM coordinate')}

    def read(self, sha):
        columns = 'original_bytes,payload' if self.legacy else 'original_bytes,root,style,ascii_only,ending'
        document = self.db.execute(f'SELECT {columns} FROM documents WHERE id=?', (sha,)).fetchone()
        if document is None:
            raise ValueError('missing benchmark document: ' + sha)
        if self.legacy:
            size, packed = document
            data = self.decompress(packed, size)
        else:
            size, root, style, ascii_only, ending = document
            if ending.strip(' \t\r\n'):
                raise ValueError('invalid benchmark input whitespace')
            data = render(self.section(root), style, ascii_only)
            before = 0
            parts = []
            for start, stop, spacing in self.db.execute(
                    'SELECT start,stop,spacing FROM whitespace WHERE document=? ORDER BY start', (sha,)):
                if (not before <= start <= stop <= len(data) or spacing.strip(' \t\r\n')
                        or data[start:stop].strip(b' \t\r\n')):
                    raise ValueError('invalid benchmark input whitespace')
                parts.extend((data[before:start], spacing.encode()))
                before = stop
            parts.extend((data[before:], ending.encode()))
            data = b''.join(parts)
        if len(data) != size or digest(data) != sha:
            raise ValueError('benchmark document checksum changed: ' + sha)
        return data

    def pipeline(self, block):
        stages = {}
        for stage, argument in self.db.execute(
                'SELECT stage,argument FROM argument WHERE pipeline_id=? ORDER BY stage,position', (block,)):
            stages.setdefault(stage, []).append(argument)
        return list(stages.values())

    def output(self, key):
        return self.db.execute('SELECT sha256 FROM output WHERE id=?', (key,)).fetchone()[0]

    def section(self, block):
        attributes = self.db.execute('SELECT field,kind,value FROM attribute WHERE section_id=? ORDER BY position',
                                     (block,))
        samples = {}
        children = {}
        for trial, ordinal, code, rss in self.db.execute(
                'SELECT trial_id,sample_id,exit_code,rss_bytes FROM pipeline_child WHERE section_id=? '
                'ORDER BY trial_id,sample_id,position', (block,)):
            children.setdefault((trial, ordinal), []).append((code, rss))
        for row in self.db.execute('SELECT * FROM sample WHERE section_id=? ORDER BY trial_id,position', (block,)):
            samples.setdefault(row[1], []).append(row)

        results = self.db.execute('SELECT * FROM recorded_result WHERE section_id=? ORDER BY position', (block,))
        baselines = self.db.execute('SELECT * FROM recorded_baseline WHERE section_id=? ORDER BY position', (block,))

        def read():
            field, kind, value = next(attributes)
            if kind == 'map':
                value = dict(read() for _ in range(value))
            elif kind == 'list':
                value = [read()[1] for _ in range(value)]
            elif kind == 'bool':
                value = bool(value)
            elif kind == 'integer':
                value = int(value)
            elif kind == 'set':
                value = self.section(value)
            elif kind.startswith('build-'):
                value = render(self.shared(value), kind.removeprefix('build-'), True).decode()
            elif kind == 'shared':
                value = self.shared(value)
            elif kind == 'results':
                rows = []
                for _ in range(value):
                    _, _, layout, cell, *metrics = next(results)
                    data = dict(zip(_AXES + _RESULT, self.coordinates[cell] + metrics, strict=True))
                    rows.append({name: data[name] for name in self.shapes[layout]})
                value = rows
            elif kind == 'baseline':
                _, _, layout, cell, *values = next(baselines)
                field = json.dumps(self.coordinates[cell])
                data = dict(zip(_BASELINE, values, strict=True))
                if data['window'] is not None:
                    data['window'] = self.shared(data['window'])
                value = {name: data[name] for name in self.shapes[layout]}
            elif kind == 'pipeline':
                value = self.commands(value)
            elif kind in ('task', 'invocation'):
                value = dict(self.shared(value))
                for _ in range(2 if kind == 'invocation' else 1):
                    name, child = read()
                    value[name] = child
            elif kind in ('samples', 'event'):
                observations = []
                for row in samples.pop(value):
                    observation = {}
                    for name in self.shapes[row[3]]:
                        if name in ('exit_codes', 'child_peak_rss_bytes'):
                            column = 0 if name == 'exit_codes' else 1
                            first = row[4 + (_CODE if column == 0 else _RSS)]
                            values = [first] if first is not None else []
                            if rest := children.get((value, row[2])):
                                values.extend(pair[column] for pair in rest if pair[column] is not None)
                            observation[name] = values
                        elif name == 'stdout_sha256' and row[4 + _OUTPUT] is not None:
                            observation[name] = self.outputs(row[4 + _OUTPUT])
                        elif name in _COLUMNS:
                            observation[name] = row[4 + _COLUMNS[name]]
                        else:
                            observation[name] = read()[1]
                    observations.append(observation)
                value = observations[0] if kind == 'event' else observations
            elif kind != 'value':
                raise ValueError('unknown benchmark attribute type')
            return field, value

        result = read()[1]
        if next(attributes, None) or samples or next(results, None) or next(baselines, None):
            raise ValueError('unassociated benchmark evidence')
        return result
