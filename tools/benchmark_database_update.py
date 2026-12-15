# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Back up current aggregates and verify an independent updated copy before activation."""

from contextlib import closing
import json
import gzip
from pathlib import Path
import shutil
import sqlite3

import benchmark_database_storage as storage
import benchmark_provenance


class Backup:
    def __init__(self, root, destination):
        self.root, self.directory = root, destination
        self.manifest = storage.read_manifest(root)
        destination.mkdir(parents=True)
        self.legacy = {}
        self.copied_files = {}
        self.baselines = {}
        self.restorable = {}
        self.raw_files = {}
        if self.manifest is None:
            # Initial migration has no database generation to retain. Preserve its
            # original inputs in the backup before the candidate touches them.
            for source in root.rglob('*'):
                if source.is_file():
                    self._copy(source.relative_to(root).as_posix())
                    if source.name.endswith(('.json', '.json.gz')) and not source.name.startswith('landscape.'):
                        name = source.relative_to(root).as_posix()
                        if name not in ('catalog.json', 'datasets.json') and not name.startswith('imports/'):
                            packed = name.endswith('.gz')
                            canonical = name[:-3] if packed else name
                            data = gzip.decompress(source.read_bytes()) if packed else source.read_bytes()
                            self.legacy[canonical] = storage.digest(data)
        else:
            self._copy(storage.MANIFEST)
            for series in self.manifest['series']:
                for name in storage.transport_files(series):
                    self._copy(name)
                # Verify the first backup before constructing the updated copy.
                sql = destination / (series['id'] + '.sqlite')
                storage.unpack(destination, series, sql)
                with closing(sqlite3.connect(sql.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                    if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                        raise ValueError('benchmark backup SQLite integrity failure')
                    self.baselines[series['id']] = (
                        {row[0] for row in db.execute('SELECT id FROM documents')},
                        set(db.execute('SELECT source,path,document FROM paths')))
                    indexes = dict(db.execute('SELECT path,document FROM files'))
                    self.restorable.update(indexes)
                    self.raw_files[series['id']] = {path: sha for path, sha in indexes.items()
                        if path.endswith('/report.json') and path.startswith(
                            ('runs/', 'backfills/', 'local/', 'previews/', 'extended/observations/'))}
                sql.unlink()
        (destination / 'backup-verification.json').write_text(json.dumps(dict(
            status='PASS', root=str(root), series=len((self.manifest or {}).get('series', [])),
            legacy_files=len(self.legacy), files=self.copied_files), sort_keys=True) + '\n')

    def _copy(self, name):
        source, target = self.root / name, self.directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        expected = storage.digest(source.read_bytes())
        if expected != storage.digest(target.read_bytes()):
            raise ValueError('benchmark backup copy differs: ' + name)
        self.copied_files[name] = dict(sha256=expected, bytes=target.stat().st_size)

    def working_copy(self, series, destination):
        storage.unpack(self.directory, series, destination)
        if storage.digest(destination.read_bytes()) != series['sha256']:
            raise ValueError('benchmark update copy differs from verified backup')

    def discard_restored(self, root):
        """Release scratch copies already held by the verified backup, never new inputs."""
        removed = 0
        for name, sha in self.restorable.items():
            path = root.joinpath(*storage.relative(name).parts)
            for candidate in (path, path.with_suffix(path.suffix + '.gz')):
                if not candidate.is_file():
                    continue
                data = (gzip.decompress(candidate.read_bytes()) if candidate.suffix == '.gz'
                        else candidate.read_bytes())
                if storage.digest(data) == sha:
                    candidate.unlink()
                    removed += 1
        if removed:
            storage.invalidate(root)
        return removed

    def verify(self, root, manifest, working):
        """Validate packed output, original evidence, source associations and navigation."""
        old = {series['id']: series for series in (self.manifest or {}).get('series', [])}
        reports, associations = set(), set()
        verified = []
        for series in manifest['series']:
            sql = working / (series['id'] + '.sqlite')
            storage.unpack(root, series, sql)
            with closing(sqlite3.connect(sql.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                db.execute('PRAGMA query_only=ON')
                db.execute('PRAGMA trusted_schema=OFF')
                if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                    raise ValueError('updated benchmark database integrity failure')
                documents = set()
                for sha, size, payload in db.execute('SELECT id,original_bytes,payload FROM documents'):
                    original = storage.decompress(payload, size)
                    if len(original) != size or storage.digest(original) != sha:
                        raise ValueError('updated benchmark document checksum changed')
                    documents.add(sha)
                paths = set(db.execute('SELECT source,path,document FROM paths'))
                files = set(db.execute('SELECT path,document FROM files'))
                if any(sha not in documents for _, _, sha in paths) or any(sha not in documents for _, sha in files):
                    raise ValueError('updated benchmark file references missing evidence')
                current_files = dict(files)
                for path, previous in self.raw_files.get(series['id'], {}).items():
                    if path not in current_files:
                        raise ValueError('benchmark update would lose a canonical measurement path')
                    if previous not in documents:
                        raise ValueError('benchmark update would lose original measurement evidence')
                    if current_files[path] == previous:
                        continue
                    identities = []
                    for sha in (previous, current_files[path]):
                        row = db.execute('SELECT original_bytes,payload FROM documents WHERE id=?', (sha,)).fetchone()
                        original = json.loads(storage.decompress(row[1], row[0]))
                        if original.get('kind') == 'extended-production':
                            measured = {key: value for key, value in original.items()
                                        if key not in ('identity', 'view_verification', 'publication_source')}
                            identities.append(json.dumps(measured, sort_keys=True, allow_nan=False))
                        else:
                            identities.append(benchmark_provenance.measurement_identity(original))
                    if identities[0] != identities[1]:
                        raise ValueError('benchmark update would alter an existing measurement: ' + path)
                associations.update((path, sha) for _, path, sha in paths)
                for report, dependencies in db.execute('SELECT id,documents FROM reports'):
                    if not set(json.loads(dependencies)) <= documents:
                        raise ValueError('updated benchmark report references missing evidence')
                    reports.add(report)
                if series['id'] in old:
                    previous_documents, previous_paths = self.baselines[series['id']]
                    if not previous_documents <= documents or not previous_paths <= paths:
                        raise ValueError('benchmark update would lose original evidence or source associations')
                verified.append(dict(series=series['id'], documents=len(documents), associations=len(paths),
                                     sqlite_sha256=series['sha256'], compressed_sha256=series.get('compressed_sha256')))
            sql.unlink()
        if set(old) - {series['id'] for series in manifest['series']}:
            raise ValueError('benchmark update would lose a dataseries')
        if not set(self.legacy.items()) <= associations:
            raise ValueError('benchmark migration would lose original inputs')
        previous_catalog = {(item['platform'], item.get('source', 'merged'), item['commit'])
                            for item in (self.manifest or {}).get('catalog', [])
                            if item.get('source', 'merged') == 'merged'}
        current_catalog = {(item['platform'], item.get('source', 'merged'), item['commit'])
                           for item in manifest['catalog']}
        if not previous_catalog <= current_catalog:
            raise ValueError('benchmark update would lose merged history selections')
        for item in manifest['catalog']:
            if item['record_id'] not in reports:
                raise ValueError('benchmark navigation points to a missing report')
        for alias in manifest.get('aliases', {}):
            target, seen = alias, set()
            while target in manifest['aliases']:
                if target in seen:
                    raise ValueError('benchmark report alias cycle')
                seen.add(target)
                target = manifest['aliases'][target]
            if target not in reports:
                raise ValueError('benchmark alias points to a missing report')
        receipt = dict(status='PASS', series=verified, merged_selections_preserved=len(previous_catalog))
        (self.directory / 'update-verification.json').write_text(json.dumps(receipt, sort_keys=True) + '\n')
        return receipt


def prune(root):
    """Called after verified activation/publication; retain current and one old generation."""
    import re
    manifest = storage.read_manifest(root)
    if manifest is None:
        return 0
    allowed = {name for series in manifest['series']
               for generation in (series, *series.get('generations', []))
               for name in storage.transport_files(generation)}
    removed = 0
    for path in (root / 'data').glob('*.sqlite.*'):
        if (re.fullmatch(r'[0-9a-f]{20}-[0-9a-f]{16}\.sqlite\.zst(?:\.part[0-9]{3})?(?:\.tmp)?', path.name)
                and path.relative_to(root).as_posix() not in allowed):
            path.unlink()
            removed += 1
    manifest['storage']['files'] = sum(path.is_file() for path in root.rglob('*'))
    (root / storage.MANIFEST).write_text(json.dumps(manifest, separators=(',', ':'), allow_nan=False) + '\n')
    return removed


def verify_pushed(repo, report=None):
    """Git's content-addressed commit proves the verified tree reached the retained branch."""
    import subprocess
    local = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
    remote = subprocess.check_output(['git', '-C', str(repo), 'ls-remote', 'origin',
                                      'refs/heads/coverage-pages'], text=True).split()
    if not remote or remote[0] != local:
        raise ValueError('published retained tree does not match the verified commit')
    if report is not None:
        receipt = json.loads(report.read_text())
        if receipt.get('status') not in ('PASS', 'PUBLISHED_VERIFIED'):
            raise ValueError('database update verification must pass before publication')
        receipt.update(status='PUBLISHED_VERIFIED', published_commit=local)
        report.write_text(json.dumps(receipt, indent=2) + '\n')
    print('Verified published retained tree: ' + local, flush=True)


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('prune', 'verify-pushed'))
    parser.add_argument('--root', type=Path)
    parser.add_argument('--repo', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.operation == 'prune':
        if args.root is None:
            parser.error('prune requires --root')
        print('Removed obsolete benchmark database files: ' + str(prune(args.root)))
    else:
        if args.repo is None:
            parser.error('verify-pushed requires --repo')
        verify_pushed(args.repo, args.report)


if __name__ == '__main__':
    main()
