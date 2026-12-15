# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Integration tests for the coverage index against real Git histories."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

import coverage_index
from coverage_index_test_support import summary as _summary


def _git(repository, *args):
    return subprocess.check_output(
        ["git", "-C", str(repository), "-c", "user.name=Coverage Test",
         "-c", "user.email=coverage@example.invalid", "-c", "commit.gpgsign=false",
         "-c", "tag.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args], text=True,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "GIT_AUTHOR_DATE": "2026-08-20T10:30:00Z",
             "GIT_COMMITTER_DATE": ("2026-08-20T10:31:00Z" if args[0] == "tag"
                                    else "2026-08-20T10:30:00Z")},
    ).strip()


class CoverageIndexHistoryTest(unittest.TestCase):
    def test_merge_refresh_reorders_existing_report_without_replacing_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "repository"
            repository.mkdir()
            git = partial(_git, repository)
            git("init")
            git("commit", "--allow-empty", "-m", "merge")
            sha = git("rev-parse", "HEAD")
            reports = root / "reports"
            original = {}
            for number in (881, 882):
                target = f"pr/{number}"
                folder = reports / target
                folder.mkdir(parents=True)
                metadata = coverage_index.report_metadata(
                    _summary(95), target, "2026-09-19T17:00:00Z", "2026-09-19T17:00:00Z",
                    "2026-09-19T17:01:00Z", number, 1, "tested-head")
                original[number] = metadata
                (folder / "coverage-meta.json").write_text(json.dumps(metadata))
                (folder / "details.html").write_text("retained detailed coverage")
            pulls = [{"number": 881, "state": "closed", "merged_at": "2026-09-18T12:00:00Z", "merge_commit_sha": sha},
                     {"number": 882, "state": "open", "merged_at": None, "merge_commit_sha": None}]
            coverage_index.update_history(reports, repository, pulls)
            before = coverage_index.render_site(reports)
            self.assertLess(before.index("PR #881"), before.index("PR #882"))
            pulls[1].update(state="closed", merged_at="2026-09-19T18:12:50Z", merge_commit_sha=sha)
            coverage_index.update_history(reports, repository, pulls)
            after = coverage_index.render_site(reports)
            self.assertLess(after.index("PR #882"), after.index("PR #881"))
            refreshed = json.loads((reports / "pr/882/coverage-meta.json").read_text())
            self.assertEqual(refreshed["source"], original[882]["source"])
            self.assertEqual(refreshed["coverage"], original[882]["coverage"])
            self.assertEqual((reports / "pr/882/details.html").read_text(), "retained detailed coverage")

    def test_history_uses_merge_and_peeled_tag_commits_and_refreshes_old_reports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "source"
            repository.mkdir()
            git = partial(_git, repository)
            git("init")
            git("commit", "--allow-empty", "-m", "older merge")
            older = git("rev-parse", "HEAD")
            git("tag", "v0.9.0")
            git("commit", "--allow-empty", "-m", "release commit")
            release = git("rev-parse", "HEAD")
            git("tag", "-a", "v0.10.0", "-m", "release")
            git("commit", "--allow-empty", "-m", "newer merge")
            newer = git("rev-parse", "HEAD")
            reports = root / "reports"
            for target in ("main", "pr/900", "pr/1", "pr/2", "tag/0.9.0", "tag/0.10.0", "tag/9.9.9"):
                folder = reports / target
                folder.mkdir(parents=True)
                metadata = coverage_index.report_metadata(
                    _summary(95), target, "2026-08-22T10:00:00Z", "2026-08-22T10:00:00Z",
                    "2026-08-22T10:01:00Z", 1, 1, "tested-pr-head",
                )
                metadata["history"] = {"position": 999, "commit": "stale"}
                (folder / "coverage-meta.json").write_text(json.dumps(metadata))
            pulls = [
                {"number": 900, "merged_at": "2026-08-20T10:00:00Z", "merge_commit_sha": older},
                {"number": 1, "merged_at": "2026-08-21T10:00:00Z", "merge_commit_sha": newer},
                {"number": 2, "state": "closed", "merged_at": None, "merge_commit_sha": older},
            ]
            pages = root / "pulls.json"
            pages.write_text(json.dumps([pulls[:1], pulls[1:]]))
            with mock.patch.object(sys, "argv", [
                "coverage_index.py", "history", str(reports), str(repository), str(pages)
            ]):
                self.assertEqual(coverage_index.main(), 0)
            expected = {"pr/900": (0, older), "tag/0.9.0": (0, older),
                        "tag/0.10.0": (1, release), "pr/1": (2, newer)}
            for target, (position, commit) in expected.items():
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertEqual(metadata["history"], {"position": position, "commit": commit})
                self.assertEqual(metadata["source"]["head_sha"], "tested-pr-head")
            for target, timestamp in (("tag/0.9.0", "2026-08-20T10:30:00Z"),
                                      ("tag/0.10.0", "2026-08-20T10:31:00Z"),
                                      ("pr/1", "2026-08-21T10:00:00Z")):
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertEqual(metadata["reference_time"], timestamp)
            for target in ("main", "pr/2", "tag/9.9.9"):
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertIsNone(metadata["history"])
            rendered = coverage_index.render_site(reports)
            order = ["pr/1", "tag/0.10.0", "tag/0.9.0", "pr/900"]
            offsets = [rendered.index(f'href="{target}/"') for target in order]
            self.assertEqual(offsets, sorted(offsets))
            self.assertNotIn('href="pr/2/"', rendered)
            self.assertTrue((reports / "pr/2/coverage-meta.json").is_file())
            pulls[-1]["state"] = "open"
            coverage_index.update_history(reports, repository, pulls)
            self.assertIn('href="pr/2/"', coverage_index.render_site(reports))
            # A PR report can be published before the PR is merged. Refreshing must move it
            # into the main chronology without replacing its coverage or workflow identity.
            pulls[-1]["merged_at"] = "2026-08-22T10:00:00Z"
            coverage_index.update_history(reports, repository, pulls)
            refreshed = json.loads((reports / "pr/2/coverage-meta.json").read_text())
            self.assertEqual(refreshed["history"]["position"], 0)

    def test_aggregated_prs_keep_individual_reports_at_the_first_main_integration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "source"
            repository.mkdir()

            git = partial(_git, repository)
            git("init")
            # Build the real merge graph without checking out branches or running merge hooks.
            tree = git("write-tree")

            def make_commit(message, *parents):
                args = [arg for parent in parents for arg in ("-p", parent)]
                return git("commit-tree", tree, *args, "-m", message)

            initial = make_commit("initial")
            git("tag", "v1.0.0", initial)
            first = make_commit("merge first PR", initial, make_commit("first feature", initial))
            second = make_commit("merge second PR", first, make_commit("second feature", first))
            unmerged = make_commit("not integrated", second)
            release = make_commit("release before integration", initial)
            git("tag", "v2.0.0", release)
            git("update-ref", "HEAD", release)
            reports = root / "reports"
            originals = {}
            targets = ("main", "pr/1", "pr/99", "pr/5", "pr/77", "pr/88", "tag/1.0.0", "tag/2.0.0")
            for run, target in enumerate(targets, 1):
                folder = reports / target
                (folder / "lcov").mkdir(parents=True)
                metadata = coverage_index.report_metadata(
                    _summary(90 + run), target, "2026-08-22T10:00:00Z", "2026-08-22T10:00:00Z",
                    "2026-08-22T10:01:00Z", run, 1, f"measured-head-{run}",
                )
                originals[target] = metadata
                (folder / "coverage-meta.json").write_text(json.dumps(metadata))
                (folder / "lcov/index.html").write_text(f"details-{run}")
            pulls = [
                {"number": 1, "merged_at": "2026-08-20T10:00:00Z", "merge_commit_sha": first},
                {"number": 99, "merged_at": "2026-08-20T11:00:00Z", "merge_commit_sha": second},
                {"number": 77, "merged_at": "2026-08-20T12:00:00Z", "merge_commit_sha": unmerged},
                {"number": 88, "merged_at": "2026-08-20T12:00:00Z", "merge_commit_sha": "f" * 40},
            ]
            coverage_index.update_history(reports, repository, pulls)
            for target in ("pr/1", "pr/99"):
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertIsNone(metadata["history"])
            integration = make_commit("merge aggregation PR", release, second)
            git("update-ref", "HEAD", make_commit("later main commit", integration))
            pulls.append({"number": 5, "merged_at": "2026-08-21T12:00:00Z", "merge_commit_sha": integration})
            coverage_index.update_history(reports, repository, pulls)
            for target, commit in (("pr/1", first), ("pr/99", second)):
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertEqual(metadata["history"]["commit"], commit)
                self.assertEqual(metadata["history"]["integration_commit"], integration)
                self.assertEqual(metadata["history"]["position"], 2)
            for target in ("pr/77", "pr/88"):
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertIsNone(metadata["history"])
            for run, target in enumerate(targets, 1):
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertEqual(metadata["source"], originals[target]["source"])
                self.assertEqual(metadata["coverage"], originals[target]["coverage"])
                self.assertEqual((reports / target / "lcov/index.html").read_text(), f"details-{run}")
            rendered = coverage_index.render_site(reports)
            ordered = ["pr/5", "pr/99", "tag/2.0.0", "tag/1.0.0", "pr/1"]
            offsets = [rendered.index(f'href="{target}/"') for target in ordered]
            self.assertEqual(offsets, sorted(offsets))
            self.assertIn("Aggregated PRs retain their own pre-merge reports", rendered)

            # Squashing the aggregation removes nested merges from main ancestry.
            # PR metadata identifies the parent; its recorded head must contain each child.
            squashed = make_commit("squash aggregation", release)
            git("update-ref", "HEAD", squashed)
            for pull in pulls[:-1]:
                pull["base"] = {"ref": "integration", "repo": {"full_name": "owner/repo"}}
            pulls[-1].update(merge_commit_sha=squashed, head={
                "ref": "integration", "sha": second, "repo": {"full_name": "owner/repo"},
            })
            coverage_index.update_history(reports, repository, pulls)
            for target in ("pr/1", "pr/99"):
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertEqual(metadata["history"]["integration_commit"], squashed)
                self.assertEqual(metadata["history"]["position"], 2)
                self.assertEqual(metadata["source"], originals[target]["source"])
            for target in ("pr/77", "pr/88"):
                metadata = json.loads((reports / target / "coverage-meta.json").read_text())
                self.assertIsNone(metadata["history"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
