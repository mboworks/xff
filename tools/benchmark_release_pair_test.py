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

    def test_native_release_selection_includes_the_first_eligible_commit(self):
        before = '2026-12-19T14:23:29Z'
        first = '2026-12-19T14:23:30Z'
        arm = '2026-12-19T23:42:08Z'
        self.assertIsNone(pair.local_profile('linux', 'x86_64', before))
        self.assertEqual(pair.local_profile('linux', 'x86_64', first), 'optimized')
        self.assertEqual(pair.local_profile('macos', 'arm64', first), 'macos')
        self.assertIsNone(pair.local_profile('macos', 'x86_64', arm))
        for machine in ('aarch64', 'arm64'):
            self.assertIsNone(pair.local_profile('linux', machine, first))
            self.assertEqual(pair.local_profile('linux', machine, arm), 'arm64')

    def test_optimized_rebuild_uses_each_revisions_builder(self):
        for rev in ('base', 'head'):
            checkout = self.root / rev
            self.assertEqual(pair.release_builder(checkout, 'optimized'), checkout.resolve() / 'tools/build_release.sh')
        self.assertEqual(pair.release_builder(self.root, 'legacy'), Path(pair.__file__).resolve().with_name('build_release.sh'))

    def test_reuse_checks_whether_the_source_revision_trains(self):
        pair.verify_trainer(self.root, 'optimized', {})
        trainer = self.root / 'tools/release_pgo.py'
        trainer.parent.mkdir()
        trainer.write_bytes(b'trainer')
        evidence = dict(pgo=dict(training_sha256=pair.build.digest(trainer)))
        pair.verify_trainer(self.root, 'optimized', evidence)
        pair.verify_trainer(self.root, 'portable', {})
        with self.assertRaisesRegex(ValueError, 'training evidence'):
            pair.verify_trainer(self.root, 'optimized', {})
        trainer.write_bytes(b'different')
        with self.assertRaisesRegex(ValueError, 'training evidence'):
            pair.verify_trainer(self.root, 'optimized', evidence)
        trainer.unlink()
        with self.assertRaisesRegex(ValueError, 'training evidence'):
            pair.verify_trainer(self.root, 'optimized', evidence)

    def test_training_requires_both_tools_and_an_actual_profile_use_compile(self):
        training = dict(training_sha256='1' * 64, profile_sha256='2' * 64, llvm='LLVM version 23',
                        instrumented=dict(xff='3' * 64, xff_full='4' * 64),
                        commands=dict(xff={'files': 2}, xff_full={'archive-tar': 2}))
        command = ['--fdo_optimize=/scratch/training.profdata']
        manifest = dict(profile='optimized', command=command, pgo=training,
                        configuration={'tools/release_pgo.py': '1' * 64})
        args = ['-flto=thin', '-ffat-lto-objects', '-fprofile-use=bazel-out/fdo/training.profdata', 'xff/engine/walk.cc']
        actions = [dict(mnemonic='CppCompile', arguments=args)]
        pair.records.verify_training(manifest, actions)
        pair.records.verify_training(dict(profile='optimized', command=[]), [])
        for changed in (dict(command=[]), dict(command=['--fdo_instrument=/scratch']), dict(pgo={}),
                        dict(profile='portable'), dict(pgo=dict(training, commands={'xff': {'files': 2}})),
                        dict(pgo=dict(training, profile_sha256='')), dict(configuration={})):
            with self.assertRaises(ValueError):
                pair.records.verify_training(dict(manifest, **changed), actions)
        with self.assertRaisesRegex(ValueError, 'unexpected release profile'):
            pair.records.verify_training(dict(profile='optimized', command=[]), actions)
        with self.assertRaisesRegex(ValueError, 'instrumented release'):
            pair.records.verify_training(manifest, actions + [dict(arguments=['-fprofile-generate=raw'])])
        for missing in ([], [dict(mnemonic='CppCompile', arguments=args[1:])],
                        [dict(mnemonic='CppCompile', arguments=[*args, '-fprofile-use=other.profdata'])],
                        [dict(mnemonic='CppCompile', arguments=[args[0], *args[2:]])],
                        [dict(mnemonic='CppCompile', arguments=[*args, '-fno-lto'])],
                        [dict(mnemonic='CppCompile', arguments=[args[0], args[-1]])]):
            with self.assertRaisesRegex(ValueError, 'profile-use compilation'):
                pair.records.verify_training(manifest, missing)

    def test_freeze_keeps_the_profile_receipt_with_the_optimized_pair(self):
        checkout, frozen = self.root / 'source', self.root / 'saved'
        (checkout / 'tools').mkdir(parents=True)
        frozen.mkdir()
        trainer = checkout / 'tools/release_pgo.py'
        trainer.write_bytes(b'training policy')
        receipt = dict(training_sha256=pair.build.digest(trainer), profile_sha256='5' * 64, llvm='LLVM',
                       instrumented=dict(xff='7' * 64, xff_full='8' * 64),
                       commands=dict(xff={'files': 2}, xff_full={'archive-tar': 1}))

        label = '--//xff/cli:startup_profile=@xff_training//:profile'
        profile = '-Wl,--irpgo-profile=external/xff_training/training.profdata'
        order = '-Wl,--bp-startup-sort=function'

        def stage(command, repo, log):
            self.assertEqual(repo, checkout)
            self.assertEqual(command[:-1], [str(checkout.resolve() / 'tools/build_release.sh'), 'optimized', '0.0.0'])
            target = 'linux-x86_64-v3-optimized'
            output = Path(command[-1])
            (output / 'dist').mkdir()
            for name in ('xff', 'xff_full'):
                (output / 'dist' / f'{name}-{target}').write_bytes(name.encode())
            (repo / 'unstripped').write_bytes(b'full')
            (output / 'build.args').write_text('\n'.join([
                target, 'unstripped', 'bazel', 'build', '--config=linux_optimized', '--config=xff_full',
                '--linkopt=-Wl,--lto-O3', '--fdo_optimize=/test/training.profdata', label,
                '//xff/cli:xff', '//xff/cli:xff_full']))
            pair.build.write(output / 'training.json', receipt)
            pair.build.write(output / 'link-actions.json', dict(actions=[
                dict(mnemonic='CppCompile', arguments=[
                    '-flto=thin', '-ffat-lto-objects', '-fprofile-use=out/training.profdata', 'xff/engine/walk.cc']),
                dict(mnemonic='CcStrip', arguments=['-o', 'stripped', 'unstripped']),
                dict(mnemonic='CppLink', arguments=[
                    '-flto=thin', '-Wl,--fat-lto-objects', '-Wl,--lto-O3', profile, order, '-o', 'unstripped'])]))

        with (mock.patch.object(pair.build, 'build_logged', side_effect=stage),
              mock.patch.object(pair.build, 'clean_source', return_value=self.source)):
            pair.freeze(checkout, frozen, self.source, 'optimized')
        saved = pair.verify(frozen, self.source, 'optimized')
        actions = pair.records.read(frozen / 'link-actions.json')['actions']
        for removed in ('-flto=thin', '-Wl,--fat-lto-objects', '-Wl,--lto-O3', profile, order):
            link = dict(actions[-1], arguments=[arg for arg in actions[-1]['arguments'] if arg != removed])
            with self.subTest(removed=removed), self.assertRaisesRegex(ValueError, 'link'):
                pair.records.production_link(saved, [*actions[:-1], link])
        full = [dict(action, arguments=[{'-flto=thin': '-flto=full', '-Wl,--fat-lto-objects': '-ffat-lto-objects'}
                                        .get(arg, arg) for arg in action['arguments']]) for action in actions]
        with self.assertRaisesRegex(ValueError, 'link options'):
            pair.records.production_link(saved, full)
        full[-1]['arguments'].append('-Wl,-z,keep-text-section-prefix')
        self.assertIn('-flto=full', pair.records.production_link(saved, full))
        with self.assertRaisesRegex(ValueError, 'profile-use compilation'):
            pair.records.production_link(saved, [*actions[:-1], full[-1]])
        for conflict in ('-flto=thin', '-fno-lto'):
            link = dict(full[-1], arguments=[*full[-1]['arguments'], conflict])
            with self.subTest(conflict=conflict), self.assertRaisesRegex(ValueError, 'link evidence'):
                pair.records.production_link(saved, [*full[:-1], link])
        original = actions[-1]['arguments']
        without = [arg for arg in original if arg not in (profile, order)]
        for flags in ([profile + '.other', order], [profile, order, order], [profile, profile, order]):
            link = dict(actions[-1], arguments=without + flags)
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, 'startup profile'):
                pair.records.production_link(saved, [*actions[:-1], link])
        ordinary = dict(saved, command=[arg for arg in saved['command'] if arg != label])
        with self.assertRaisesRegex(ValueError, 'startup profile'):
            pair.records.production_link(ordinary, actions)
        pair.records.production_link(ordinary, [*actions[:-1], dict(actions[-1], arguments=without)])
        self.assertEqual(saved['pgo'], receipt)
        self.assertEqual(saved['configuration']['tools/release_pgo.py'], receipt['training_sha256'])
        self.assertFalse((frozen / 'training.json').exists())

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
        pair.build.write(link, dict(actions=[dict(mnemonic='CppLink', arguments=['-flto=thin', '-o', 'bin/xff_full'])]))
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
                  mock.patch.object(pair.build, 'revision', side_effect=[dict(sha=head), dict(sha=self.sha)]),
                  mock.patch.object(pair.build, 'git', return_value=self.sha),
                  mock.patch.object(pair.build, 'clean_source', side_effect=[dict(revision=head), self.source]),
                  mock.patch.object(pair, 'retained', return_value=None if rebuild else raw) as retained,
                  mock.patch.object(pair, 'freeze') as freeze,
                  mock.patch.object(pair, 'verify', return_value=dict(target='linux-x86_64-v2-portable',
                                                                    sha256='full', lean_sha256='lean'))):
                root = self.root / str(rebuild)
                bazel = ['/opt/bazel', '--nosystem_rc', '--nohome_rc'] if rebuild else None
                pair.prepare(repo, parent, root, 'linux_portable', self.repo, bazel=bazel)
                retained.assert_called_once_with(self.repo, self.sha, 'linux_portable')
                self.assertEqual([call.args[0] for call in freeze.call_args_list], [repo, parent] if rebuild else [repo])
                for call in freeze.call_args_list:
                    self.assertEqual(call.kwargs['bazel'], bazel)
                self.assertEqual((root / 'head-profile').read_text().strip(), 'linux-x86_64-v2-portable')


if __name__ == '__main__':
    unittest.main()
