#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Measure paired revisions and publish bounded, reproducible benchmark history."""

import argparse
import html
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import tempfile

import benchmark_compare
import benchmark_matrix
import benchmark_records

SCHEMA = 1
METRICS = ("elapsed_seconds", "first_stdout_seconds", "user_cpu_seconds",
           "system_cpu_seconds", "peak_child_rss_bytes", "stdout_bytes")
SHA = re.compile(r"[0-9a-f]{40}")


def checked_sha(value):
    if not SHA.fullmatch(value):
        raise ValueError("expected a full commit SHA")
    return value


def build_identity(checkout, profile):
    """Keep untrained identities stable and compare training policies across revisions."""
    target = profile.read_bytes()
    identity = hashlib.sha256()
    for path in (".bazelrc", "bazelmod/llvm.MODULE.bazel"):
        identity.update((checkout / path).read_bytes())
    identity.update(target)
    # The profile itself varies with both source and scheduling. Include the
    # recipe so a retrain does not suppress every subsequent paired ratio.
    trainer = checkout / "tools/release_pgo.py"
    if target.strip() == b"linux-x86_64-v3-optimized" and trainer.is_file():
        # The trainer imports the command builders and corpus generators.
        # A change there can alter the counts even with the same driver.
        for path in ("tools/build_release.sh", "xff/cli/BUILD.bazel", "tools/release_pgo.py",
                     "tools/benchmark_compare.py", "tools/benchmark_extended.py", "tools/benchmark_fixture.py"):
            identity.update(hashlib.sha256((checkout / path).read_bytes()).digest())
    return identity.hexdigest()


def statistics_for(values):
    values = [value for value in values if value is not None]
    if not values:
        return None
    if any(not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("benchmark values must be finite, nonnegative numbers")
    return {"n": len(values), "median": statistics.median(values), "min": min(values),
            "max": max(values), "stdev": statistics.stdev(values) if len(values) > 1 else 0}


def summarize(record):
    """Compare only the two revisions measured together with one fixture contract."""
    if record["schema"] != SCHEMA:
        raise ValueError("unsupported benchmark schema")
    grouped = {}
    comparable = record["contract"].get("base_build_identity") == record["contract"].get("head_build_identity")
    for side in ("base", "head"):
        samples = record["samples"][side]
        if len(samples) != record["contract"]["repetitions"]:
            raise ValueError("missing repetition")
        expected = None
        binary_hash = samples[0]["binary_sha256"]
        for report in samples:
            if report["binary_sha256"] != binary_hash:
                raise ValueError("binary changed between repetitions")
            fixture = {key: value for key, value in report["fixture"].items() if key != "directory"}
            if fixture != record["contract"]["fixture"]:
                raise ValueError("incompatible fixture contract")
            keys = []
            for row in report["measurements"]:
                if row["exit_code"] != 0:
                    raise ValueError("failed benchmark invocation")
                key = (row["shape"], row["scenario"])
                keys.append(key)
                grouped.setdefault(key, {}).setdefault(side, []).append(row)
            if len(keys) != len(set(keys)) or not keys:
                raise ValueError("missing or duplicate scenarios")
            if expected is not None and set(keys) != expected:
                raise ValueError("inconsistent scenario set")
            expected = set(keys)
    result = []
    for (shape, scenario), sides in sorted(grouped.items()):
        if set(sides) != {"base", "head"}:
            raise ValueError("base/head scenario mismatch")
        metrics = {}
        for metric in METRICS:
            base = statistics_for([row[metric] for row in sides["base"]])
            head = statistics_for([row[metric] for row in sides["head"]])
            ratio = head["median"] / base["median"] if comparable and base and head and base["median"] else None
            metrics[metric] = {"base": base, "head": head, "head_over_base": ratio}
        result.append({"shape": shape, "scenario": scenario, "metrics": metrics})
    return result


def measure_pair(args):
    record = {"schema": SCHEMA, "head": checked_sha(args.head), "base": checked_sha(args.base),
              "contract": {"scenario_version": 1, "fixture_version": 1, "repetitions": args.repetitions,
                           "build": args.build, "runner_class": args.runner_class,
                           "platform": platform.platform(), "machine": platform.machine(),
                           "cpu_count": os.cpu_count(), "python": platform.python_version(),
                           "tools": args.tools, "base_build_identity": args.base_build_identity,
                           "head_build_identity": args.head_build_identity, "order": "alternate base/head, then head/base"},
              "samples": {"base": [], "head": []}}
    if getattr(args, "platform", ""):
        record["platform"] = args.platform
    with tempfile.TemporaryDirectory(prefix="xff-benchmark-pair-") as temporary:
        for repetition in range(args.repetitions):
            order = ("base", "head") if repetition % 2 == 0 else ("head", "base")
            for side in order:
                output = Path(temporary) / f"{side}-{repetition}.json"
                command = [str(args.driver), str(getattr(args, f"{side}_binary")),
                           f"--output={output}", f"--files={args.files}", f"--depth={args.depth}",
                           "--repetitions=1", f"--jobs={args.jobs}", f"--build-label={record[side]};{args.build}"]
                if getattr(args, "resource_launcher", None) is not None:
                    command.append(f"--resource-launcher={args.resource_launcher}")
                counter = getattr(args, f"{side}_read_counter", None)
                if counter is not None:
                    command.append(f"--read-counter={counter}")
                subprocess.run(command, check=True)
                report = json.loads(output.read_text())
                record["samples"][side].append(report)
                if "fixture" not in record["contract"]:
                    record["contract"]["fixture"] = {key: value for key, value in report["fixture"].items()
                                                      if key != "directory"}
                args.output.write_text(json.dumps(record, indent=2) + "\n")
    fixture = json.dumps(record["contract"]["fixture"], sort_keys=True)
    record["contract"]["fixture_identity"] = hashlib.sha256(("fixture-v1:" + fixture).encode()).hexdigest()
    record["summary"] = summarize(record)
    args.output.write_text(json.dumps(record, indent=2) + "\n")


def retain(root, record, source):
    """Attach trusted run provenance; retain all published measurements."""
    record = dict(record)
    record["summary"] = summarize(record)
    if "tool_comparisons" in record:
        benchmark_compare.render(record["tool_comparisons"])
        if record["tool_comparisons"]["tools"]["xff"]["sha256"] != record["samples"]["head"][0]["binary_sha256"]:
            raise ValueError("tool comparison does not use measured head binary")
    checked_sha(record["base"])
    if checked_sha(record["head"]) != source["head_sha"]:
        raise ValueError("report commit does not match source workflow")
    run, attempt = int(source["id"]), int(source["run_attempt"])
    if run < 1 or attempt < 1:
        raise ValueError("invalid run identity")
    record["source"] = {key: source[key] for key in (
        "id", "run_attempt", "created_at", "head_sha", "head_branch", "event", "pull_requests")}
    if "reference_time" in source:
        record["source"]["reference_time"] = source["reference_time"]
    platform_key = record.get("platform", "")
    contract = record.get("tool_comparisons", {}).get("contract", {})
    profile = contract.get("release_profile")
    if platform_key == "linux_arm64" or profile == "linux-arm64-portable":
        if (platform_key != "linux_arm64" or profile != "linux-arm64-portable"
                or contract.get("machine") not in ("aarch64", "arm64")):
            raise ValueError("ARM64 release profile does not match benchmark platform or machine")
    elif profile and profile.endswith("-portable") != (platform_key == "linux_portable"):
        raise ValueError("release profile does not match benchmark platform")
    if platform_key not in ("", "linux", "linux_portable", "linux_arm64", "macos"):
        raise ValueError("invalid benchmark platform")
    folder = root / "runs" / str(run) / str(attempt)
    if platform_key:
        folder /= platform_key
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / "report.json"
    if benchmark_records.exists(destination):
        if benchmark_records.read(destination) != record:
            raise ValueError("an existing run attempt cannot change")
    else:
        destination.write_text(json.dumps(record, indent=2) + "\n")


def page(title, body):
    return (f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{html.escape(title)}</title>'
            '<style>body{font:16px system-ui;margin:2rem}table{border-collapse:collapse}'
            'td,th{border:1px solid #aaa;padding:.4rem;text-align:right}td:first-child,th:first-child{text-align:left}'
            '</style><h1>' + html.escape(title) + '</h1>' + body + '</html>\n')


def presentation_baselines(root, checkout):
    """Reconstruct missing main-run baselines without changing any retained observation."""
    records = {path: benchmark_records.read(path) for path in benchmark_records.run_paths(root)}
    main = {path: record for path, record in records.items()
            if record.get('source', {}).get('event') == 'push'
            and record['source'].get('head_branch') == 'main'
            and record.get('tool_comparisons', {}).get('contract', {}).get('estimator') == 'mean-fastest'}
    missing = {path: record for path, record in main.items()
               if record['tool_comparisons'].get('baseline', {}).get('status') != 'available'}
    if not missing:
        return {}
    revisions = subprocess.check_output(
        ['git', '-C', str(checkout), 'rev-list', '--first-parent', 'HEAD'], text=True).splitlines()
    positions = {revision: index for index, revision in enumerate(revisions)}
    baselines = {}
    for path, record in missing.items():
        position = positions.get(record['head'])
        if position is None:
            continue  # An unrelated or unavailable history must not become a claimed baseline.
        comparison = dict(record['tool_comparisons'])
        benchmark_matrix.attach_baseline_records(comparison, main.values(), revisions[position + 1:])
        if comparison['baseline']['status'] == 'available':
            baselines[path] = comparison['baseline']
    return baselines


def render_report(record, history_href="../../../", baseline=None):
    if benchmark_records.is_local(record):
        body = (f'<p><a href="{html.escape(history_href)}">Benchmark history</a> | '
                '<a href="report.json">Raw observations and provenance</a> | '
                '<a href="../batch.json">Host and build contract</a></p>'
                f'<p>Local series: <strong>{html.escape(record["series"])}</strong>. '
                f'Commit: <code>{html.escape(record["head"])}</code>. '
                f'Measured: {html.escape(record["completed_at"])}.</p>'
                '<p>Additional measurements on one local host; these do not replace CI results. '
                'Ratios compare XFF with reference tools measured together. '
                'macOS allocations request workers; Linux allocations pin physical cores. '
                'No cross-host normalization is applied.</p>')
        return page('Local benchmarks: ' + record['series'], body + benchmark_compare.render(record['tool_comparisons']))
    if benchmark_records.is_backfill(record):
        body = (f'<p><a href="{html.escape(history_href)}">Benchmark history</a> | '
                '<a href="report.json">Raw observations and provenance</a> | '
                '<a href="batch.json">Host and build contract</a> | '
                '<a href="../../campaign.json">Complete campaign plan</a></p>'
                f'<p>CI backfill for commit <code>{html.escape(record["head"])}</code>. '
                'The complete file-count, worker-allocation and task matrix for this revision ran on one host, '
                'with its reference tools. Other revisions can use different hosts. '
                'Raw times across hosts are not paired comparisons; same-run tool ratios remain available.</p>'
                '<p>This report replaces the selected CI comparison data for this platform and commit. '
                'It does not invent a historical base/head pair.</p>')
        originals = record.get('original_reports', [])
        if originals:
            body += '<p>Original measurements, including paired base/head results:</p><ul>'
            body += ''.join(f'<li><a href="{html.escape(history_href + path.removesuffix("report.json"))}">'
                            f'{html.escape(path.removesuffix("/report.json"))}</a></li>' for path in originals)
            body += '</ul>'
        body += benchmark_compare.render(record['tool_comparisons'])
        return page(benchmark_compare.benchmark_matrix.platform_title(record['tool_comparisons']), body)
    rows = []
    for result in summarize(record):
        for metric, values in result["metrics"].items():
            cells = [f'{result["shape"]}/{result["scenario"]}', metric]
            for side in ("base", "head"):
                stats = values[side]
                cells.append("no output" if stats is None else
                             f'{stats["median"]:.6g} [{stats["min"]:.6g}, {stats["max"]:.6g}], sd {stats["stdev"]:.3g}, n={stats["n"]}')
            ratio = values["head_over_base"]
            cells.append("n/a" if ratio is None else f"{ratio:.3f}")
            rows.append("<tr>" + "".join(f"<td>{html.escape(cell)}</td>" for cell in cells) + "</tr>")
    body = (f'<p><a href="{html.escape(history_href)}">Benchmark history</a> | <a href="report.json">Raw observations and provenance</a></p>'
            '<p>Paired on the same runner; medians [min, max], sample standard deviation, and sample count. '
            'Ratios are head/base, not significance tests. Time is seconds; memory/output are bytes. '
            'Peak memory is per measured invocation, not cumulative across repetitions. '
            'No regression threshold is enforced. Ratios are omitted when build identities differ.</p>'
            f'<p>Base: <code>{html.escape(record["base"])}</code>; head: <code>{html.escape(record["head"])}</code>.</p>'
            '<details><summary>Measurement contract</summary><pre>' + html.escape(json.dumps(record["contract"], indent=2)) + '</pre></details>'
            '<table><tr><th>Scenario</th><th>Metric</th><th>Base</th><th>Head</th><th>Ratio</th></tr>' + ''.join(rows) + '</table>')
    if "tool_comparisons" in record:
        comparison = record["tool_comparisons"]
        if baseline is not None:
            comparison = dict(comparison, baseline=baseline)
            body += ('<p>The comparison baseline was reconstructed from compatible retained earlier main '
                     'measurements during publication. Raw observations remain unchanged.</p>')
        body += benchmark_compare.render(comparison)
    return page(benchmark_compare.benchmark_matrix.platform_title(record), body)


def recorded_platform(record):
    return benchmark_records.platform_key(record)


def render_site(root, pulls, repository, baselines=None):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("invalid repository")
    by_sha = {pull["merge_commit_sha"]: pull for pull in pulls if pull.get("merged_at")}
    by_number = {pull["number"]: pull for pull in pulls}
    replacements = benchmark_records.replacements(root)
    selected = {}
    local_rows = []
    for path in benchmark_records.paths(root):
        record = benchmark_records.read(path)
        if benchmark_records.is_local(record):
            relative = path.parent.relative_to(root).as_posix()
            (path.parent / "index.html").write_text(render_report(record, "../" * len(path.parent.relative_to(root).parts)))
            local_rows.append((benchmark_records.reference_time(record),
                               f'<tr><td><a href="{relative}/">{html.escape(record["series"])}</a></td>'
                               f'<td>{html.escape(record["revision"]["date"])}</td>'
                               f'<td>{record["head"][:10]}</td><td>{html.escape(record["completed_at"])}</td></tr>'))
            continue
        source = record["source"]
        phase = ""
        if source["event"] == "pull_request":
            numbers = source.get("pull_requests", [])
            if len(numbers) != 1:
                continue
            number = numbers[0]["number"]
            pull = by_number.get(number, {})
            if pull.get("state") == "closed" and not pull.get("merged_at"):
                continue
            label, phase = f"PR {number}", "pre-merge"
            reference = pull.get("merged_at") or source["created_at"]
        elif re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", source["head_branch"]):
            label, reference = source["head_branch"], source.get("reference_time", source["created_at"])
        elif record["head"] in by_sha:
            pull = by_sha[record["head"]]
            label, phase, reference = f'PR {pull["number"]}', "post-merge", pull["merged_at"]
        else:
            label, reference = "main", benchmark_records.reference_time(record)
        key = (label, phase, recorded_platform(record))
        replacement = replacements.get((recorded_platform(record), record['head']))
        if phase != 'pre-merge' and replacement is not None and replacement != path:
            path = replacement
            record = benchmark_records.read(path)
        rank = (reference, benchmark_records.preference(record))
        if key not in selected or rank > selected[key][0]:
            selected[key] = (rank, reference, path, record)
    rows = []
    for (label, phase, platform_key), (_, reference, path, record) in sorted(selected.items(), key=lambda item: (
            item[1][1], item[0][0], item[0][1] == "post-merge"), reverse=True):
        source = record["source"]
        relative = path.parent.relative_to(root).as_posix()
        (path.parent / "index.html").write_text(render_report(
            record, "../" * len(path.parent.relative_to(root).parts), (baselines or {}).get(path)))
        commit = record["head"]
        base = record.get("base")
        baseline = (f'<a href="https://github.com/{repository}/commit/{base}">{base[:7]}</a>'
                    if base else 'CI backfill; reference tools')
        rows.append(f'<tr><td><a href="{relative}/">{html.escape(label)} {phase} {html.escape(platform_key)}</a></td>'
                    f'<td>{html.escape(reference)}</td><td><a href="https://github.com/{repository}/commit/{commit}">{commit[:7]}</a></td>'
                    f'<td>{baseline}</td>'
                    f'<td><a href="https://github.com/{repository}/actions/runs/{int(source["id"])}">{int(source["id"])}, attempt {int(source["run_attempt"])}</a></td></tr>')
    return page("Benchmark history", '<p>Informational measurements; paired results compare commits on one host, '
                'and CI backfills compare each historical commit with reference tools on one host. '
                'Validated complete campaigns replace the selected platform/commit results, preserving original measurements. '
                'Each PR phase/release shows its latest retained attempt. Missing or failed runs produce no result. '
                'Ordinary run retention excludes backfills and their preserved originals.</p>'
                '<table><tr><th>Source</th><th>Reference time</th>'
                '<th>Head</th><th>Baseline</th><th>Workflow</th></tr>' + ''.join(rows) + '</table>' +
                ('<h2>Local machine series</h2><p>Independent local observations, also available in the platform selector above.</p>'
                 '<table><tr><th>Machine series</th><th>Revision time</th><th>Commit</th><th>Measured</th></tr>' +
                 ''.join(row for _, row in sorted(local_rows, reverse=True)) + '</table>' if local_rows else ''))


def prepare_reports(root, baselines=None):
    """Regenerate disposable report pages from original observations after SQLite restore."""
    records = []
    for path in benchmark_records.paths(root):
        record = benchmark_records.read(path)
        if benchmark_records.is_local(record):
            continue
        records.append((record, path.parent.relative_to(root).as_posix()))
        (path.parent / "index.html").write_text(render_report(
            record, "../" * len(path.parent.relative_to(root).parts), (baselines or {}).get(path)))
    return records


def reference_pages(root, pulls, repository_path, repository="mboworks/xff", baselines=None, *, links_only=False):
    """Resolve stable PR/tag URLs without inventing measurements or rerunning them."""
    tags = subprocess.check_output(
        ["git", "-C", str(repository_path), "tag", "--list", "v*"], text=True).splitlines()
    references = {}
    version_links = {}
    def add_link(commit, label, path):
        if commit:
            value = {'label': label, 'href': f'https://github.com/{repository}/{path}'}
            links = version_links.setdefault(commit, [])
            if value not in links:
                links.append(value)
    for tag in tags:
        if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
            continue
        commit = subprocess.check_output(
            ["git", "-C", str(repository_path), "rev-parse", f"{tag}^{{commit}}"], text=True).strip()
        references[f"tag/{tag[1:]}"] = (f"Release {tag}", commit, None)
        add_link(commit, f'Release {tag}', f'releases/tag/{tag}')
    for pull in pulls:
        number = int(pull["number"])
        if number < 1:
            raise ValueError("invalid PR number")
        references[f"pr/{number}"] = (f"PR {number}", pull.get("merge_commit_sha") if pull.get("merged_at") else None, number)
        add_link(pull.get('merge_commit_sha') if pull.get('merged_at') else None, f'PR #{number}', f'pull/{number}')
        add_link(pull.get('head', {}).get('sha'), f'PR #{number}', f'pull/{number}')
    (root / 'version-links.json').write_text(json.dumps(version_links, indent=2) + '\n')
    if links_only:
        return
    records = prepare_reports(root, baselines)
    for relative, (label, commit, number) in references.items():
        candidates = {}
        for record, report_path in records:
            source = record["source"]
            post = (source["event"] == "push" or benchmark_records.is_backfill(record)) and record["head"] == commit
            pre = number is not None and source["event"] == "pull_request" and any(
                pull["number"] == number for pull in source.get("pull_requests", []))
            if post or pre:
                rank = (post, benchmark_records.preference(record))
                platform_key = recorded_platform(record)
                if platform_key not in candidates or rank > candidates[platform_key][0]:
                    candidates[platform_key] = (rank, report_path)
        folder = root / relative
        folder.mkdir(parents=True, exist_ok=True)
        if candidates and set(candidates) != {""}:
            links = []
            for platform_key, platform_label in (("linux", "Linux"), ("linux_portable", "Linux portable"),
                                                 ("linux_arm64", "Linux ARM64"), ("macos", "macOS")):
                if platform_key in candidates:
                    rank, report_path = candidates[platform_key]
                    phase = "post-merge" if rank[0] else "pre-merge preview"
                    target = "../../" + report_path + "/"
                    links.append(f'<li><a href="{html.escape(target)}">{platform_label}</a> ({phase})</li>')
                else:
                    links.append(f'<li>{platform_label}: no retained result yet</li>')
            body = '<ul>' + ''.join(links) + '</ul><p><a href="../../">Benchmark history</a></p>'
        elif candidates:
            target = "../../" + candidates[""][1] + "/"
            body = (f'<meta http-equiv="refresh" content="0; url={html.escape(target)}">'
                    f'<p><a href="{html.escape(target)}">Open retained benchmark result</a></p>')
        else:
            body = ('<p>No retained benchmark measurement is available for this reference. '
                    'It may not have been measured yet, its run may have failed, or retention may have expired.</p>'
                    '<p><a href="../../">Benchmark history</a></p>')
        (folder / "index.html").write_text(page(label + " benchmarks", body))
    # A removed reference must not keep redirecting to an expired or unrelated report.
    for path in [*root.glob("tag/*/index.html"), *root.glob("pr/*/index.html")]:
        if path.parent.relative_to(root).as_posix() not in references:
            path.write_text(page("Benchmark reference unavailable", '<p><a href="../../">Benchmark history</a></p>'))


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    identity = commands.add_parser("build-identity")
    identity.add_argument("--checkout", type=Path, default=Path("."))
    identity.add_argument("--profile-file", type=Path, required=True)
    measure = commands.add_parser("measure")
    for name in ("driver", "base-binary", "head-binary", "output"):
        measure.add_argument("--" + name, type=Path, required=True)
    measure.add_argument("--resource-launcher", type=Path)
    for side in ("base", "head"):
        measure.add_argument(f"--{side}-read-counter", type=Path)
    for name in ("base", "head", "build", "runner-class", "tools", "base-build-identity", "head-build-identity"):
        measure.add_argument("--" + name, required=True)
    for name, default in (("files", 2000), ("depth", 40), ("repetitions", 5), ("jobs", 1)):
        measure.add_argument("--" + name, type=positive, default=default)
    measure.add_argument("--platform", choices=("linux", "linux_portable", "linux_arm64", "macos"), default="")
    publish = commands.add_parser("publish")
    for name in ("root", "report", "source", "pulls"):
        publish.add_argument("--" + name, type=Path, required=True)
    publish.add_argument("--repository", required=True)
    refresh = commands.add_parser("refresh")
    for name in ("root", "pulls", "checkout"):
        refresh.add_argument("--" + name, type=Path, required=True)
    refresh.add_argument("--repository", required=True)
    refresh.add_argument("--links-only", action="store_true", help="Refresh SQLite viewer links without HTML pages")
    args = parser.parse_args()
    if args.action == "build-identity":
        print(build_identity(args.checkout, args.profile_file))
    elif args.action == "measure":
        measure_pair(args)
    else:
        args.root.mkdir(parents=True, exist_ok=True)
        if args.action == "publish":
            source = json.loads(args.source.read_text())
            record = benchmark_records.read(args.report)
            retain(args.root, record, source)
        pages = json.loads(args.pulls.read_text())
        pulls = [pull for group in pages for pull in group] if pages and isinstance(pages[0], list) else pages
        if args.action == "refresh" and args.links_only:
            reference_pages(args.root, pulls, args.checkout, args.repository, links_only=True)
            return 0
        baselines = presentation_baselines(args.root, args.checkout) if args.action == "refresh" else {}
        (args.root / "index.html").write_text(render_site(args.root, pulls, args.repository, baselines))
        if args.action == "refresh":
            reference_pages(args.root, pulls, args.checkout, args.repository, baselines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
