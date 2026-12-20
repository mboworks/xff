#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Compare two xff binaries on a pinned Linux CPU with a tmpfs fixture."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import statistics
import subprocess
import tempfile
import time


def fixture(path, width, size, literal):
    row = b'INFO: ok ' + b'x' * (width - 10) + b'\n'
    if literal:
        message = b'INFO: request status=200 method=GET user=test resource=index.html took=23ms '
        row = (message * (width // len(message) + 1))[:width - 1] + b'\n'
    rows = (2**20 // width)
    with path.open('wb') as stream:
        for _ in range(size):
            stream.write(row * rows)
        stream.write(b'needle')
    return rows * size + 1


def measure(programs, args, expected, rng, rounds):
    observations = []
    for block in range(rounds // 2 + 1):
        order = rng.sample(list(programs), 2)
        for index in (order, order[::-1]):
            row = {}
            for label in index:
                start = time.perf_counter_ns()
                result = subprocess.run([programs[label], '--no-config', '--no-pager', *args],
                                        capture_output=True, check=False)
                row[label] = time.perf_counter_ns() - start
                if result.returncode != (0 if expected else 1) or result.stdout != expected or result.stderr:
                    raise ValueError(f'{label} output mismatch {result.stdout[:100]!r} {result.stderr[:100]!r}')
            if block:
                observations.append(row)
    return observations


def source_cases(path, root, size):
    """Repeat a stable mixture of real source lines, with independent count oracles."""
    sources = sorted(p for p in root.rglob('*') if p.suffix in ('.cc', '.h') and p.is_file())
    data = b''.join(p.read_bytes().rstrip(b'\n') + b'\n' for p in sources)
    if not data or b'\0' in data:
        raise ValueError('expected nonempty text sources')
    repeats = max(1, (size * 2**20) // len(data))
    with path.open('wb') as output:
        for _ in range(repeats):
            output.write(data)
    print(json.dumps(dict(source_sha256=hashlib.sha256(data).hexdigest(), repeats=repeats, bytes=path.stat().st_size)))
    tasks = []
    for needle in ('std::', 'return', 'std::string_view', 'no_such_xff_symbol'):
        count = sum(needle.encode() in row for row in data.split(b'\n')) * repeats
        tasks.append((needle, ['--rg', '-F', '-c', needle, path], f'{count}\n'.encode() if count else b''))
    return tasks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('candidate', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--source', type=Path, help='repeat .cc and .h lines from this directory')
    mode.add_argument('--literal', action='store_true', help='vary literal prefix frequency')
    parser.add_argument('--rounds', type=int, default=12)
    parser.add_argument('--mib', type=int, default=128)
    parser.add_argument('--cpu', type=int, default=2)
    parser.add_argument('--seed', type=int, default=20261219)
    args = parser.parse_args()
    if args.rounds < 2 or args.rounds % 2 or args.mib < 1:
        parser.error('use even positive rounds and a positive input size')
    if args.base.samefile(args.candidate):
        parser.error('supply distinct executables')
    os.sched_setaffinity(0, [args.cpu])
    rng = random.Random(args.seed)
    programs = dict(base=args.base.resolve(), candidate=args.candidate.resolve())
    print(json.dumps(dict(cpu=args.cpu, literal=args.literal, rounds=args.rounds, seed=args.seed, mib=args.mib,
                          sha256={k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in programs.items()})))
    with tempfile.TemporaryDirectory(dir='/dev/shm') as root:
        path = Path(root) / 'input'
        widths = (16, 80, 128, 256, 4096) if args.literal else (16, 80, 256, 4096)
        for width in ([None] if args.source else widths):
            if args.source:
                tasks = source_cases(path, args.source, args.mib)
            else:
                tasks = line_cases(path, width, args.mib, args.literal)
            for name, command, expected in tasks:
                samples = measure(programs, command, expected, rng, args.rounds)
                a, b = (statistics.median(row[k] for row in samples) for k in programs)
                print(json.dumps(dict(width=width, task=name, base_ms=a / 1e6, candidate_ms=b / 1e6,
                                      delta=round(100 * (b / a - 1), 2), samples_ns=samples)), flush=True)


def line_cases(path, width, size, literal):
    lines = fixture(path, width, size, literal)
    tasks = (
        ('literal', ['--rg', '-F', '-c', 'needle', path], b'1\n'),
        ('regex', ['--rg', '-c', 'needl[eE]', path], b'1\n'),
        ('count', [path, '-printf', '%{lines}'], str(lines).encode()),
    )
    if literal:
        tasks = (
            ('late-match', ['--rg', '-F', '-c', 'needle', path], b'1\n'),
            ('early-match', ['--rg', '-F', '-c', 'INFO:', path], f'{lines - 1}\n'.encode()),
            ('dense-prefix', ['--rg', '-F', '-c', 'error', path], b''),
            ('common-prefix', ['--rg', '-F', '-c', 'elapsed', path], b''),
        )
    return tasks


if __name__ == '__main__':
    main()
