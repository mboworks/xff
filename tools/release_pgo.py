#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Train the two instrumented Linux release tools on fresh, verified inputs."""

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

import benchmark_compare as core
import benchmark_extended as extended


@dataclass(frozen=True)
class Workload:
    name: str
    jobs: int
    args: list[str]
    directory: Path
    expected: list[bytes]
    separator: bytes = b'\0'


def workloads(root):
    """Keep training sizes and trees separate from evaluation fixtures."""
    tools = dict(xff={'path': 'xff'}, find={}, rg={}, fzf={})
    cases = [extended.Case(task, shape, 8192 if task == 'archive-tar' else 24680, jobs)
             for shape in ('broad', 'deep') for jobs in (1, 3) for task in extended.TASKS]
    content = extended.Case('content-regex', 'broad', 32, 1)
    extended.prepare(root, [*cases, content])
    # Reuse the existing independent oracles. Only xff commands run.
    for case in cases:
        commands, cwd, separator = extended.commands(case, root, 'xff', dict(find='find', rg='rg', tar='tar'))
        args = commands['xff'][1:]
        expected = extended.expected(case, root)
        yield Workload(case.name, case.cpus, args, cwd, expected, separator)
        if case.name in ('files-exact', 'name-native'):
            yield Workload(case.name + '-sorted', case.cpus,
                           [a for a in args if a != '--sort=none'], cwd, expected, separator)
    for depth in (0, 17):
        cwd = root / f'source-{depth}'
        files = core.fixture(cwd, 6144, depth)
        for jobs in (1, 3):
            for name, expected, commands in core.scenarios(cwd, files, tools, jobs):
                if 'xff' in commands:
                    command, = commands['xff']
                    yield Workload(name, jobs, command[1:], cwd, expected)
    yield from flat_workloads(root)

    # Exercise the byte and line scanners on a few longer inputs.
    commands, cwd, _ = extended.commands(content, root, 'xff', dict(find='find', rg='rg', tar='tar'))
    paths = sorted(cwd.rglob('*.txt'))
    hashes, counts = [], []
    for index, path in enumerate(paths):
        data = f'warning foo item{628 + index}\nnext line\n'.encode() * 27315
        path.write_bytes(data)
        hashes.append(os.fsencode(path) + b'\t' + hashlib.sha256(data).hexdigest().encode())
        counts.append(os.fsencode(path) + b'\t' + str(data.count(b'\n')).encode())
    args = commands['xff'][1:]
    if args[-3:] != ['-rxc', extended.PATTERN, '-print0']:
        raise ValueError('unexpected content workload')
    for name, fmt, expected in [('sha256', r'%p\t%{hash:sha256}\0', hashes), ('lines', r'%p\t%{lines}\0', counts)]:
        yield Workload(name, 1, [*args[:-3], '-printf', fmt], cwd, expected)


def flat_workloads(root, count=32768):
    cwd = root / 'flat'
    cwd.mkdir()
    paths = []
    for n in range(count):
        index = (17381 * n + 733) % count
        name = f'src_{index:06x}' + '-' * (index % 26) + ('.cc' if index % 2 else '.txt')
        (cwd / name).touch(exist_ok=False)
        paths.append(os.fsencode('./' + name))
    text = [path for path in paths if path.endswith(b'.txt')]
    layer = root / 'overrides.json'
    layer.write_text('{"application/x-train":{"extensions":["txt"],"source":"local"}}')
    for jobs in (1, 3):
        args = ['--no-config', '--no-pager', '--hidden', '--gitignore=off', f'--jobs={jobs}', '.', '-type', 'f']
        for order in ([], ['--sort=none']):
            yield Workload('flat-all', jobs, [*args, *order, '-print0'], cwd, paths)
            yield Workload('flat-txt', jobs, [*args, *order, '-name', '*.txt', '-print0'], cwd, text)
        yield Workload('mime-glob', jobs, [*args, '-mime', 'text/p*', '-name', '*.txt', '-print0'], cwd, text)
        yield Workload('mime-field', jobs, [*args, '-name', '*.txt', '-printf', r'%p\t%{mime}\0'],
                       cwd, [path + b'\ttext/plain' for path in text])
        yield Workload('mime-layer', jobs,
                       [*args, '--mime-vocabulary=' + str(layer), '-mime', 'application/x-train', '-print0'], cwd, text)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(binary, workload, profile):
    if profile.exists():
        raise ValueError('refusing to reuse a raw profile')
    env = dict(LC_ALL='C', TZ='UTC', HOME=str(profile.parent), LLVM_PROFILE_FILE=str(profile))
    proc = subprocess.run([binary, *workload.args], cwd=workload.directory, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    extended.validate(dict(exit_codes=[proc.returncode], stderr=proc.stderr, stderr_bytes=len(proc.stderr),
                           output=proc.stdout, stdout_bytes=len(proc.stdout)), workload.expected, workload.separator)
    if not profile.is_file() or not profile.stat().st_size:
        raise ValueError(f'{binary.name} produced no profile for {workload.name}')
    return profile


def train(binaries, profdata, output):
    """Generate one merged profile from this build, failing closed on incomplete training."""
    if output.exists():
        raise ValueError('expected a fresh profile path')
    allowed = os.sched_getaffinity(0)
    receipts = {name: Counter() for name in binaries}
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp)
        raw = root / 'raw'
        raw.mkdir()
        inputs = []
        try:
            for workload in workloads(root / 'corpus'):
                os.sched_setaffinity(0, sorted(allowed)[:workload.jobs])
                for name, binary in binaries.items():
                    if name == 'xff' and workload.name == 'archive-tar':
                        continue
                    inputs.append(run(binary, workload, raw / f'{len(inputs):03d}.profraw'))
                    receipts[name][workload.name] += 1
        finally:
            os.sched_setaffinity(0, allowed)
        if not all(receipts.values()):
            raise ValueError('incomplete release training')
        subprocess.run([profdata, 'merge', '--failure-mode', 'any', '-o', output, *inputs], check=True)
        subprocess.run([profdata, 'show', output], check=True)
    return dict(training_sha256=digest(Path(__file__)), profile_sha256=digest(output),
                llvm=subprocess.check_output([profdata, '--version'], text=True).strip(),
                instrumented={name: digest(binary) for name, binary in binaries.items()}, commands=receipts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lean', type=Path, required=True)
    parser.add_argument('--full', type=Path, required=True)
    parser.add_argument('--profdata', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    # Preserve argv[0] when a toolchain uses symlinks to a multicall executable.
    receipt = train(dict(xff=args.lean.absolute(), xff_full=args.full.absolute()),
                    args.profdata.absolute(), args.output.resolve())
    args.output.with_suffix('.json').write_text(json.dumps(receipt, sort_keys=True, indent=2) + '\n')
    print('Release training:', json.dumps(receipt, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
