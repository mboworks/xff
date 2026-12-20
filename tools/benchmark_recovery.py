#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Find missing merged PR benchmarks and start bounded targeted CI backfills."""

import argparse
import base64
from datetime import date, datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

import benchmark_campaign as campaign
import benchmark_history
import benchmark_history_views
import benchmark_preview_ci
import benchmark_reconcile_ci as reconcile
import benchmark_recovery_platforms as series
import benchmark_viewer_coverage as viewer

PLATFORMS = tuple(series.RUNNERS)
SELECTIONS = {**{p: (p,) for p in PLATFORMS}, 'linux_native': ('linux', 'linux_arm64'),
              'both': series.ORIGINAL, 'all': PLATFORMS}


def report_available(api, run, artifact, platform):
    # Retrieval failures propagate: an API timeout is not evidence that costly
    # measurements must be repeated. Only received, invalid data is rejected.
    raw = api.request(f"actions/artifacts/{artifact['id']}/zip", raw=True)
    try:
        if len(raw) > 128 * 1024 * 1024:
            raise ValueError('benchmark report archive exceeds 128 MiB')
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entry = archive.getinfo(artifact['name'] + '.json')
            if entry.file_size > 128 * 1024 * 1024:
                raise ValueError('benchmark report exceeds 128 MiB')
            report = json.loads(archive.read(entry))
        if report.get('platform') != platform or report.get('head') != run['head_sha'] or not report.get('tool_comparisons'):
            raise ValueError('report lacks matching head/platform/viewer measurements')
        # Use the publisher's actual completeness, command and binary-identity
        # checks, writing only into a disposable local directory.
        with tempfile.TemporaryDirectory(prefix='xff-recovery-report-') as temporary:
            benchmark_history.retain(Path(temporary), report, run)
        return True
    except (ValueError, KeyError, zipfile.BadZipFile) as error:
        print(f"::warning::unpublishable run {run['id']} {platform}: {error}", file=sys.stderr, flush=True)
        return False


def catalog(api):
    metadata = api.request('contents/benchmarks/catalog.json?ref=coverage-pages')
    if not metadata.get('content') and metadata.get('sha'):
        metadata = api.request('git/blobs/' + metadata['sha'])
    if metadata.get('encoding') != 'base64' or not metadata.get('content'):
        raise ValueError('published benchmark catalog is unavailable')
    value = json.loads(base64.b64decode(metadata['content'], validate=False))
    if not isinstance(value, list):
        raise ValueError('invalid published benchmark catalog')
    return value


def extended_checkpoints(api, runs, wanted):
    """Use publication validation on retained reports before recommending another measurement."""
    since = (datetime.now(timezone.utc) - timedelta(days=30)).date().isoformat()
    historical = api.pages('actions/workflows/benchmark_extended_backfill.yml/runs?event=workflow_dispatch'
                           f'&branch=main&status=completed&created=%3E%3D{since}', 'workflow_runs')
    with tempfile.TemporaryDirectory(prefix='xff-recovery-extended-') as folder:
        root = Path(folder)
        for run in historical:
            for item in reconcile.artifacts(api, run, 'benchmark-extended-backfill-report-'):
                match = re.fullmatch(r'benchmark-extended-backfill-report-([a-z0-9_]+)-([0-9a-f]{40})-[1-9][0-9]*',
                                     item['name'])
                if match and (match[2], match[1]) in wanted:
                    reconcile.retain_extended_artifact(api, root, run, item, match[1])
        for run in runs:
            if (run.get('event') != 'push' or run.get('status') != 'completed'
                    or run['created_at'][:10] < since):
                continue
            names = {'benchmark-extended-report-' + platform for sha, platform in wanted if sha == run['head_sha']}
            if names:
                items = [item for item in reconcile.artifacts(api, run, 'benchmark-extended-report-')
                         if item['name'] in names]
                reconcile.retain_extended(api, root, run, items, strict_network=True,
                                          warn=lambda message: print(message, file=sys.stderr))
        checked = reconcile.benchmark_extended_campaign.checkpoints(root, reconcile.benchmark_extended_records)
        return {(sha, platform) for platform, sha in checked}


def inventory(api, since, number=None, *, platforms=PLATFORMS, snapshot=None, suite='core'):
    # An extended-only CI view is selectable even when the core report is missing.
    if snapshot is None:
        entries = benchmark_history_views.original_catalog(catalog(api))
    else:
        entries = [entry for entry, complete in viewer.read(platforms, **snapshot) if suite in complete]
    covered = set()
    for entry in entries:
        if entry.get('source') != 'merged' or entry.get('local') or entry.get('extended'):
            continue
        platform = entry.get('platform_name', '').split(' / ')[0].lower()
        sha = entry.get('commit', '')
        if platform in platforms and re.fullmatch(r'[0-9a-f]{40}', sha):
            covered.add((sha, platform))
    pulls = api.pages('pulls?state=closed&sort=updated&direction=desc')
    targets = {pull.get('merge_commit_sha'): pull['merged_at'] for pull in pulls
               if pull.get('merged_at') and pull['merged_at'][:10] >= since
               and pull.get('base', {}).get('ref') == 'main'
               and (number is None or pull['number'] == number)}
    wanted = {(sha, platform) for sha, merged in targets.items() for platform in platforms
              if series.available(platform, merged) and (sha, platform) not in covered}
    runs = api.pages('actions/workflows/benchmarks.yml/runs?branch=main', 'workflow_runs')
    by_commit = {}
    for run in runs:
        if run.get('event') == 'push':
            by_commit.setdefault(run['head_sha'], []).append(run)
    pending_backfills = set()
    if suite == 'extended':
        pending_backfills = extended_checkpoints(api, runs, wanted)
        campaigns = []
    else:
        campaigns = api.pages('actions/workflows/benchmark_backfill.yml/runs?branch=main&status=completed',
                              'workflow_runs')
    for run in campaigns:
        artifacts = api.pages(f"actions/runs/{run['id']}/artifacts", 'artifacts')
        available = {item['name']: item for item in artifacts if not item.get('expired')}
        plan = available.get('benchmark-backfill-plan')
        if not plan:
            continue
        raw = api.request(f"actions/artifacts/{plan['id']}/zip", raw=True)
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError('backfill plan artifact exceeds 16 MiB')
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entry = archive.getinfo('campaign.json')
            if entry.file_size > 16 * 1024 * 1024:
                raise ValueError('backfill plan exceeds 16 MiB')
            manifest = json.loads(archive.read(entry))
        jobs = manifest['jobs']
        for job in jobs:
            sha = job['revision']['sha']
            if (sha, job['platform']) not in wanted:
                continue
            item = available.get('benchmark-backfill-' + job['id'])
            if not item:
                continue
            raw = api.request(f"actions/artifacts/{item['id']}/zip", raw=True)
            if len(raw) > 128 * 1024 * 1024:
                raise ValueError('backfill artifact exceeds 128 MiB')
            try:
                with tempfile.TemporaryDirectory(prefix='xff-recovery-core-') as folder:
                    directory = Path(folder)
                    reconcile.extract(raw, directory)
                    status = json.loads((directory / 'status.json').read_bytes())
                    if set(status) != {sha} or status[sha]['status'] != 'complete':
                        continue
                    batch = json.loads((directory / 'batch.json').read_bytes())
                    campaign.validate_plan(manifest)
                    source = batch['contract']['collection']
                    if (manifest['source_head'] != run['head_sha'] or source['head_sha'] != run['head_sha']
                            or source['id'] != run['id'] or not 1 <= source['run_attempt'] <= run['run_attempt']):
                        continue
                    report = directory / 'reports' / sha / f"benchmark-report-{job['platform']}-{job['arch']}.json"
                    if list((directory / 'reports').glob('*/*.json')) != [report]:
                        continue
                    campaign.validate_report(json.loads(report.read_bytes()), batch, job, manifest)
                    pending_backfills.add((sha, job['platform']))
            except (KeyError, TypeError, ValueError, FileNotFoundError, zipfile.BadZipFile) as error:
                print(f"Rejected backfill {run['id']} {job['id']}: {error}", file=sys.stderr)
    rows = []
    for pull in pulls:
        if number is not None and pull['number'] != number:
            continue
        merged = pull.get('merged_at')
        sha = pull.get('merge_commit_sha')
        if not merged or merged[:10] < since or pull.get('base', {}).get('ref') != 'main':
            continue
        if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{40}', sha):
            raise ValueError(f"PR {pull['number']} has no valid merge commit")
        missing = [platform for platform in platforms if (sha, platform) in wanted]
        if not missing:
            continue
        source_runs = by_commit.get(sha, [])
        active = any(run['status'] != 'completed' for run in source_runs)
        available = {platform for platform in missing if (sha, platform) in pending_backfills}
        for run in source_runs if suite == 'core' else ():
            if run.get('status') != 'completed':
                continue
            artifacts = api.pages(f"actions/runs/{run['id']}/artifacts", 'artifacts')
            for artifact in artifacts:
                match = re.fullmatch(r'benchmark-report-([a-z0-9_]+)-[A-Za-z0-9_.-]+', artifact['name'])
                if (match and match.group(1) in missing and not artifact.get('expired')
                        and artifact['created_at'] >= run['run_started_at']
                        and report_available(api, run, artifact, match.group(1))):
                    available.add(match.group(1))
        state = ('measuring' if active else 'awaiting publication' if set(missing) <= available
                 else 'needs backfill')
        rows.append({'pr': pull['number'], 'commit': sha, 'merged_at': merged,
                     'missing': missing, 'available_artifacts': sorted(available), 'state': state})
    return sorted(rows, key=lambda row: (row['merged_at'], row['pr']), reverse=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', required=True, help='GitHub owner/repository')
    parser.add_argument('--since', default='2026-09-19', help='Inclusive merge date (YYYY-MM-DD)')
    parser.add_argument('--pr', type=int, help='Limit the inventory to one PR number')
    parser.add_argument('--platform', choices=tuple(SELECTIONS), default='all',
                        help='linux_native selects optimized x86-64 and ARM64 only')
    parser.add_argument('--suite', choices=('core', 'extended'), default='core',
                        help='Inspect one of the two grids in the merged 3D viewer')
    parser.add_argument('--root', type=Path, default=Path.home() / 'xff-benchmarks',
                        help='local storage for verified database downloads')
    parser.add_argument('--history-root', type=Path, help='inspect saved viewer databases against live GitHub metadata')
    parser.add_argument('--manifest-url', help='HTTPS location of the deployed database manifest')
    parser.add_argument('--dispatch-next', action='store_true',
                        help='Start a bounded backfill after checking for an active campaign')
    parser.add_argument('--batch-size', type=int, default=4, help='Maximum PRs per campaign (1 through 8)')
    args = parser.parse_args()
    date.fromisoformat(args.since)
    if not 1 <= args.batch_size <= 8:
        parser.error('--batch-size must be between 1 and 8')
    api = benchmark_preview_ci.GitHub(args.repository)
    if args.history_root and args.dispatch_next:
        parser.error('a saved snapshot is for inspection only')
    if args.suite == 'extended' and args.dispatch_next and (args.pr or args.since != '2026-09-19'):
        parser.error('extended campaigns select the newest available gaps across the full retained history')
    url = args.manifest_url
    if not url and args.repository == 'mboworks/xff':
        url = 'https://mboworks.github.io/xff/benchmarks/database-manifest.json'
    snapshot = dict(history=args.history_root, url=url, cache=args.root / 'production')
    if not url and not args.history_root:
        if args.suite == 'extended':
            parser.error('specify --manifest-url for another repository')
        snapshot = None
    rows = inventory(api, args.since, args.pr, platforms=SELECTIONS[args.platform], snapshot=snapshot,
                     suite=args.suite)
    print(json.dumps({'since': args.since, 'suite': args.suite, 'platforms': SELECTIONS[args.platform],
                      'missing': rows}, indent=2), flush=True)
    if not args.dispatch_next:
        return
    if args.suite == 'extended':
        if not any(row['state'] == 'needs backfill' for row in rows):
            print('No extended gaps to check.')
            return
        runs = api.pages('actions/workflows/benchmark_extended_backfill.yml/runs?branch=main', 'workflow_runs')
        if any(run['status'] != 'completed' for run in runs):
            raise ValueError('an extended campaign is already active or queued')
        subprocess.run(['gh', 'workflow', 'run', 'benchmark_extended_backfill.yml', '--repo', api.repository,
                        '--ref', 'main', '-f', 'platform=' + args.platform, '-f', f'batch_size={args.batch_size}'],
                       check=True)
        return
    candidates = [row for row in rows if row['state'] == 'needs backfill']
    if not candidates:
        print('No PR requires backfill.', flush=True)
        return
    campaigns = api.pages('actions/workflows/benchmark_backfill.yml/runs?branch=main', 'workflow_runs')
    if any(run['status'] != 'completed' for run in campaigns):
        raise ValueError('a backfill campaign is already active or queued; retry after it finishes')
    # A cross-product of different missing-platform sets would repeat successful
    # configurations. Recover the newest gap and batch only identical requests.
    def requested(row):
        return tuple(platform for platform in PLATFORMS if platform in row['missing']
                     and platform not in row.get('available_artifacts', []))

    platforms = requested(candidates[0])
    if not platforms:
        raise ValueError('backfill candidate has no unavailable platform')
    selected = [row for row in candidates if requested(row) == platforms][:args.batch_size]
    # The deployed workflow must support the revisions input added by PR #1147.
    subprocess.run(['gh', 'workflow', 'run', 'benchmark_backfill.yml', '--repo', api.repository,
                    '--ref', 'main', '-f', 'revisions=' + ','.join(row['commit'] for row in selected),
                    '-f', 'platforms=' + ','.join(platforms)], check=True)
    print('Dispatched ' + ', '.join(platforms) + ' for '
          + ', '.join(f"PR #{row['pr']}" for row in selected) + '.', flush=True)


if __name__ == '__main__':
    main()
