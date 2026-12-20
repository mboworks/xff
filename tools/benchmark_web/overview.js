// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

export function renderOverview(host, summary) {
  if (!host) return;
  const heading = document.createElement("h2");
  heading.textContent = "Performance overview";
  host.replaceChildren(heading);
  const text = (value) => {
    const paragraph = document.createElement("p");
    paragraph.textContent = value;
    host.append(paragraph);
    return paragraph;
  };
  if (summary?.parent) {
    heading.textContent = "Same-job comparison";
    text(
      `${summary.parent}. The chart compares the five extended workloads with the first parent measured alongside this merge. Above zero means the merge took less time.`,
    );
    text(
      `Across ${summary.cells} cells, elapsed time changed by ${((summary.ratio - 1) * 100).toFixed(2)}% using the geometric mean of merge-to-parent ratios.`,
    );
    if (summary.identical)
      text(
        "Both executables have the same SHA-256. Differences here show measurement variability.",
      );
    return;
  }
  if (summary?.allocator) {
    const { all, large } = summary.allocator;
    const change = (ratio) => ((ratio - 1) * 100).toFixed(2) + "%";
    heading.textContent = "Allocator comparison";
    text(
      "Above zero means faster than system XFF. Heights use median wall times. Hover for the paired geometric time ratio and its 95% bootstrap interval.",
    );
    text(
      `Across ${all.cells} cells, wall time changed by ${change(all.time_ratio)} and peak RSS by ${change(all.rss_ratio)}. At 10,000 files and above, wall time changed by ${change(large.time_ratio)}. These are geometric means of cell ratios.`,
    );
    text(
      `Paired intervals favor the candidate in ${all.faster} cells and system in ${all.slower}. The other intervals include parity. These are per-cell estimates from this run.`,
    );
    return;
  }
  if (!summary || summary.status === "unavailable") {
    text(
      "No compatible merged baseline comparisons are available; regression status is unknown.",
    );
    return;
  }
  const signed = (value) => `${value >= 0 ? "+" : ""}${value.toFixed(1)}%`;
  const status = text(
    summary.warning_count
      ? `WARNING: ${summary.warning_count} cases exceed the ${summary.threshold_percent}% slowdown threshold. Advisory only.`
      : `No compatible case exceeds the ${summary.threshold_percent}% slowdown threshold. Advisory only.`,
  );
  if (summary.warning_count) status.style.color = "#a12622";
  status.style.fontWeight = "bold";
  const counts = summary.all;
  text(
    `Typical change: ${signed(counts.change_percent)}; ${counts.faster} faster, ${counts.within_threshold} within ${summary.threshold_percent}%, ${counts.slower} slower. ` +
      `${counts.comparisons}/${summary.total_comparisons} compatible comparisons; ${summary.unmatched_comparisons} unavailable.`,
  );
  text(
    "Each XFF/main timing ratio is divided by its reference-tool timing ratio. Typical change is their equal-weight geometric mean. Positive is slower; negative is faster. Correlated cases are not a significance test.",
  );
  if (summary.baseline?.head)
    text(
      `Baseline: ${summary.baseline.head.slice(0, 10)}; run ${summary.baseline.run || "unrecorded"}, attempt ${summary.baseline.attempt || "unrecorded"}; ${summary.baseline.policy || "sampling policy unrecorded"}.`,
    );
  if (!summary.largest_regressions.length) return;
  const table = document.createElement("table");
  const caption = document.createElement("caption");
  caption.textContent = "Largest regressions";
  caption.style.textAlign = "left";
  table.append(caption);
  const row = (values, tag) => {
    const tr = document.createElement("tr");
    values.forEach((value, index) => {
      const cell = document.createElement(tag);
      cell.textContent = value;
      cell.style.textAlign = [2, 3, 5].includes(index) ? "right" : "left";
      tr.append(cell);
    });
    table.append(tr);
  };
  row(["Task", "Tree", "Workers", "Files", "Reference", "Change"], "th");
  for (const result of summary.largest_regressions)
    row(
      [
        result.task,
        result.dataset,
        result.cpus,
        result.files.toLocaleString(),
        result.reference,
        signed(result.normalized_change_percent),
      ],
      "td",
    );
  host.append(table);
}
