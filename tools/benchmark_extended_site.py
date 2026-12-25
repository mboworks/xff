# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Import measured extended history and expose it in the existing benchmark viewer."""

import argparse
import hashlib
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import re

import benchmark_database_storage as storage
import benchmark_offline_store as offline
import benchmark_datasets
import benchmark_extended as suite
import benchmark_extended_records as records
import benchmark_history_views
import benchmark_landscape as landscape
import benchmark_matrix as matrix
import benchmark_normalization
import benchmark_records


def import_campaign(campaign, builds_root, root, series, platform, machine, *, completed_only=False):
    records.require(not offline.exists(campaign / 'invalid.json'), 'campaign integrity check failed')
    progress = records.read(campaign / 'progress.json')
    finished = progress['state'] == 'complete' and progress['completed'] == progress['total']
    records.require(finished or completed_only, 'campaign is incomplete')
    contract = records.read(campaign / 'contract.json')
    records.require(progress['total'] == len(contract['cases']) * len(contract['revisions']), 'campaign grid changed')
    anchor = contract['anchor']
    anchor_build = records.build_proof(builds_root / 'binaries' / anchor['sha'], anchor)
    result = []
    for revision in reversed(contract['revisions']):
        if not finished:
            marker = campaign / 'verified' / (revision['sha'] + '.json')
            if not offline.exists(marker):
                continue
            records.require(records.read(marker) == revision, 'verified revision changed')
        rows = [records.read(campaign / 'cells' / revision['sha'] / suite.Case(**case).key / 'complete.json')
                for case in contract['cases']]
        builds = {anchor['sha']: anchor_build,
                  revision['sha']: records.build_proof(builds_root / 'binaries' / revision['sha'], revision)}
        record = records.make_record(contract, revision, rows, builds, platform, machine, series, 'fixed-anchor',
                                     retention_reference=str(builds_root / 'binaries' / revision['sha'] / 'xff_full')
                                     + ' (original retained production executable)')
        canonical = 'extended/observations/' + record['identity'] + '/report.json'
        parts = ['Local', record['series'], platform, machine, record['contract']['recipe']]
        key = hashlib.sha256(json.dumps(parts, ensure_ascii=False,
                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()[:20]
        path = offline.package(root, {canonical: (json.dumps(record, allow_nan=False) + '\n').encode()},
                               key, ' / '.join(parts))
        result.append(path)
        print(f'IMPORTED {len(result)}/{len(contract["revisions"])} {revision["sha"]} {path}', flush=True)
    return result


def descriptor(record, view):
    return {'series': record['series'], 'origin': record['origin'], 'platform': record['platform'],
            'machine': record['machine'], 'recipe': record['contract']['recipe'], 'view': view,
            'comparison': record['comparison'],
            'fixed_anchor': record['contract']['anchor']['sha'] if record['comparison'] == 'fixed-anchor' else None,
            'target': '//xff/cli:xff_full', 'repetitions': 9, 'keep': 7,
            'storage': 'tmpfs' if record['platform'] != 'macos' else 'case-sensitive HFS+ RAM',
            'accounting': {key: record['contract']['launcher'][key] for key in ('wall_method', 'memory_method')}}


def retained(root):
    storage.expand(root, ('extended/observations/',))
    paths = {*root.glob('extended/observations/*/report.json'),
             *(path.with_suffix('') for path in root.glob('extended/observations/*/report.json.gz'))}
    selected = {}
    for path in sorted(paths):
        record = records.read(path)
        records.require(record['origin'] != 'ci' or record.get('publication_source'),
                        'CI publication requires trusted workflow metadata')
        records.validate(record, record.get('publication_source'))
        for view in ('traditional', 'anchor'):
            description = descriptor(record, view)
            series_id = records.identity(description)
            key = series_id, record['revision']['sha']
            collection = record.get('collection') or {}
            rank = (record['completed_at'], int(collection.get('run_id', 0)), int(collection.get('run_attempt', 0)),
                    bool(record.get('controls')), record['identity'])
            if key not in selected or rank > selected[key][0]:
                selected[key] = (rank, path, record, view, description)
    values = list(selected.values())
    def population(item):
        record = item[2]
        return (record['origin'], record['series'], record['platform'], record['machine'],
                record['revision']['sha'], item[3], record['comparison'], record['contract']['anchor']['sha'])
    dense = {population(item) for item in values if item[2]['contract']['recipe'] == suite.DENSE_RECIPE}
    values = [item for item in values if item[2]['contract']['recipe'] == suite.DENSE_RECIPE
              or population(item) not in dense]
    return sorted(values, key=lambda item: (item[2]['revision']['date'], item[2]['revision']['sha'], item[3]))


def publish(root, repository='mboworks/xff', *, database_orders=None):
    storage.expand(root)
    selected = retained(root)
    catalog_path = root / 'catalog.json'
    catalog = benchmark_history_views.original_catalog(records.read(catalog_path)) if catalog_path.exists() else []
    ci_views = []
    parents = {}
    links_path = root / 'version-links.json'
    version_links = records.read(links_path) if links_path.exists() else {}
    groups = {}
    for _, path, record, view, description in selected:
        series_id = records.identity(description)
        wrapper = records.view_report(record, view)
        groups.setdefault(series_id, []).append((path, record, view, description, wrapper))
    count = len(selected)
    del selected
    for series_id in tuple(groups):
        group = groups.pop(series_id)
        order = landscape.common_task_order([matrix.relative_results(wrapper['tool_comparisons']) for *_, wrapper in group])
        windows = benchmark_normalization.reference_windows([(record['identity'], wrapper) for _, record, _, _, wrapper in group])
        for path, record, view, description, wrapper in group:
            recipe = record['contract']['recipe']
            revision = record['revision']
            anchor = record['contract']['anchor']
            directory = root / 'extended' / 'views' / series_id / revision['sha']
            directory.mkdir(parents=True, exist_ok=True)
            (directory / 'report.json').write_text(json.dumps(wrapper, allow_nan=False) + '\n')
            report = wrapper['tool_comparisons']
            normalization = windows.get(record['identity'], {})
            title = ('Traditional tools' if view == 'traditional' else 'Parent XFF' if record['comparison'] == 'parent'
                     else 'Fixed XFF ' + anchor['sha'][:12])
            (directory / 'normalization.json').write_text(json.dumps(normalization, allow_nan=False) + '\n')
            if database_orders is not None:
                database_orders[(directory / 'landscape.json').relative_to(root).as_posix()] = order
            else:
                data = landscape.figures(report, normalization, order)
                (directory / 'landscape.json').write_text(json.dumps(data, allow_nan=False) + '\n')
                document = landscape.render(report, '', normalization, order)
                asset = html.escape(os.path.relpath(root / 'assets/three-landscape.js', directory), quote=True)
                document = document.replace('<script></script>', f'<script src="{asset}"></script>')
                raw = html.escape(os.path.relpath(path, directory), quote=True)
                introduction = ('<p>Extended production suite: <code>' + recipe + '</code>; full production CLI. '
                                + html.escape(title) + '. <a href="' + raw + '">Original observations and provenance</a>.</p>')
                document = document.replace('</h1>', '</h1>' + introduction, 1)
                (directory / 'index.html').write_text(document)
            local = record['origin'] == 'local'
            experiment = local and revision['pr'] <= 0
            label = ('Experiment ' + revision['sha'][:12] if experiment else
                     ('PR #' + str(revision['pr']) if revision['pr'] > 0 else 'main') + ' / ' + revision['sha'][:10])
            links = version_links.get(revision['sha'], [])
            if not links and revision['pr'] > 0:
                links = [{'label': 'PR #' + str(revision['pr']), 'href': f'https://github.com/{repository}/pull/{revision["pr"]}'}]
            pr_labels = [link['label'] for link in links if re.fullmatch(r'PR #[0-9]+', link.get('label', ''))]
            if not experiment and pr_labels:
                label = ', '.join(pr_labels) + ' / ' + revision['sha'][:10]
            links = [*links, {'label': ('Parent ' if record['comparison'] == 'parent' else 'Fixed reference ') + anchor['sha'][:12],
                              'href': f'https://github.com/{repository}/commit/{anchor["sha"]}'}]
            origin_label = 'Local / ' + record['series'] if local else 'CI / ' + record['platform']
            collection = record.get('collection') or {}
            entry = {'platform': origin_label + ' / ' + recipe + ' / ' + title,
                            'platform_name': record['platform'] + ' / ' + record['machine'],
                            'cpu_capped': benchmark_records.cpu_capped(report),
                            'dataset_type': recipe + ' / ' + title, 'commit': revision['sha'],
                            'label': label, 'date': datetime.fromisoformat(revision['date']).astimezone(timezone.utc).isoformat(),
                            'measurement_date': record['completed_at'],
                            'source': 'experiment' if experiment else 'merged',
                            'source_label': 'Unmerged experiments' if experiment else 'Merged history',
                            'comparison_role': ('Parent ' if record['comparison'] == 'parent' else 'Fixed reference ') + anchor['sha'][:12],
                            'local': local, 'extended': True, 'series_id': series_id,
                            'measured': record['completed_at'], 'run': collection.get('run_id', 0),
                            'attempt': collection.get('run_attempt', 0), 'links': links,
                            'binary': landscape.binary_evidence(directory / 'report.json', wrapper),
                            'report': directory.relative_to(root).as_posix() + '/',
                            'figures': (directory / 'landscape.json').relative_to(root).as_posix(),
                            'identity': record['contract']['platform'] + ' / ' + recipe,
                            'platform_details': record['contract']['platform']}
            if local:
                catalog.append(entry)
            elif recipe == suite.DENSE_RECIPE and view == 'anchor':
                # Keep the exact observation and first parent chosen for this series.
                parent = f'PR #{anchor["pr"]} / ' if anchor.get('pr', 0) > 0 else ''
                parents[entry['report']] = dict(
                    entry, source='parent', source_label='Same-job parent',
                    comparison_role='Parent ' + parent + anchor['sha'][:12],
                    parent_sha256=anchor['binary_sha256'], observation=path.relative_to(root).as_posix())
            elif view == 'traditional' and recipe == suite.DENSE_RECIPE:
                parent_series = records.identity(descriptor(record, 'anchor'))
                entry['parent_report'] = f'extended/views/{parent_series}/{revision["sha"]}/'
                ci_views.append((entry, directory / 'report.json', wrapper, normalization))
    catalog = benchmark_history_views.publish(root, catalog, ci_views, database_orders=database_orders)
    # Only expose the paired source for observations selected in merged history.
    # It shares the platform and raw evidence but has its own order and reference.
    paired = []
    for entry in catalog:
        for part in entry.get('workload_observations', []):
            if part.get('parent_report'):
                paired.append(dict(parents[part['parent_report']], platform=entry['platform']))
    catalog.extend(paired)
    catalog_path.write_text(json.dumps(catalog, indent=2, allow_nan=False) + '\n')
    if database_orders is None:
        landscape.publish_history(root, catalog)
    benchmark_datasets.publish(root, render_page=database_orders is None)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    importer = modes.add_parser('import')
    importer.add_argument('--completed-only', action='store_true',
                          help='stage verified whole revisions from an interrupted campaign')
    for name in ('campaign', 'build-root', 'root'):
        importer.add_argument('--' + name, type=Path, required=True)
    for name in ('series', 'platform', 'machine'):
        importer.add_argument('--' + name, required=True)
    renderer = modes.add_parser('publish')
    renderer.add_argument('--root', type=Path, required=True)
    renderer.add_argument('--repository', default='mboworks/xff')
    args = parser.parse_args()
    if args.mode == 'import':
        import_campaign(args.campaign, args.build_root, args.root, args.series, args.platform, args.machine,
                        completed_only=args.completed_only)
    else:
        print(f'Published {publish(args.root, args.repository)} extended views')


if __name__ == '__main__':
    main()
