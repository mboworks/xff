#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Freeze staged lean/full pairs and reuse the trusted first parent's pair."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

import benchmark_extended_build as build
import benchmark_extended_records as records
import benchmark_recovery_platforms as series

PROFILES = {platform: name for name, (platform, _, _) in records.RELEASES.items() if name != 'legacy'}
FILES = ('xff', 'xff_full', 'build.json', 'link-actions.json')


def local_profile(system, machine, date):
    """Use the native release available at this revision, including the ARM64 transition."""
    platform = {
        ('linux', 'x86_64'): 'linux',
        ('linux', 'aarch64'): 'linux_arm64',
        ('linux', 'arm64'): 'linux_arm64',
        ('macos', 'arm64'): 'macos',
    }.get((system, machine.lower()))
    if platform and series.has_release_pair(date) and series.available(platform, date):
        return PROFILES[platform]
    return None


def local_profiles(system, machine, revisions):
    return {rev['sha']: profile for rev in revisions
            if (profile := local_profile(system, machine, rev['date']))}


def native_profiles(revisions):
    system = 'macos' if sys.platform == 'darwin' else sys.platform
    return local_profiles(system, platform.machine(), revisions)


def isolated_bazel():
    # The release script calls bare bazel. Resolve it before adding our launcher
    # to PATH, and ignore setup-bazel's shared output base in the runner's home rc.
    bazel = shutil.which('bazel')
    if not bazel:
        raise ValueError('Bazel is required to build historical revisions')
    return [str(Path(bazel).resolve()), *build.STARTUP_FLAGS]


def freeze_local_full(checkout, directory, sha, profile, disk_cache, jobs, library_path=None):
    """Use one build procedure for standalone campaigns and local parent comparisons."""
    if not profile:
        return build.freeze_build(checkout, directory, sha, disk_cache, jobs, library_path)
    source = build.clean_source(checkout, sha)
    if not (directory / 'build.json').exists():
        directory.mkdir(parents=True, exist_ok=True)
        options = ['--disk_cache=' + str(disk_cache.resolve()), '--jobs=' + str(jobs)]
        if library_path:
            options.append('--action_env=LD_LIBRARY_PATH=' + str(library_path.resolve()))
        freeze(checkout, directory, source, profile, bazel=isolated_bazel(), options=options,
               script=checkout.resolve() / 'tools/build_release.sh')
    return verify(directory, source, profile)


def api(repository, endpoint):
    return subprocess.check_output(['gh', 'api', f'repos/{repository}/actions/{endpoint}'])


def retained(repository, sha, platform):
    """Only accept the same repository's main-push Benchmarks workflow for this SHA."""
    query = f'workflows/benchmarks.yml/runs?branch=main&event=push&head_sha={sha}'
    for run in json.loads(api(repository, query))['workflow_runs']:
        if (run['head_sha'] != sha or run['event'] != 'push' or run['head_branch'] != 'main'
                or run['path'] != '.github/workflows/benchmarks.yml'
                or run['repository']['full_name'] != repository):
            continue
        name = 'benchmark-extended-build-' + platform
        items = json.loads(api(repository, f"runs/{run['id']}/artifacts?name={name}"))['artifacts']
        for item in sorted(items, key=lambda a: a['id'], reverse=True):
            if item['expired'] or item['name'] != name:
                continue
            raw = api(repository, f"artifacts/{item['id']}/zip")
            records.require(item['digest'] == 'sha256:' + hashlib.sha256(raw).hexdigest(),
                            'retained pair archive digest mismatch')
            print(f"Reusing {sha} from run {run['id']}, artifact {item['id']}", flush=True)
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                return archive.read('benchmark-extended-build.tar')
    return None


def restore(raw, directory, sha):
    # The same artifact also contains *its* parent. Read only the requested
    # revision's regular files, never paths or links supplied by the archive.
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as archive:
        for filename in FILES:
            member = archive.getmember(f'./binaries/{sha}/{filename}')
            records.require(member.isfile(), 'invalid retained pair member')
            path = directory / filename
            with archive.extractfile(member) as source, path.open('xb') as dest:
                shutil.copyfileobj(source, dest)
            if filename in ('xff', 'xff_full'):
                path.chmod(0o755)


def verify(directory, source, profile):
    manifest = records.read(directory / 'build.json')
    records.require(manifest['source'] == source and manifest['profile'] == profile,
                    'retained pair source or profile mismatch')
    records.require(build.digest(directory / 'xff') == manifest['lean_sha256'], 'lean executable changed')
    records.build_proof(directory, dict(sha=source['revision'], binary_sha256=manifest['sha256'],
                                       build_sha256=build.digest(directory / 'build.json'),
                                       link_actions_sha256=manifest['links_sha256']))
    return manifest


def verify_trainer(checkout, profile, manifest):
    # An untrained pair is valid for older optimized revisions only. Check
    # the revision itself before accepting either a rebuild or a download.
    trainer = checkout / 'tools/release_pgo.py'
    expected = build.digest(trainer) if profile == 'optimized' and trainer.is_file() else None
    records.require(manifest.get('pgo', {}).get('training_sha256') == expected,
                    'training evidence does not match the release checkout')


def release_builder(repo, profile):
    # An older optimized parent must keep the release policy it shipped.
    # The shared builder still supports the pre-profile and ARM64 transitions.
    if profile == 'optimized':
        return repo.resolve() / 'tools/build_release.sh'
    return Path(__file__).resolve().with_name('build_release.sh')


def freeze(repo, directory, source, profile, *, bazel=None, options=(), script=None):
    # Local batches run the exact revision's script, including through Bazel
    # runfiles where this driver's directory has no release scripts.
    script = script or release_builder(repo, profile)
    with tempfile.TemporaryDirectory(dir=directory) as tmp, (directory / 'build.log').open('w') as log:
        evidence = Path(tmp)
        run = [str(script), profile, '0.0.0', tmp]
        if bazel:
            # Historical builders invoke bare bazel for both PGO passes and all
            # queries. Preserve the batch's RC isolation and cache on every call.
            launcher = evidence / 'bazel'
            launcher.write_text(f'#!/bin/sh\nexec {shlex.join(bazel)} "$@" {shlex.join(options)}\n')
            launcher.chmod(0o755)
            run = ['env', f'PATH={tmp}{os.pathsep}{os.environ["PATH"]}', *run]
        build.build_logged(run, repo, log)
        target, artifact, *command = (evidence / 'build.args').read_text().splitlines()
        if bazel:
            records.require(command[:2] == ['bazel', 'build'], 'unexpected release build command')
            command = [*bazel, *command[1:], *options]
        for name in ('xff', 'xff_full'):
            shutil.copy2(evidence / 'dist' / f'{name}-{target}', directory / name)
        shutil.copy2(evidence / 'link-actions.json', directory / 'link-actions.json')
        records.require(build.clean_source(repo, source['revision']) == source, 'source changed during release build')
        full = directory / 'xff_full'
        manifest = dict(
            source=source, profile=profile, target=target, command=command, artifact=artifact,
            sha256=build.digest(full), bytes=full.stat().st_size, lean_sha256=build.digest(directory / 'xff'),
            links_sha256=build.digest(directory / 'link-actions.json'),
            unstripped_sha256=build.digest(repo / artifact),
            configuration={name: build.digest(repo / name) for name in
                           ('.bazelrc', '.bazelversion', 'MODULE.bazel', 'MODULE.bazel.lock',
                            'bazelmod/llvm.MODULE.bazel') if (repo / name).is_file()})
        if (evidence / 'training.json').exists():
            manifest['pgo'] = records.read(evidence / 'training.json')
            manifest['configuration']['tools/release_pgo.py'] = build.digest(repo / 'tools/release_pgo.py')
        verify_trainer(repo, profile, manifest)
        build.write(directory / 'build.json', manifest)


def prepare(repo, parent, root, platform, repository, *, bazel=None):
    head, base = build.revision(repo), build.revision(parent)
    records.require(build.git(repo, 'rev-parse', 'HEAD^1') == base['sha'], 'expected the first parent')
    profiles = {}
    for checkout, selected, role in ((repo, head, 'head'), (parent, base, 'base')):
        sha = selected['sha']
        source = build.clean_source(checkout, sha)
        directory = root / 'binaries' / sha
        directory.mkdir(parents=True)
        profile = PROFILES[platform]
        # At the transition the only available Linux parent was generic glibc.
        # Keep its actual identity in the comparison, never as a portable observation.
        if role == 'base' and platform != 'macos' and not (checkout / 'tools/build_release.sh').is_file():
            profile = 'legacy'
        raw = None
        if repository and role == 'base' and (checkout / 'tools/benchmark_release_pair.py').is_file():
            try:
                raw = retained(repository, sha, platform)
            except subprocess.CalledProcessError:
                print('Parent download unavailable. Rebuilding from the clean checkout.', flush=True)
        if raw is None:
            freeze(checkout, directory, source, profile, bazel=bazel)
        else:
            restore(raw, directory, sha)
        manifest = verify(directory, source, profile)
        if raw is not None:
            verify_trainer(checkout, profile, manifest)
        profiles[role] = manifest['target']
        (root / (role + '-profile')).write_text(manifest['target'] + '\n')
        print(f"{role}: {sha} {manifest['target']} lean={manifest['lean_sha256']} full={manifest['sha256']}")
    build.write(root / 'revisions.json', [head, base])
    build.write(root / 'build-contract.json', dict(target='//xff/cli:xff_full', revisions=[head, base],
                                                   profiles=profiles, driver_sha256=build.digest(Path(__file__))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--parent', type=Path, required=True)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--platform', choices=PROFILES, required=True)
    args = parser.parse_args()
    prepare(Path.cwd(), args.parent.resolve(), args.root.resolve(), args.platform, args.repository)


if __name__ == '__main__':
    main()
