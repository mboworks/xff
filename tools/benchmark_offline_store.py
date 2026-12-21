# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Transactional offline observations, retaining exact source bytes in SQLite."""

from contextlib import closing
import fnmatch
import gzip
import tempfile
import hashlib
import json
from pathlib import Path
import sqlite3

import benchmark_database_storage as storage

NAME = 'measurements.sqlite'


def initialize(root):
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / NAME)) as db, db:
        db.executescript('''
            PRAGMA journal_mode=DELETE;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,original_bytes INTEGER,payload BLOB) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY,document TEXT) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS paths(source TEXT,path TEXT,document TEXT,
                PRIMARY KEY(source,path,document)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS events(path TEXT,sequence INTEGER,payload BLOB,
                PRIMARY KEY(path,sequence)) WITHOUT ROWID;
        ''')
        db.execute("INSERT OR IGNORE INTO metadata VALUES('offline-benchmark-v1','1')")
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
            row = db.execute('SELECT id,original_bytes,payload FROM files JOIN documents ON document=id WHERE path=?',
                             (name,)).fetchone()
            if row is not None:
                sha, size, payload = row
                value = storage.decompress(payload, size)
                if len(value) != size or hashlib.sha256(value).hexdigest() != sha:
                    raise ValueError('offline observation checksum changed: ' + name)
                return value
            rows = db.execute('SELECT payload FROM events WHERE path=? ORDER BY sequence', (name,)).fetchall()
            if rows:
                return b''.join(row[0] for row in rows)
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
    sha = hashlib.sha256(value).hexdigest()
    payload = storage.compress(value)
    db.execute('INSERT OR IGNORE INTO documents VALUES(?,?,?)', (sha, len(value), payload))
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
        db.execute('INSERT INTO events SELECT ?,COALESCE(MAX(sequence)+1,0),? FROM events WHERE path=?',
                   (name, payload, name))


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
        for name, value in sorted(payloads.items()):
            storage.relative(name)
            write_bytes(stage / name, value)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("UPDATE paths SET source='retained-benchmarks'")
            db.commit()
            db.execute('VACUUM')
        original = database.read_bytes()
        descriptor = dict(id=series, label=label, file='measurements.sqlite.zst',
                          expanded_bytes=len(original), sha256=hashlib.sha256(original).hexdigest(),
                          paths=sorted(payloads))
        packed = storage.compress(original)
        (stage / descriptor['file']).write_bytes(packed)
        descriptor.update(compressed_bytes=len(packed), compressed_sha256=hashlib.sha256(packed).hexdigest())
        storage.retain_transport(stage, descriptor)
        database.unlink()
        (stage / storage.MANIFEST).write_text(json.dumps(dict(schema=1, format='sqlite-zstd',
                    offline_import=indexes, series=[descriptor], catalog=[]), sort_keys=True) + '\n')
        stage.rename(destination)
    return destination
