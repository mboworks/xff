# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Transactional offline observations with byte-exact source reconstruction."""

from contextlib import closing
import fnmatch
import gzip
import tempfile
import hashlib
import json
from pathlib import Path
import sqlite3

import benchmark_database_storage as storage
import benchmark_evidence as evidence

NAME = 'measurements.sqlite'


def _initialize(db):
    evidence.initialize(db)
    db.execute('CREATE TABLE events(path TEXT,sequence INTEGER,document TEXT, '
               'PRIMARY KEY(path,sequence)) WITHOUT ROWID')
    db.execute("INSERT INTO metadata VALUES(?,'1')", (f'offline-benchmark-v{evidence.SCHEMA}',))


def _verify_documents(db):
    reader = evidence.Reader(db, storage.decompress)
    for sha, in db.execute('SELECT id FROM documents'):
        reader.read(sha)


def _upgrade(db):
    """Only a writer resuming a legacy collection upgrades a checkpoint.

    The caller holds the collection lock and an immediate transaction. Readers
    and uploads leave an active v1 database alone. Keep the source tables until
    every input and every attempted sample has passed its original checksum.
    """
    if not db.execute("SELECT 1 FROM metadata WHERE key='offline-benchmark-v1'").fetchone():
        raise ValueError('unknown offline measurement database')
    db.execute('ALTER TABLE documents RENAME TO previous_documents')
    db.execute('ALTER TABLE events RENAME TO previous_events')
    _initialize(db)
    writer = evidence.Writer(db)
    for sha, size, packed in db.execute('SELECT id,original_bytes,payload FROM previous_documents'):
        writer.add(storage.decompress(packed, size), sha)
    for path, index, data in db.execute('SELECT path,sequence,payload FROM previous_events'):
        sha = storage.digest(data)
        writer.add(data, sha)
        db.execute('INSERT INTO events VALUES(?,?,?)', (path, index, sha))
    _verify_documents(db)
    db.execute('DROP TABLE previous_events')
    db.execute('DROP TABLE previous_documents')
    db.execute("DELETE FROM metadata WHERE key='offline-benchmark-v1'")


def _document(db, value):
    if not db.in_transaction:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN IMMEDIATE')
    version, = db.execute('PRAGMA user_version').fetchone()
    if version == 0:
        _upgrade(db)
    elif version == evidence.PREVIOUS_SCHEMA:
        if not db.execute("SELECT 1 FROM metadata WHERE key='offline-benchmark-v3'").fetchone():
            raise ValueError('unknown offline measurement database')
        evidence.upgrade(db)
        _verify_documents(db)
        db.execute("UPDATE metadata SET key=? WHERE key='offline-benchmark-v3'",
                   (f'offline-benchmark-v{evidence.SCHEMA}',))
    elif version != evidence.SCHEMA:
        raise ValueError('unsupported offline measurement version')
    sha = storage.digest(value)
    evidence.Writer(db).add(value, sha)
    evidence.Reader(db, storage.decompress).read(sha)
    return sha


def initialize(root):
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / NAME)) as db, db:
        # Never replace a checkpoint another collector can still have open.
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='metadata'").fetchone():
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            _initialize(db)
    return root / NAME


def location(path):
    path = Path(path).resolve()
    for parent in path.parents:
        if (parent / NAME).is_file():
            return parent / NAME, path.relative_to(parent).as_posix()
    return None


def exists(path):
    if path.is_file() or path.with_suffix(path.suffix + '.gz').is_file():
        return True
    found = location(path)
    if found is not None:
        database, name = found
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('SELECT 1 FROM files WHERE path=? UNION ALL SELECT 1 FROM events WHERE path=? LIMIT 1',
                          (name, name)).fetchone() is not None:
                return True
    return storage.restore_path(path)


def read_bytes(path):
    found = location(path)
    if found is not None:
        database, name = found
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            reader = evidence.Reader(db, storage.decompress)
            row = db.execute('SELECT document FROM files WHERE path=?', (name,)).fetchone()
            if row:
                return reader.read(row[0])
            if reader.legacy:
                rows = db.execute('SELECT payload FROM events WHERE path=? ORDER BY sequence', (name,)).fetchall()
                if rows:
                    return b''.join(row[0] for row in rows)
            else:
                rows = db.execute('SELECT document FROM events WHERE path=? ORDER BY sequence', (name,)).fetchall()
                if rows:
                    return b''.join(reader.read(sha) for sha, in rows)
    # Legacy exports and retained executable sidecars remain readable.
    if path.is_file():
        return path.read_bytes()
    packed = path.with_suffix(path.suffix + '.gz')
    if packed.is_file():
        return gzip.decompress(packed.read_bytes())
    if storage.restore_path(path):
        return read_bytes(path)
    raise FileNotFoundError(path)


def read(path):
    return json.loads(read_bytes(path))


def write_bytes(path, value):
    found = location(path)
    if found is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + '.tmp')
        temporary.write_bytes(value)
        temporary.replace(path)
        return
    database, name = found
    with closing(sqlite3.connect(database)) as db, db:
        _store(db, name, value)


def _store(db, name, value):
    sha = _document(db, value)
    db.execute('INSERT OR IGNORE INTO paths VALUES(?,?,?)', ('offline-collection', name, sha))
    db.execute('INSERT OR REPLACE INTO files VALUES(?,?)', (name, sha))


def encoded(value):
    return (json.dumps(value, indent=2, allow_nan=False) + '\n').encode()


def write(path, value):
    write_bytes(path, encoded(value))


def complete(report_path, report, status_path, status):
    """An interruption must expose either the previous batch or the whole new revision."""
    database, report_name = location(report_path)
    status_database, status_name = location(status_path)
    if status_database != database:
        raise ValueError('report and status must share a checkpoint database')
    with closing(sqlite3.connect(database)) as db, db:
        _store(db, report_name, encoded(report))
        _store(db, status_name, encoded(status))


def append(path, value):
    """Commit each checked sample after its measured interval, including failed attempts."""
    found = location(path)
    payload = (json.dumps(value, allow_nan=False) + '\n').encode()
    if found is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('ab') as stream:
            stream.write(payload)
            stream.flush()
        return
    database, name = found
    with closing(sqlite3.connect(database)) as db, db:
        sha = _document(db, payload)
        db.execute('INSERT INTO events SELECT ?,COALESCE(MAX(sequence)+1,0),? FROM events WHERE path=?',
                   (name, sha, name))


def glob(root, pattern):
    result = set(root.glob(pattern))
    if pattern.endswith('.json'):
        result.update(path.with_suffix('') for path in root.glob(pattern + '.gz'))
    found = location(root / '_probe')
    parent = pattern.rsplit('/', 1)[0] if '/' in pattern else ''
    for database in root.glob((parent + '/' if parent else '') + NAME):
        candidate = database.parent / pattern.rsplit('/', 1)[-1]
        if exists(candidate):
            result.add(candidate)
    if found is not None:
        database, _ = found
        base = database.parent
        prefix = root.resolve().relative_to(base).as_posix()
        prefix = '' if prefix == '.' else prefix + '/'
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            for (name,) in db.execute('SELECT path FROM files UNION SELECT path FROM events'):
                if name.startswith(prefix) and fnmatch.fnmatchcase(name[len(prefix):], pattern):
                    result.add(root / name[len(prefix):])
    return sorted(result)


def package(root, payloads, series, label):
    """Stage validated canonical observations as an immutable SQLite merge input."""
    indexes = {name: hashlib.sha256(value).hexdigest() for name, value in sorted(payloads.items())}
    key = hashlib.sha256(json.dumps(indexes, sort_keys=True).encode()).hexdigest()
    parent = root / 'imports'
    destination = parent / key
    if destination.exists():
        manifest = storage.read_manifest(destination)
        if manifest.get('offline_import') != indexes:
            raise ValueError('offline import identity changed')
        return destination
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.import-', dir=parent) as temporary:
        stage = Path(temporary)
        database = initialize(stage)
        with closing(sqlite3.connect(database)) as db, db:
            writer = evidence.Writer(db)
            for name, value in sorted(payloads.items()):
                storage.relative(name)
                sha = indexes[name]
                writer.add(value, sha)
                db.execute('INSERT INTO files VALUES(?,?)', (name, sha))
                db.execute("INSERT INTO paths VALUES('retained-benchmarks',?,?)", (name, sha))
            evidence.compact(db)
            _verify_documents(db)
            db.commit()
            db.execute('VACUUM')
        descriptor = dict(id=series, label=label, file='measurements.sqlite.zst',
                          expanded_bytes=database.stat().st_size, sha256=storage.checksum(database),
                          paths=sorted(payloads))
        packed = stage / descriptor['file']
        storage.pack(database, packed)
        descriptor.update(compressed_bytes=packed.stat().st_size, compressed_sha256=storage.checksum(packed))
        storage.retain_transport(stage, descriptor)
        database.unlink()
        (stage / storage.MANIFEST).write_text(json.dumps(dict(schema=evidence.SCHEMA, format='sqlite-zstd',
                    offline_import=indexes, series=[descriptor], catalog=[]), sort_keys=True) + '\n')
        stage.rename(destination)
    return destination
