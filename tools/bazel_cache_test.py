#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Regression checks for disk eviction and immutable GitHub cache lifecycle."""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from test_paths import repository_file

import bazel_cache


class BazelCacheTest(unittest.TestCase):
    def test_preserves_small_outputs_over_new_large_executable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = [("cas/object", 6, 1), ("ac/object", 2, 2),
                     ("cas/executable", 20, 3), ("ac/executable", 1, 4)]
            for name, size, age in files:
                path = root / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"x" * size)
                os.utime(path, (age, age))
            self.assertEqual(bazel_cache.trim(root, 9), (29, 9, 1))
            self.assertEqual((root / "cas/object").read_bytes(), b"xxxxxx")
            self.assertEqual((root / "ac/object").read_bytes(), b"xx")
            self.assertFalse((root / "cas/executable").exists())
            self.assertEqual(bazel_cache.trim(root, 9), (9, 9, 0))

    def test_equal_sizes_evict_oldest_first(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "cas").mkdir()
            for name, age in (("old", 1), ("new", 2)):
                path = root / "cas" / name
                path.write_bytes(b"1234")
                os.utime(path, (age, age))
            self.assertEqual(bazel_cache.trim(root, 4), (8, 4, 1))
            self.assertEqual((root / "cas/new").read_bytes(), b"1234")

    def test_cli_budget_and_invalid_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "cas").mkdir()
            (root / "cas/output").write_bytes(b"1234")
            command = [sys.executable, str(Path(bazel_cache.__file__)), str(root)]
            invalid = subprocess.run(command + ["--max-bytes=-1"], capture_output=True, check=False)
            self.assertNotEqual(invalid.returncode, 0)
            self.assertTrue((root / "cas/output").exists())
            subprocess.run(command + ["--max-bytes=2600000000"], capture_output=True, check=True)
            self.assertTrue((root / "cas/output").exists())
            subprocess.run(command + ["--max-bytes=0"], capture_output=True, check=True)
            self.assertFalse((root / "cas/output").exists())

    def test_instrumented_jobs_have_explicit_larger_budgets(self):
        root = repository_file("")
        workflow = (root / ".github/workflows/main.yml").read_text()
        self.assertEqual(workflow.count("max-bytes:"), 4)
        self.assertIn("matrix.config.name == 'asan' && '3000000000' || '1000000000'", workflow)
        for job, following, limit in (("coverage", "tsan", 1500000000),
                                      ("tsan", "msan", 2600000000),
                                      ("msan", "minimal", 4000000000)):
            section = workflow.split(f"  {job}:", 1)[1].split(f"  {following}:", 1)[0]
            self.assertIn(f'max-bytes: "{limit}"', section)
        save = (root / ".github/actions/bazel-cache-save/action.yml").read_text()
        self.assertEqual(bazel_cache.MAX_BYTES, 1_000_000_000)
        self.assertIn(f'default: "{bazel_cache.MAX_BYTES}"', save)
        self.assertIn('--max-bytes="${CACHE_MAX_BYTES}"', save)

    def test_missing_cache_is_harmless(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(bazel_cache.trim(Path(temporary) / "missing"), (0, 0, 0))

    def test_does_not_follow_symlinks_or_touch_other_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "cas").mkdir()
            (root / "keep").write_bytes(b"untouched")
            (root / "cas/link").symlink_to(root / "keep")
            self.assertEqual(bazel_cache.trim(root, 0), (0, 0, 0))
            self.assertEqual((root / "keep").read_bytes(), b"untouched")

    def test_hosted_linux_build_space_is_reclaimed_before_cache_expansion(self):
        action = repository_file(".github/actions/bazel-cache-restore/action.yml").read_text()
        cleanup, restore = action.split("    - id: restore", 1)
        self.assertIn("runner.os == 'Linux' && runner.environment == 'github-hosted'", cleanup)
        self.assertIn("sudo rm -rf -- /usr/local/lib/android", cleanup)
        self.assertNotIn("rm -rf", restore)
        self.assertEqual(cleanup.count('df -h -- "${GITHUB_WORKSPACE}"'), 2)
        # Only these unused SDKs may be removed. Preserve workspace/action caches,
        # installed Java/Python/Node tools and every self-hosted runner.
        deletion = next(line.strip() for line in cleanup.splitlines() if "rm -rf" in line)
        expected = ["sudo", "rm", "-rf", "--", "/usr/local/lib/android", "/usr/share/dotnet",
                    "/usr/local/.ghcup", "/opt/ghc"]
        self.assertEqual(shlex.split(deletion), expected)
        # Exercise argument expansion without allowing any real deletion.
        with tempfile.TemporaryDirectory() as directory:
            fake_sudo = Path(directory) / "sudo"
            fake_sudo.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            fake_sudo.chmod(0o755)
            result = subprocess.run(["bash", "-e", "-c", deletion],
                                    env=dict(os.environ, PATH=directory + os.pathsep + os.environ["PATH"]),
                                    text=True, capture_output=True, check=True)
            self.assertEqual(result.stdout.splitlines(), expected[1:])
        for variable in ("ANDROID_HOME", "ANDROID_SDK_ROOT", "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT"):
            self.assertIn(f"'{variable}='", cleanup)
        self.assertIn('>>"${GITHUB_ENV}"', cleanup)

        command = next(line.strip() for line in cleanup.splitlines() if line.strip().startswith("printf "))
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "github-env"
            subprocess.run(["bash", "-e", "-c", command],
                           env=dict(os.environ, GITHUB_ENV=str(environment)), check=True)
            self.assertEqual(environment.read_text().splitlines(),
                             ["ANDROID_HOME=", "ANDROID_SDK_ROOT=", "ANDROID_NDK_HOME=", "ANDROID_NDK_ROOT="])



    def test_hosted_msan_keeps_line_reports_without_full_debug_payload(self):
        workflow = repository_file(".github/workflows/main.yml").read_text()
        section = workflow.split("  msan:\n", 1)[1].split("\n  # Minimal core archive:", 1)[0]
        command = section.split("          bazel test ", 1)[1].split("\n      - name:", 1)[0]
        arguments = shlex.split(command.replace("\\\n", " "))
        self.assertIn("--config=msan", arguments)
        self.assertIn("--config=xff_fuse_tests_required", arguments)
        self.assertEqual([arg for arg in arguments if arg.startswith("--copt=-g")],
                         ["--copt=-gline-tables-only"])
        # The hosted storage choice must not remove full debugging from developer configs.
        self.assertIn("common:msan --copt=-g\n", repository_file(".bazelrc").read_text())

    def test_workflows_refresh_only_main_and_release_only_restores(self):
        root = repository_file("")
        workflow = (root / ".github/workflows/main.yml").read_text()
        sections = re.split(r"^  ([a-z][a-z0-9-]*):$", workflow, flags=re.MULTILINE)
        jobs = dict(zip(sections[1::2], sections[2::2], strict=True))
        self.assertIn("benchmark-build", jobs)
        self.assertIn("arm64-release", jobs)
        cached_jobs = []
        for name, section in jobs.items():
            restores = section.count("uses: ./.github/actions/bazel-cache-restore")
            saves = section.count("uses: ./.github/actions/bazel-cache-save")
            if not restores:
                self.assertEqual(saves, 0, name)
                continue
            cached_jobs.append(name)
            with self.subTest(job=name):
                if name in ("benchmark-build", "arm64-release"):
                    self.assertIn("if: github.event_name == 'pull_request'", section)
                    self.assertEqual(restores, 1)
                    self.assertEqual(saves, 0)
                else:
                    self.assertEqual(saves, restores)
                    self.assertEqual(section.count("!cancelled() && github.ref == 'refs/heads/main'"), saves)
        self.assertIn("test", cached_jobs)
        release = (root / ".github/workflows/release.yml").read_text()
        self.assertEqual(release.count("uses: ./.github/actions/bazel-cache-restore"), 2)
        self.assertNotIn("actions/cache/save", release)
        self.assertNotIn("actions/bazel-cache-save", release)
        self.assertNotIn("actions/cache@", release)
        deep_fuzz = (root / ".github/workflows/fuzz.yml").read_text()
        self.assertIn("uses: ./.github/actions/bazel-cache-restore", deep_fuzz)
        self.assertIn("namespace: fuzz", deep_fuzz)
        self.assertIn("uses: ./.github/actions/bazel-cache-save", deep_fuzz)
        self.assertIn("!cancelled() && github.ref == 'refs/heads/main'", deep_fuzz)
        self.assertNotIn("actions/cache@", deep_fuzz)
        self.assertNotIn("--disk-cache-max-size", deep_fuzz)
        self.assertIn('workflows: [Test, Release, Deep fuzz]',
                      (root / ".github/workflows/cache_size.yml").read_text())
        reference_build = release[release.index("bazel build"):release.index("cp bazel-bin/xff/cli/XFF.md.actual")]
        self.assertIn("--disk_cache=", reference_build)
        restore = (root / ".github/actions/bazel-cache-restore/action.yml").read_text()
        self.assertIn("github.run_id", restore)
        self.assertIn("github.run_attempt", restore)
        self.assertIn("runner.arch", restore)
        self.assertIn("actions/cache/restore@", restore)
        save = (root / ".github/actions/bazel-cache-save/action.yml").read_text()
        self.assertLess(save.index("bazel shutdown"), save.index("tools/bazel_cache.py"))
        self.assertLess(save.index("tools/bazel_cache.py"), save.index("actions/cache/save@"))
        self.assertLess(save.index("actions/cache/save@"), save.index("--replacement-key"))
        self.assertIn("if: github.ref == 'refs/heads/main'", save)
        self.assertIn("--ref refs/heads/main", save)
        self.assertIn('GH_TOKEN: ${{ github.token }}', save)
        self.assertEqual(workflow.count("actions: write"), 9)
        self.assertIn("actions: write", deep_fuzz)


if __name__ == "__main__":
    unittest.main()
