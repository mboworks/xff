# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Lossless SQLite storage for ordered benchmark attributes and raw samples."""

from datetime import datetime, timedelta, timezone
from itertools import groupby
import struct


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MICROSECOND = timedelta(microseconds=1)
_DIAGNOSTICS = frozenset(('meminfo', 'cpu_stat', 'cpu', 'memory', 'io', 'vm_stat', 'memory_pressure'))
_BLOCK_BYTES = 4 * 1024 * 1024
# Attribute position and exact UTF-8 length. A block never spans evidence sections.
_HEADER = struct.Struct('<II')


def timestamp(value):
    """Encode only the exact spelling emitted by datetime.now(timezone.utc).isoformat()."""
    if not isinstance(value, str):
        raise ValueError('expected a benchmark UTC timestamp string')
    if len(value) not in (25, 32) or not value.endswith('+00:00'):
        return value
    try:
        instant = datetime.fromisoformat(value)
    except ValueError:
        return value
    if instant.isoformat() != value:
        return value
    return (instant - _EPOCH) // _MICROSECOND


def _utc(column):
    # Pass only whole seconds to SQLite's date functions. Integer division
    # truncates towards zero, so negative fractional seconds need a correction.
    return f"""strftime('%Y-%m-%dT%H:%M:%S',
                        {column}/1000000 - ({column}%1000000 < 0), 'unixepoch') ||
               CASE WHEN {column}%1000000 = 0 THEN ''
                    ELSE printf('.%06d', ({column}%1000000 + 1000000)%1000000) END || '+00:00'"""


_SAMPLE_START = """section_id,trial_id,position,layout,
    elapsed_seconds,first_stdout_seconds,user_cpu_seconds,system_cpu_seconds,
    peak_child_rss_bytes,sum_child_peak_rss_bytes,stdout_bytes,stderr_bytes,round,shard_index"""
_SAMPLE_END = """output_id,validated_records,stderr,exit_code,child_rss_bytes,repetition"""
_ATTRIBUTE_VALUE = """CASE WHEN a.text_id IS NULL THEN a.value
                           ELSE (SELECT value FROM attribute_text WHERE id=a.text_id) END"""

# Keep the measurement columns without affinity, including the timestamp
# fallback. The sample and attribute views preserve the original SQL interface.
_TABLES = f"""
    CREATE TABLE attribute_tag(id INTEGER PRIMARY KEY, field TEXT, kind TEXT NOT NULL, UNIQUE(field,kind));
    CREATE TABLE attribute_text(id INTEGER PRIMARY KEY, value TEXT NOT NULL UNIQUE);
    CREATE TABLE attribute_data(
        section_id INTEGER REFERENCES section, position INTEGER, tag INTEGER NOT NULL REFERENCES attribute_tag,
        value, text_id INTEGER REFERENCES attribute_text, CHECK(text_id IS NULL OR value IS NULL),
        PRIMARY KEY(section_id,position)
    ) WITHOUT ROWID;
    CREATE TABLE diagnostic_block(
        section_id INTEGER NOT NULL, position INTEGER NOT NULL, frame BLOB NOT NULL, PRIMARY KEY(section_id,position),
        FOREIGN KEY(section_id,position) REFERENCES attribute_data(section_id,position)
    );
    CREATE VIEW attribute AS
        SELECT a.section_id, a.position, t.field, CASE t.kind WHEN 'utc_us' THEN 'value' ELSE t.kind END AS kind,
               CASE WHEN t.kind='utc_us' THEN {_utc('a.value')} ELSE {_ATTRIBUTE_VALUE} END AS value
          FROM attribute_data a JOIN attribute_tag t ON a.tag=t.id;
    CREATE TABLE sample_name(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
    CREATE TABLE sample_data(
        section_id INTEGER, trial_id INTEGER, position INTEGER, layout INTEGER NOT NULL,
        elapsed_seconds, first_stdout_seconds, user_cpu_seconds, system_cpu_seconds,
        peak_child_rss_bytes, sum_child_peak_rss_bytes, stdout_bytes, stderr_bytes,
        round, shard_index, phase_id INTEGER REFERENCES sample_name, label_id INTEGER REFERENCES sample_name,
        utc, output_id INTEGER REFERENCES output, validated_records,
        stderr TEXT, exit_code, child_rss_bytes, repetition, PRIMARY KEY(section_id,trial_id,position),
        FOREIGN KEY(section_id,trial_id) REFERENCES trial(section_id,position)
    ) WITHOUT ROWID;
    CREATE VIEW sample AS
        SELECT {_SAMPLE_START}, p.name AS phase, l.name AS label,
               CASE typeof(utc) WHEN 'integer' THEN {_utc('utc')} ELSE utc END AS utc,
               {_SAMPLE_END}
          FROM sample_data LEFT JOIN sample_name p ON p.id=phase_id LEFT JOIN sample_name l ON l.id=label_id;
    CREATE TABLE pipeline_child(
        section_id INTEGER, trial_id INTEGER, sample_id INTEGER, position INTEGER,
        exit_code INTEGER, rss_bytes INTEGER, PRIMARY KEY(section_id,trial_id,sample_id,position),
        FOREIGN KEY(section_id,trial_id,sample_id) REFERENCES sample_data(section_id,trial_id,position)
    ) WITHOUT ROWID;
    CREATE VIEW observation AS
        SELECT d.document, coalesce(t.role,b.role) AS role, t.dataset, t.task, t.cpus, t.files,
               coalesce(t.tool,s.label) AS tool, t.invocation_id, t.pipeline_id, t.parent_trial,
               o.sha256 AS stdout_sha256, s.*
          FROM document_section d JOIN trial t USING(section_id)
          JOIN section b ON b.id=t.section_id
          JOIN sample s ON s.section_id=t.section_id AND s.trial_id=t.position LEFT JOIN output o ON o.id=s.output_id;
"""


def initialize(db):
    # executescript would commit the transaction holding an offline checkpoint.
    for statement in _TABLES.split(';'):
        if statement.strip():
            db.execute(statement)


class Writer:
    def __init__(self, db):
        self.db = db
        self.tags = {}
        self.names = {}
        self.compressor = None

    def sample_name(self, value):
        if value is None:
            return None
        if value not in self.names:
            self.db.execute('INSERT OR IGNORE INTO sample_name(name) VALUES(?)', (value,))
            self.names[value], = self.db.execute('SELECT id FROM sample_name WHERE name=?', (value,)).fetchone()
        return self.names[value]

    def tag(self, field, kind):
        key = field, kind
        if key not in self.tags:
            # A list item has a NULL field. UNIQUE alone cannot deduplicate it.
            row = self.db.execute('SELECT id FROM attribute_tag WHERE field IS ? AND kind=?', key).fetchone()
            self.tags[key] = row[0] if row else self.db.execute(
                'INSERT INTO attribute_tag(field,kind) VALUES(?,?)', key).lastrowid
        return self.tags[key]

    def _block(self, section, data):
        if self.compressor is None:
            import zstandard
            self.compressor = zstandard.ZstdCompressor(level=9, write_checksum=True)
        first, _ = _HEADER.unpack_from(data)
        self.db.execute('INSERT INTO diagnostic_block VALUES(?,?,?)',
                        (section, first, self.compressor.compress(data)))

    def _attributes(self, section, role, rows):
        diagnostics = role in ('rows', 'controls')
        data = bytearray()
        for position, field, kind, value in rows:
            if kind == 'value' and isinstance(value, str):
                if diagnostics and field in _DIAGNOSTICS and len(value) <= _BLOCK_BYTES:
                    raw = value.encode()
                    size = _HEADER.size + len(raw)
                    # An unusually large individual reading can stay inline.
                    if size <= _BLOCK_BYTES:
                        if len(data) + size > _BLOCK_BYTES:
                            self._block(section, data)
                            data.clear()
                        data.extend(_HEADER.pack(position, len(raw)))
                        data.extend(raw)
                        kind, value = 'diagnostic', None
                elif field == 'utc':
                    value = timestamp(value)
                    if isinstance(value, int):
                        kind = 'utc_us'
            yield section, position, self.tag(field, kind), value
        if data:
            self._block(section, data)

    def attributes(self, section, role, rows):
        self.db.executemany('INSERT INTO attribute_data(section_id,position,tag,value) VALUES(?,?,?,?)',
                            self._attributes(section, role, rows))


def share_text(db):
    """Deduplicate across sections at pack time, outside timed collection."""
    # Pay for a dictionary entry and its index only for recurring strings.
    # Existing IDs remain stable when an incremental publication adds rows.
    db.execute("""
        INSERT OR IGNORE INTO attribute_text(value)
        SELECT value FROM attribute_data WHERE typeof(value)='text' AND length(CAST(value AS BLOB))>=6
        GROUP BY value HAVING count(*)>=3 ORDER BY count(*) DESC,value
    """)
    db.execute("""
        UPDATE attribute_data AS a SET text_id=(SELECT id FROM attribute_text WHERE value=a.value), value=NULL
         WHERE typeof(value)='text' AND value IN (SELECT value FROM attribute_text)
    """)


def upgrade(db):
    """Convert only the schema 3 columns in the caller's working transaction."""
    if not db.in_transaction:
        raise ValueError('benchmark storage upgrade requires a transaction')
    db.execute('DROP VIEW observation')
    for name in ('attribute', 'sample', 'pipeline_child'):
        db.execute(f'ALTER TABLE {name} RENAME TO previous_{name}')
    initialize(db)
    # SQLite stores 0 and 1 without payload bytes. Give the most common
    # names those IDs once, then append new names without renumbering.
    db.execute("""
        INSERT INTO sample_name(id,name)
        SELECT row_number() OVER (ORDER BY count(*) DESC,name)-1, name FROM (
            SELECT phase AS name FROM previous_sample WHERE phase IS NOT NULL
            UNION ALL SELECT label FROM previous_sample WHERE label IS NOT NULL
        ) GROUP BY name
    """)
    db.create_function('benchmark_timestamp', 1, timestamp, deterministic=True)
    try:
        db.execute(f"""INSERT INTO sample_data
                       SELECT {_SAMPLE_START},
                              (SELECT id FROM sample_name WHERE name=phase),
                              (SELECT id FROM sample_name WHERE name=label),
                              CASE WHEN utc IS NOT NULL THEN benchmark_timestamp(utc) END, {_SAMPLE_END}
                         FROM previous_sample""")
    finally:
        db.create_function('benchmark_timestamp', 1, None)
    db.execute('INSERT INTO pipeline_child SELECT * FROM previous_pipeline_child')
    db.execute('DROP TABLE previous_pipeline_child')
    db.execute('DROP TABLE previous_sample')
    db.execute("""
        INSERT INTO attribute_tag(id,field,kind)
        SELECT row_number() OVER (ORDER BY count(*) DESC,field,kind)-1, field, kind
          FROM previous_attribute GROUP BY field,kind
    """)
    writer = Writer(db)
    roles = dict(db.execute('SELECT id,role FROM section'))
    rows = db.execute('SELECT section_id,position,field,kind,value FROM previous_attribute ORDER BY section_id,position')
    for section, entries in groupby(rows, lambda row: row[0]):
        writer.attributes(section, roles[section], (row[1:] for row in entries))
    db.execute('DROP TABLE previous_attribute')


def _readings(db, section):
    import zstandard

    decoder = zstandard.ZstdDecompressor()
    for first, frame in db.execute('SELECT position,frame FROM diagnostic_block WHERE section_id=? ORDER BY position',
                                   (section,)):
        if not isinstance(frame, bytes):
            raise ValueError('expected binary benchmark diagnostic block')
        try:
            params = zstandard.get_frame_parameters(frame)
            if not _HEADER.size <= params.content_size <= _BLOCK_BYTES:
                raise ValueError('invalid benchmark diagnostic block size')
            if not params.has_checksum:
                raise ValueError('missing benchmark diagnostic checksum')
            data = decoder.decompress(frame, allow_extra_data=False)
        except zstandard.ZstdError as error:
            raise ValueError('corrupt benchmark diagnostic block') from error
        offset = 0
        while offset < len(data):
            if len(data) - offset < _HEADER.size:
                raise ValueError('truncated benchmark diagnostic header')
            position, size = _HEADER.unpack_from(data, offset)
            if not offset and position != first:
                raise ValueError('misplaced benchmark diagnostic block')
            offset += _HEADER.size
            if size > len(data) - offset:
                raise ValueError('truncated benchmark diagnostic text')
            try:
                text = data[offset:offset + size].decode()
            except UnicodeDecodeError as error:
                raise ValueError('invalid UTF-8 in benchmark diagnostic block') from error
            yield position, text
            offset += size


class Reader:
    """Reuse the small field dictionary during verification of millions of attributes."""

    def __init__(self, db):
        self.db = db
        self.tags = {key: (field, kind) for key, field, kind in db.execute('SELECT id,field,kind FROM attribute_tag')}
        self.diagnostics = {row[0] for row in db.execute('SELECT DISTINCT section_id FROM diagnostic_block')}

    def attributes(self, section):
        readings = _readings(self.db, section) if section in self.diagnostics else iter(())
        attributes = self.db.execute(f"""SELECT position,tag,{_ATTRIBUTE_VALUE}
                                         FROM attribute_data a WHERE section_id=? ORDER BY position""", (section,))
        for position, tag, value in attributes:
            try:
                field, kind = self.tags[tag]
            except KeyError as error:
                raise ValueError('unknown benchmark attribute tag') from error
            if kind == 'diagnostic':
                item = next(readings, None)
                if item is None or item[0] != position or value is not None:
                    raise ValueError('missing or misplaced benchmark diagnostic reading')
                kind, value = 'value', item[1]
            elif kind == 'utc_us':
                if not isinstance(value, int):
                    raise ValueError('invalid benchmark UTC microseconds')
                try:
                    kind, value = 'value', (_EPOCH + value * _MICROSECOND).isoformat()
                except OverflowError as error:
                    raise ValueError('invalid benchmark UTC microseconds') from error
            yield field, kind, value
        if next(readings, None) is not None:
            raise ValueError('unused benchmark diagnostic reading')
