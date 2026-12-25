# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Packed data stays lossless and supports repeated publication."""

import gzip
import json
from pathlib import Path
import tempfile
import unittest

import coverage_index
from coverage_index_test_support import summary
import site_storage as storage


class SiteStorageTest(unittest.TestCase):
    def test_archived_coverage_returns_to_overview_from_fresh_and_packed_reports(self):
        for target, overview in (('main', '../'), ('pr/42', '../../'), ('tag/1.0.0', '../../')):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / 'coverage'
                live = root / target
                fresh = root / 'runs/100/1'
                retained = root / 'runs/100/2'
                html = coverage_index.render_report(summary(95.0), target)
                for report in (live, fresh, retained):
                    report.mkdir(parents=True)
                    (report / 'coverage-meta.json').write_text('{}')
                    (report / 'index.html').write_text(html)
                # Pack the retained copy before it participates in a full archive publication.
                storage.compact_summaries(retained)
                storage.compact_summaries(root)
                current = gzip.decompress((live / 'page.html.gz').read_bytes()).decode()
                original = f'<a href="{overview}">All reports</a>'
                self.assertIn(original, current)
                expected = current.replace(original, '<a href="../../../">All reports</a>')
                for report in (fresh, retained):
                    archived = gzip.decompress((report / 'page.html.gz').read_bytes()).decode()
                    self.assertEqual(archived, expected)
                before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
                storage.compact_summaries(root)
                self.assertEqual(before, {p: p.read_bytes() for p in root.rglob('*') if p.is_file()})

    def test_unchanged_expanded_measurements_reuse_exact_compressed_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.json'
            original = b'{ "samples": [1.000, true, -0.0, null] }\n'
            retained = gzip.compress(original, compresslevel=1, mtime=123)
            path.with_suffix('.json.gz').write_bytes(retained)
            path.write_bytes(original)
            storage.compact_json(path)
            self.assertFalse(path.exists())
            self.assertEqual(path.with_suffix('.json.gz').read_bytes(), retained)

    def test_changed_expanded_inputs_replace_retained_bytes_including_scalar_types_and_signs(self):
        for before, after in ((1, True), (1, 1.0), (-0.0, 0.0), (['before'], ['after'])):
            for intern in (False, True):
                with self.subTest(before=before, after=after, intern=intern), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / 'landscape.json'
                    path.write_text(json.dumps(before))
                    storage.compact_json(path, intern)
                    original = json.dumps(after).encode()
                    path.write_bytes(original)
                    storage.compact_json(path, intern)
                    actual = gzip.decompress(path.with_suffix('.json.gz').read_bytes())
                    if intern:
                        actual = json.dumps(storage.unpacked(json.loads(actual))).encode()
                    self.assertEqual(actual, original)

    def test_missing_or_corrupt_retained_payload_is_rebuilt_from_expanded_input(self):
        invalid_deflate = bytearray(gzip.compress(b'payload'))
        invalid_deflate[10] = 7  # Reserved DEFLATE block type, after the ten-byte gzip header.
        for previous in (None, b'not gzip', gzip.compress(b'stale payload'), gzip.compress(b'truncated')[:-2],
                         invalid_deflate):
            with self.subTest(previous=previous), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'report.json'
                if previous is not None:
                    path.with_suffix('.json.gz').write_bytes(previous)
                original = b'{ "valid": [1, true] }\n'
                path.write_bytes(original)
                storage.compact_json(path)
                self.assertEqual(gzip.decompress(path.with_suffix('.json.gz').read_bytes()), original)

    def test_shared_json_values_round_trip_without_type_collisions(self):
        row = {'sample': [1, True, 1.0, None, False, 0, -0.0], 'label': '</script>', '__proto__': 'literal'}
        value = {'a': row, 'b': row, 'nested': [[row] * 200]}
        packed = storage.packed(value)
        self.assertEqual(storage.unpacked(packed), value)
        self.assertLess(len(json.dumps(packed)), len(json.dumps(value)) / 10)
        with self.assertRaisesRegex(ValueError, 'reference'):
            storage.unpacked({'xff_storage': 1, 'root': 0, 'nodes': [['l', 0]]})

    def test_raw_observations_retain_exact_bytes_and_chart_has_one_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'benchmarks'
            report = root / 'runs/1/1/linux'
            report.mkdir(parents=True)
            original = b'{ "value": 1.000, "samples": [3, 2, 1] }\n'
            report.joinpath('report.json').write_bytes(original)
            figure = {'a': ['sample', 2]}
            report.joinpath('landscape.json').write_text(json.dumps(figure))
            report.joinpath('index.html').write_text('<html><head></head><body><div id="landscape"></div>'
                '<script>const figures=' + json.dumps(figure) + ';window.chart=figures;</script></body></html>')
            storage.compact_benchmarks(root)
            self.assertEqual(gzip.decompress(report.joinpath('report.json.gz').read_bytes()), original)
            self.assertFalse(report.joinpath('report.json').exists())
            page = gzip.decompress(report.joinpath('page.html.gz').read_bytes()).decode()
            self.assertIn('await window.XffSiteStorage.read("landscape.json")', page)
            self.assertNotIn('const figures={', page)
            self.assertIn('../../../../site-storage.js', page)
            self.assertEqual(storage.unpacked(json.loads(gzip.decompress(report.joinpath('landscape.json.gz').read_bytes()))), figure)
            before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
            storage.compact_benchmarks(root)
            self.assertEqual(before, {p: p.read_bytes() for p in root.rglob('*') if p.is_file()})
            storage.expand_benchmarks(root)
            self.assertEqual(report.joinpath('report.json').read_bytes(), original)
            self.assertEqual(json.loads(report.joinpath('landscape.json').read_bytes()), figure)
            self.assertEqual(report.joinpath('index.html').read_text(), page)

    def test_chart_disagreement_fails_before_overwriting_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath('index.html').write_text('<script>const figures={"a":1};run();</script>')
            root.joinpath('landscape.json').write_text('{"a":2}')
            with self.assertRaisesRegex(ValueError, 'differs'):
                storage.compact_benchmarks(root)
            self.assertEqual(json.loads(root.joinpath('landscape.json').read_text()), {'a': 2})


if __name__ == '__main__':
    unittest.main()
