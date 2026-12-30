# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Test benchmark compatibility, source association, rendering, and retention."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

import benchmark_history as history
from test_paths import repository_file

HEAD = "a" * 40
BASE = "b" * 40


def sample(value=2):
    row = {metric: value for metric in history.METRICS}
    row.update(shape="broad", scenario="listing", exit_code=0)
    return {"fixture": {"files_per_root": 2, "directory": "/temporary"},
            "binary_sha256": "binary", "measurements": [row]}


def record():
    return {"schema": 1, "head": HEAD, "base": BASE,
            "contract": {"repetitions": 2, "fixture": {"files_per_root": 2}},
            "samples": {"base": [sample(2), sample(4)], "head": [sample(4), sample(8)]}}


def source(run=1, attempt=1, event="pull_request", sha=HEAD):
    return {"id": run, "run_attempt": attempt, "created_at": f"2026-09-19T10:{run:02}:00Z",
            "head_sha": sha, "head_branch": "feature", "event": event, "pull_requests": [{"number": 9}]}


def comparison(elapsed=2):
    observed = {metric: elapsed for metric in history.benchmark_compare.METRICS}
    observed.update(stderr='', exit_codes=[0])
    return {'schema': 1, 'contract': {
                'repetitions': 1, 'retained': 1, 'estimator': 'mean-fastest',
                'file_counts': [10], 'cpu_counts': [1], 'build_identity': 'build',
                'storage': {'filesystem': 'tmpfs', 'memory_required': True},
                'affinity_by_cpu_count': {'1': [0]}},
            'tools': {'xff': {'sha256': 'binary'}, 'find': {'sha256': 'find', 'status': 'available'}},
            'tasks': [{'dataset': 'broad', 'shape': 'broad-10', 'name': 'files', 'cpus': 1, 'files': 10,
                       'fixture_identity': 'fixture', 'expected_sha256': 'output', 'input_files': 10,
                       'expected_count': 10, 'skips': {},
                       'participants': {tool: {'samples': [observed], 'pipeline': [[tool, '.']]}
                                        for tool in ('xff', 'find')}}]}


class BenchmarkPresentationBaselineTest(unittest.TestCase):
    def retain(self, root, run, head, elapsed=2, event='push', branch='main', baseline=None):
        value = record()
        value.update(head=head, tool_comparisons=comparison(elapsed))
        if baseline is not None:
            value['tool_comparisons']['baseline'] = baseline
        provenance = source(run, event=event, sha=head)
        provenance['head_branch'] = branch
        history.retain(root, value, provenance)
        return root / 'runs' / str(run) / '1' / 'report.json'

    def reconstruct(self, root, revisions):
        with mock.patch.object(history.subprocess, 'check_output', return_value='\n'.join(revisions)) as git:
            result = history.presentation_baselines(root, root)
        git.assert_called_once_with(['git', '-C', str(root), 'rev-list', '--first-parent', 'HEAD'], text=True)
        return result

    def test_uses_nearest_ancestor_even_if_older_revision_was_measured_later(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = self.retain(root, 2, HEAD)
            self.retain(root, 1, BASE, 3)
            self.retain(root, 4, 'c' * 40, 4)  # Older revision, newer measurement date.
            self.retain(root, 5, 'd' * 40, 5)  # Future revision.
            self.retain(root, 6, 'e' * 40, 6, event='pull_request')
            before = {path: path.read_bytes() for path in root.rglob('report.json')}
            result = self.reconstruct(root, ['d' * 40, HEAD, 'e' * 40, BASE, 'c' * 40])
            self.assertEqual(result[current]['head'], BASE)
            self.assertEqual(result[current]['run'], 1)
            self.assertEqual(result[current]['averages']['broad/files/1/10']['xff'], 3)
            self.assertEqual(before, {path: path.read_bytes() for path in root.rglob('report.json')})

    def test_existing_baseline_and_unrelated_revision_are_not_rewritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recorded = self.retain(root, 1, HEAD, baseline={
                'status': 'available', 'head': BASE, 'run': 7, 'attempt': 1,
                'policy': 'mean of fastest 1/1 runs', 'averages': {}})
            unrelated = self.retain(root, 2, 'c' * 40)
            self.retain(root, 3, BASE)
            result = self.reconstruct(root, [HEAD, BASE])
            self.assertNotIn(recorded, result)
            self.assertNotIn(unrelated, result)
            self.assertEqual(result, {})  # The oldest known commit cannot compare with itself.

    def test_incompatible_nearest_ancestor_falls_back_to_compatible_older_one(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = self.retain(root, 3, HEAD)
            changed = self.retain(root, 2, BASE)
            value = json.loads(changed.read_text())
            value['tool_comparisons']['contract']['build_identity'] = 'different-build'
            changed.write_text(json.dumps(value))
            self.retain(root, 1, 'c' * 40)
            result = self.reconstruct(root, [HEAD, BASE, 'c' * 40])
            self.assertEqual(result[current]['head'], 'c' * 40)

    def test_packed_reports_are_read_without_modifying_the_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = self.retain(root, 2, HEAD)
            previous = self.retain(root, 1, BASE)
            packed = previous.with_suffix('.json.gz')
            original = gzip.compress(previous.read_bytes())
            packed.write_bytes(original)
            previous.unlink()
            self.assertEqual(self.reconstruct(root, [HEAD, BASE])[current]['head'], BASE)
            self.assertEqual(packed.read_bytes(), original)
            self.assertFalse(previous.exists())

    def test_refreshed_pages_render_reconstructed_baseline_but_raw_json_stays_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = self.retain(root, 2, HEAD)
            self.retain(root, 1, BASE)
            original = current.read_bytes()
            baselines = self.reconstruct(root, [HEAD, BASE])
            for render in (lambda: history.render_site(root, [], 'owner/repo', baselines),
                           lambda: history.reference_pages(root, [], root, 'owner/repo', baselines)):
                with self.subTest(render=render), mock.patch.object(history.subprocess, 'check_output', return_value=''):
                    render()
                    document = current.with_name('index.html').read_text()
                    self.assertIn('baseline was reconstructed', document)
                    self.assertNotIn('No compatible merged baseline', document)
                    self.assertIn(BASE[:10], document)
                    self.assertEqual(current.read_bytes(), original)

    def test_no_main_results_needs_no_git_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.retain(root, 1, HEAD, event='pull_request')
            with mock.patch.object(history.subprocess, 'check_output') as git:
                self.assertEqual(history.presentation_baselines(root, root), {})
            git.assert_not_called()

    def test_refresh_command_connects_reconstruction_to_published_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = self.retain(root, 2, HEAD)
            self.retain(root, 1, BASE)
            pulls = root / 'pulls.json'
            pulls.write_text('[]')
            arguments = ['benchmark_history.py', 'refresh', '--root', str(root), '--pulls', str(pulls),
                         '--checkout', str(root), '--repository', 'owner/repo']
            def git(command, text):
                self.assertTrue(text)
                return HEAD + '\n' + BASE if 'rev-list' in command else ''
            with mock.patch('sys.argv', arguments), mock.patch.object(history.subprocess, 'check_output', side_effect=git):
                self.assertEqual(history.main(), 0)
            self.assertIn('baseline was reconstructed', current.with_name('index.html').read_text())
            self.assertNotIn('baseline', json.loads(current.read_text())['tool_comparisons'])


class BenchmarkHistoryTest(unittest.TestCase):
    def test_comparisons_are_rendered_and_bound_to_head_binary(self):
        value = record()
        comparison = {"schema": 1, "tools": {"xff": {"sha256": "binary"}},
                      "contract": {"repetitions": 1},
                      "tasks": [{"shape": "broad", "name": "files", "expected_count": 0,
                                 "participants": {}, "skips": {"<fzf>": "not installed"}}]}
        value["tool_comparisons"] = comparison
        self.assertIn("Tool comparisons", history.render_report(value))
        self.assertIn("&lt;fzf&gt;", history.render_report(value))
        with tempfile.TemporaryDirectory() as directory:
            history.retain(Path(directory), value, source())
            comparison["contract"]["release_profile"] = "linux-x86_64-v2-portable"
            with self.assertRaisesRegex(ValueError, "profile"):
                history.retain(Path(directory), dict(value, platform="linux"), source(2))
            history.retain(Path(directory), dict(value, platform="linux_portable"), source(2))
            arm = dict(value, platform='linux_arm64')
            with self.assertRaisesRegex(ValueError, 'profile'):
                history.retain(Path(directory), arm, source(2))
            comparison['contract'].update(release_profile='linux-arm64-portable', machine='x86_64')
            with self.assertRaisesRegex(ValueError, 'machine'):
                history.retain(Path(directory), arm, source(2))
            comparison['contract']['machine'] = 'aarch64'
            with self.assertRaisesRegex(ValueError, 'profile'):
                history.retain(Path(directory), dict(value, platform='linux_portable'), source(2))
            history.retain(Path(directory), arm, source(2))
            comparison["tools"]["xff"]["sha256"] = "different"
            with self.assertRaisesRegex(ValueError, "head binary"):
                history.retain(Path(directory), value, source(2))

    def test_main_measurement_queue_preserves_pending_merged_revisions(self):
        workflow = repository_file('.github/workflows/benchmarks.yml').read_text()
        concurrency = workflow.split('\nconcurrency:\n', 1)[1].split('\njobs:', 1)[0]
        self.assertIn('group: benchmarks-${{ github.ref }}', concurrency)
        self.assertRegex(concurrency, r'(?m)^  queue: max$')
        self.assertRegex(concurrency, r'(?m)^  cancel-in-progress: false$')

    def test_workflow_keeps_measurement_unprivileged_and_publication_serialized(self):
        measure = repository_file(".github/workflows/benchmarks.yml").read_text()
        shard_action = repository_file(".github/actions/benchmark-measure/action.yml").read_text()
        publish = repository_file(".github/workflows/benchmark_pages.yml").read_text()
        self.assertIn("permissions:\n  actions: read\n  contents: read", measure)
        self.assertIn("persist-credentials: false", measure)
        self.assertNotIn("pull_request:", measure)
        self.assertNotIn("tags:", measure)
        self.assertIn("branches: [main]", measure)
        self.assertIn("workflow_dispatch: {}", measure)
        self.assertIn('base_sha="$(git rev-parse HEAD^1)"', measure)
        self.assertIn("tools/benchmark_release_pair.py", measure)
        self.assertIn("platform: [linux, linux_portable, linux_arm64, macos]", measure)
        self.assertIn("--release-profile=", shard_action)
        self.assertEqual(measure.count("tools/benchmark_history.py build-identity"), 2)
        self.assertIn("tools/benchmark_history.py build-identity", shard_action)
        self.assertIn('--build-identity="${identity}"', shard_action)
        self.assertIn("target.files_to_run.executable.path", measure)
        self.assertIn("'default-ubuntu24' || 'default'", measure)
        self.assertNotIn("bazel-cache-save", measure)
        self.assertIn("group: benchmark-publication-latest-${{ github.ref }}\n  queue: single\n  cancel-in-progress: false", publish)
        self.assertIn("group: coverage-pages\n      queue: max\n      cancel-in-progress: false", publish)
        self.assertIn("ref: main\n          path: source", publish)
        self.assertNotIn("actions/deploy-pages@", publish)
        self.assertIn('python3 source/tools/publish_site.py --repo=site', publish)
        self.assertIn("bash -c 'set -euo pipefail; refresh_site'", publish)
        self.assertIn("benchmark_reconcile_ci.py", publish)
        self.assertNotIn("--keep=100", publish)
        self.assertIn("retention-days: 30", shard_action)
        self.assertIn("shard: [0, 1, 2]", measure)
        self.assertIn("fail-fast: false", measure)

        self.assertIn("--adaptive --count=5", measure)
        self.assertIn("--partition=samples --repetitions=15 --keep=15", measure)
        self.assertIn("--shard-plan=benchmark-plan.json", shard_action)
        self.assertIn("--repetitions=3 --keep=3", shard_action)
        self.assertIn("--merge-adaptive-directory=candidate-shards", measure)
        self.assertNotIn('shards/*/*.json', measure)
        self.assertIn("git -C site add --all", publish)

    def test_disposable_pages_regenerate_from_packed_observations_without_mutating_them(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            history.retain(root, record(), source(event='push'))
            report = root / 'runs/1/1/report.json'
            original = report.read_bytes()
            packed = report.with_suffix('.json.gz')
            payload = gzip.compress(original)
            packed.write_bytes(payload)
            report.unlink()
            page = report.with_name('index.html')
            page.unlink(missing_ok=True)
            prepared = history.prepare_reports(root)
            self.assertEqual(len(prepared), 1)
            self.assertTrue(page.is_file())
            self.assertFalse(report.exists())
            self.assertEqual(packed.read_bytes(), payload)

    def test_database_publication_verifies_remote_before_removing_old_backups(self):
        workflow = repository_file('.github/workflows/benchmark_pages.yml').read_text()
        pack = workflow.index('benchmark_database.py --root=site/benchmarks')
        push = workflow.index('python3 source/tools/publish_site.py --repo=site', pack)
        verify = workflow.index('benchmark_database_update.py verify-pushed', push)
        prune = workflow.index('benchmark_database_update.py prune', verify)
        cleanup_push = workflow.index('python3 source/tools/publish_site.py --repo=site', prune)
        self.assertEqual(sorted((pack, push, verify, prune, cleanup_push)),
                         [pack, push, verify, prune, cleanup_push])
        self.assertIn('--defer-cleanup', workflow[pack:push])
        self.assertIn('name: Retain benchmark database verification\n        if: always()', workflow)
        self.assertIn('benchmark-update-verification.json', workflow)

    def test_pages_waits_for_a_unique_uploaded_artifact_before_deployment(self):
        workflow = repository_file('.github/workflows/pages_deploy.yml').read_text()
        upload = workflow.index('uses: actions/upload-pages-artifact@')
        wait = workflow.index('name: Wait for the uploaded Pages artifact', upload)
        deploy = workflow.index('uses: actions/deploy-pages@', wait)
        self.assertEqual(sorted((upload, wait, deploy)), [upload, wait, deploy])
        guard = workflow[wait:deploy]
        self.assertIn('for delay in 15 30 60', guard)
        self.assertIn('gh api --paginate --slurp', guard)
        self.assertIn('.expired == false', guard)
        self.assertIn('length == 1', guard)
        self.assertIn('exit 1', guard)

    def test_full_suite_runs_independently_of_paired_measurements(self):
        workflow = repository_file('.github/workflows/benchmarks.yml').read_text()
        build = workflow.split('  build:\n', 1)[1].split('  expression:\n', 1)[0]
        expression = workflow.split('  expression:\n', 1)[1].split('  measure:\n', 1)[0]
        aggregate = workflow.split('  aggregate:\n', 1)[1]
        self.assertNotIn('Measure alternating base and head workloads', build)
        self.assertNotIn('Measure expression preparation', build)
        self.assertIn('name: benchmark-build-${{ matrix.platform }}', build)
        self.assertIn('needs: build', expression)
        self.assertIn('name: benchmark-seed-${{ matrix.platform }}', expression)
        self.assertIn('--resource-launcher="${RUNNER_TEMP}/benchmark-resource-launcher"', expression)
        self.assertIn('  measure:\n    needs: build', workflow)
        self.assertIn('pattern: benchmark-seed-*', aggregate)
        self.assertIn('--seed-directory=seed-metadata', aggregate)
        self.assertIn("needs.expression.result == 'success'", aggregate)

    def test_publication_coalesces_requests_and_reconciles_sources(self):
        workflow = repository_file('.github/workflows/benchmark_pages.yml').read_text()
        self.assertIn('types: [completed]', workflow)
        self.assertIn('group: benchmark-publication-latest', workflow)
        reconcile = repository_file('tools/benchmark_reconcile_ci.py').read_text()
        self.assertIn('benchmark_preview_ci.collect', reconcile)
        self.assertIn("('benchmarks.yml', 'push', 'completed', retain_benchmarks)", reconcile)
        self.assertIn("('benchmark_backfill.yml', 'workflow_dispatch', 'completed', retain_backfill)", reconcile)

    def test_fifth_candidate_requires_unresolved_fourth_agreement(self):
        workflow = repository_file('.github/workflows/benchmarks.yml').read_text()
        for platform_name in ('linux', 'macos'):
            with self.subTest(platform=platform_name):
                job = workflow.split(f'  measure-fifth-{platform_name}:', 1)[1]
                job = re.split(r'\n  [a-z][a-z-]*:', job, maxsplit=1)[0]
                self.assertIn('needs: select-fourth', job)
                self.assertIn("needs.select-fourth.result == 'success'", job)
                self.assertIn(f"needs.select-fourth.outputs.{platform_name}_fifth == 'true'", job)
                self.assertNotIn('needs.select-initial.outputs', job)

    def test_pr_expression_measurements_do_not_block_full_suite(self):
        workflow = repository_file('.github/workflows/main.yml').read_text()
        build = workflow.split('  benchmark-build:\n', 1)[1].split('  benchmark-expression:\n', 1)[0]
        expression = workflow.split('  benchmark-expression:\n', 1)[1].split('  benchmark-measure:\n', 1)[0]
        self.assertNotIn('Measure expression preparation', build)
        self.assertIn('expression_benchmark expression_run_benchmark', build)
        self.assertIn('"${RUNNER_TEMP}/expression_benchmark"', expression)
        self.assertIn('"${RUNNER_TEMP}/expression_run_benchmark"', expression)
        self.assertIn('  benchmark-measure:\n    name:', workflow)

    def test_pr_builds_overlap_tests_but_measurements_wait_for_both(self):
        workflow = repository_file('.github/workflows/main.yml').read_text()
        def job(name):
            source = workflow.split('\n  ' + name + ':\n', 1)[1]
            return re.split(r'\n  [\w-]+:', source, maxsplit=1)[0]

        for name in ('test', 'benchmark-build'):
            self.assertIn('needs: [pre-commit, trunk]', job(name))
        for name in ('benchmark-release', 'benchmark-expression', 'benchmark-measure'):
            self.assertIn('needs: [test, benchmark-build]', job(name))
            self.assertNotIn('always()', job(name))
        # These jobs tolerate skipped shards. Never select or publish after a failed test.
        for name in ('benchmark-select-initial', 'benchmark-aggregate'):
            for dependency in ('test', 'benchmark-build'):
                self.assertIn(f"needs.{dependency}.result == 'success'", job(name))

        build = job('benchmark-build')
        self.assertIn("if: github.event_name == 'pull_request'", build)
        self.assertIn('tools/build_release.sh portable 0.0.0', job('test'))
        self.assertIn('name: release-candidate-ubuntu-latest', job('test'))
        for os_name, profile, target in (('ubuntu-24.04', 'optimized', 'linux-x86_64-v3-optimized'),
                                         ('macos-latest', 'macos', 'macos-arm64')):
            entry = build.split('- os: ' + os_name, 1)[1].split('- os: ', 1)[0]
            self.assertIn('profile: ' + profile, entry)
            self.assertIn('target: ' + target, entry)
        self.assertIn('name: release-candidate-${{ matrix.os }}', build)
        self.assertLess(build.index('cp "${executable}"'), build.index('run: tools/build_release.sh'))
        self.assertLess(build.index('run: tools/build_release.sh'), build.index('Freeze staged benchmark CLI'))

    def test_merge_gate_includes_every_workflow_job(self):
        jobs = repository_file('.github/workflows/main.yml').read_text().split('\njobs:\n', 1)[1]
        declared = set(re.findall(r'(?m)^  ([\w-]+):$', jobs)) - {'done'}
        gate = jobs.split('\n  done:\n', 1)[1].split('    needs:', 1)[1].split(']', 1)[0]
        self.assertIn('benchmark-release', declared)
        self.assertCountEqual(re.findall(r'[\w-]+', gate), declared)

    def test_pr_and_main_measurements_use_the_same_runner_identity(self):
        main = repository_file(".github/workflows/benchmarks.yml").read_text()
        pr = repository_file(".github/workflows/main.yml").read_text()
        shard_action = repository_file(".github/actions/benchmark-measure/action.yml").read_text()
        self.assertIn('--runner-class="github-hosted ${BENCHMARK_RUNNER}"', shard_action)
        self.assertIn("runner: ${{ matrix.os }}", main)
        self.assertIn("runner: ${{ matrix.os }}", pr)
        self.assertIn("platform: linux\n            os: ubuntu-latest", main)
        self.assertIn("platform: macos\n            os: macos-latest", main)
        self.assertIn("platform: linux_arm64\n            os: ubuntu-24.04-arm", main)
        for stage in ("fourth", "fifth"):
            job = main.split(f"  measure-{stage}-arm64:\n", 1)[1].split("\n\n", 1)[0]
            self.assertIn("runs-on: ubuntu-24.04-arm", job)
            self.assertIn("platform: linux_arm64", job)
            self.assertIn(f"linux_arm64_{stage} == 'true'", job)

    def test_ci_shards_receive_the_prebuilt_native_resource_launcher(self):
        for workflow, job in (('.github/workflows/main.yml', 'benchmark-build'),
                              ('.github/workflows/benchmarks.yml', 'build')):
            with self.subTest(workflow=workflow):
                source = repository_file(workflow).read_text().split('\n  ' + job + ':', 1)[1]
                source = re.split(r'\n  [a-z][a-z-]*:', source, maxsplit=1)[0]
                self.assertIn("bazel cquery 'config(//tools:process_resources_native, target)' "
                              "--config=clang_opt", source)
                self.assertIn('cp "${launcher}" "${RUNNER_TEMP}/benchmark-resource-launcher"', source)
                self.assertIn('tar -cf benchmark-build.tar -C "${RUNNER_TEMP}" '
                              'benchmark-head release-profile', source)
                self.assertIn('expression_benchmark expression_run_benchmark expression-cpu', source)
                # A Python driver's data dependency can use a transitioned configuration.
                # Build the exact target configuration queried and copied below.
                head_build = source.split('bazel build ', 1)[1].split('\n', 1)[0].split()
                self.assertIn('//tools:process_resources_native', head_build)
                self.assertIn('--config=clang_opt', head_build)
                self.assertNotIn('bazel build //xff/cli:xff', source)
                self.assertIn('Freeze staged benchmark CLI', source)
                self.assertLess(source.index('bazel build '),
                                source.index('bazel cquery '))
        action = repository_file('.github/actions/benchmark-measure/action.yml').read_text()
        self.assertIn('test -x "${RUNNER_TEMP}/benchmark-resource-launcher"', action)
        self.assertIn('--resource-launcher="${RUNNER_TEMP}/benchmark-resource-launcher"', action)
        self.assertNotIn('bazel build', action)
        self.assertNotIn('bazel run', action)

    def test_native_benchmarks_share_release_codegen_without_production_lto(self):
        rc = repository_file('.bazelrc').read_text()
        self.assertNotRegex(rc, r'(?m)^common:clang_opt .*fat_lto_objects')
        self.assertRegex(rc, r'(?m)^common:clang_release .*--features=fat_lto_objects')
        for release, cpu, flags in (
                ('linux_optimized', 'linux_optimized_cpu', '--copt=-O3 --copt=-march=x86-64-v3 --copt=-mtune=generic'),
                ('linux_arm64_portable', 'linux_arm64_cpu', '--copt=-march=armv8-a')):
            self.assertRegex(rc, rf'(?m)^common:{release} .*--config={cpu}$')
            self.assertIn(f'common:{cpu} {flags}\n', rc)

    def test_benchmark_binaries_are_frozen_from_matching_configurations(self):
        cases = [('main.yml', 'linux', 'linux_optimized_cpu'), ('main.yml', 'macos', ''),
                 ('benchmarks.yml', 'linux', 'linux_optimized_cpu'), ('benchmarks.yml', 'macos', ''),
                 ('benchmarks.yml', 'linux_arm64', 'linux_arm64_cpu'), ('benchmarks.yml', 'linux_portable', '')]
        for workflow, platform, cpu in cases:
            with self.subTest(workflow=workflow, platform=platform), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                tools = root / 'tools'
                tools.mkdir()
                bazel = tools / 'bazel'
                bazel.write_text('#!' + sys.executable + '\n' + textwrap.dedent("""\
                    import os
                    import pathlib
                    import re
                    import sys
                    args = sys.argv[1:]
                    parent = pathlib.Path.cwd().name == 'benchmark-base'
                    if parent:
                        startup = args.pop(0)
                        assert startup == '--output_base=' + str(pathlib.Path.home() / 'benchmark-base-output')
                        assert {'--config=clang', '--config=release', '--features=-thin_lto'} <= set(args)
                    if parent or args[0] == 'cquery' or '//tools:process_resources_native' in args:
                        assert '--repository_cache=' + str(pathlib.Path.home() / '.cache/bazel-repo') in args
                        assert '--disk_cache=' + str(pathlib.Path.home() / '.cache/bazel-disk') in args
                        if not parent:
                            cpu = os.environ['BENCHMARK_CPU']
                            expected = ['--config=clang_opt'] + (['--config=' + cpu] if cpu else [])
                            assert [a for a in args if a.startswith('--config=')] == expected, args
                            if os.environ['PLATFORM'] == 'linux_portable':
                                assert not any(':expression' in a for a in args), args
                    config = 'production' if '--config=clang_release' in args else 'native'
                    if parent:
                        config = 'parent'
                    output = pathlib.Path('configured-output') / config
                    def artifact(label):
                        return output / label.removeprefix('//').replace(':', '/')
                    if args[0] == 'build':
                        for label in args:
                            if label.startswith('//'):
                                binary = artifact(label)
                                binary.parent.mkdir(parents=True, exist_ok=True)
                                binary.write_text(config + ' ' + label)
                                binary.chmod(0o755)
                        link = pathlib.Path('bazel-bin')
                        link.unlink(missing_ok=True)
                        link.symlink_to(output)
                    elif args[0] == 'cquery':
                        label = re.fullmatch(r'config[(](//[^,]+), target[)]', args[1])
                        label = label.group(1) if label else args[1]
                        binary = artifact(label)
                        assert binary.is_file(), binary
                        print(binary)
                    else:
                        raise AssertionError(args)
                    """))
                bazel.chmod(0o755)
                source = repository_file('.github/workflows/' + workflow).read_text()
                job = 'benchmark-build' if workflow == 'main.yml' else 'build'
                entry = source.split('\n  ' + job + ':', 1)[1].split('    runs-on:', 1)[0]
                entry = entry.split('platform: ' + platform + '\n', 1)[1].split('- os:', 1)[0]
                self.assertEqual(re.findall(r'cpu_config: (\w+)', entry), [cpu] if cpu else [])
                self.assertIn('BENCHMARK_CPU: ${{ matrix.cpu_config }}', source)
                self.assertEqual(source.count('cpu_config=$(cat "${RUNNER_TEMP}/expression-cpu"),lto=false,pgo=false'), 2)
                def step(name):
                    block = source.split('      - name: ' + name + '\n', 1)[1].split('\n      - ', 1)[0]
                    return textwrap.dedent(block.split('        run: |\n', 1)[1])
                helper_name = 'Build benchmark helpers (optimized, no LTO)'
                production_name = 'Freeze staged benchmark CLI'
                self.assertLess(source.index(helper_name), source.index(production_name))
                environment = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ['PATH'],
                                   BENCHMARK_CPU=cpu, PLATFORM=platform,
                                   HOME=str(root), RUNNER_TEMP=str(root), GITHUB_ENV=str(root / 'github-env'))
                subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', step(helper_name)], cwd=root,
                               env=environment, check=True, capture_output=True, text=True)
                launcher = root / 'benchmark-resource-launcher'
                self.assertEqual(launcher.read_text(), 'native //tools:process_resources_native')
                # A later configuration switch can change bazel-bin or overwrite original artifacts.
                (root / 'configured-output/native/tools/process_resources_native').write_text('overwritten')
                helpers = ('expression_benchmark', 'expression_run_benchmark')
                if platform == 'linux_portable':
                    self.assertFalse(any((root / target).exists() for target in helpers))
                    helpers = ()
                else:
                    self.assertEqual((root / 'expression-cpu').read_text().strip(), cpu or 'default')
                for target in helpers:
                    (root / 'configured-output/native/xff/engine' / target).write_text('overwritten')
                profile = 'linux-x86_64-v3-optimized'
                environment.update(PROFILE=profile, BENCHMARK_HEAD='head', BENCHMARK_BASE='base')
                if workflow == 'main.yml':
                    (root / 'dist').mkdir()
                    staged = root / 'dist' / ('xff-' + profile)
                else:
                    pair = root / 'extended-build'
                    for role in ('head', 'base'):
                        (pair / 'binaries' / role).mkdir(parents=True)
                        (pair / (role + '-profile')).write_text(profile)
                    (pair / 'binaries/base/xff').write_text('parent')
                    staged = pair / 'binaries/head/xff'
                staged.write_text('production //xff/cli:xff')
                subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', step(production_name)], cwd=root,
                               env=environment, check=True, capture_output=True, text=True)
                self.assertEqual((root / 'release-profile').read_text().strip(), profile)
                if workflow == 'benchmarks.yml':
                    self.assertEqual((root / 'benchmark-base-bin').read_text(), 'parent')
                    parent = root / 'benchmark-base'
                    parent.mkdir()
                    subprocess.run(['bash', '-e', '-o', 'pipefail', '-c',
                                    step('Build baseline read helper (optimized, no LTO)')],
                                   cwd=parent, env=environment, check=True, capture_output=True, text=True)
                    for role, config in [('head', 'native'), ('base', 'parent')]:
                        self.assertEqual((root / f'benchmark-{role}-reads').read_text(),
                                         config + ' //xff/engine:read_benchmark')
                frozen = root / 'benchmark-head'
                self.assertTrue(os.access(frozen, os.X_OK))
                self.assertEqual(frozen.read_text(), 'production //xff/cli:xff')
                subprocess.run([str(bazel), 'build', '//xff/cli:xff', '--config=clang_opt'],
                               cwd=root, env=environment, check=True, capture_output=True, text=True)
                self.assertEqual(frozen.read_text(), 'production //xff/cli:xff')
                self.assertEqual(launcher.read_text(), 'native //tools:process_resources_native')
                for target in helpers:
                    self.assertEqual((root / target).read_text(), 'native //xff/engine:' + target)

    def test_workflow_lto_builds_select_only_shipping_cli_targets(self):
        import shlex
        shipping = {'//xff/cli:xff', '//xff/cli:xff_full'}
        for workflow in ('main.yml', 'benchmarks.yml', 'benchmark_backfill.yml', 'release.yml'):
            source = repository_file('.github/workflows/' + workflow).read_text().replace('\\\n', ' ')
            for line in source.splitlines():
                command = line.strip()
                if not command.startswith('bazel ') or '--config=clang_release' not in command:
                    continue
                args = shlex.split(command)
                if args[1] == 'cquery':
                    continue
                with self.subTest(workflow=workflow, command=command):
                    self.assertEqual(args[1], 'build')
                    targets = {arg for arg in args if arg.startswith(('//', '@'))}
                    self.assertTrue(targets)
                    self.assertLessEqual(targets, shipping)

    def test_native_launcher_queries_select_only_the_built_target_configuration(self):
        for workflow in ('.github/workflows/main.yml', '.github/workflows/benchmarks.yml',
                         '.github/workflows/benchmark_backfill.yml'):
            with self.subTest(workflow=workflow):
                source = repository_file(workflow).read_text()
                query = source.split('launcher="$(bazel cquery ', 1)[1].split('cp "${launcher}"', 1)[0]
                self.assertIn("'config(//tools:process_resources_native, target)' --config=clang_opt", query)

    def test_backfill_checkouts_filter_source_blobs_and_keep_the_history_selection(self):
        for workflow in ('benchmark_backfill.yml', 'benchmark_extended_backfill.yml'):
            with self.subTest(workflow=workflow):
                source = repository_file('.github/workflows/' + workflow).read_text()
                driver = 'ref: ${{ github.sha }}\n          fetch-depth: 0\n          filter: blob:none'
                plan, worker = source.split('\n  backfill:', 1)
                self.assertIn(driver, plan)
                self.assertIn(driver, worker)
                self.assertIn('/benchmarks/database-manifest.json', plan)
                if workflow == 'benchmark_backfill.yml':
                    for path in ('/benchmarks/runs/', '/benchmarks/data/'):
                        self.assertIn("inputs.revisions == '' && '" + path + "' || ''", plan)
                    self.assertIn("if: inputs.revisions == ''\n        run: python3 tools/benchmark_database_storage.py expand",
                                  plan)
                else:
                    self.assertIn('/benchmarks/data/', plan)
                    self.assertIn('--extended-only --active-main=active-main.json', plan)

    def test_ci_backfill_builds_native_launcher_before_freezing_and_measuring(self):
        source = repository_file('.github/workflows/benchmark_backfill.yml').read_text()
        build = source.index('bazel build //tools:process_resources_native --config=clang_opt')
        query = source.index("bazel cquery 'config(//tools:process_resources_native, target)' --config=clang_opt")
        copy = source.index('cp "${launcher}" "${RUNNER_TEMP}/benchmark-resource-launcher"')
        run = source.index('python3 tools/benchmark_campaign.py run')
        self.assertLess(build, query)
        self.assertLess(query, copy)
        self.assertLess(copy, run)
        self.assertIn('--resource-launcher="${RUNNER_TEMP}/benchmark-resource-launcher"', source[run:])

    def test_pr_and_main_aggregation_attach_only_earlier_main_baselines(self):
        for workflow, job in (('.github/workflows/benchmarks.yml', 'aggregate'),
                              ('.github/workflows/main.yml', 'benchmark-aggregate')):
            with self.subTest(workflow=workflow):
                source = repository_file(workflow).read_text().split('\n  ' + job + ':', 1)[1]
                source = re.split(r'\n  [a-z][a-z-]*:', source, maxsplit=1)[0]
                self.assertIn('fetch-depth: 0', source)
                self.assertIn('ref: coverage-pages', source)
                self.assertIn('/benchmarks/runs/', source)
                self.assertIn('/benchmarks/database-manifest.json', source)
                self.assertIn('/benchmarks/data/', source)
                self.assertIn('uses: ./.github/actions/benchmark-storage', source)
                self.assertIn('git rev-list --first-parent HEAD^1 > benchmark-baseline-revisions.txt', source)
                self.assertIn('--baseline-root=benchmark-baseline/benchmarks', source)
                self.assertIn('--baseline-revisions=benchmark-baseline-revisions.txt', source)

    def test_tag_on_a_merge_commit_remains_a_release_and_uses_commit_time(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            event = source(event="push")
            event.update(head_branch="v1.0.0", reference_time="2026-09-18T10:00:00Z")
            history.retain(root, record(), event)
            pulls = [{"number": 9, "merged_at": "2026-09-19T12:00:00Z", "merge_commit_sha": HEAD}]
            rendered = history.render_site(root, pulls, "owner/repo")
            self.assertIn("v1.0.0", rendered)
            self.assertIn("2026-09-18T10:00:00Z", rendered)
            self.assertNotIn("PR 9", rendered)

    def test_statistics_reconcile_with_raw_records(self):
        result = history.summarize(record())[0]["metrics"]["elapsed_seconds"]
        self.assertEqual(result["base"]["median"], 3)
        self.assertEqual(result["base"]["min"], 2)
        self.assertEqual(result["base"]["max"], 4)
        self.assertAlmostEqual(result["base"]["stdev"], 2 ** .5)
        self.assertEqual(result["head_over_base"], 2)
        self.assertEqual(result["head"]["n"], 2)

    def test_invalid_or_incompatible_records_are_rejected(self):
        for change in (
            lambda value: value.update(schema=2),
            lambda value: value["samples"]["base"].pop(),
            lambda value: value["samples"]["head"][0]["fixture"].update(files_per_root=3),
            lambda value: value["samples"]["head"][0]["measurements"][0].update(exit_code=1),
            lambda value: value["samples"]["head"][0]["measurements"].clear(),
            lambda value: value["samples"]["head"][0]["measurements"].append(sample()["measurements"][0]),
            lambda value: value["samples"]["head"][0]["measurements"][0].update(scenario="hash"),
            lambda value: value["samples"]["head"][0]["measurements"][0].update(elapsed_seconds=float("nan")),
            lambda value: value["samples"]["head"][0]["measurements"][0].update(elapsed_seconds=-1),
        ):
            with self.subTest(change=change):
                value = record()
                change(value)
                with self.assertRaises(ValueError):
                    history.summarize(value)

    def test_training_changes_only_the_optimized_build_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'bazelmod').mkdir()
            (root / 'tools').mkdir()
            (root / '.bazelrc').write_bytes(b'config')
            (root / 'bazelmod/llvm.MODULE.bazel').write_bytes(b'llvm')
            profile = root / 'profile'
            trainer = root / 'tools/release_pgo.py'
            builder = root / 'tools/build_release.sh'
            (root / 'xff/cli').mkdir(parents=True)
            inputs = [root / path for path in ('xff/cli/BUILD.bazel', 'tools/benchmark_compare.py',
                                               'tools/benchmark_extended.py', 'tools/benchmark_fixture.py')]
            for target in ('macos-arm64', 'linux-x86_64-v2-portable', 'linux-arm64-portable',
                           'linux-x86_64-v3-optimized'):
                with self.subTest(target=target):
                    profile.write_text(target + '\n')
                    old = hashlib.sha256(b'configllvm' + profile.read_bytes()).hexdigest()
                    self.assertEqual(history.build_identity(root, profile), old)
                    builder.write_text('build')
                    for path in inputs:
                        path.write_text('recipe')
                    trainer.write_text('train')
                    trained = history.build_identity(root, profile)
                    trainer.write_text('new recipe')
                    revised = history.build_identity(root, profile)
                    builder.write_text('new flags')
                    updated = history.build_identity(root, profile)
                    identities = {old, trained, revised, updated}
                    for path in inputs:
                        path.write_text('new recipe')
                        identities.add(history.build_identity(root, profile))
                    if target == 'linux-x86_64-v3-optimized':
                        self.assertEqual(len(identities), 4 + len(inputs))
                    else:
                        self.assertEqual(identities, {old})
                    trainer.unlink()

    def test_changed_build_identity_omits_ratios(self):
        value = record()
        value["contract"].update(base_build_identity="old", head_build_identity="new")
        metrics = history.summarize(value)[0]["metrics"]
        self.assertTrue(all(metric["head_over_base"] is None for metric in metrics.values()))
        self.assertEqual(metrics["elapsed_seconds"]["head"]["median"], 6)
        value["samples"]["base"][1]["binary_sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "binary changed"):
            history.summarize(value)

    def test_missing_first_output_and_zero_baseline_have_no_ratio(self):
        value = record()
        for side in value["samples"].values():
            for report in side:
                report["measurements"][0].update(first_stdout_seconds=None, elapsed_seconds=0)
        metrics = history.summarize(value)[0]["metrics"]
        self.assertIsNone(metrics["first_stdout_seconds"]["head"])
        self.assertIsNone(metrics["elapsed_seconds"]["head_over_base"])
        self.assertIn("no output", history.render_report(value))

    def test_measurement_order_and_failure_do_not_create_successful_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = argparse.Namespace(head=HEAD, base=BASE, build="optimized", runner_class="test", tools="test",
                                      base_build_identity="same", head_build_identity="same", repetitions=2, driver=Path("driver"), base_binary=Path("base"),
                                      head_binary=Path("head"), files=2, depth=1, jobs=1, output=root / "result.json")
            calls = []
            history.platform.platform()  # Resolve host metadata before mocking command execution.

            def run(command, check):
                self.assertTrue(check)
                calls.append(command[1])
                output = Path(next(arg.removeprefix("--output=") for arg in command if arg.startswith("--output=")))
                output.write_text(json.dumps(sample()))

            with mock.patch.object(history.subprocess, "run", side_effect=run):
                history.measure_pair(args)
            self.assertEqual(calls, ["base", "head", "head", "base"])
            measured = json.loads(args.output.read_text())
            self.assertEqual(measured["head"], HEAD)
            self.assertEqual(measured["base"], BASE)
            self.assertEqual(measured["contract"]["fixture"], {"files_per_root": 2})
            self.assertTrue(measured["summary"])
            with mock.patch.object(history.subprocess, "run", side_effect=RuntimeError("failed")):
                with self.assertRaises(RuntimeError):
                    history.measure_pair(args)

    def test_retention_keeps_all_history_and_preserves_run_attempt_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            history.retain(root, record(), source(2))
            history.render_site(root, [], "owner/repo")
            history.retain(root, record(), source(1))
            stale_payload = root / "runs/1/1/landscape.json"
            stale_payload.write_text("{}")
            history.retain(root, record(), source(3))
            self.assertTrue(stale_payload.exists())
            self.assertTrue((root / "runs/1").exists())
            self.assertTrue((root / "runs/2/1/report.json").exists())
            history.retain(root, record(), source(3))
            packed = root / "runs/3/1/report.json"
            packed.with_suffix('.json.gz').write_bytes(gzip.compress(packed.read_bytes()))
            packed.unlink()
            history.retain(root, record(), source(3))
            changed = record()
            changed["samples"]["head"][0]["measurements"][0]["elapsed_seconds"] = 10
            with self.assertRaisesRegex(ValueError, "cannot change"):
                history.retain(root, changed, source(3))
            history.retain(root, record(), source(3, 2))
            self.assertTrue((root / "runs/2").exists())
            self.assertTrue((root / "runs/3/2/report.json").exists())

    def test_source_commit_must_match_and_paths_are_not_supplied_by_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "does not match"):
                history.retain(root, record(), source(sha=BASE))
            for sha in ("short", "../../outside", "<script>"):
                value = record()
                value["base"] = sha
                with self.assertRaises(ValueError):
                    history.retain(root, value, source())
            with self.assertRaises(ValueError):
                history.retain(root, record(), source(run=0))
            with self.assertRaises(ValueError):
                history.render_site(root, [], "../../outside")

    def test_phases_reruns_and_merge_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pulls = [{"number": 9, "merged_at": "2026-09-19T12:00:00Z", "merge_commit_sha": BASE, "state": "closed"}]
            history.retain(root, record(), source(5))
            history.retain(root, record(), source(6, 2))
            post = record()
            post["head"], post["base"] = BASE, HEAD
            history.retain(root, post, source(3, event="push", sha=BASE))
            rendered = history.render_site(root, pulls, "owner/repo")
            self.assertEqual(rendered.count("PR 9 pre-merge"), 1)
            self.assertEqual(rendered.count("PR 9 post-merge"), 1)
            self.assertLess(rendered.index("post-merge"), rendered.index("pre-merge"))
            self.assertIn('href="runs/6/2/"', rendered)
            self.assertNotIn('href="runs/5/1/"', rendered)
            self.assertIn(f"/commit/{BASE}", rendered)
            self.assertIn('href="report.json"', (root / "runs/6/2/index.html").read_text())
            pulls[0].update(merged_at=None)
            self.assertNotIn("PR 9", history.render_site(root, pulls, "owner/repo"))

    def test_reference_pages_use_exact_commits_and_survive_expired_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pulls = [{"number": 9, "merge_commit_sha": HEAD, "merged_at": "2026-09-19T12:00:00Z"}]
            history.retain(root, record(), source(1))
            history.retain(root, record(), source(2, event="push"))
            history.retain(root, record(), source(3))  # Later pre-merge cannot win.

            def git(command, text):
                self.assertTrue(text)
                if command[-3:] == ["tag", "--list", "v*"]:
                    return "v1.0.0\nv2.0.0\nv-invalid\n"
                self.assertEqual(command[-2], "rev-parse")
                return (HEAD if command[-1] == "v1.0.0^{commit}" else BASE) + "\n"

            with mock.patch.object(history.subprocess, "check_output", side_effect=git):
                with mock.patch.object(history, "prepare_reports", side_effect=AssertionError):
                    history.reference_pages(root, pulls, root, links_only=True)
                direct = (root / 'version-links.json').read_bytes()
                self.assertFalse((root / 'pr/9/index.html').exists())
                history.reference_pages(root, pulls, root)
            self.assertEqual(direct, (root / 'version-links.json').read_bytes())
            links = json.loads(direct)
            self.assertIn({'label': 'Release v1.0.0', 'href': 'https://github.com/mboworks/xff/releases/tag/v1.0.0'}, links[HEAD])
            self.assertIn({'label': 'PR #9', 'href': 'https://github.com/mboworks/xff/pull/9'}, links[HEAD])
            for reference in ("tag/1.0.0", "pr/9"):
                html = (root / reference / "index.html").read_text()
                self.assertIn('url=../../runs/2/1/', html)
                self.assertTrue((root / "runs/2/1/index.html").is_file())
            self.assertIn("No retained benchmark", (root / "tag/2.0.0/index.html").read_text())
            self.assertFalse((root / "tag/-invalid").exists())
            # New measurements never expire release or merged-PR measurements.
            changed = record()
            changed["head"] = BASE
            history.retain(root, changed, source(4, event="push", sha=BASE))
            with mock.patch.object(history.subprocess, "check_output", side_effect=git):
                history.reference_pages(root, pulls, root)
            self.assertIn('url=../../runs/2/1/', (root / "tag/1.0.0/index.html").read_text())
            self.assertIn('url=../../runs/2/1/', (root / "pr/9/index.html").read_text())
            self.assertIn('url=../../runs/4/1/', (root / "tag/2.0.0/index.html").read_text())
            with mock.patch.object(history.subprocess, "check_output", return_value=""):
                history.reference_pages(root, [], root)
            self.assertNotIn("http-equiv", (root / "tag/2.0.0/index.html").read_text())

    def test_legacy_platform_comes_from_recorded_contract(self):
        self.assertEqual(history.recorded_platform({'contract': {'platform': 'Linux-6.8-x86_64'}}), 'linux')
        self.assertEqual(history.recorded_platform({'contract': {'platform': 'macOS-26.6-arm64'}}), 'macos')
        self.assertEqual(history.recorded_platform({'contract': {}}), '')

    def test_platform_reports_coexist_and_release_lists_all_profiles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for platform_key in ('linux', 'linux_portable', 'linux_arm64', 'macos'):
                value = dict(record(), platform=platform_key)
                if platform_key == 'linux_arm64':
                    value['tool_comparisons'] = comparison()
                    value['tool_comparisons']['contract'].update(machine='aarch64', release_profile='linux-arm64-portable')
                history.retain(root, value, source(2, event='push'))
                self.assertTrue((root / 'runs/2/1' / platform_key / 'report.json').is_file())
            rendered = history.render_site(root, [], 'owner/repo')
            self.assertIn('runs/2/1/linux/', rendered)
            self.assertIn('runs/2/1/macos/', rendered)
            with mock.patch.object(history.subprocess, 'check_output', side_effect=['v1.0.0\n', HEAD + '\n']):
                history.reference_pages(root, [], root)
            page = (root / 'tag/1.0.0/index.html').read_text()
            self.assertIn('../../runs/2/1/linux/', page)
            self.assertIn('../../runs/2/1/linux_portable/', page)
            self.assertIn('../../runs/2/1/linux_arm64/', page)
            self.assertIn('../../runs/2/1/macos/', page)
            self.assertNotIn('http-equiv', page)
            self.assertIn('href="../../../../"', (root / 'runs/2/1/macos/index.html').read_text())
            with self.assertRaisesRegex(ValueError, 'platform'):
                history.retain(root, dict(record(), platform='../bad'), source(3))

    def test_release_refresh_reconciles_measurement_artifacts(self):
        publish = repository_file(".github/workflows/benchmark_pages.yml").read_text()
        self.assertRegex(publish, r'workflows:\s*\[\s*Test,\s*Benchmarks,\s*Release,\s*Benchmark backfill,\s*Extended benchmark backfill,?\s*\]')
        self.assertIn("workflow_dispatch: {}", publish)
        self.assertIn("fetch-depth: 0", publish)
        self.assertIn("benchmark_reconcile_ci.py", publish)
        refresh = publish.split("      - name: Reconcile and retain available benchmarks", 1)[1].split(
            "      - uses: actions/upload-pages-artifact", 1)[0]
        self.assertNotIn("SOURCE_RUN", refresh)
        self.assertNotIn("download-artifact", refresh)
        self.assertIn("benchmark_history.py refresh --links-only", refresh)
        self.assertIn("--refresh-pulls=pulls.json", refresh)
        self.assertNotIn("benchmark_landscape.py --site-root", refresh)
        self.assertNotIn("benchmark_extended_site.py publish", refresh)

    def test_html_escapes_provenance_and_scenario_text(self):
        value = record()
        value["contract"]["build"] = "<script>evil</script>"
        for side in value["samples"].values():
            for report in side:
                report["measurements"][0]["scenario"] = "<img>"
        rendered = history.render_report(value)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("&lt;img&gt;", rendered)


if __name__ == "__main__":
    unittest.main()
