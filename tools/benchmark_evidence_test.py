# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Query, share and exactly restore the measured facts behind benchmark reports."""

import json
import sqlite3
import unittest

import benchmark_database_storage as storage
import benchmark_evidence as evidence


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
        self.db.execute('UPDATE sample SET elapsed_seconds=0.25')
        with self.assertRaisesRegex(ValueError, 'checksum changed'):
            evidence.Reader(self.db, storage.decompress).read(sha)


if __name__ == '__main__':
    unittest.main()
