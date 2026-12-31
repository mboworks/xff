# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Retained benchmark paths and preference, without changing raw observations."""

from datetime import datetime, timezone
import json
import benchmark_database_storage
import benchmark_offline_store as offline


def has_cpu_mask(contract, count):
    """A recorded worker count alone never establishes the CPUs available to a command."""
    masks = contract.get('affinity_by_cpu_count')
    mask = masks.get(str(count)) if isinstance(masks, dict) else None
    return (type(count) is int and count > 0 and isinstance(mask, list) and len(mask) == count
            and all(type(cpu) is int and cpu >= 0 for cpu in mask) and len(set(mask)) == count)


def cpu_capped(report):
    """Check each source independently, ignoring gaps in a combined history grid."""
    if 'workload_reports' in report:
        parts = report['workload_reports']
        return bool(parts) and all(cpu_capped(part['report']) for part in parts)
    contract = report['contract']
    counts = contract.get('cpu_counts') or []
    return (bool(counts) and all(has_cpu_mask(contract, count) for count in counts)
            and all(task.get('cpus') in counts for task in report.get('tasks', [])))


def paths(root):
    benchmark_database_storage.expand(root, ('runs/', 'backfills/', 'local/'))
    patterns = ('runs/*/*/**/report.json', 'backfills/*/*/*/*/report.json', 'local/*/*/*/report.json')
    return sorted({path for pattern in patterns for path in root.glob(pattern)} |
                  {path.with_suffix('') for pattern in patterns for path in root.glob(pattern + '.gz')})


def run_paths(root):
    """Canonical report paths for either expanded or packed retained runs."""
    benchmark_database_storage.expand(root, ('runs/',))
    return sorted({*root.glob('runs/*/*/**/report.json'),
                   *(path.with_suffix('') for path in root.glob('runs/*/*/**/report.json.gz'))})


def read_bytes(path):
    """Read the exact source document from offline SQLite, retained SQLite, JSON or gzip."""
    return offline.read_bytes(path)


def read(path):
    return offline.read(path)


def exists(path):
    return offline.exists(path)


def is_local(record):
    return record.get('kind') == 'backfill' and record.get('purpose') == 'local-addition'


def is_backfill(record):
    return record.get('kind') == 'backfill' and record.get('purpose') == 'ci-replacement'


def is_preview(record):
    return record.get('kind') == 'pr-preview' or record.get('source', {}).get('event') == 'pull_request'


def platform_key(record):
    if record.get('platform'):
        return record['platform']
    contract = record.get('tool_comparisons', record).get('contract', {})
    value = contract.get('platform', '').lower()
    if value.startswith('linux'):
        return 'linux'
    if value.startswith(('macos', 'darwin')):
        return 'macos'
    return ''


def preference(record):
    source = record['source']
    return (is_backfill(record), source['created_at'], int(source['id']), int(source['run_attempt']))


def local_preference(completed_at, identity):
    """Compare actual measurement times. Use the report path only to break ties."""
    return datetime.fromisoformat(completed_at), identity


def replacements(root):
    benchmark_database_storage.expand(root, ('backfills/',))
    selected = {}
    for path in root.glob('backfills/*/*/*/*/report.json'):
        record = json.loads(path.read_text())
        key = (platform_key(record), record['head'])
        rank = preference(record)
        if key not in selected or rank > selected[key][0]:
            selected[key] = (rank, path)
    return {key: path for key, (_, path) in selected.items()}


def reference_time(record):
    if is_backfill(record) or is_local(record):
        value = record['revision']['date']
    else:
        value = record['source'].get('reference_time', record['source']['created_at'])
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
