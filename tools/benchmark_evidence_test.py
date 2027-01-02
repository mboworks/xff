# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Query, share and exactly restore the measured facts behind benchmark reports."""

import json
import sqlite3
import struct
import unittest
from unittest import mock

import zstandard

import benchmark_database_storage as storage
import benchmark_evidence as evidence
import benchmark_evidence_columns as columns


class BenchmarkEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        evidence.initialize(self.db)
        self.writer = evidence.Writer(self.db)

    def check(self, original):
        sha = storage.digest(original)
        self.assertTrue(self.writer.add(original))
        self.assertFalse(self.writer.add(original))
        self.assertEqual(evidence.Reader(self.db, storage.decompress).read(sha), original)
        return sha

    def test_timing_values_are_directly_queryable_and_invocations_share_arguments(self):
        arguments = [['xff', '-type', 'f'], ['wc', '-l']]
        sample = dict(elapsed_seconds=.25, user_cpu_seconds=0, system_cpu_seconds=0.0,
                      peak_child_rss_bytes=8192, sum_child_peak_rss_bytes=12288,
                      child_peak_rss_bytes=[8192, 4096], exit_codes=[0, 1], stderr='message',
                      first_stdout_seconds=None, validated_records=23, stdout_sha256='b' * 64)
        tasks = [dict(dataset='broad', name='files', cpus=1, files=23, participants={
            'xff': dict(pipeline=arguments, cwd=cwd, samples=[sample, dict(sample, elapsed_seconds=.75)])})
            for cwd in ('first', 'second')]
        report = dict(tool_comparisons=dict(tasks=tasks))
        first = self.check(json.dumps(report).encode())
        second = self.check((json.dumps(dict(report, head='a' * 40), indent=2) + '\n').encode())
        self.assertEqual(self.db.execute('SELECT count(*) FROM argument').fetchone(), (5,))
        self.assertEqual(self.db.execute('SELECT count(*) FROM sample').fetchone(), (4,))
        self.assertEqual(self.db.execute('SELECT count(*) FROM output').fetchone(), (1,))
        rows = self.db.execute("""
            SELECT document,role,dataset,task,cpus,files,tool,avg(elapsed_seconds),max(peak_child_rss_bytes)
              FROM observation GROUP BY document,role,dataset,task,cpus,files,tool
        """)
        self.assertEqual(set(rows), {(sha, 'tasks', 'broad', 'files', 1, 23, 'xff', .5, 8192)
                                     for sha in (first, second)})
        self.assertEqual(self.db.execute("""
            SELECT DISTINCT typeof(user_cpu_seconds),typeof(system_cpu_seconds),first_stdout_seconds FROM sample
        """).fetchall(), [('integer', 'real', None)])
        self.assertEqual(self.db.execute('SELECT DISTINCT exit_code,rss_bytes FROM pipeline_child').fetchall(),
                         [(1, 4096)])

    def test_extended_controls_and_resource_measurements_keep_roles_and_unfamiliar_metadata(self):
        case = dict(name='files-exact', cpus=4, files=100, shape='deep')
        attempt = dict(round=1, elapsed_seconds=.5, phase='warmup', label='anchor', exit_codes=[],
                       extra={'nested': [False, True, None]})
        value = dict(rows=[dict(case=case, samples=[dict(attempt, label='xff')])],
                     controls=[dict(case=case, samples=[attempt])],
                     samples={'base': [dict(measurements=[dict(shape='tree', scenario='listing',
                                elapsed_seconds=.125, exit_code=0, logical_read_run=dict(bytes=456))])]})
        self.check(json.dumps(value, separators=(',', ':')).encode())
        self.assertEqual(set(self.db.execute('SELECT role,task,tool,elapsed_seconds FROM observation')), {
            ('rows', 'files-exact', 'xff', .5), ('controls', 'files-exact', 'anchor', .5),
            ('measurements', 'listing', 'base', .125)})
        self.assertEqual(self.db.execute("SELECT value FROM attribute WHERE field='bytes'").fetchone(), (456,))

    def test_resource_trials_keep_their_own_axes_and_separate_read_counter(self):
        measurements = [
            dict(shape='broad', scenario='listing', repetition=0, elapsed_seconds=.5,
                 logical_read_run=dict(workload='listing', separate_invocation=True, elapsed_seconds=.125)),
            dict(shape='deep', scenario='content', repetition=0, elapsed_seconds=1.0),
        ]
        report = dict(fixture=dict(files_per_root=500, jobs=3), measurements=measurements)
        self.check(json.dumps(dict(samples=dict(head=[report]))).encode())
        self.assertEqual(self.db.execute("""
            SELECT role,dataset,task,cpus,files,tool,elapsed_seconds,parent_trial
              FROM observation ORDER BY trial_id
        """).fetchall(), [
            ('measurements', 'broad', 'listing', 3, 500, 'head', .5, None),
            ('logical_read_run', 'broad', 'listing', 3, 500, 'head', .125, 0),
            ('measurements', 'deep', 'content', 3, 500, 'head', 1., None)])
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_parent_comparison_uses_participant_name_and_keeps_the_original_label(self):
        attempt = dict(label='anchor', round=1, elapsed_seconds=.25)
        parent = dict(pipeline=[['xff-parent', '.']], samples=[attempt])
        task = dict(dataset='deep', name='listing', cpus=3, files=100, participants={'xff-parent': parent})
        self.check(json.dumps(dict(tasks=[task])).encode())
        self.assertEqual(self.db.execute('SELECT role,tool,label FROM observation').fetchone(),
                         ('tasks', 'xff-parent', 'anchor'))

    def test_coordinates_and_raw_normalization_windows_are_relations(self):
        label = ['deep', 'files', 3, 500, 'find']
        baseline = dict(status='available', window=[dict(commit='c' * 40, date='2026-01-01')], factor=.75)
        self.check(json.dumps({json.dumps(label): baseline}).encode())
        result = dict(task='files', dataset='deep', cpus=3, files=500, reference='find', xff_seconds=.5,
                      reference_seconds=1, xff_over_reference=.5, difference_seconds=-.5,
                      difference_percent=-50, main_ratio=None, normalized_change_percent=None)
        self.check(json.dumps(dict(relative_results=[result])).encode())
        self.assertEqual(self.db.execute("""
            SELECT task,files,reference,xff_over_reference,b.factor FROM recorded_result r
            JOIN coordinate c ON r.cell=c.id JOIN recorded_baseline b ON b.cell=c.id
        """).fetchall(), [('files', 500, 'find', .5, .75)])
        self.assertFalse(self.db.execute("SELECT 1 FROM attribute WHERE field LIKE '[%'").fetchone())

    def test_historical_contract_build_configuration_is_stored_as_individual_hashes(self):
        hashes = {'.bazelrc': 'a' * 64, 'MODULE.bazel': 'b' * 64}
        for separators in (None, (',', ':')):
            value = dict(build_identity=json.dumps(hashes, sort_keys=True, separators=separators))
            self.check(json.dumps(value).encode())
        self.assertEqual(self.db.execute("SELECT count(*) FROM section WHERE role='build'").fetchone(), (1,))
        self.assertFalse(self.db.execute("SELECT 1 FROM attribute WHERE value LIKE '{%'").fetchone())
        self.assertEqual(dict(self.db.execute("SELECT field,value FROM attribute WHERE kind='value'")), hashes)

    def test_whitespace_only_adjustments_and_scalar_identity(self):
        self.check(b'  { "data":[0, 0.0,-0.0,18446744073709551617],\r\n "empty": {} }\n')
        self.check(json.dumps({'proof': 'a"b[]\\c', 'key': '\u00e4'}, ensure_ascii=False).encode())
        self.check(json.dumps({'proof': 'a"b[]\\c', 'key': '\u00e4'}).encode())
        gaps = self.db.execute('SELECT spacing FROM whitespace').fetchall()
        self.assertTrue(gaps)
        self.assertFalse(any(text.strip() for text, in gaps))
        self.assertFalse(self.db.execute("SELECT 1 FROM attribute WHERE typeof(value)='blob'").fetchone())
        self.assertFalse(self.db.execute("SELECT 1 FROM pragma_table_info('documents') WHERE name='payload'").fetchone())

    def test_non_reproducible_input_is_rejected_without_an_opaque_fallback(self):
        for raw in (b'{"n":1e00}', b'{"x":1,"x":2}', b'{"x":NaN}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.writer.add(raw)
        self.assertFalse(self.db.execute('SELECT 1 FROM documents').fetchone())

    def test_missing_document_and_non_whitespace_edits_are_rejected(self):
        reader = evidence.Reader(self.db, storage.decompress)
        with self.assertRaisesRegex(ValueError, 'missing benchmark document'):
            reader.read('0' * 64)
        sha = self.check(b'{}\n')
        self.db.execute("UPDATE documents SET ending='another object'")
        with self.assertRaisesRegex(ValueError, 'invalid benchmark input whitespace'):
            reader.read(sha)

    def test_modified_sample_fails_export(self):
        sha = self.check(b'{"round": 0, "elapsed_seconds": 1.25}\n')
        self.db.execute('UPDATE sample_data SET elapsed_seconds=0.25')
        with self.assertRaisesRegex(ValueError, 'checksum changed'):
            evidence.Reader(self.db, storage.decompress).read(sha)

    def test_integer_times_and_labels_keep_sql_values_and_exact_utc_spelling(self):
        times = ['1969-12-31T23:59:59.999999+00:00', '1970-01-01T00:00:00+00:00',
                 '1970-01-01T00:00:00.000001+00:00', '9999-12-31T23:59:59.999999+00:00',
                 '2026-12-31T01:02:03.000000+00:00', '2026-12-31T01:02:03Z', '2026-12-31T01:02:03+01:00',
                 '2026-02-31T01:02:03+00:00', '000123', None]
        samples = [dict(round=i, elapsed_seconds=.125, phase='measured', label='xff', utc=t)
                   for i, t in enumerate(times)]
        data = dict(rows=[dict(before={'utc': times[2]}, samples=samples)], utc=123)
        self.check(json.dumps(data).encode())
        self.assertEqual([t for t, in self.db.execute('SELECT utc FROM sample_data ORDER BY round')],
                         [-1, 0, 1, 253402300799999999, *times[4:]])
        self.assertEqual(list(self.db.execute('SELECT utc,phase,label FROM observation ORDER BY round')),
                         [(t, 'measured', 'xff') for t in times])
        self.assertEqual(set(self.db.execute('SELECT name FROM sample_name')), {('measured',), ('xff',)})
        self.assertEqual(set(self.db.execute("SELECT value FROM attribute WHERE field='utc'")), {(times[2],), (123,)})

    def test_dictionary_shares_across_documents_and_survives_reopen(self):
        documents = []
        for i in range(3):
            raw = json.dumps(dict(id=i, args=['--no-config', '123456', 123456, 'short', None])).encode()
            documents.append((self.check(raw), raw))
        evidence.compact(self.db)
        names = dict(self.db.execute('SELECT value,id FROM attribute_text'))
        self.assertEqual(set(names), {'--no-config', '123456'})
        self.assertEqual(self.db.execute('SELECT count(*) FROM attribute_data WHERE text_id IS NOT NULL').fetchone(),
                         (6,))
        self.writer = evidence.Writer(self.db)
        raw = b'{"args":["--no-config",123456,"new unique value"]}'
        documents.append((self.check(raw), raw))
        evidence.compact(self.db)
        evidence.compact(self.db)
        self.assertEqual(dict(self.db.execute('SELECT value,id FROM attribute_text')), names)
        self.assertEqual(self.db.execute('SELECT count(*) FROM attribute_data WHERE text_id=?',
                                         (names['--no-config'],)).fetchone(), (4,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM attribute_tag "
                                         "WHERE field IS NULL AND kind='value'").fetchone(), (1,))
        reader = evidence.Reader(self.db, storage.decompress)
        for sha, original in documents:
            self.assertEqual(reader.read(sha), original)
        self.assertEqual(list(self.db.execute('PRAGMA foreign_key_check')), [])

    def test_missing_tag_and_invalid_integer_timestamp_fail_export(self):
        sha = self.check(b'{"utc":"1970-01-01T00:00:00+00:00"}')
        self.db.commit()
        self.db.execute('PRAGMA foreign_keys=OFF')
        for bad in (1.25, 1 << 62):
            self.db.execute("UPDATE attribute_data SET value=? WHERE position=1", (bad,))
            with self.assertRaisesRegex(ValueError, 'UTC microseconds'):
                evidence.Reader(self.db, storage.decompress).read(sha)
        self.db.execute('UPDATE attribute_data SET tag=-1 WHERE position=1')
        with self.assertRaisesRegex(ValueError, 'attribute tag'):
            evidence.Reader(self.db, storage.decompress).read(sha)

    def test_does_not_confuse_numeric_sample_input_with_encoded_microseconds(self):
        with self.assertRaisesRegex(ValueError, 'UTC timestamp string'), self.db:
            self.writer.add(b'{"samples":[{"elapsed_seconds":1,"utc":123}]}')
        self.assertFalse(self.db.execute('SELECT 1 FROM section').fetchone())

    def test_linux_and_macos_diagnostics_are_bounded_and_section_local(self):
        linux = dict(meminfo='MemTotal:   123 kB\n', cpu_stat='cpu  01 2 3\n',
                     pressure=dict(cpu='some avg10=0.00\n', memory='', io='io\n'))
        mac = dict(vm_stat='Mach Virtual Memory Statistics\n', memory_pressure='usage: 10%\u00a0\r\n')
        raw = json.dumps(dict(rows=[dict(before=linux, after=linux)], controls=[dict(before=mac)],
                              metadata={'cpu': 'unrelated'})).encode()
        with mock.patch.object(columns, '_BLOCK_BYTES', 48):
            sha = self.check(raw)
            frames = list(self.db.execute('SELECT section_id,frame FROM diagnostic_block'))
            self.assertEqual(len({section for section, _ in frames}), 2)
            self.assertGreater(len(frames), 2)
            for _, frame in frames:
                self.assertLessEqual(len(storage.decompress(frame, 48)), 48)
        self.assertEqual(self.db.execute("SELECT count(*) FROM attribute WHERE kind='diagnostic'").fetchone(), (12,))
        self.assertEqual(self.db.execute("SELECT value FROM attribute WHERE field='cpu' AND kind='value'").fetchall(),
                         [('unrelated',)])
        self.assertEqual(evidence.Reader(self.db, storage.decompress).read(sha), raw)

    def test_oversize_reading_stays_inline(self):
        raw = json.dumps(dict(rows=[dict(meminfo='0123456789', cpu_stat='ok')])).encode()
        with mock.patch.object(columns, '_BLOCK_BYTES', 16):
            self.check(raw)
        self.assertEqual(self.db.execute("SELECT kind,value FROM attribute WHERE field='meminfo'").fetchone(),
                         ('value', '0123456789'))

    def test_diagnostic_must_match_stored_position_even_when_order_is_unchanged(self):
        sha = self.check(b'{"rows":[{"meminfo":"memory","cpu_stat":"cpu"}]}')
        self.db.execute("""UPDATE attribute_data SET position=position+1
                           WHERE tag=(SELECT id FROM attribute_tag WHERE field='cpu_stat')""")
        with self.assertRaisesRegex(ValueError, 'misplaced benchmark diagnostic'):
            evidence.Reader(self.db, storage.decompress).read(sha)

    def test_malformed_diagnostics_are_rejected_before_export(self):
        sha = self.check(b'{"rows":[{"meminfo":"original","samples":[{"elapsed_seconds":0.5}]}]}')
        first, original = self.db.execute('SELECT position,frame FROM diagnostic_block').fetchone()
        data = storage.decompress(original)
        for reason, frame in (
                ('bad header', b'invalid'),
                ('invalid storage class', 'oops'),
                ('missing checksum', zstandard.ZstdCompressor(write_checksum=False).compress(data)),
                ('unknown expanded size', zstandard.ZstdCompressor(write_checksum=True,
                                                                  write_content_size=False).compress(data)),
                ('truncated frame', original[:-1]),
                ('concatenated frames', original * 2),
                ('extra field', storage.compress(data * 2)),
                ('wrong position', storage.compress(struct.pack('<II', first + 1, 0))),
                ('truncated field', storage.compress(data[:-1])),
                ('invalid UTF-8', storage.compress(data[:-1] + b'\xff')),
                ('incomplete header', storage.compress(data + b'!'))):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, 'diagnostic'):
                self.db.execute('UPDATE diagnostic_block SET frame=?', (frame,))
                evidence.Reader(self.db, storage.decompress).read(sha)
        self.db.execute('UPDATE diagnostic_block SET frame=?', (original,))
        with mock.patch.object(columns, '_BLOCK_BYTES', len(data) - 1), \
                self.assertRaisesRegex(ValueError, 'diagnostic block size'):
            evidence.Reader(self.db, storage.decompress).read(sha)
        self.db.execute('DELETE FROM diagnostic_block')
        # Measurement queries remain independent of diagnostic decoding.
        self.assertEqual(self.db.execute('SELECT elapsed_seconds FROM observation').fetchall(), [(.5,)])
        with self.assertRaisesRegex(ValueError, 'missing or misplaced benchmark diagnostic'):
            evidence.Reader(self.db, storage.decompress).read(sha)


if __name__ == '__main__':
    unittest.main()
