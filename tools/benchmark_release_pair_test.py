# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Release pair provenance, fallback and restored executable checks."""

import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

import benchmark_release_pair as pair


class ReleasePairTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.sha = 'a' * 40
        self.source = dict(revision=self.sha, tree='b' * 40, clean=True)
        self.repo = 'owner/xff'
        self.run = dict(id=123, head_sha=self.sha, event='push', head_branch='main',
                        path='.github/workflows/benchmarks.yml', repository=dict(full_name=self.repo))

    def test_reuse_only_matching_push_artifact_with_verified_digest(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as archive:
            archive.writestr('benchmark-extended-build.tar', b'pair')
        raw = buf.getvalue()
        artifact = dict(id=456, name='benchmark-extended-build-linux', expired=False,
                        digest='sha256:' + hashlib.sha256(raw).hexdigest())
        runs = [dict(self.run, event='pull_request'), dict(self.run, head_sha='c' * 40),
                dict(self.run, path='other.yml'), dict(self.run, head_branch='other'), self.run]
        items = [dict(artifact, name='benchmark-extended-build-linux_portable', id=458),
                 dict(artifact, expired=True, id=457), artifact]
        with mock.patch.object(pair, 'api') as api:
            for data in (raw, raw + b'x'):
                api.side_effect = [json.dumps(dict(workflow_runs=runs)), json.dumps(dict(artifacts=items)), data]
                if data == raw:
                    self.assertEqual(pair.retained(self.repo, self.sha, 'linux'), b'pair')
                else:
                    with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                        pair.retained(self.repo, self.sha, 'linux')
                api.assert_called_with(self.repo, 'artifacts/456/zip')

    def test_missing_or_expired_parent_is_unavailable(self):
        with mock.patch.object(pair, 'api') as api:
            api.side_effect = [json.dumps(dict(workflow_runs=[self.run])),
                               json.dumps(dict(artifacts=[dict(id=123, expired=True)]))]
            self.assertIsNone(pair.retained(self.repo, self.sha, 'linux'))
            self.assertEqual(api.call_count, 2)

    def artifact(self, symlink=False):
        directory = self.root / 'build'
        directory.mkdir()
        (directory / 'xff').write_bytes(b'lean')
        (directory / 'xff_full').write_bytes(b'full')
        link = directory / 'link-actions.json'
        pair.build.write(link, dict(actions=[dict(arguments=['-flto=thin', '-o', 'bin/xff_full'])]))
        pair.build.write(directory / 'build.json', dict(
            source=self.source, profile='portable', target='linux-x86_64-v2-portable',
            command=['--config=linux_portable', '--config=xff_full', '//xff/cli:xff_full'],
            artifact='bin/xff_full', sha256=pair.build.digest(directory / 'xff_full'),
            lean_sha256=pair.build.digest(directory / 'xff'), links_sha256=pair.build.digest(link)))
        if symlink:
            (directory / 'xff').unlink()
            (directory / 'xff').symlink_to('../outside')
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w') as archive:
            archive.add(directory, arcname='./binaries/' + self.sha)
        return buf.getvalue()

    def test_restore_binds_profile_source_both_binaries_and_link(self):
        pair.restore(self.artifact(), self.root, self.sha)
        pair.verify(self.root, self.source, 'portable')
        self.assertTrue(os.access(self.root / 'xff', os.X_OK))
        for source, profile in [(self.source, 'optimized'), (dict(self.source, tree='other'), 'portable')]:
            with self.assertRaisesRegex(ValueError, 'source or profile'):
                pair.verify(self.root, source, profile)
        for name in ('xff', 'xff_full', 'link-actions.json'):
            path = self.root / name
            original = path.read_bytes()
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'changed'):
                pair.verify(self.root, self.source, 'portable')
            path.write_bytes(original)

    def test_never_extract_links(self):
        with self.assertRaisesRegex(ValueError, 'member'):
            pair.restore(self.artifact(symlink=True), self.root, self.sha)

    def test_prepare_only_builds_unavailable_revisions(self):
        repo, parent = self.root / 'head', self.root / 'base'
        (parent / 'tools').mkdir(parents=True)
        for name in ('build_release.sh', 'benchmark_release_pair.py'):
            (parent / 'tools' / name).touch()
        raw = self.artifact()
        head = 'd' * 40
        for rebuild in (False, True):
            with (self.subTest(rebuild=rebuild),
                  mock.patch.object(pair.ci, 'revision', side_effect=[dict(sha=head), dict(sha=self.sha)]),
                  mock.patch.object(pair.build, 'git', return_value=self.sha),
                  mock.patch.object(pair.build, 'clean_source', side_effect=[dict(revision=head), self.source]),
                  mock.patch.object(pair, 'retained', return_value=None if rebuild else raw) as retained,
                  mock.patch.object(pair, 'freeze') as freeze,
                  mock.patch.object(pair, 'verify', return_value=dict(target='linux-x86_64-v2-portable',
                                                                    sha256='full', lean_sha256='lean'))):
                root = self.root / str(rebuild)
                pair.prepare(repo, parent, root, 'linux_portable', self.repo)
                retained.assert_called_once_with(self.repo, self.sha, 'linux_portable')
                self.assertEqual([call.args[0] for call in freeze.call_args_list], [repo, parent] if rebuild else [repo])
                self.assertEqual((root / 'head-profile').read_text().strip(), 'linux-x86_64-v2-portable')


if __name__ == '__main__':
    unittest.main()
