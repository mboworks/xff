#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0

"""Run cross-feature smoke checks against a supplied, already staged executable."""

import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from release_smoke_unicode import unicode_smoke


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_linux_linkage(binary, profile):
    """Reject mislabeled, dynamically dependent or too-new Linux distributions."""
    elf = subprocess.check_output(
        ["readelf", "-WShldV", binary], text=True, env={**os.environ, "LC_ALL": "C"})
    check("__llvm_prf" not in elf, "release binary still contains LLVM profiling counters")
    machine = "AArch64" if profile == "arm64" else "Advanced Micro Devices X86-64"
    check(re.search(rf"Machine:\s+{machine}\s*$", elf, re.MULTILINE), f"expected a {machine} ELF executable")
    check("ELF64" in elf and "little endian" in elf, "expected a little-endian ELF64 executable")
    libraries = set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", elf))
    versions = [tuple(map(int, version.split("."))) for version in re.findall(r"GLIBC_([0-9.]+)", elf)]
    if profile in ("portable", "arm64"):
        check("INTERP" not in elf and not libraries and not versions, "portable binary must be static")
        stack = re.search(r"GNU_STACK\s+(?:0x\w+\s+){4}(0x\w+)", elf)
        check(stack and int(stack[1], 16) >= 8 * 1024 * 1024, "portable thread stack below 8 MiB")
    else:
        check("INTERP" in elf and "libc.so.6" in libraries, "optimized binary must use glibc")
        for section in (".text.hot", ".text.unlikely", ".text.split"):
            check(section in elf.split(), f"optimized binary missing {section} section")
        check(libraries <= {"libc.so.6", "libm.so.6", "ld-linux-x86-64.so.2"},
              f"unexpected runtime dependencies: {libraries}")
        check(versions and max(versions) <= (2, 39), "optimized binary requires newer glibc than 2.39")


def comparison_patch_smoke(run, root):
    """Apply the staged executable's Git patch, including empty and binary files."""
    left, right, applied = (root / name for name in ("patch-left", "patch-right", "patch-applied"))
    left_files = {
        "same.txt": b"unchanged\n",
        "empty-stays": b"",
        "empty-delete": b"",
        "binary-delete": b"before\x00delete\xff",
        "binary-update": b"before\x00update\xff",
        "empty-to-binary": b"",
        "binary-to-empty": b"before\x00empty\xff",
        "text-update": b"before\n",
    }
    right_files = {
        "same.txt": b"unchanged\n",
        "empty-stays": b"",
        "empty-add": b"",
        "binary-add": b"after\x00add\xff",
        "binary-update": b"after\x00update\xfe",
        "empty-to-binary": b"after\x00empty\xfe",
        "binary-to-empty": b"",
        "text-update": b"after\n",
    }
    for directory, files in ((left, left_files), (right, right_files)):
        directory.mkdir()
        for name, content in files.items():
            (directory / name).write_bytes(content)

    patch = run("--compare=diff", left, right)
    check("GIT binary patch" in patch, "comparison patch is missing binary payloads")
    check("new file mode" in patch and "deleted file mode" in patch,
          "comparison patch is missing file creation/deletion records")
    shutil.copytree(left, applied)

    def git_apply(*args):
        result = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "apply", *args],
            input=patch,
            cwd=applied,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        check(result.returncode == 0,
              f"git apply {args!r}: exit {result.returncode}\n{result.stderr}")

    def snapshot():
        return {path.name: path.read_bytes() for path in applied.iterdir()}

    git_apply("--check")
    git_apply()
    check(snapshot() == right_files, "Git-applied comparison patch differs from the right tree")
    git_apply("--reverse", "--check")
    git_apply("--reverse")
    check(snapshot() == left_files, "reverse Git-applied comparison patch did not restore the left tree")


def smoke(binary, expected_version, profile=None):
    if profile in ("portable", "arm64", "optimized"):
        check_linux_linkage(binary, profile)
    binary = str(Path(binary).resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix="xff-release-smoke-") as directory:
        root = Path(directory)

        def run(*args):
            result = subprocess.run(
                [binary, "--no-config", "--no-pager", "--color=never", *map(str, args)],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            check(result.returncode == 0, f"{args!r}: exit {result.returncode}\n{result.stderr}")
            return result.stdout

        version = run("--version").strip()
        check(version == f"xff {expected_version}", f"unexpected version: {version!r}")
        check("--help" in run("--help"), "help is missing its usage options")
        if profile:
            full = Path(binary).name.startswith("xff_full-")
            archive = re.search(r"^\s*archive\s+\[built into this binary\]", run("--help=extras"), re.MULTILINE)
            check(bool(archive) == full, "lean/full binary mismatch")
            if profile in ("portable", "arm64"):
                check("Rich Felker" in run("--help=license=musl"), "missing musl attribution")
                check("Daan Leijen" in run("--help=license=mimalloc"), "missing mimalloc attribution")
            # Cross a vector boundary and leave an unterminated line.
            probe = root / "lines.txt"
            probe.write_bytes(b"abc\n" * 1024 + b"x")
            check(run(probe, "-printf", "%{lines}") == "1025", "line count")
            probe.unlink()
        left, right = root / "left", root / "right"
        left.mkdir()
        right.mkdir()
        left_files = {"same.txt": "same\n", "changed.txt": "before\n", 'left,\"\n\t\\.total': "left\n"}
        right_files = {"same.txt": "same\n", "changed.txt": "after\n", "right.txt": "right\n"}
        for folder, files in ((left, left_files), (right, right_files)):
            for name, content in files.items():
                (folder / name).write_text(content, encoding="utf-8")

        records = [json.loads(line) for line in run(left, "-type", "f", "--format=jsonl").splitlines()]
        check(
            {row["path"] for row in records} == {str(left / name) for name in left_files},
            "JSONL filename round trip",
        )
        csv_output = run(left, "-type", "f", "--format=csv", "--columns=name,size")
        rows = list(csv.DictReader(io.StringIO(csv_output)))
        check(
            {row["name"]: int(row["size"]) for row in rows}
            == {name: len(content.encode("utf-8")) for name, content in left_files.items()},
            "CSV filename/size round trip",
        )

        paths = {str(left / name) for name in left_files}
        nul_output = run(left, "-type", "f", "--format=nul")
        check(nul_output.endswith("\0"), "missing NUL record terminator")
        check(set(nul_output[:-1].split("\0")) == paths, "NUL filename round trip")

        def escape_path(path):
            return path.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")

        escaped_paths = {escape_path(path) for path in paths}
        plain = run(left, "-type", "f", "--path-encoding=escape")
        check(set(plain.splitlines()) == escaped_paths, "escaped plain filename boundaries")
        tsv = run(left, "-type", "f", "--format=tsv")
        check(tsv.splitlines()[0] == "path", "TSV header")
        check(set(tsv.splitlines()[1:]) == escaped_paths, "TSV filename encoding")

        profile = root / "smoke.ini"
        profile.write_text('[smoke]\n-type f -name "same.txt" # only the shared file\n', encoding="utf-8")
        configured = run(left, f"--xffrc={profile}", "--config=smoke", "--format=jsonl")
        selected = [json.loads(line) for line in configured.splitlines()]
        check(selected == [{"path": str(left / "same.txt")}], "named INI selection")

        output = run(left, "-type", "f", "--summary=ext", "--summary=ext", "--format=jsonl")
        summaries = [json.loads(line) for line in output.splitlines()]
        for request in (0, 1):
            group = [row for row in summaries if row["request"] == request]
            totals = [row for row in group if row["is_total"]]
            check(len(totals) == 1 and totals[0]["count"] == 3, "repeated summary identity/count")
            check(
                any(row["group"] == "total" and not row["is_total"] for row in group),
                "literal total extension identity",
            )

        comparison = run("--compare=summary", left, right, "-type", "f")
        for category in ("left-only", "right-only", "different", "identical"):
            check(
                re.search(rf"\b{category}\s+1\s+25\.00%", comparison),
                f"comparison category {category}: {comparison}",
            )
        comparison_patch_smoke(run, root)
        unicode_smoke(run, root, check)
    print(f"Release smoke passed: {binary} ({expected_version})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--profile", choices=("portable", "arm64", "optimized", "macos"))
    args = parser.parse_args()
    smoke(args.binary, args.expected_version, args.profile)


if __name__ == "__main__":
    main()
