// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

// Only read the selected report. The browser never needs to open a measurement archive.
export function readReport(query, record, series) {
  const header = query("SELECT * FROM report WHERE report_hash=?", [record])[0];
  if (!header || header.database_id !== series)
    throw new Error("Report is absent from series database");
  const rowsFor = (sql) => query(sql, [header.id]);
  const catalog = {
    ...header,
    record_id: record,
    database: series,
    commit: header.revision,
    local: !!header.local,
    cpu_capped: !!header.cpu_capped,
    links: rowsFor(
      "SELECT label,href FROM link WHERE report_id=? ORDER BY position",
    ),
  };
  const binaries = rowsFor(
    "SELECT * FROM binary WHERE report_id=? ORDER BY position",
  );
  if (binaries.length)
    catalog.binary = { ...binaries[0], binaries: binaries.slice(1) };
  const allocator = rowsFor(
    "SELECT * FROM allocator_summary WHERE report_id=?",
  );
  if (allocator.length) {
    catalog.allocator_summary = Object.fromEntries(
      allocator.map((r) => [r.scope, r]),
    );
    catalog.allocator_stats = Object.fromEntries(
      rowsFor("SELECT * FROM allocator WHERE report_id=?").map((r) => [
        r.cell,
        { ...r, paired_interval: [r.low, r.high] },
      ]),
    );
  }

  const cpus = rowsFor(
    "SELECT count,allocation FROM cpu WHERE report_id=? ORDER BY position",
  );
  const rows = rowsFor(
    "SELECT * FROM comparison WHERE report_id=? ORDER BY position",
  );
  const workloads = new Map(
    rowsFor(
      "SELECT * FROM workload WHERE id IN (SELECT workload_id FROM measurement WHERE report_id=?)",
    ).map((row) => [row.id, row]),
  );
  for (const row of rows)
    if (row.workload_id != null) row.workload = workloads.get(row.workload_id);

  const windows = new Map();
  for (const member of rowsFor(
    `SELECT m.window_id, b.revision AS [commit], b.date, b.origin AS report
       FROM window_member m JOIN baseline b ON b.id=m.baseline_id
      WHERE m.window_id IN (SELECT window_id FROM normalization WHERE report_id=?)
      ORDER BY m.window_id, m.position`,
  )) {
    if (!windows.has(member.window_id)) windows.set(member.window_id, []);
    windows.get(member.window_id).push(member);
  }
  const normalization = {};
  for (const r of rowsFor(
    `SELECT n.*,d.* FROM normalization n JOIN dimension d ON n.cell=d.id WHERE n.report_id=?`,
  )) {
    const key = JSON.stringify([
      r.dataset,
      r.task,
      r.cpus,
      r.files,
      r.reference,
    ]);
    normalization[key] = {
      status: r.status,
      reason: r.reason,
      factor: r.factor,
      reference_mean_seconds: r.reference_mean_seconds,
      xff_seconds: r.xff_seconds,
      window: windows.get(r.window_id),
    };
  }
  const stats = rowsFor("SELECT * FROM summary WHERE report_id=?")[0];
  const model = {
    rows,
    normalization,
    title: header.title,
    cpus: cpus.map((r) => r.count),
    allocations: Object.fromEntries(cpus.map((r) => [r.count, r.allocation])),
    counts: rowsFor(
      "SELECT count FROM file_count WHERE report_id=? ORDER BY position",
    ).map((r) => r.count),
    order: {
      recipe: header.order_recipe,
      revisions: header.order_revisions,
      pairs: rowsFor(
        "SELECT task,reference FROM task_order WHERE report_id=? ORDER BY position",
      ).map((r) => [r.task, r.reference]),
    },
    overview: {
      ...stats,
      all: stats,
      baseline: stats,
      largest_regressions: rowsFor(
        "SELECT * FROM regression WHERE report_id=? ORDER BY position",
      ),
    },
  };
  return { catalog, model };
}
