# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Stage per-file coverage for Pages after the retention window has been applied."""

from array import array
from collections import defaultdict
import gzip
import hashlib
import json
import re
import shutil

import zstandard


def encoded(value):
    return json.dumps(value, separators=(',', ':')).encode()


class Source:
    """One line dictionary covers all retained versions of a coverage page."""

    def __init__(self, mime):
        self.mime = mime
        self.lines = {}
        self.versions = {}
        self.bases = {}

    def add(self, directory, slot, record):
        digest = record['base']
        if not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('invalid coverage base identity')
        if digest not in self.bases:
            path = directory / 'bases' / (digest + '.json.gz')
            source = json.loads(gzip.decompress(path.read_bytes()))
            if hashlib.sha256(source.encode()).hexdigest() != digest:
                raise ValueError('coverage base identity changed')
            self.bases[digest] = source.splitlines(keepends=True)
        base = self.bases[digest]
        # Index only lines referenced by an active version. The retained
        # base can predate the seven-day window and include deleted source.
        lines = base
        if 'edits' in record:
            lines = []
            for edit in record['edits']:
                if isinstance(edit, str):
                    lines.extend(edit.splitlines(keepends=True))
                else:
                    start, end = edit
                    if not 0 <= start <= end <= len(base):
                        raise ValueError('invalid coverage base range')
                    lines.extend(base[start:end])
        indices = array('I', (self.lines.setdefault(line, len(self.lines)) for line in lines))
        self.versions[slot] = (bool(record.get('numbered')), indices)

    def pack(self, directory, count, compressor):
        # Expand only this source file's integer arrays during serialization.
        versions = {slot: [numbered, list(indices)] for slot, (numbered, indices) in self.versions.items()}
        raw = encoded([list(self.lines), versions])
        packed = compressor.compress(raw)
        digest = hashlib.sha256(packed).hexdigest()
        (directory / (digest + '.json.zst')).write_bytes(packed)
        missing = [index for index in range(count) if index not in self.versions]
        return [self.mime, digest, missing]


def publish(root, renderer):
    """Convert only the disposable public tree. Keep every active report and alias."""
    descriptors = defaultdict(list)
    for descriptor in sorted(root.rglob('details.json')):
        details = json.loads(descriptor.read_text())
        if 'archive' in details:
            path = details['archive']
            if not re.fullmatch(r'assets/reports/[0-9a-f]{64}\.json\.gz', path):
                raise ValueError('invalid retained coverage path')
            descriptors[path].append((descriptor, details))
    if not descriptors:
        return

    directory = root / 'assets/reports'
    pages = {}
    for slot, name in enumerate(sorted(descriptors)):
        raw = gzip.decompress((root / name).read_bytes())
        if hashlib.sha256(raw).hexdigest() != (root / name).name.removesuffix('.json.gz'):
            raise ValueError('coverage archive identity changed')
        archive = json.loads(raw)
        if archive['schema'] != 1:
            raise ValueError('unsupported retained coverage format')
        for path, (mime, record) in archive['files'].items():
            if path not in pages:
                pages[path] = Source(mime)
            if pages[path].mime != mime:
                raise ValueError('inconsistent coverage file type')
            pages[path].add(directory, slot, record)

    compressor = zstandard.ZstdCompressor(level=12, write_checksum=True)
    files = {name: pages.pop(name).pack(directory, len(descriptors), compressor) for name in sorted(pages)}
    # The worker and the coverage module share the same pinned zstd WebAssembly.
    shutil.copyfile(renderer / 'coverage-zstd.js', root / 'coverage-zstd.js')
    shared = root.parent / 'benchmarks/assets/zstd.wasm'
    use_shared = shared.is_file() and shared.read_bytes() == (renderer / 'zstd.wasm').read_bytes()
    if not use_shared:
        for name in ('zstd.wasm', 'database-NOTICES.txt'):
            shutil.copyfile(renderer / name, root / name)
    index = encoded(dict(schema=2, files=files, shared=use_shared, reports=len(descriptors)))
    target = directory / (hashlib.sha256(index).hexdigest() + '.json.gz')
    target.write_bytes(gzip.compress(index, mtime=0))
    for slot, name in enumerate(sorted(descriptors)):
        for descriptor, details in descriptors[name]:
            details.update(archive=target.relative_to(root).as_posix(), slot=slot)
            descriptor.write_bytes(encoded(details) + b'\n')
        (root / name).unlink()
    (directory / 'bases.json').unlink(missing_ok=True)
    for base in (directory / 'bases').glob('*.json.gz'):
        base.unlink()
