# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Coverage retention expires source details, never aggregate measurements."""

import datetime
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import zstandard

import coverage_projection as projection
import coverage_storage as storage


class CoverageStorageTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / 'coverage'
        self.now = datetime.datetime(2026, 10, 3, tzinfo=datetime.timezone.utc)

    def report(self, target, days):
        path = self.root / target
        path.joinpath('lcov').mkdir(parents=True)
        path.joinpath('coverage-meta.json').write_text(json.dumps({'source': {
            'completed_at': (self.now - datetime.timedelta(days=days)).isoformat(), 'head_sha': 'actual-commit'}}))
        path.joinpath('coverage-summary.json').write_text('{"aggregate":42,"patch":17}\n')
        path.joinpath('index.html').write_text('original aggregate table')
        path.joinpath('lcov/index.html').write_text('<html>Source\n<a href="file.cc.gcov.html#L3">file</a></html>')
        path.joinpath('lcov/file.cc.gcov.html').write_text('<html>Source\n<span id="L3">return 42;</span></html>')
        return path

    def test_seven_day_boundary_alias_deduplication_and_expiration_preserve_all_summaries(self):
        recent = self.report('runs/12/1', 7)
        alias = self.report('pr/7', 7)
        expired = self.report('runs/11/1', 7.01)
        summaries = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file() and 'lcov' not in p.parts}
        storage.compact(self.root, self.now)
        first = json.loads(recent.joinpath('details.json').read_text())
        self.assertEqual(first, json.loads(alias.joinpath('details.json').read_text()))
        archive = self.root / first['archive']
        self.assertTrue(archive.exists())
        self.assertNotIn('archive', json.loads(expired.joinpath('details.json').read_text()))
        self.assertEqual(list(recent.joinpath('lcov').iterdir()), [recent / 'lcov/index.html'])
        for path, data in summaries.items():
            self.assertEqual(path.read_bytes(), data)
        storage.compact(self.root, self.now + datetime.timedelta(days=1))
        self.assertFalse(archive.exists())
        self.assertEqual(list(self.root.glob('assets/reports/bases/*.json.gz')), [])
        for path, data in summaries.items():
            self.assertEqual(path.read_bytes(), data)

    def test_shared_base_and_edits_reconstruct_every_source_byte(self):
        assets = self.root / 'assets/reports'
        bases = {}
        initial = {'file.cc.gcov.html': ['text/html', 'line 1\nline 2\nline 3\n']}
        original = storage.pack_report(initial, assets, bases)
        changed = {'file.cc.gcov.html': ['text/html', 'first\nline 2\nline 3\nlast without newline']}
        packed = storage.pack_report(changed, assets, bases)
        record = packed['files']['file.cc.gcov.html'][1]
        self.assertEqual(record['base'], original['files']['file.cc.gcov.html'][1]['base'])
        base = json.loads(gzip.decompress((assets / 'bases' / (record['base'] + '.json.gz')).read_bytes()))
        lines = base.splitlines(keepends=True)
        actual = ''.join(edit if isinstance(edit, str) else ''.join(lines[edit[0]:edit[1]]) for edit in record['edits'])
        self.assertEqual(actual, changed['file.cc.gcov.html'][1])

    def renderer(self):
        renderer = self.root.parent / 'dist'
        renderer.mkdir()
        for name in ('zstd.wasm', 'coverage-zstd.js', 'database-NOTICES.txt'):
            (renderer / name).write_text('fixture ' + name)
        return renderer

    def test_public_files_preserve_content_membership_aliases_and_expiration(self):
        new = self.report('runs/14/1', 1)
        old = self.report('runs/11/1', 7)
        alias = self.report('pr/7', 7)
        expired = self.report('runs/8/1', 8)
        name = 'file.cc.gcov.html'
        (new / 'lcov' / name).write_text('<span id="L1"><span class="lineNum">1</span>new</span>\n')
        (new / 'lcov/new.html').write_text('added')
        (new / 'lcov/style.css').write_text('body { color: blue }')
        (new / 'lcov/logo.png').write_bytes(b'png')
        original = (old / 'lcov' / name).read_text()
        storage.compact(self.root, self.now)
        summaries = {path: path.read_bytes() for path in self.root.rglob('*') if path.is_file()
                     and path.name in ('coverage-meta.json', 'coverage-summary.json', 'index.html')}
        expired_info = (expired / 'details.json').read_bytes()
        renderer = self.renderer()
        shared = self.root.parent / 'benchmarks/assets/zstd.wasm'
        shared.parent.mkdir(parents=True)
        shared.write_bytes((renderer / 'zstd.wasm').read_bytes())
        projection.publish(self.root, renderer)
        self.assertFalse((self.root / 'zstd.wasm').exists())
        self.assertEqual(expired_info, (expired / 'details.json').read_bytes())
        self.assertEqual((old / 'details.json').read_bytes(), (alias / 'details.json').read_bytes())
        for path, contents in summaries.items():
            self.assertEqual(path.read_bytes(), contents)
        first, last = [json.loads((p / 'details.json').read_bytes()) for p in (old, new)]
        self.assertEqual(first['archive'], last['archive'])
        index = json.loads(gzip.decompress((self.root / first['archive']).read_bytes()))
        self.assertEqual(index['reports'], 2)
        self.assertTrue(index['shared'])
        self.assertEqual(index['files']['new.html'][2], [first['slot']])
        self.assertEqual(index['files']['logo.png'][0], 'image/png')
        self.assertEqual(index['files']['style.css'][0], 'text/css')
        mime, digest, missing = index['files'][name]
        self.assertEqual((mime, missing), ('text/html', []))
        packed = (self.root / 'assets/reports' / (digest + '.json.zst')).read_bytes()
        self.assertEqual(hashlib.sha256(packed).hexdigest(), digest)
        lines, versions = json.loads(zstandard.ZstdDecompressor().decompress(packed))
        numbered, order = versions[str(first['slot'])]
        self.assertFalse(numbered)
        self.assertEqual(''.join(lines[i] for i in order), original)
        numbered, order = versions[str(last['slot'])]
        self.assertTrue(numbered)
        self.assertIn('@LINE@</span>new', ''.join(lines[i] for i in order))

    def test_public_dictionary_omits_expired_base_lines_and_checks_archive_integrity(self):
        old = self.report('runs/1/1', 7)
        (old / 'lcov/index.html').write_text('expired only\n')
        storage.compact(self.root, self.now)
        recent = self.report('runs/2/1', 1)
        storage.compact(self.root, self.now + datetime.timedelta(days=1))
        archive = self.root / json.loads((recent / 'details.json').read_text())['archive']
        good = archive.read_bytes()
        archive.write_bytes(gzip.compress(b'{}'))
        renderer = self.renderer()
        with self.assertRaisesRegex(ValueError, 'archive identity'):
            projection.publish(self.root, renderer)
        archive.write_bytes(good)
        projection.publish(self.root, renderer)
        self.assertEqual((self.root / 'zstd.wasm').read_bytes(), (renderer / 'zstd.wasm').read_bytes())
        self.assertTrue((self.root / 'database-NOTICES.txt').exists())
        for file in (self.root / 'assets/reports').glob('*.json.zst'):
            self.assertNotIn(b'expired only', zstandard.ZstdDecompressor().decompress(file.read_bytes()))


if __name__ == '__main__':
    unittest.main()
