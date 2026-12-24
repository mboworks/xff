# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Lossless, verified SQLite transport for retained benchmark JSON and evidence."""

import hashlib
import gzip
from contextlib import closing
import json
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import tempfile
import re
import argparse

import benchmark_viewer as viewer

MANIFEST = "database-manifest.json"
MAX_DATABASE = 2 * 1024 * 1024 * 1024
PART_BYTES = 48 * 1024 * 1024
VIEWER_ASSETS = frozenset((
    "three-landscape.js", "database-app.js", "database-worker.js", "database.css",
    "sql-wasm.js", "sql-wasm.wasm", "zstd.wasm", "database-NOTICES.txt",
))
_expanded = set()


def compress(data):
    import zstandard

    return zstandard.ZstdCompressor(level=9, write_checksum=True).compress(data)


def decompress(data, limit=MAX_DATABASE):
    import zstandard

    size = zstandard.frame_content_size(data)
    if size < 0 or size > limit:
        raise ValueError("benchmark database expanded size exceeds its bound")
    result = zstandard.ZstdDecompressor().decompress(data, max_output_size=limit)
    if len(result) > limit:
        raise ValueError("expanded benchmark data exceeds its bound")
    return result


def digest(data):
    return hashlib.sha256(data).hexdigest()


def relative(value):
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or str(path) != value
        or any(part in (".", "..") for part in path.parts)
        or any(char in value for char in ("\\", ":", "?", "#", "%"))
    ):
        raise ValueError("unsafe benchmark database path: " + value)
    return path


def read_manifest(root, *, allow_viewer=False):
    path = root / MANIFEST
    if not path.exists():
        return None
    value = json.loads(path.read_text())
    schemas = (1, viewer.SCHEMA) if allow_viewer else (1,)
    if value.get("schema") not in schemas or value.get("format") != "sqlite-zstd":
        raise ValueError("unsupported benchmark database manifest")
    seen = set()
    for series in value["series"]:
        relative(series["file"])
        if (
            not re.fullmatch("[0-9a-f]{20}", series["id"])
            or series["id"] in seen
            or not 0 < series["expanded_bytes"] <= MAX_DATABASE
        ):
            raise ValueError("invalid or duplicate benchmark database series")
        if (
            len(series["sha256"]) != 64
            or any(c not in "0123456789abcdef" for c in series["sha256"])
            or not 0 < series["compressed_bytes"] <= MAX_DATABASE
        ):
            raise ValueError("invalid benchmark database identity")
        seen.add(series["id"])
        chunks = series.get("chunks", [])
        if chunks:
            if len(chunks) > 1024 or sum(chunk["bytes"] for chunk in chunks) != series["compressed_bytes"]:
                raise ValueError("invalid benchmark database transport parts")
            for chunk in chunks:
                relative(chunk["file"])
                if not 0 < chunk["bytes"] <= PART_BYTES or not re.fullmatch("[0-9a-f]{64}", chunk["sha256"]):
                    raise ValueError("benchmark transport part exceeds Git storage bound")
    return value


def unpack(root, series, destination):
    path = root.joinpath(*relative(series["file"]).parts)
    if path.exists():
        packed = path.read_bytes()
    else:
        parts = []
        for chunk in series.get('chunks', []):
            value = root.joinpath(*relative(chunk['file']).parts).read_bytes()
            if len(value) != chunk['bytes'] or digest(value) != chunk['sha256']:
                raise ValueError('benchmark transport part identity changed')
            parts.append(value)
        packed = b''.join(parts)
    if series.get('compressed_sha256') and digest(packed) != series['compressed_sha256']:
        raise ValueError('benchmark transport checksum differs from manifest')
    if len(packed) != series["compressed_bytes"]:
        raise ValueError("benchmark transport size differs from manifest")
    data = decompress(packed, series["expanded_bytes"])
    if len(data) != series["expanded_bytes"] or digest(data) != series["sha256"]:
        raise ValueError("benchmark database does not match manifest")
    destination.write_bytes(data)


def transport_files(series):
    return [chunk["file"] for chunk in series.get("chunks", [])] or (
        [series["file"]] if "file" in series else []
    )


def retain_transport(root, series):
    """Keep Git blobs below its hard file bound without splitting the logical DB."""
    if series.get("chunks") or "file" not in series:
        return
    path = root.joinpath(*relative(series["file"]).parts)
    data = path.read_bytes()
    series["compressed_sha256"] = digest(data)
    if len(data) <= PART_BYTES:
        return
    chunks = []
    for offset in range(0, len(data), PART_BYTES):
        part = data[offset : offset + PART_BYTES]
        target = path.with_name(path.name + f".part{len(chunks):03d}")
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_bytes(part)
        temporary.replace(target)
        chunks.append(
            {"file": target.relative_to(root).as_posix(), "bytes": len(part), "sha256": digest(part)}
        )
    series["chunks"] = chunks
    path.unlink()


def merge_progress(path, before, incoming):
    """Local completion grows monotonically; original measurement reports stay immutable."""
    if not re.fullmatch(r'local/[^/]+/[0-9a-f]{64}/status\.json', path):
        return None
    previous, latest = json.loads(before), json.loads(incoming)
    if not isinstance(previous, dict) or not isinstance(latest, dict):
        raise ValueError('invalid local completion checkpoint')
    result = {}
    for sha in sorted(previous.keys() | latest.keys()):
        values = [value[sha] for value in (previous, latest) if sha in value]
        if not re.fullmatch('[0-9a-f]{40}', sha) or any(not isinstance(value, dict) for value in values):
            raise ValueError('invalid local completion checkpoint')
        complete = [value for value in values if value.get('status') == 'complete']
        result[sha] = max(complete or values, key=lambda value: json.dumps(value, sort_keys=True))
    return (json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + '\n').encode()


def restore_path(path):
    """Restore one explicitly requested canonical input for standalone readers."""
    if path.is_file() or path.with_suffix(path.suffix + '.gz').is_file():
        return True
    for root in path.parents:
        if (root / MANIFEST).is_file() or (root / 'imports').is_dir():
            name = path.relative_to(root).as_posix()
            expand(root, (name,))
            return path.is_file() or path.with_suffix(path.suffix + '.gz').is_file()
    return False


def invalidate(root):
    """Permit restoration again after a publisher releases verified scratch copies."""
    identity = str(root.resolve())
    _expanded.difference_update(key for key in tuple(_expanded) if key[0] == identity)


def import_roots(root):
    """Only complete content-addressed offline packages are eligible merge inputs."""
    result = []
    for path in sorted((root / 'imports').glob('*/' + MANIFEST)):
        if not re.fullmatch('[0-9a-f]{64}', path.parent.name):
            continue
        manifest = read_manifest(path.parent)
        if not isinstance(manifest.get('offline_import'), dict):
            raise ValueError('missing offline import index')
        expected = digest(json.dumps(manifest['offline_import'], sort_keys=True).encode())
        if path.parent.name != expected:
            raise ValueError('offline import identity changed')
        result.append(path.parent)
    return result


def expand(root, prefixes=()):
    """Hydrate trusted tooling scratch inputs without executing retained site code.

    Existing expanded or gzip JSON takes precedence, preserving new uploads which
    have not reached the aggregate yet. Symlink destinations are rejected.
    """
    root = root.resolve()
    sources = [(root, read_manifest(root)), *[(path, read_manifest(path)) for path in import_roots(root)]]
    sources = [(source, manifest) for source, manifest in sources if manifest is not None]
    if not sources:
        return 0
    key = (str(root), tuple((str(source), (source / MANIFEST).stat().st_mtime_ns)
                           for source, _ in sources))
    if (*key, ()) in _expanded or (*key, prefixes) in _expanded:
        return 0
    count = 0
    for source, manifest in sources:
        for series in manifest["series"]:
            if prefixes and not any(path.startswith(prefixes) for path in series.get("paths", [])):
                continue
            with tempfile.TemporaryDirectory(prefix="xff-database-read-") as temporary:
                database = Path(temporary) / "series.sqlite"
                unpack(source, series, database)
                with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as db:
                    db.execute("PRAGMA query_only=ON")
                    db.execute("PRAGMA trusted_schema=OFF")
                    for path, sha, size, payload in db.execute(
                        "SELECT files.path,documents.id,original_bytes,payload FROM files "
                        "JOIN documents ON documents.id=files.document ORDER BY files.path"
                    ):
                        if prefixes and not path.startswith(prefixes):
                            continue
                        target = root.joinpath(*relative(path).parts)
                        if any(part.is_symlink() for part in (target, *target.parents)):
                            raise ValueError("benchmark database destination contains a symlink")
                        if target.exists() or target.with_suffix(target.suffix + ".gz").exists():
                            if source != root:
                                existing = target.read_bytes() if target.exists() else gzip.decompress(
                                    target.with_suffix(target.suffix + '.gz').read_bytes())
                                if digest(existing) != sha:
                                    incoming = decompress(payload, size)
                                    if len(incoming) != size or digest(incoming) != sha:
                                        raise ValueError("retained benchmark JSON identity changed")
                                    merged = merge_progress(path, existing, incoming)
                                    if merged is None:
                                        raise ValueError("offline import conflicts with an existing observation: " + path)
                                    target.write_bytes(merged)
                            continue
                        data = decompress(payload, size)
                        if len(data) != size or digest(data) != sha:
                            raise ValueError("retained benchmark JSON identity changed")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(data)
                        count += 1
    _expanded.add((*key, prefixes))
    return count


def renderer_assets(renderer):
    assets = {name: renderer / ('landscape.js' if name == 'three-landscape.js' else name) for name in VIEWER_ASSETS}
    if any(not path.is_file() for path in assets.values()):
        raise ValueError('build the pinned benchmark renderer before packing databases')
    return assets


def install_renderer(root, assets):
    (root / 'assets').mkdir(exist_ok=True)
    for name, path in assets.items():
        shutil.copyfile(path, root / 'assets' / name)


def retained_url(retained):
    """Resolve a pinned GitHub repository and commit, never an arbitrary download URL."""
    repo, revision = retained['repository'], retained['revision']
    if (not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*', repo)
            or not re.fullmatch('[a-f0-9]{40}', revision)
            or not re.fullmatch('[a-f0-9]{64}', retained['sha256'])):
        raise ValueError('invalid retained benchmark snapshot')
    return f'https://raw.githubusercontent.com/{repo}/{revision}/benchmarks/{MANIFEST}'


def project_series(root, series, catalog):
    with tempfile.TemporaryDirectory(prefix='xff-benchmark-viewer-') as temporary:
        archive = Path(temporary) / 'archive.sqlite'
        public = Path(temporary) / 'viewer.sqlite'
        unpack(root, series, archive)
        viewer.project(archive, public, series, catalog)
        raw = public.read_bytes()
    sha = digest(raw)
    filename = f"data/{series['id']}-{sha[:16]}.sqlite.zst"
    packed = compress(raw)
    (root / filename).write_bytes(packed)
    return dict(id=series['id'], label=series['label'], reports=series['reports'], file=filename,
                expanded_bytes=len(raw), compressed_bytes=len(packed), sha256=sha, compressed_sha256=digest(packed))


def stage_deployment(root, *, renderer, repository, revision):
    """Project the retained series in the disposable Pages checkout only."""
    manifest = read_manifest(root)
    if manifest is None:
        return
    assets = renderer_assets(renderer)
    retained = dict(repository=repository, revision=revision, sha256=digest((root / MANIFEST).read_bytes()))
    retained_url(retained)
    ids = {item['id'] for item in manifest['series']}
    if any(entry['database'] not in ids for entry in manifest['catalog']):
        raise ValueError('viewer navigation references an absent series')
    current = [project_series(root, item, manifest['catalog']) for item in manifest['series']]
    public = {key: manifest[key] for key in ('catalog', 'aliases', 'legacy_paths', 'task_orders') if key in manifest}
    public.update(schema=viewer.SCHEMA, format='sqlite-zstd', series=current, retained=retained)
    # Pin local discovery to the same archive even if Pages changes during a collection.
    datasets = root / 'datasets.json'
    if datasets.exists():
        value = json.loads(datasets.read_text())
        value['storage'] = dict(format='sqlite-zstd', manifest=MANIFEST, retained=retained)
        datasets.write_text(json.dumps(value, separators=(',', ':'), allow_nan=False) + '\n')
    install_renderer(root, assets)
    allowed = {MANIFEST, 'index.html', 'catalog.json', 'datasets.json'}
    allowed.update('assets/' + name for name in assets)
    allowed.update(item['file'] for item in current)
    for path in root.rglob('*'):
        if path.is_file() and path.relative_to(root).as_posix() not in allowed:
            path.unlink()
    size = sum(item['compressed_bytes'] for item in current)
    public['storage'] = dict(current_database_bytes=size, files=sum(path.is_file() for path in root.rglob('*')))
    (root / MANIFEST).write_text(json.dumps(public, separators=(',', ':'), allow_nan=False) + '\n')
    print(f"Staged {len(current)} viewer databases with {len(public['catalog'])} reports in {size} bytes")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    restore = commands.add_parser('expand')
    restore.add_argument('root', type=Path)
    restore.add_argument('--prefix', action='append', default=[])
    stage = commands.add_parser('stage-deployment')
    stage.add_argument('root', type=Path)
    stage.add_argument('--renderer-dir', type=Path, required=True)
    stage.add_argument('--repository', required=True)
    stage.add_argument('--revision', required=True)
    args = parser.parse_args()
    if args.operation == 'expand':
        expand(args.root, tuple(args.prefix))
    else:
        stage_deployment(args.root, renderer=args.renderer_dir, repository=args.repository, revision=args.revision)
