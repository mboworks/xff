#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Correctness-checked benchmark comparisons and informational main baselines."""

import argparse
import base64
from collections import Counter
from contextlib import chdir, contextmanager
import hashlib
import html
import json
import math
import os
from pathlib import Path
import platform
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time

import benchmark_fixture
import benchmark_layouts
import benchmark_matrix
import benchmark_overview
import benchmark_shards
import process_resources

DEFAULT_FILE_COUNTS = (10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000)

METRICS = ("elapsed_seconds", "first_stdout_seconds", "user_cpu_seconds", "system_cpu_seconds",
           "peak_child_rss_bytes", "sum_child_peak_rss_bytes", "stdout_bytes")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def measure(spec):
    """Fresh worker; fork measured commands after leaving Python's address space."""
    if sys.platform not in {"darwin", "linux"}:
        raise ValueError("resource accounting supports macOS and Linux only")
    process_resources.bind_measurement_cpus(spec["cpus"], spec["cpu_affinity"])
    with open(spec["stdin"], "rb") as source:
        sample = process_resources.measure_pipeline(
            spec["pipeline"], source=source, cwd=spec.get("cwd"), environment=spec["environment"],
            launcher=spec.get("resource_launcher"))
    sample["output"] = base64.b64encode(sample["output"]).decode()
    return sample


def invoke(spec, worker):
    timeout = spec.get('command_timeout_seconds', 60)
    if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('comparison timeout must be finite and positive')
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json") as request:
        json.dump(spec, request)
        request.flush()
        child = subprocess.Popen([*worker, "--worker", request.name], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, start_new_session=True)
        try:
            stdout, stderr = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.communicate()
            raise ValueError(f"comparison command exceeded {timeout} seconds: {spec.get('pipeline', [])}") from None
        if child.returncode:
            raise ValueError(f"comparison worker failed: {stderr.decode(errors='replace')}")
        return json.loads(stdout)


def validate_output(sample, expected, pipeline):
    output = base64.b64decode(sample.pop("output"), validate=True)
    if any(code not in (0, 1) for code in sample["exit_codes"]) or sample["stderr"]:
        raise ValueError(f"failed comparison command: {pipeline}: {sample}")
    # Only search tools may use 1 for no match; producers and xff must still succeed.
    for command, code in zip(pipeline, sample["exit_codes"], strict=True):
        if code and (expected or Path(command[0]).name not in {"rg", "fzf"}):
            raise ValueError(f"unexpected exit status: {command}: {code}")
    if output and not output.endswith(b"\0"):
        raise ValueError("comparison output is not NUL terminated")
    records = output[:-1].split(b"\0") if output else []
    if Counter(records) != Counter(expected):
        raise ValueError(f"comparison output differs from fixture oracle: {pipeline}")


def tool_info(name, executable):
    if executable is None:
        return {"status": "unavailable", "reason": f"{name} executable not found"}
    path = str(Path(executable).resolve(strict=True))
    version = subprocess.run([path, "--version"], capture_output=True, text=True, check=False, timeout=10)
    if version.returncode == 0:
        identity = version.stdout.strip()
    elif name == "find" and sys.platform == "darwin":
        identity = "BSD find; " + platform.platform()
    else:
        raise ValueError(f"cannot identify {name}: {version.stderr}")
    return {"status": "available", "path": path, "version": identity, "sha256": digest(path)}


def fixture_entries(files, depth):
    entries = []
    for index in range(files - 1):
        parent = 'd/' * (index % (depth + 1))
        name = (".hidden_" if index % 11 == 0 else "item_") + f"{index:05}." + ("txt" if index % 2 else "log")
        content = (b"needle beta\n" if index % 3 == 0 else b"plain alpha\n") * 96
        entries.append(benchmark_fixture.Entry(parent + name, 'file', content))
    entries.extend([benchmark_fixture.Entry('.gitignore', 'file', b'*.txt\n'),
                    benchmark_fixture.Entry('file-link', 'link', entries[0].name if entries else '.gitignore'),
                    benchmark_fixture.Entry('dir-link', 'link', '.')])
    return entries


def fixture(root, files, depth):
    return benchmark_fixture.materialize(root, fixture_entries(files, depth))


def scenarios(root, rows, tools, cpus=1):
    def relative(path):
        return os.fsencode("./" + path.relative_to(root).as_posix())
    paths = [relative(path) for path, _ in rows]
    xff = [tools["xff"]["path"], "--no-config", "--no-pager", "--color=never", f"--jobs={cpus}",
           "--sort=none", "--exact", "--case=sensitive", "--gitignore=off", "--hidden", ".", "-type", "f"]
    find = [tools["find"].get("path", "find"), "-P", ".", "-type", "f"]
    rg = [tools["rg"].get("path", "rg"), "--no-config", "--hidden", "--no-ignore", f"--threads={cpus}", "--color=never"]
    yield "files", paths, {"xff": [xff + ["-print0"]], "find": [find + ["-print0"]],
                           "rg": [rg + ["--files", "-0", "."]]}
    yield "files-safe", paths, {"xff": [[xff[0], "--safe", *xff[1:], "-print0"]]}
    yield "name-txt", [relative(p) for p, _ in rows if p.name.endswith('.txt')], {
        "xff": [xff + ["-name", "*.txt", "-print0"]], "find": [find + ["-name", "*.txt", "-print0"]],
        "rg": [rg + ["--files", "-g", "*.txt", "-0", "."]]}
    for query in ("needle", "absent_marker"):
        yield "content-" + query, [relative(p) for p, data in rows if query.encode() in data], {
            "xff": [xff + ["--regextype=EXACT", "-rxc", query, "-print0"]],
            "rg": [rg + ["--case-sensitive", "--text", "--files-with-matches", "--null", "--fixed-strings", query, "."]]}
    # Plain ASCII query: ordered subsequence acceptance only, not ranking or score equivalence.
    for query in ("itm", "hdn", "zzzz"):
        expected = []
        for path in paths:
            remaining = iter(path.decode())
            if all(any(char == candidate for candidate in remaining) for char in query):
                expected.append(path)
        fzf = [tools["fzf"].get("path", "fzf"), "--read0", "--print0", "--no-sort", "+i", "--filter=" + query]
        yield "fuzzy-discovery-" + query, expected, {
            "xff": [xff + ["-fuzzypath:fzf", query, "-print0"]], "find+fzf": [find + ["-print0"], fzf]}
        yield "fuzzy-list-" + query, expected, {"fzf": [fzf]}


def fixture_storage(parent, require_memory=False):
    parent = Path(parent or tempfile.gettempdir()).resolve()
    if not parent.is_dir():
        raise ValueError("fixture parent must be an existing directory")
    kind = "unverified host filesystem"
    if sys.platform == "linux":
        result = subprocess.run(["findmnt", "--noheadings", "--output", "FSTYPE", "--target", str(parent)],
                                capture_output=True, text=True, check=False)
        if result.returncode == 0:
            kind = result.stdout.strip()
    if require_memory and kind != "tmpfs":
        raise ValueError("memory-backed fixtures require a verified Linux tmpfs mount")
    return {"parent": str(parent), "filesystem": kind,
            "memory_required": require_memory,
            "scope": "fixture storage only; filesystem syscalls and production VFS remain measured"}


class MeasurementProgress:
    """Bound log volume while keeping long-running measurements visibly active."""

    def __init__(self, write=None):
        self.last = None
        self.write = write or (lambda message: print(message, file=sys.stderr, flush=True))

    def __call__(self, message, *, force=False):
        now = time.monotonic()
        if force or self.last is None or now - self.last >= 5:
            self.write(message)
            self.last = now


def cpu_allocation(cpus, require_cpu_affinity=False):
    """Reject oversubscription on every platform; return an enforceable mask if supported."""
    if cpus < 1:
        raise ValueError("CPU count must be positive")
    get_affinity = getattr(os, 'sched_getaffinity', None)
    available = sorted(get_affinity(0)) if get_affinity else None
    capacity = len(available) if available is not None else os.cpu_count()
    if capacity is None or capacity < 1:
        raise ValueError("cannot determine available CPU count")
    if cpus > capacity:
        raise ValueError(f"requested {cpus} CPUs, only {capacity} available")
    if available is None and require_cpu_affinity:
        raise ValueError("CPU affinity enforcement requires Linux")
    return available[:cpus] if available is not None else None


def collect(binary, files=2000, depth=40, repetitions=9, worker=None, require_tools=False,
            fixture_parent=None, require_memory=False, cpus=1, require_cpu_affinity=False, keep=None, fixtures=None, progress=None,
            shapes=("broad", "deep"), round_offset=0, prepared_fixtures=None, resource_launcher=None,
            command_timeout=60):
    progress = progress or MeasurementProgress()
    keep = min(7, repetitions) if keep is None else keep
    if not 1 <= keep <= repetitions:
        raise ValueError("retained samples must be between one and repetitions")
    affinity = cpu_allocation(cpus, require_cpu_affinity)
    storage = fixture_storage(fixture_parent, require_memory)
    tools = {name: tool_info(name, str(binary) if name == "xff" else shutil.which(name))
             for name in ("xff", "find", "rg", "fzf")}
    if require_tools and any(tool["status"] != "available" for tool in tools.values()):
        raise ValueError("comparison tools are required: " + json.dumps(tools))
    accounting = process_resources.launcher_identity(resource_launcher)
    worker = worker or [sys.executable, str(Path(__file__).resolve())]
    report = {"schema": 1, "tools": tools, "resource_launcher": accounting, "contract": {
        "files": files, "file_counts": [files], "cpu_counts": [cpus], "depth": depth, "storage": storage, "repetitions": repetitions, "fixture_version": 2, "retained": keep, "estimator": "mean-fastest",
        "platform": platform.platform(), "machine": platform.machine(), "cpu_count": os.cpu_count(), "requested_cpus": cpus, "cpu_affinity": affinity,
        "order": "rotate starting participant by task and round", "warmup_rounds": 1,
        "cache": "just written, then reused; no flush; discarded correctness-checked warmup round",
        "output": "NUL paths, unordered multiset; drained pipe; validation after timing",
        "memory": "single-process peak RSS; pipeline sum of individual peaks is an upper bound, not simultaneous peak",
        "resource_accounting": {key: value for key, value in accounting.items() if key != "path"},
        "scope": "batch discovery versus separate precomputed-list filtering; no interactive/ranking equivalence",
        "environment": "inherited platform environment; isolated HOME; LC_ALL=C; FZF defaults removed; rg config disabled",
        "children": "direct leaf commands only; no shell or unaccounted subprocess trees"}, "tasks": []}
    with tempfile.TemporaryDirectory(prefix="xff-tool-comparison-", dir=storage["parent"]) as temporary:
        base = Path(temporary)
        environment = {k: v for k, v in os.environ.items() if not k.startswith("FZF_")}
        environment.update(HOME=str(base), LC_ALL="C", GOMAXPROCS=str(cpus))
        empty = base / "empty"
        empty.write_bytes(b"")
        datasets = fixtures or {shape: (fixture_entries(files, levels), None)
                                for shape, levels in (("broad", 0), ("deep", depth)) if shape in shapes}
        if prepared_fixtures is not None:
            datasets = {shape: prepared_fixtures[shape] for shape in shapes}
        for shape, source in datasets.items():
            layout = None
            if prepared_fixtures is None:
                entries, source_hash = source
                root = base / shape
                progress(f'Workers: {cpus} Files: {files:,} Preparing: {shape}')
                rows = benchmark_fixture.materialize(root, entries)
                fixture_identity = benchmark_fixture.identity(entries)
                anchor_hash = fixture_identity
                progress(f'Workers: {cpus} Files: {len(rows):,} Fixture ready: {shape}')
            else:
                prepared, materialized_root, all_rows = source
                anchor = prepared.anchors[files]
                root = materialized_root / anchor
                prefix = root.as_posix() + '/'
                rows = [(path, data) for path, data in all_rows if path.as_posix().startswith(prefix)]
                source_hash = None
                fixture_identity = prepared.anchor_hashes[files]
                anchor_hash = fixture_identity
                layout = prepared.identity
                progress(f'Workers: {cpus} Files: {len(rows):,} Fixture ready: {shape}')
            candidates = base / (shape + ".paths")
            candidates.write_bytes(b"".join(os.fsencode("./" + path.relative_to(root).as_posix()) + b"\0" for path, _ in rows))
            for name, expected, commands in scenarios(root, rows, tools, cpus):
                task = {"shape": shape, "name": name, "expected_count": len(expected),
                        "input_files": len(rows), "files": files, "cpus": cpus, "dataset": shape,
                        "fixture_identity": fixture_identity, "fixture_source_sha256": source_hash,
                        "expected_sha256": hashlib.sha256(b"\0".join(sorted(expected))).hexdigest(),
                        "participants": {}, "skips": {}}
                if layout is not None:
                    task.update(anchor_sha256=anchor_hash, layout=layout)
                report["tasks"].append(task)
                if name.startswith("content-") and any(b"\0" in data for _, data in rows):
                    task["skips"] = {label: "binary fixture: xff/rg binary-skip semantics differ" for label in commands}
                    continue
                for label, pipeline in commands.items():
                    missing = [tool for tool in label.split("+") if tools[tool]["status"] != "available"]
                    if missing:
                        task["skips"][label] = "unavailable: " + ", ".join(missing)
                        continue
                    stdin = candidates if name.startswith("fuzzy-list-") else empty
                    task["participants"][label] = {"pipeline": pipeline, "stdin": str(stdin), "cwd": str(root), "samples": []}
                labels = list(task["participants"])
                completed = 0
                total = len(labels) * (repetitions + 1)
                for repetition in range(repetitions + 1):
                    offset = (len(report['tasks']) - 1 + repetition + round_offset) % len(labels) if labels else 0
                    order = labels[offset:] + labels[:offset]
                    for label in order:
                        entry = task["participants"][label]
                        phase = 'warm-up' if repetition == 0 else f'sample: {repetition}/{repetitions}'
                        progress(f'Workers: {cpus} Files: {files:,} Run: {completed + 1}/{total}; '
                                 f'{shape}/{name}; {label}; {phase}')
                        sample = invoke({"pipeline": entry["pipeline"], "stdin": entry["stdin"], "cwd": entry["cwd"],
                                         "environment": environment, "cpus": cpus, "cpu_affinity": affinity,
                                         "resource_launcher": accounting["path"],
                                         "command_timeout_seconds": command_timeout}, worker)
                        validate_output(sample, expected, entry["pipeline"])
                        completed += 1
                        if repetition:
                            entry["samples"].append(sample)
                progress(f'Workers: {cpus} Files: {files:,} Completed: {completed}/{total}; {shape}/{name}')
    if command_timeout != 60:
        report['contract']['command_timeout_seconds'] = command_timeout
    for tool in tools.values():
        if tool["status"] == "available" and digest(tool["path"]) != tool["sha256"]:
            raise ValueError("tool binary changed during measurement")
    if process_resources.launcher_identity(accounting["path"]) != accounting:
        raise ValueError("native resource launcher changed during measurement")
    return report


@contextmanager
def _prepared_layouts(layouts, file_counts, fixture_parent, require_memory, progress):
    if layouts is None:
        yield None, None
        return
    storage = fixture_storage(fixture_parent, require_memory)
    with tempfile.TemporaryDirectory(prefix='xff-prepared-layouts-', dir=storage['parent']) as directory:
        parent = Path(directory)
        prepared_fixtures = {}
        layout_definitions = []
        for layout in benchmark_layouts.registered(layouts):
            prepared = benchmark_layouts.prepare(layout.label, tuple(file_counts))
            root = parent / layout.label.replace('/', '-')
            progress(f'Preparing layout: {layout.label}', force=True)
            # The standard deep/v2 tree alone takes 1002 bytes of Darwin's 1024-byte
            # path limit. Keep the temporary prefix out of serial setup and verification.
            # Measurement commands, callbacks and row filtering still use absolute roots.
            with chdir(parent):
                rows = [(parent / path, data)
                        for path, data in benchmark_fixture.materialize(Path(root.name), prepared.entries)]
            prepared_fixtures[layout.name] = (prepared, root, rows)
            definition = prepared.identity
            definition['generator_identity'] = benchmark_layouts.generator_identity(prepared)
            definition['anchor_hashes'] = {str(key): value for key, value in prepared.anchor_hashes.items()}
            layout_definitions.append(definition)
        try:
            yield prepared_fixtures, layout_definitions
        finally:
            for prepared, root, _ in prepared_fixtures.values():
                with chdir(parent):
                    actual = benchmark_fixture.tree_identity(Path(root.name))
                if actual != benchmark_fixture.materialized_identity(prepared.entries):
                    raise ValueError(f'prepared layout changed during measurement: {prepared.layout.label}')


def collect_scales(binary, file_counts, depth=40, repetitions=9, require_tools=False,
                   fixture_parent=None, require_memory=False, cpu_counts=(1, 4), require_cpu_affinity=False, keep=None, fixtures=None,
                   shard_plan=None, shard_index=0, progress=None, layouts=None, resource_launcher=None,
                   command_timeout=60):
    """Retain independent scales without mixing sample populations or tool identities."""
    if not file_counts or len(set(file_counts)) != len(file_counts) or min(file_counts) < 1 or depth < 1:
        raise ValueError("file counts must be unique and positive; depth must be positive")
    if not cpu_counts or len(set(cpu_counts)) != len(cpu_counts) or min(cpu_counts) < 1:
        raise ValueError("CPU counts must be unique and positive")
    cpu_allocation(max(cpu_counts), require_cpu_affinity)
    if layouts is not None and (fixtures is not None or shard_plan is not None):
        raise ValueError('prepared layouts do not support custom fixtures or CI shards')
    selected = benchmark_shards.assigned_fixtures(shard_plan, shard_index) if shard_plan else None
    if shard_plan and (list(file_counts) != shard_plan['file_counts'] or list(cpu_counts) != shard_plan['cpu_counts'] or fixtures):
        raise ValueError('shard plan requires its exact standard fixture grid')
    sampling = benchmark_shards.sample_policy(shard_plan) if shard_plan else None
    if sampling and (repetitions, min(7, repetitions) if keep is None else keep) != (sampling[0], sampling[0]):
        raise ValueError('sample shard must retain every planned round')
    combined = None
    invocation = {"files": list(file_counts), "cpus": list(cpu_counts), "depth": depth,
                  "fixtures": [{"dataset": shape, "files": count, "source_sha256": value[1],
                                "tree_sha256": benchmark_fixture.identity(value[0])}
                               for (shape, count), value in sorted((fixtures or {}).items())]}
    progress = progress or MeasurementProgress()
    total_scales = len({(files, cpus) for files, cpus, _ in selected}) if selected is not None else len(cpu_counts) * len(file_counts)
    if layouts is not None:
        shapes_order = [layout.name for layout in benchmark_layouts.registered(layouts)]
        coordinates = ((cpus, files, shape) for shape in shapes_order for cpus in cpu_counts for files in file_counts)
        total_scales *= len(shapes_order)
    else:
        coordinates = ((cpus, files, None) for cpus in cpu_counts for files in file_counts)
    completed_scales = 0
    with _prepared_layouts(layouts, file_counts, fixture_parent, require_memory, progress) as prepared:
        prepared_fixtures, layout_definitions = prepared
        for cpus, files, shape in coordinates:
            shapes = ([shape] if shape is not None else
                      [name for name in ('broad', 'deep') if selected is None or (files, cpus, name) in selected])
            if not shapes:
                continue
            progress(f'Workers: {cpus} Files: {files:,} Scale: {completed_scales + 1}/{total_scales}', force=True)
            report = collect(binary, files, min(files, depth), repetitions, require_tools=require_tools,
                             fixture_parent=fixture_parent, require_memory=require_memory, cpus=cpus,
                             require_cpu_affinity=require_cpu_affinity, keep=keep, progress=progress, shapes=shapes,
                             round_offset=shard_index * sampling[0] if sampling else 0,
                             fixtures={shape: value for (shape, count), value in fixtures.items() if count == files}
                             if fixtures is not None else None, prepared_fixtures=prepared_fixtures,
                             resource_launcher=resource_launcher, command_timeout=command_timeout)
            completed_scales += 1
            progress(f'Workers: {cpus} Files: {files:,} Completed scale: {completed_scales}/{total_scales}', force=True)
            for task in report["tasks"]:
                task["shape"] = f"{cpus}cpu/{files}/{task['shape']}"
            if combined is None:
                combined = report
                combined["contract"].pop("files")
                combined["contract"].pop("requested_cpus", None)
                affinity = combined["contract"].pop("cpu_affinity", None)
                combined["contract"]["cpu_counts"] = list(cpu_counts)
                combined["contract"]["affinity_by_cpu_count"] = {str(cpus): affinity}
                combined["contract"]["file_counts"] = list(file_counts)
                combined["contract"]["invocation"] = invocation
                combined["contract"]["depth"] = depth
                combined["contract"]["depth_rule"] = "deep levels = min(files, depth); broad levels = 0"
            else:
                if report["tools"] != combined["tools"]:
                    raise ValueError("tool identity changed between fixture scales")
                if report.get("resource_launcher") != combined.get("resource_launcher"):
                    raise ValueError("native resource launcher changed between fixture scales")
                affinity = report["contract"].get("cpu_affinity")
                if combined["contract"]["affinity_by_cpu_count"].setdefault(str(cpus), affinity) != affinity:
                    raise ValueError("CPU affinity changed between fixture scales")
                combined["tasks"].extend(report["tasks"])
    if combined is None:
        raise ValueError('shard contains no measurements')
    if shard_plan:
        combined['contract']['shard'] = {'index': shard_index, 'plan': shard_plan}
        combined['host_id'] = hashlib.sha256(platform.node().encode()).hexdigest()
    if layout_definitions is not None:
        combined['contract']['layouts'] = layout_definitions
        combined['contract']['fixture_version'] = 3
        combined['contract']['collection_order'] = 'layout, worker count, file count'
    return combined


def render(report):
    if report["schema"] != 1:
        raise ValueError("unsupported comparison schema")
    accounting = report.get("resource_launcher")
    method = report["contract"].get("resource_accounting")
    process_resources.validate_accounting_contract(accounting, method)
    if report["contract"]["repetitions"] < 1 or not report["tasks"]:
        raise ValueError("empty comparison report")
    rows = []
    overview = []
    keys = set()
    layout_values = report['contract'].get('layouts', [])
    definitions = {layout['name']: layout for layout in layout_values}
    if ((report['contract'].get('fixture_version') == 3) != bool(definitions)
            or len(definitions) != len(layout_values)):
        raise ValueError('measurement contract has missing or duplicate layout definitions')
    layout_labels = ', '.join(f"{layout['name']}/v{layout['revision']}"
                              for layout in report['contract'].get('layouts', []))
    for task in report["tasks"]:
        if definitions:
            definition = definitions.get(task['dataset'])
            layout = task.get('layout')
            expected_layout = ({key: value for key, value in definition.items()
                                if key not in ('generator_identity', 'anchor_hashes')} if definition else None)
            if (layout != expected_layout or task.get('anchor_sha256') !=
                    (definition or {}).get('anchor_hashes', {}).get(str(task.get('files')))):
                raise ValueError('task layout or anchor identity disagrees with measurement contract')
        elif task.get('layout') or task.get('anchor_sha256'):
            raise ValueError('task has layout identity but measurement contract does not')
        key = (task["shape"], task["name"])
        if key in keys:
            raise ValueError("duplicate comparison task")
        keys.add(key)
        for label, entry in task["participants"].items():
            if len(entry["samples"]) != report["contract"]["repetitions"]:
                raise ValueError("missing tool comparison samples")
            for sample in entry["samples"]:
                if accounting is not None:
                    process_resources.validate_usage(
                        {"rss_bytes": sample.get("child_peak_rss_bytes"), "exit_codes": sample["exit_codes"],
                         "user_cpu_seconds": sample["user_cpu_seconds"],
                         "system_cpu_seconds": sample["system_cpu_seconds"]}, len(entry["pipeline"]))
                    rss = sample["child_peak_rss_bytes"]
                    expected_peak = rss[0] if len(rss) == 1 else None
                    if sample["peak_child_rss_bytes"] != expected_peak or sample["sum_child_peak_rss_bytes"] != sum(rss):
                        raise ValueError("native process peaks do not match aggregate memory metrics")
                if sample["stderr"] or any(code not in (0, 1) for code in sample["exit_codes"]):
                    raise ValueError("failed comparison sample")
                if any(value is not None and (not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0)
                       for value in (sample[metric] for metric in METRICS)):
                    raise ValueError("invalid comparison metric")
            selected = benchmark_matrix.selected_samples(report, entry)
            def average_cell(metric, scale):
                values = [sample[metric] for sample in selected if sample[metric] is not None]
                mean = statistics.fmean if report["contract"].get("estimator") == "mean-fastest" else statistics.median
                return f"{mean(values) * scale:.2f}" if values else "n/a"
            elapsed = benchmark_matrix.elapsed_mean(report, entry)
            throughput = f"{task['input_files'] / elapsed:.0f}" if task.get("input_files") and elapsed > 0 else "n/a"
            shape = task["shape"] + (f"/v{task['layout']['revision']}" if task.get('layout') else '')
            cells = [shape + "/" + task["name"], label, str(task["expected_count"]),
                     average_cell("elapsed_seconds", 1000), throughput, average_cell("first_stdout_seconds", 1000),
                     average_cell("peak_child_rss_bytes", 1 / 1048576),
                     average_cell("sum_child_peak_rss_bytes", 1 / 1048576) if len(entry["pipeline"]) > 1 else "n/a",
                     str(len(entry["samples"]))]
            overview.append('<tr>' + ''.join('<td>' + html.escape(cell) + '</td>' for cell in cells) + '</tr>')
            for metric in METRICS:
                values = [sample[metric] for sample in entry["samples"] if sample[metric] is not None]
                if values:
                    cells = [shape + "/" + task["name"], label, metric,
                             f"{statistics.median(values):.6g}", f"{min(values):.6g}", f"{max(values):.6g}",
                             f"{statistics.stdev(values) if len(values) > 1 else 0:.6g}", str(len(values))]
                    rows.append('<tr>' + ''.join('<td>' + html.escape(cell) + '</td>' for cell in cells) + '</tr>')
        for label, reason in task["skips"].items():
            shape = task["shape"] + (f"/v{task['layout']['revision']}" if task.get('layout') else '')
            skipped = ('<tr><td>' + html.escape(shape + '/' + task["name"]) + '</td><td>' +
                       html.escape(label) + '</td><td colspan="6">Skipped: ' + html.escape(reason) + '</td></tr>')
            rows.append(skipped)
            overview.append(skipped.replace('colspan="6"', 'colspan="7"'))
    layout_text = ('<p><strong>Layouts:</strong> ' + html.escape(layout_labels) + '</p>' if layout_labels else '')
    accounting_note = (
        'Native resource accounting: ' + accounting['memory_method'] + '. ' + accounting['wall_method'] +
        '. Launcher SHA-256: ' + accounting['sha256'] + '.' if accounting is not None else
        'Legacy Python-launcher RSS can include its pre-exec footprint, confirmed by native Linux controls. '
        'Do not interpret the small-command floor as tool allocation or mix accounting methods.')
    return (benchmark_overview.render_html(report) + layout_text +
            '<p><strong>Resource accounting:</strong> ' + html.escape(accounting_note) + '</p>' +
            '<h2>Tool comparisons</h2><p>Correctness-checked batch tasks; no ranking or interactive comparison. '
            'Overview: selected averages in ms and MiB (legacy reports use medians); raw-sample details: seconds and bytes. Pipeline memory is a sum of process high-water marks, '
            'not simultaneous peak memory. No cross-scope ratios.</p><details><summary>Tools and contract</summary><pre>' +
            html.escape(json.dumps({"tools": report["tools"], "contract": report["contract"]}, indent=2)) +
            '</pre></details><details><summary>Detailed comparison tables</summary>' + benchmark_matrix.render_html(report) +
            '</details><details><summary>Per-task metrics</summary><table><tr><th>Task</th><th>Tool</th><th>Matches</th><th>Elapsed ms</th>'
            '<th>Input files/s</th><th>First output ms</th><th>Peak RSS MiB</th><th>Pipeline sum RSS MiB</th><th>N</th></tr>' +
            ''.join(overview) + '</table></details><details><summary>All metrics and variability</summary><table><tr>'
            '<th>Task</th><th>Tool</th><th>Metric</th><th>Median</th><th>Min</th>'
            '<th>Max</th><th>Stddev</th><th>N</th></tr>' + ''.join(rows) + '</table></details>')


def render_document(report):
    title = html.escape(benchmark_matrix.platform_title(report))
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><title>' + title + '</title>'
            '<style>body{font:16px system-ui;margin:2rem}table{border-collapse:collapse}'
            'td,th{border:1px solid #aaa;padding:.4rem;text-align:right}'
            'td:first-child,th:first-child{text-align:left}</style><h1>' + title + '</h1>' +
            render(report) + '</html>\n')


def render_summary(report):
    return (benchmark_overview.render_markdown(report) + '\n<details><summary>Detailed comparison tables</summary>\n\n' +
            benchmark_matrix.render_markdown(report) + '\n</details>\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-runner', action='store_true',
                        help='Check capacity for --cpus before building or measuring; no binary/report required')
    parser.add_argument('--render-only', action='store_true',
                        help='Render an existing --report JSON without running measurements; requires --html or --summary')
    parser.add_argument('--shard-plan', type=Path, help='Use a shared fixture or sample shard plan')
    parser.add_argument('--shard-index', type=int, help='Zero-based shard index; requires --shard-plan')
    parser.add_argument('--worker', type=Path)
    parser.add_argument('--resource-launcher', type=Path,
                        help='Explicit prebuilt native accounting binary for direct script use')
    parser.add_argument('--binary', type=Path)
    parser.add_argument('--report', type=Path, help='Existing history report to extend')
    parser.add_argument('--files', type=int, action='append', help='Repeat for each scale; default: 1-2-5 progression from 10 through 10000')
    parser.add_argument('--depth', type=int, default=40)
    parser.add_argument('--cpus', type=int, action='append', help='Repeat for CPU allocations; default: 1, 4')
    parser.add_argument('--require-cpu-affinity', action='store_true')
    parser.add_argument('--repetitions', type=int, default=9)
    parser.add_argument('--keep', type=int, default=7)
    parser.add_argument('--fixture', action='append', default=[], help='SHAPE:COUNT=MANIFEST_OR_TAR')
    parser.add_argument('--baseline-root', type=Path, help='Retained main benchmark directory')
    parser.add_argument('--head', default='', help='Measured commit')
    parser.add_argument('--release-profile', help='Staged release target for this executable')
    parser.add_argument('--build-identity', default='', help='Comparable compiler/build configuration')
    parser.add_argument('--runner-class', default='local')
    parser.add_argument('--summary', type=Path, help='Write Markdown matrix')
    parser.add_argument('--html', type=Path, help='Write standalone HTML report')
    parser.add_argument('--alarm-percent', type=float, default=15, help='Advisory normalized slowdown threshold; never blocks')
    parser.add_argument('--require-tools', action='store_true')
    parser.add_argument('--fixture-parent', type=Path, help='Existing directory for generated fixtures')
    parser.add_argument('--require-memory', action='store_true', help='Require verified Linux tmpfs fixture storage')
    args = parser.parse_args()
    if args.render_only:
        if not args.report or not (args.html or args.summary):
            parser.error('--render-only requires --report and --html or --summary')
        report = json.loads(args.report.read_text())['tool_comparisons']
        if args.html:
            args.html.write_text(render_document(report))
        if args.summary:
            args.summary.write_text(render_summary(report))
        return

    if args.worker:
        print(json.dumps(measure(json.loads(args.worker.read_text()))))
        return
    if bool(args.shard_plan) != (args.shard_index is not None):
        parser.error('--shard-plan and --shard-index must be provided together')
    shard_plan = json.loads(args.shard_plan.read_text()) if args.shard_plan else None
    file_counts = args.files or (shard_plan['file_counts'] if shard_plan else list(DEFAULT_FILE_COUNTS))
    cpu_counts = args.cpus or (shard_plan['cpu_counts'] if shard_plan else [1, 4])
    if args.check_runner:
        try:
            if min(cpu_counts) < 1 or len(set(cpu_counts)) != len(cpu_counts):
                raise ValueError('CPU counts must be unique and positive')
            affinity = cpu_allocation(max(cpu_counts), args.require_cpu_affinity)
        except ValueError as error:
            parser.error(str(error))
        policy = f'CPU affinity {affinity}' if affinity is not None else 'worker counts; no CPU pinning'
        print(f'Runner supports requested allocations {cpu_counts}: {policy}')
        return
    if (not args.binary or not args.report or min(*file_counts, args.depth, args.repetitions) < 1
            or len(set(file_counts)) != len(file_counts) or min(cpu_counts) < 1
            or len(set(cpu_counts)) != len(cpu_counts)):
        parser.error('binary/report required; unique positive sizes and positive depth')
    fixtures = benchmark_fixture.mapping(args.fixture) if args.fixture else None
    if fixtures is not None:
        file_counts = sorted({count for _, count in fixtures})
        if args.files and sorted(args.files) != file_counts:
            parser.error('--files must match the custom fixture counts')
    record = json.loads(args.report.read_text()) if args.report.exists() else {"head": args.head}
    record['tool_comparisons'] = collect_scales(
        args.binary, file_counts, args.depth, args.repetitions, require_tools=args.require_tools,
        fixture_parent=args.fixture_parent, require_memory=args.require_memory, resource_launcher=args.resource_launcher,
        cpu_counts=cpu_counts, require_cpu_affinity=args.require_cpu_affinity, keep=args.keep, fixtures=fixtures,
        shard_plan=shard_plan, shard_index=args.shard_index or 0)
    report = record["tool_comparisons"]
    if args.release_profile:
        report["contract"]["release_profile"] = args.release_profile
    report["contract"].update(build_identity=args.build_identity, runner_class=args.runner_class)
    if args.baseline_root:
        benchmark_matrix.attach_baseline(report, args.baseline_root)
    alarms = benchmark_matrix.regressions(report, args.alarm_percent, minimum_files=1)
    report['alarm'] = {'threshold_percent': args.alarm_percent, 'blocking': False, 'cells': alarms}
    for alarm in alarms:
        print(f"::warning title=Benchmark performance::{alarm['dataset']}/{alarm['task']} "
              f"({alarm['files']} files, {alarm['cpus']} CPUs): xff/{alarm['reference']} "
              f"ratio worsened {alarm['normalized_change_percent']:.1f}% versus main; informational only")
    report['relative_results'] = benchmark_matrix.relative_results(report)
    if args.summary:
        args.summary.write_text(render_summary(report))
    if args.html:
        args.html.write_text(render_document(report))
    args.report.write_text(json.dumps(record, indent=2) + '\n')


if __name__ == '__main__':
    main()
