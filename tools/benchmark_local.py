#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Import completed observations from a local batch without replacing CI data."""

import argparse
import hashlib
from datetime import datetime
import json
from pathlib import Path
import re

import benchmark_campaign as campaign
import benchmark_records
import benchmark_offline_store as offline
import benchmark_database_storage as storage


def retain(root, directory):
    batch = offline.read(directory / 'batch.json')
    status = offline.read(directory / 'status.json')
    contract = batch['contract']
    require = campaign.require
    require(batch['identity'] == campaign.identity(contract), 'batch identity changed')
    require(contract['schema'] == 1 and contract['purpose'] == 'local-addition'
            and contract['replacement_target'] is None, 'expected an additional local series')
    require(re.fullmatch('[a-z0-9][a-z0-9-]*', contract['series'])
            and not contract['series'].startswith('github-ci-'), 'invalid local series name')
    require(contract['platform'] in ('linux', 'macos'), 'unsupported local platform')
    for key in ('files', 'cpus'):
        values = contract[key]
        require(values and all(type(value) is int and value > 0 for value in values)
                and len(values) == len(set(values)), 'invalid ' + key + ' grid')
    require(contract['depth'] > 0 and 1 <= contract['retained'] <= contract['repetitions'], 'invalid sample contract')
    require(contract['driver'], 'missing measurement driver identity')
    revisions = contract['revisions']
    shas = [revision['sha'] for revision in revisions]
    require(shas and len(shas) == len(set(shas)), 'invalid revision set')
    # Collection records status only after an attempt; unattempted revisions have no entry.
    require(set(status).issubset(shas), 'status contains revision outside batch contract')
    arch = contract['environment']['machine'].lower()
    require(re.fullmatch('[a-z0-9_]+', arch), 'invalid machine architecture')
    complete = {sha for sha, state in status.items() if state.get('status') == 'complete'}
    require(complete, 'local batch has no completed observations')
    expected_paths = {directory / 'reports' / sha / f"benchmark-report-{contract['platform']}-{arch}.json"
                      for sha in complete}
    require(set(offline.glob(directory, 'reports/*/*.json')) == expected_paths, 'unexpected report set')
    tools = {'xff': {'path': 'xff'}, 'find': {}, 'rg': {}, 'fzf': {}}
    tasks = {name: sorted(participants) for name, _, participants in
             campaign.compare.scenarios(Path('.'), [], tools)}
    payloads = {'batch.json': batch, 'status.json': status}
    for revision in revisions:
        sha = revision['sha']
        require(re.fullmatch('[0-9a-f]{40}', sha), 'invalid revision')
        require(datetime.fromisoformat(revision['date']).tzinfo is not None, 'revision date needs a timezone')
        if sha not in complete:
            continue
        path = directory / 'reports' / sha / f"benchmark-report-{contract['platform']}-{arch}.json"
        record = offline.read(path)
        require('source' not in record, 'local observations cannot claim CI workflow provenance')
        started, completed = (datetime.fromisoformat(record[key]) for key in ('started_at', 'completed_at'))
        require(started.tzinfo is not None and completed.tzinfo is not None and completed >= started,
                'invalid measurement timestamps')
        campaign.validate_measurements(record, batch, revision, tasks)
        payloads[sha + '/report.json'] = record
    destination = root / 'local' / contract['series'] / batch['identity']
    storage.expand(root, (destination.relative_to(root).as_posix() + '/',))
    if destination.exists():
        saved_batch = destination / 'batch.json'
        require(benchmark_records.exists(saved_batch) and benchmark_records.read(saved_batch) == batch,
                'existing local batch cannot change')
        saved_status = benchmark_records.read(destination / 'status.json')
        for name, value in payloads.items():
            if name in ('batch.json', 'status.json'):
                continue
            saved = destination / name
            if benchmark_records.exists(saved):
                require(benchmark_records.read(saved) == value, 'existing local batch cannot change')
        already_complete = {sha for sha, state in saved_status.items() if state.get('status') == 'complete'}
        if complete <= already_complete:
            return destination
        # A previous partial upload may already be in the aggregate or in
        # an unconsumed import. Send only the new reports and their status.
        for sha in already_complete:
            payloads.pop(sha + '/report.json', None)
    report = record['tool_comparisons']['contract']
    layouts = report.get('layouts', [])
    layout = (' + '.join(f"{item['name']}/v{item['revision']}" for item in layouts)
              if layouts else 'broad/v1 + deep/v1')
    parts = ['Local', contract['series'], report.get('machine', ''), layout]
    encoded = json.dumps(parts, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    series = hashlib.sha256(encoded.encode()).hexdigest()[:20]
    canonical = {}
    for name in payloads:
        source = (directory / name if name in ('batch.json', 'status.json') else
                  directory / 'reports' / name.split('/')[0] /
                  f"benchmark-report-{contract['platform']}-{arch}.json")
        canonical[destination.relative_to(root).as_posix() + '/' + name] = offline.read_bytes(source)
    return offline.package(root, canonical, series, ' / '.join(parts))


def preview(root, renderer, repository='mboworks/xff'):
    """Build the shared SQLite viewer from validated offline merge inputs."""
    import benchmark_history
    import benchmark_landscape
    import benchmark_extended_site
    import benchmark_database
    storage.expand(root)
    (root / 'index.html').write_text(benchmark_history.render_site(root, [], repository))
    benchmark_history.prepare_reports(root)
    javascript = (renderer / 'landscape.js').read_text()
    benchmark_landscape.publish(root, javascript, repository=repository)
    benchmark_extended_site.publish(root, repository)
    return benchmark_database.publish(root, renderer, preview_exports=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True, help='benchmarks directory in a Pages checkout')
    parser.add_argument('--batch', type=Path, required=True, help='completed local backfill directory')
    parser.add_argument('--preview', action='store_true', help='Build the shared SQLite viewer after import')
    parser.add_argument('--renderer-dir', type=Path, default=Path(__file__).parent / 'benchmark_web/dist',
                        help='Pinned built shared viewer assets for --preview')
    args = parser.parse_args()
    print(retain(args.root, args.batch))
    if args.preview:
        manifest = preview(args.root, args.renderer_dir)
        print(f"Preview ready: {args.root / 'index.html'}; {len(manifest['series'])} SQLite series")


if __name__ == '__main__':
    main()
