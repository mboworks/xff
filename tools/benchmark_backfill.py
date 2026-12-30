#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Build and measure historical revisions sequentially in one reproducible host series."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial
import hashlib
import html
import json

import benchmark_records
import benchmark_recovery_platforms as series
import benchmark_release_pair as pair
import benchmark_offline_store as offline
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

import benchmark_compare as compare
import benchmark_fixture
import benchmark_layouts
import benchmark_matrix
import benchmark_provenance
import benchmark_shards
import process_resources


def now():
    return datetime.now(timezone.utc).isoformat()


def log_progress(message, index, total):
    """Keep the local wall clock and revision position on every progress line."""
    print(f'{datetime.now():%Y%m%d %H%M%S} {index}/{total} {message}', file=sys.stderr, flush=True)


def write_json(path, value):
    # Build proof sidecars remain beside retained executables for independent verification.
    if not (path.name == 'build.json' and path.parent.parent.name == 'binaries'):
        offline.write(path, value)
        return
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def git(repo, *arguments):
    return subprocess.check_output(['git', '-C', str(repo), *arguments], text=True).strip()


def host_platform():
    if sys.platform not in ('darwin', 'linux'):
        raise ValueError('backfill supports macOS and Linux')
    return 'macos' if sys.platform == 'darwin' else 'linux'


def physical_cpus(allowed, topology=Path('/sys/devices/system/cpu')):
    """Choose one allowed hardware thread from each physical package/core pair."""
    selected = {}
    for cpu in sorted(allowed):
        folder = topology / f'cpu{cpu}' / 'topology'
        try:
            package = int((folder / 'physical_package_id').read_text())
            core = int((folder / 'core_id').read_text())
        except (OSError, ValueError) as error:
            raise ValueError(f'cannot identify physical core for CPU {cpu}: {error}') from error
        if package < 0 or core < 0:
            raise ValueError(f'unknown physical topology for CPU {cpu}')
        selected.setdefault((package, core), cpu)
    return sorted(selected.values())


def allocation_policy(args, cpus):
    system = host_platform()
    required = system == 'linux' or args.require_cpu_affinity
    ids = compare.cpu_allocation(max(cpus), required)
    if args.purpose == 'ci-replacement':
        if os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
            raise ValueError('CI replacement must run on a GitHub-hosted runner; local runs add separate series')
        expected = [1, 3]
        if cpus != expected:
            raise ValueError(f'{system} CI replacement requires allocations {expected}')
        if system == 'linux' and not args.require_memory:
            raise ValueError('Linux CI replacement requires verified memory-backed fixtures')
    elif system == 'linux':
        ids = physical_cpus(os.sched_getaffinity(0))
        if len(ids) < max(cpus):
            raise ValueError(f'requested {max(cpus)} physical cores, only {len(ids)} available')
        ids = ids[:max(cpus)]
    kind = ('physical-cores' if args.purpose == 'local-addition' else 'logical-cpus') if ids is not None else 'workers'
    return {'kind': kind, 'cpu_ids': ids, 'required': required}


@contextmanager
def pinned_cpus(ids):
    if ids is None:
        yield
        return
    original = os.sched_getaffinity(0)
    try:
        process_resources.bind_measurement_cpus(len(ids), ids)
        yield
    finally:
        os.sched_setaffinity(0, original)


def revisions(repo, references, history_root=None, history_platform='macos'):
    references = list(references)
    if history_root:
        for path in benchmark_records.run_paths(history_root):
            record = benchmark_records.read(path)
            if record.get('tool_comparisons') and benchmark_records.platform_key(record) == history_platform:
                references.append(record['head'])
    if not references:
        raise ValueError('select revisions with --revision, --revisions-file or --history-root')
    selected = {}
    for reference in references:
        sha = git(repo, 'rev-parse', '--verify', '--end-of-options', reference + '^{commit}')
        if not re.fullmatch('[0-9a-f]{40}', sha):
            raise ValueError('expected a full commit SHA')
        date = git(repo, 'show', '-s', '--format=%cI', sha)
        selected[sha] = {'sha': sha, 'date': date, 'subject': git(repo, 'show', '-s', '--format=%s', sha)}
    return sorted(selected.values(), key=lambda entry: (datetime.fromisoformat(entry['date']), entry['sha']))


def environment(resource_launcher=None):
    tools = {name: compare.tool_info(name, shutil.which(name)) for name in ('find', 'rg', 'fzf')}
    if any(tool['status'] != 'available' for tool in tools.values()):
        raise ValueError('backfill requires find, rg and fzf')
    return {
        'host_id': hashlib.sha256(platform.node().encode()).hexdigest(),
        'platform': platform.platform(), 'machine': platform.machine(), 'cpu_count': os.cpu_count(),
        'allowed_cpus': sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None,
        'python': sys.version, 'tools': tools,
        'resource_launcher': process_resources.launcher_identity(resource_launcher),
    }


def driver_identity():
    result = {Path(module.__file__).name: compare.digest(module.__file__)
            for module in (sys.modules[__name__], compare, benchmark_fixture, benchmark_layouts,
                           benchmark_matrix, benchmark_shards, benchmark_provenance, process_resources, offline,
                           series, pair, pair.build, pair.records)}
    source = Path(process_resources.__file__).with_name('process_resources_native.cc')
    result[source.name] = compare.digest(source)
    return result


def check_environment(expected):
    launcher = expected.get('resource_launcher', {}).get('path')
    difference = benchmark_shards.identity_difference(expected, environment(launcher))
    if difference:
        raise ValueError('backfill environment changed: ' + difference)


def make_contract(args, *, campaign=None, collection=None):
    platform_name = getattr(args, 'campaign_platform', None)
    if platform_name is not None:
        if (not campaign or args.purpose != 'ci-replacement' or platform_name not in series.RUNNERS
                or args.series != 'github-ci-' + platform_name):
            raise ValueError('invalid historical release series')
    elif not re.fullmatch('[a-z0-9][a-z0-9-]*', args.series):
        raise ValueError('series must contain lowercase letters, digits and hyphens')
    counts = args.files or [*compare.DEFAULT_FILE_COUNTS, 20000, 50000, 100000]
    system = platform_name or host_platform()
    cpus = args.cpus
    if cpus is None:
        if args.purpose == 'local-addition':
            raise ValueError('local collection requires an explicit --cpus grid')
        cpus = [1, 3]
    if len(set(counts)) != len(counts) or min(counts) < 1 or len(set(cpus)) != len(cpus) or min(cpus) < 1:
        raise ValueError('file and CPU counts must be unique and positive')
    if getattr(args, 'layouts', None) and counts != sorted(counts):
        raise ValueError('prepared-layout file counts must be increasing')
    if getattr(args, 'layouts', None) not in (None, [], ['broad/v2', 'deep/v2']):
        raise ValueError('local prepared layouts must be broad/v2 and deep/v2 together')
    if args.depth < 1 or not 1 <= args.keep <= args.repetitions:
        raise ValueError('positive depth and 1 <= keep <= repetitions required')
    if getattr(args, 'command_timeout', 60) <= 0:
        raise ValueError('comparison command timeout must be positive')
    allocation = allocation_policy(args, cpus)
    repo = args.repo.resolve(strict=True)
    references = list(args.revision)
    if args.revisions_file:
        references.extend(args.revisions_file.read_text().split())
    selected = revisions(repo, references, args.history_root, args.history_platform or system)
    bazel = shutil.which('bazel')
    if bazel is None:
        raise ValueError('Bazel is required to build historical revisions')
    library_path = getattr(args, 'build_library_path', None)
    if library_path is not None:
        library_path = library_path.resolve(strict=True)
        if not library_path.is_dir():
            raise ValueError('build library path is not a directory: ' + str(library_path))
    contract = {
        'schema': 1, 'series': args.series, 'revisions': selected,
        'platform': system, 'purpose': args.purpose, 'allocation': allocation,
        'replacement_target': f'github-ci-{system}' if args.purpose == 'ci-replacement' else None,
        'environment': environment(getattr(args, 'resource_launcher', None)), 'driver': driver_identity(),
        'files': counts, 'cpus': cpus, 'depth': args.depth,
        'repetitions': args.repetitions, 'retained': args.keep,
        'command_timeout_seconds': getattr(args, 'command_timeout', 60),
        'require_cpu_affinity': allocation['required'],
        'storage': compare.fixture_storage(args.fixture_parent, args.require_memory),
        'build': {'config': 'clang_release', 'bazel': str(Path(bazel).resolve()),
                  'startup_flags': ['--nosystem_rc', '--nohome_rc'],
                  'version': subprocess.check_output([bazel, '--version'], text=True).strip(),
                  'library_path': str(library_path) if library_path else None},
    }
    if getattr(args, 'layouts', None):
        contract['layouts'] = list(args.layouts)
    if args.purpose == 'local-addition':
        # A single batch can span both sides of the release migration. Freeze
        # the choice up front so resuming it cannot silently change binaries.
        profiles = pair.local_profiles(system, contract['environment']['machine'], selected)
        if len(profiles) == len(selected) and len(set(profiles.values())) == 1:
            profile = next(iter(profiles.values()))
            contract['build'].update(profile=profile, config=pair.records.RELEASES[profile][1])
        elif profiles:
            contract['build']['profiles'] = profiles
    if campaign is not None:
        contract.update(campaign=campaign, collection=collection)
        if platform_name and series.has_release_pair(selected[0]['date']):
            profile = pair.PROFILES[system]
            contract['build'].update(profile=profile, config=pair.records.RELEASES[profile][1])
    if getattr(args, 'machine_id', None):
        contract['machine_id'] = args.machine_id
    if getattr(args, 'source_dataset', None):
        contract['source_dataset'] = args.source_dataset
    return contract


def prepare(args, *, campaign=None, collection=None):
    contract = make_contract(args, campaign=campaign, collection=collection)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / 'batch.json'
    if offline.exists(path):
        batch = offline.read(path)
        difference = benchmark_shards.identity_difference(batch['contract'], contract)
        if difference:
            raise ValueError('cannot resume incompatible batch: ' + difference)
        return batch
    if any(args.output.iterdir()):
        raise ValueError('new batch requires an empty output directory')
    if contract['purpose'] == 'local-addition' and offline.location(path) is None:
        offline.initialize(args.output)
    batch = {'created_at': now(), 'contract': contract,
             'identity': hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest()}
    write_json(path, batch)
    return batch


def verify_binary(binary, saved, sha):
    """Bind the executable about to run to the revision's saved build identity."""
    if saved.get('revision') != sha or saved['sha256'] != compare.digest(binary):
        raise ValueError('saved benchmark binary changed: ' + sha)


def release_profile(contract, sha):
    settings = contract.get('build', {})
    return settings.get('profiles', {}).get(sha, settings.get('profile'))


def expected_profile(contract, revision):
    if contract.get('purpose') == 'local-addition':
        return pair.local_profile(contract['platform'], contract['environment']['machine'], revision['date'])
    return pair.PROFILES[contract['platform']]


def checkout_revision(repo, checkout, sha, *, hosted):
    """Keep access to the driver's remote when CI checks out a missing historical blob."""
    if not checkout.exists():
        if hosted:
            # A shared clone borrows objects already present, but cannot fetch
            # the missing blobs of the driver's partial clone.
            subprocess.run(['git', '-C', str(repo), 'worktree', 'add', '--detach', str(checkout), sha], check=True)
            return
        subprocess.run(['git', 'clone', '--shared', '--no-checkout', str(repo), str(checkout)], check=True)
    subprocess.run(['git', '-C', str(checkout), 'checkout', '--detach', sha], check=True)


def checkout_identity(checkout, sha):
    """Reject a wrong revision, changed sources or an unrecorded workspace RC."""
    if git(checkout, 'rev-parse', 'HEAD') != sha:
        raise ValueError('benchmark checkout does not match revision: ' + sha)
    if git(checkout, 'status', '--porcelain', '--untracked-files=normal'):
        raise ValueError('benchmark checkout has changed sources: ' + sha)
    for name in ('.bazelrc.user', '.bazelrc.user.end'):
        if (checkout / name).exists():
            raise ValueError(f'benchmark checkout has an unrecorded {name}: {sha}')
    return {'revision': sha, 'tree': git(checkout, 'rev-parse', 'HEAD^{tree}'), 'clean': True}


def retained_identity(binary, record, reference):
    with binary.open('rb') as executable:
        return benchmark_provenance.verify_retention(record, executable, reference)


def build_logged(command, checkout, log):
    """Show native build progress while retaining the complete diagnostic log."""
    with subprocess.Popen(command, cwd=checkout, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, bufsize=1) as process:
        for line in process.stdout:
            log.write(line)
            log.flush()
            print(line, end='', file=sys.stderr, flush=True)
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, command)


def build(repo, output, revision, contract, disk_cache):
    folder = output / 'binaries' / revision['sha']
    folder.mkdir(parents=True, exist_ok=True)
    binary, identity = folder / 'xff', folder / 'build.json'
    profile = release_profile(contract, revision['sha'])
    if profile and profile != expected_profile(contract, revision):
        raise ValueError('incorrect historical release profile')
    if identity.exists():
        saved = json.loads(identity.read_text())
        if saved.get('profile') != profile:
            raise ValueError('saved benchmark release profile changed: ' + revision['sha'])
        verify_binary(binary, saved, revision['sha'])
        if profile:
            manifest = pair.verify(folder / 'release', saved['source'], profile)
            if saved['sha256'] != manifest['lean_sha256']:
                raise ValueError('saved binary does not match the staged release')
        return binary, saved
    checkout = output / 'checkout'
    checkout_revision(repo, checkout, revision['sha'], hosted=contract.get('purpose') == 'ci-replacement')
    source = checkout_identity(checkout, revision['sha'])
    options = []
    if disk_cache:
        options.append('--disk_cache=' + str(disk_cache.resolve()))
    if contract['build'].get('library_path'):
        options.append('--action_env=LD_LIBRARY_PATH=' + contract['build']['library_path'])
    bazel = [contract['build']['bazel'], *contract['build'].get('startup_flags', [])]
    if profile:
        # Use exactly the stripped lean executable staged by continuous CI.
        # Its sibling's full binary and LTO proof remain independently verified.
        release = folder / 'release'
        release.mkdir(exist_ok=True)
        try:
            # Both collectors must honor the frozen startup flags. CI's release
            # builder supplies its own cache options and handles legacy profiles.
            local = contract.get('purpose') == 'local-addition'
            pair.freeze(checkout, release, source, profile, bazel=bazel, options=options if local else (),
                        script=checkout.resolve() / 'tools/build_release.sh' if local else None)
        finally:
            if (release / 'build.log').exists():
                (release / 'build.log').replace(folder / 'build.log')
        manifest = pair.verify(release, source, profile)
        shutil.copy2(release / 'xff', binary)
        # The pair manifest's bytes, unstripped hash and link evidence describe
        # xff_full. Keep those separate from the lean executable's own identity.
        saved = dict(revision=revision['sha'], source=source, profile=profile, target=manifest['target'],
                     command=manifest['command'], configuration=manifest['configuration'], artifact='xff',
                     bytes=binary.stat().st_size, sha256=manifest['lean_sha256'],
                     lean_sha256=manifest['lean_sha256'], full_sha256=manifest['sha256'])
        verify_binary(binary, saved, revision['sha'])
        write_json(identity, saved)
        return binary, saved
    options.insert(0, '--config=clang_release')
    command = [*bazel, 'build', *options, '//xff/cli:xff']
    with (folder / 'build.log').open('w') as log:
        build_logged(command, checkout, log)
        query = [*bazel, 'cquery', *options, '//xff/cli:xff', '--output=starlark',
                 '--starlark:expr=target.files_to_run.executable.path']
        artifact = subprocess.check_output(query, cwd=checkout, stderr=log, text=True).strip()
    if not artifact or len(artifact.splitlines()) != 1:
        raise ValueError('Bazel did not identify one benchmark executable: ' + revision['sha'])
    checkout_identity(checkout, revision['sha'])
    # Use this revision's Bazel/toolchain configuration, then copy its executable out before checkout changes.
    executable = checkout / artifact
    original_hash = compare.digest(executable)
    shutil.copy2(executable, binary)
    saved = {'sha256': original_hash, 'revision': revision['sha'], 'command': command,
             'source': source, 'artifact': artifact,
             'configuration': {name: compare.digest(checkout / name) for name in
                               ('.bazelrc', '.bazelversion', 'MODULE.bazel', 'MODULE.bazel.lock', 'bazelmod/llvm.MODULE.bazel')
                               if (checkout / name).is_file()}}
    verify_binary(binary, saved, revision['sha'])
    write_json(identity, saved)
    return binary, saved


def render_index(output, batch, status):
    rows = []
    stored = offline.location(output / 'batch.json')
    for revision in batch['contract']['revisions']:
        sha = revision['sha']
        state = status.get(sha, {'status': 'pending'})
        label = html.escape(sha[:10] + ' ' + revision['subject'])
        if state['status'] == 'complete' and stored is None:
            label = f'<a href="{html.escape(state["report"])}">{label}</a>'
        diagnostic = html.escape(state.get('error', ''))
        if state.get('log'):
            diagnostic += f' (<a href="{html.escape(state["log"])}">build log</a>)'
        rows.append(f'<tr><td>{label}</td><td>{html.escape(state["status"])}</td>'
                    f'<td>{diagnostic}</td></tr>')
    title = 'XFF benchmark backfill: ' + html.escape(batch['contract']['series'])
    database_link = html.escape(os.path.relpath(stored[0], output), quote=True) if stored is not None else ''
    storage_links = ('<a href="' + database_link + '">Measurement database</a>'
                     if stored is not None else
                     '<a href="batch.json">Frozen measurement contract</a> | '
                     '<a href="status.json">Batch status</a>')
    (output / 'index.html').write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>' + title + '</title>'
        '<style>body{font:16px system-ui;margin:2rem}td,th{padding:.4rem;text-align:left}</style>'
        '<h1>' + title + '</h1><p>' + storage_links + '</p><p>' +
        ('CI replacement for ' + html.escape(batch['contract']['replacement_target'])
         if batch['contract']['purpose'] == 'ci-replacement' else 'Additional local series') +
        '. Raw observations are retained; '
        'no cross-host or cross-allocation normalization is applied.</p>'
        '<table><tr><th>Revision</th><th>Status</th><th>Diagnostic</th></tr>' + ''.join(rows) + '</table>')


def build_failure(output, sha, error):
    log = output / 'binaries' / sha / 'build.log'
    diagnostic = str(error)
    if log.is_file():
        errors = [line.strip() for line in log.read_text(errors='replace').splitlines()
                  if 'error:' in line.lower()]
        if errors:
            diagnostic = '\n'.join(dict.fromkeys(errors[-4:]))
    return {'status': 'build-failed', 'error': diagnostic,
            'log': log.relative_to(output).as_posix()}


def build_revisions(args, batch, revisions_to_run, status):
    contract, output = batch['contract'], args.output
    total = len(revisions_to_run)
    status_path = output / 'status.json'
    for index, revision in enumerate(revisions_to_run, 1):
        sha = revision['sha']
        check_environment(contract['environment'])
        reused = (output / 'binaries' / sha / 'build.json').exists()
        log_progress(f'{"Reuse saved build" if reused else "Build"}: {sha}; '
                     f'log: {output / "binaries" / sha / "build.log"}', index, total)
        try:
            binary, identity = build(args.repo.resolve(), output, revision, contract, args.disk_cache)
            log_progress(f'Build verified: {sha}; binary: {binary}; SHA-256: {identity["sha256"]}', index, total)
        except subprocess.CalledProcessError as error:
            status[sha] = build_failure(output, sha, error)
            log_progress(f'Build failed: {sha}: {status[sha]["error"]}; log: {status[sha]["log"]}', index, total)
            write_json(status_path, status)
            render_index(output, batch, status)
            continue
        yield index, revision, binary, identity


def run(args, batch):
    contract, output = batch['contract'], args.output
    selected = getattr(args, 'pending', None)
    by_sha = {revision['sha']: revision for revision in contract['revisions']}
    revisions_to_run = contract['revisions'] if selected is None else [by_sha[sha] for sha in selected]
    total = len(revisions_to_run)
    status_path = output / 'status.json'
    status = offline.read(status_path) if offline.exists(status_path) else {}
    builds = build_revisions(args, batch, revisions_to_run, status)
    # Automatic backfill checkpoints the newest revision before building the next.
    # Explicit batches keep their frozen build phase separate from measurement.
    for index, revision, binary, build_record in (list(builds) if selected is None else builds):
        sha = revision['sha']
        check_environment(contract['environment'])
        verify_binary(binary, build_record, sha)
        folder = output / 'reports' / sha
        folder.mkdir(parents=True, exist_ok=True)
        basename = 'benchmark-report-' + contract['platform'] + '-' + platform.machine().lower()
        path = folder / (basename + '.json')
        reused = offline.exists(path)
        if reused:
            record = benchmark_records.read(path)
            if (record['batch'] != batch['identity'] or record['head'] != sha
                    or record['tool_comparisons']['tools']['xff']['sha256'] != build_record['sha256']):
                raise ValueError('saved report does not match batch/binary: ' + sha)
            compare.render_document(record['tool_comparisons'])  # Validate retained observations before reuse.
            log_progress(f'Reuse completed report: {sha}', index, total)
        else:
            log_progress(f'Measure: {sha}; binary: {binary}; SHA-256: {build_record["sha256"]}', index, total)
            progress = compare.MeasurementProgress(write=partial(log_progress, index=index, total=total))
            started = now()
            try:
                with pinned_cpus(contract['allocation']['cpu_ids']):
                    report = compare.collect_scales(
                        binary, contract['files'], depth=contract['depth'], repetitions=contract['repetitions'],
                        keep=contract['retained'], cpu_counts=contract['cpus'], require_tools=True,
                        fixture_parent=contract['storage']['parent'], require_memory=contract['storage']['memory_required'],
                        require_cpu_affinity=contract['require_cpu_affinity'], progress=progress,
                        layouts=contract.get('layouts') or None,
                        command_timeout=contract.get('command_timeout_seconds', 60),
                        resource_launcher=contract['environment'].get('resource_launcher', {}).get('path'))
                check_environment(contract['environment'])
                if report['tools']['xff']['sha256'] != build_record['sha256']:
                    raise ValueError('measured binary does not match build: ' + sha)
                verify_binary(binary, build_record, sha)
                report['contract'].update(runner_class=contract['series'], batch=batch['identity'],
                                          build_identity=json.dumps(build_record['configuration'], sort_keys=True))
                if 'profile' in build_record:
                    report['contract']['release_profile'] = build_record['target']
                record = {'schema': 1, 'kind': 'backfill', 'head': sha, 'series': contract['series'],
                          'batch': batch['identity'], 'revision': revision, 'build': build_record,
                          'platform': contract['platform'], 'purpose': contract['purpose'],
                          'replacement_target': contract['replacement_target'], 'allocation': contract['allocation'],
                          'started_at': started, 'completed_at': now(), 'tool_comparisons': report}
                record['binary_verification'] = retained_identity(record=record, binary=binary,
                                                                 reference='binaries/' + sha + '/xff')
            except (ValueError, subprocess.SubprocessError) as error:
                check_environment(contract['environment'])  # Host/tool drift stops the whole series.
                log_progress(f'Measurement failed: {sha}: {error}', index, total)
                status[sha] = {'status': 'measurement-failed', 'error': str(error)}
                write_json(status_path, status)
                render_index(output, batch, status)
                continue
        page = path.with_suffix('.html')
        status[sha] = {'status': 'complete', 'report': page.relative_to(output).as_posix()}
        if offline.location(path) is not None:
            if reused:
                write_json(status_path, status)
            else:
                offline.complete(path, record, status_path, status)
        else:
            if not reused:
                write_json(path, record)
            page.write_text(compare.render_document(record['tool_comparisons']))
            write_json(status_path, status)
        render_index(output, batch, status)
        stored = offline.location(path)
        saved = f'{stored[0]} [{stored[1]}]' if stored is not None else str(page)
        log_progress(f'Complete: {saved}', index, total)
    failures = [item['sha'] for item in revisions_to_run
                if status.get(item['sha'], {}).get('status') != 'complete']
    if failures:
        log_progress(f'{len(failures)} revisions incomplete; repeat the identical backfill command to retry them',
                     total, total)
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(os.environ.get('BUILD_WORKSPACE_DIRECTORY', Path.cwd())))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--series', required=True, help='Stable host-series label, e.g. macos-m5-pro or linux-zen5')
    parser.add_argument('--purpose', choices=('local-addition', 'ci-replacement'), default='local-addition',
                        help='Local runs add a machine series; hosted backfills replace their CI history')
    parser.add_argument('--revision', action='append', default=[])
    parser.add_argument('--revisions-file', type=Path, help='Whitespace-separated Git references; resolved and frozen to commits')
    parser.add_argument('--history-root', type=Path, help='Select retained comparison commits below this benchmark directory')
    parser.add_argument('--history-platform', choices=('macos', 'linux'), help='Historical selection; defaults to this host platform')
    parser.add_argument('--files', action='append', type=int)
    parser.add_argument('--cpus', action='append', type=int,
                        help='Explicit local grid; CI requires 1/3 on both platforms; local Linux pins distinct physical cores')
    parser.add_argument('--depth', type=int, default=40)
    parser.add_argument('--layout-revision', choices=('legacy', 'v2'), default='v2',
                        help='local generated layouts; hosted CI remains legacy')
    parser.add_argument('--repetitions', type=int, default=9)
    parser.add_argument('--keep', type=int, default=7)
    parser.add_argument('--command-timeout', type=int, default=60, help='Maximum seconds per comparison command')
    parser.add_argument('--require-cpu-affinity', action='store_true')
    parser.add_argument('--fixture-parent', type=Path)
    parser.add_argument('--require-memory', action='store_true')
    parser.add_argument('--disk-cache', type=Path)
    parser.add_argument('--build-library-path', type=Path,
                        help='runtime libraries for historical build tools; passed to Bazel build actions')
    parser.add_argument('--resource-launcher', type=Path,
                        help='Explicit prebuilt native accounting binary for direct script use')
    parser.add_argument('--run', action='store_true', help='Build and measure; otherwise only write/validate the batch plan')
    args = parser.parse_args()
    args.layouts = ([] if args.purpose == 'ci-replacement' or args.layout_revision == 'legacy'
                    else ['broad/v2', 'deep/v2'])
    args.output = args.output.resolve()
    try:
        batch = prepare(args)
        total = len(batch['contract']['revisions'])
        log_progress(f'{total} revisions; allocations {batch["contract"]["cpus"]}; '
                     f'batch {batch["identity"]}; output {args.output}', 0, total)
        return run(args, batch) if args.run else 0
    except (ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    raise SystemExit(main())
