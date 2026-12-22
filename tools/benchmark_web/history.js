// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0
import { chartSidebar, panelStyle, reserveChart, viewOptions } from "./view.js";
import { renderOverview } from "./overview.js";

window.XffBenchmarkHistory = function historyExplorer(
  root,
  catalog,
  options = {},
) {
  // Standalone catalogs omit record IDs. Only a deep link overrides the default dataset.
  const initialRecord = options.initialRecord
    ? catalog.find((row) => row.record_id === options.initialRecord)
    : undefined;
  let initialSelection = initialRecord?.record_id;
  const allocatorOnly =
    catalog.length && catalog.every((row) => row.source === "allocator");
  if (allocatorOnly || catalog.some((row) => row.source === "parent")) {
    const range = root.querySelector('[data-control="range"]');
    range.add(new Option("+/- 5%", "0.05"), 1);
    range.add(new Option("+/- 10%", "0.1"), 2);
  }
  if (allocatorOnly) {
    root.querySelector('[data-control="range"]').value = "0.1";
    const timing = root.querySelector('[data-control="normalization"]');
    timing.value = "raw";
    timing.disabled = true;
    root.querySelector('[data-control="source"]').replaceChildren();
  }
  const chartPanel = root.querySelector("#benchmark-history-chart");
  const foldControl = root.ownerDocument.querySelector(
    "[data-history-chart-toggle]",
  );
  function syncFoldControl() {
    if (!foldControl || !chartPanel) return;
    foldControl.setAttribute("aria-expanded", String(chartPanel.open));
    foldControl.textContent = chartPanel.open ? "Hide chart" : "Show chart";
  }
  foldControl?.addEventListener("click", () => {
    chartPanel.open = !chartPanel.open;
    syncFoldControl();
  });
  chartPanel?.addEventListener("toggle", syncFoldControl);
  syncFoldControl();
  const platform = root.querySelector('[data-control="platform"]');
  const source = root.querySelector('[data-control="source"]');
  const version = root.querySelector('[data-control="version"]');
  const previousVersion = root.querySelector("[data-version-previous]");
  const nextVersion = root.querySelector("[data-version-next]");
  const status = root.querySelector('[role="status"]');
  const reportLink = root.querySelector("[data-report]");
  const versionLinks = root.querySelector("[data-version-links]");
  const host = root.querySelector("[data-chart]");
  reserveChart(host);
  const viewPanel = root.querySelector("[data-view-panel]");
  const viewPlatform = viewPanel.querySelector("[data-view-platform]");
  const versionPanel = root.querySelector("[data-version-panel]");
  const performancePanel = root.querySelector("[data-performance-panel]");
  const helpPanel = root.querySelector("[data-help-panel]");
  viewPanel.style.cssText = panelStyle;
  versionPanel.style.cssText = panelStyle;
  performancePanel.style.cssText = panelStyle;
  helpPanel.style.cssText = panelStyle;
  chartSidebar(host).append(viewPanel, versionPanel, performancePanel);
  chartSidebar(host, "right").append(helpPanel);
  const versionStyle = document.createElement("style");
  versionStyle.textContent = `.landscape-card>summary{cursor:pointer;user-select:none;margin:-2px 0 6px}
    .landscape-card:not([open])>summary{margin-bottom:-2px}
    [data-view-platform]{display:block;margin-top:4px;font-weight:normal;overflow-wrap:anywhere}
    [data-view-panel][open] [data-view-platform]{display:none}
    .landscape-view-controls{display:grid;gap:6px}
    .landscape-view-controls>label:not([hidden]){display:grid;grid-template-columns:58px minmax(0,1fr);align-items:center;gap:6px}
    .landscape-view-controls select{width:100%;min-width:0;font:inherit}
    .landscape-view-controls button{justify-self:end;font:inherit}
    .landscape-help-body p{margin:0 0 1lh}
    .landscape-help-body p:last-child{margin-bottom:0}
    .landscape-version-table{width:100%;border-collapse:collapse;margin:0;font:inherit}
    .landscape-version-table th,.landscape-version-table td{padding:2px 4px;border:0;vertical-align:top;background:transparent}
    .landscape-version-table th{text-align:left;font-weight:500;white-space:nowrap}
    .landscape-version-table td{text-align:right;overflow-wrap:anywhere}
    [data-binary-details]{margin:0;font:inherit}
    [data-binary-details] summary{font-weight:normal;cursor:pointer}
    [data-binary-sha256]{display:block;overflow-wrap:anywhere;user-select:text}
    [data-binary-evidence]{margin-top:4px;text-align:left}
    [data-platform-details]{height:48px;line-height:16px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
    [data-version-panel] [role=status]{margin-top:4px;height:16px;line-height:16px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    [data-version-panel] [role=status][hidden]{display:block;visibility:hidden}
    .landscape-version-control{display:flex;align-items:center;gap:6px;margin-top:6px;width:100%}
    .landscape-version-control input{flex:1;min-width:0;width:100%}
    .landscape-version-control button{width:28px;height:24px;padding:0;font-weight:bold}`;
  host.append(versionStyle);
  const metric = root.querySelector('[data-control="metric"]');
  const range = root.querySelector('[data-control="range"]');
  const overflow = root.querySelector('[data-control="overflow"]');
  const normalization = root.querySelector('[data-control="normalization"]');
  const allocations = root.querySelector('[data-control="allocations"]');
  let loadedFigures;
  const order = root.querySelector('[data-control="order"]');
  let records = [],
    current,
    chart,
    serial = 0,
    pending;
  function updateVersionControls() {
    const index = Number(version.value);
    previousVersion.disabled = version.disabled || index <= 0;
    nextVersion.disabled = version.disabled || index >= records.length - 1;
  }
  // A platform can have both pinned and worker-only history. Never put
  // those measurements on the same version slider.
  const cappedPlatforms = new Set(
    catalog.filter((row) => row.cpu_capped).map((row) => row.platform),
  );
  function dataset(row) {
    return !row.cpu_capped && cappedPlatforms.has(row.platform)
      ? row.platform + " (worker only)"
      : row.platform;
  }
  for (const [value, label] of new Map(
    catalog
      .filter((row) => row.source && row.source !== "merged")
      .map((row) => [row.source, row.source_label]),
  ))
    source?.add(new Option(label, value));
  async function selectVersion() {
    const index = Number(version.value);
    const record = records[index];
    current = record;
    const request = ++serial;
    pending?.abort();
    pending = new AbortController();
    host.setAttribute("aria-busy", "true");
    const reportText = `${record.label} | ${record.date} | ${record.local ? `measured ${record.measured}` : `run ${record.run}, attempt ${record.attempt}`}`;
    function showReport() {
      reportLink.href = record.report;
      reportLink.textContent = record.commit.slice(0, 10);
      reportLink.title = `Open the full benchmark report: ${reportText}`;
      root.querySelector("[data-version-count]").textContent =
        `${index + 1} of ${records.length}`;
      const comparisonRow = root.querySelector("[data-comparison-row]");
      if (comparisonRow) {
        comparisonRow.hidden = !record.comparison_role;
        comparisonRow.querySelector("[data-comparison-role]").textContent =
          record.comparison_role || "";
      }
      updateVersionControls();
      const parts = record.platform.split(" / ");
      const local = parts[0] === "Local";
      root.querySelector("[data-platform]").textContent =
        record.platform_name ||
        (local ? parts.slice(1, -1).join(" / ") : record.platform);
      root.querySelector("[data-dataset-type]").textContent =
        record.dataset_type || (local ? parts.at(-1) : "Not recorded");
      const binary = record.binary || {
        state: "Not recorded",
        reason: "Binary evidence was not included in this catalog.",
      };
      root.querySelector("[data-binary-state]").textContent = binary.state;
      root.querySelector("[data-binary-state]").title = binary.reason;
      root.querySelector("[data-binary-hash]").textContent = binary.sha256
        ? `${binary.sha256.slice(0, 12)}...`
        : binary.binaries?.length > 1
          ? `${binary.binaries.length} binaries`
          : "Not recorded";
      const hashes = binary.binaries
        ?.map((entry) => `${entry.name}: ${entry.sha256 || "Not recorded"}`)
        .join("\n");
      root.querySelector("[data-binary-hash]").title =
        binary.sha256 || hashes || "";
      root.querySelector("[data-binary-sha256]").textContent =
        binary.sha256 || hashes || "";
      root.querySelector("[data-binary-evidence]").textContent = binary.reason;
      root.querySelector("[data-platform-details]").textContent =
        record.platform_details || record.identity;
      root.querySelector("[data-platform-details]").title =
        record.platform_details || record.identity;
      const date = root.querySelector("[data-revision-date]");
      date.textContent = record.date.slice(0, 10);
      date.title = record.date;
      const measured = record.measurement_date || record.measured;
      root.querySelector("[data-measured]").textContent =
        measured?.slice(0, 10) || "Not recorded";
      root.querySelector("[data-measured]").title = measured || "";
      versionLinks.replaceChildren();
      for (const link of record.links || []) {
        const target = new URL(link.href, location.href);
        if (target.protocol !== "https:") continue;
        const anchor = document.createElement("a");
        anchor.href = target.href;
        anchor.textContent = link.label;
        if (versionLinks.childElementCount) versionLinks.append(" / ");
        versionLinks.append(anchor);
      }
      if (!versionLinks.childElementCount)
        versionLinks.textContent = "Not available";
    }
    if (!chart) showReport();
    version.setAttribute("aria-valuetext", reportText);
    status.textContent = `Loading ${record.label}...`;
    status.title = status.textContent;
    status.hidden = false;
    try {
      const figures = options.provider
        ? await options.provider.load(record, pending.signal)
        : await (async () => {
            const response = await fetch(record.figures, {
              signal: pending.signal,
            });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            return response.json();
          })();
      if (request !== serial) return;
      loadedFigures = figures;
      const previous = allocations.value;
      allocations.replaceChildren();
      for (const pair of figures.allocation_pairs || [])
        allocations.add(new Option(pair.label, pair.value));
      if ([...allocations.options].some((option) => option.value === previous))
        allocations.value = previous;
      root.querySelector("[data-allocation-label]").hidden =
        !figures.allocation_pairs;
      const selected = selectedFigures();
      if (!chart) chart = window.XffLandscape(host, selected);
      chart.update(
        order.value,
        metric.value,
        selected,
        viewOptions(metric.value, range, overflow, normalization),
      );
      showReport();
      renderOverview(root.querySelector("[data-overview]"), figures.overview);
      status.textContent = "";
      status.title = "";
      status.hidden = true;
      host.dataset.commit = record.commit;
    } catch (error) {
      if (request !== serial) return;
      status.textContent = `Unable to load ${record.commit.slice(0, 10)} (${error.message}). ${chart ? "The previous result remains visible. " : ""}Open the linked report or select another version.`;
      status.title = status.textContent;
    } finally {
      if (request === serial) host.removeAttribute("aria-busy");
    }
  }
  function selectedFigures() {
    return (
      loadedFigures?.allocation_pairs?.find(
        (pair) => pair.value === allocations.value,
      )?.figures || loadedFigures
    );
  }
  function selectPlatform() {
    viewPlatform.textContent =
      platform.selectedOptions[0]?.textContent || "No measured datasets";
    viewPlatform.title = viewPlatform.textContent;
    const commit = current?.commit;
    records = catalog.filter(
      (row) =>
        dataset(row) === platform.value &&
        (row.source || "merged") === (source?.value || "merged"),
    );
    if (!records.length) return;
    version.max = String(records.length - 1);
    version.disabled = records.length < 2;
    const matching = records.findIndex(
      (row) =>
        (initialSelection && row.record_id === initialSelection) ||
        row.commit === commit,
    );
    initialSelection = null;
    version.value = String(matching < 0 ? records.length - 1 : matching);
    updateVersionControls();
    selectVersion();
  }
  let savedTiming,
    savedRange,
    parentRange = "0.1";
  function selectSource() {
    // Each merge has a different reference executable, measured in the same job.
    if (source?.value === "parent") {
      savedTiming ??= normalization.value;
      savedRange ??= range.value;
      range.value = parentRange;
      normalization.value = "raw";
      normalization.disabled = true;
    } else if (savedTiming !== undefined) {
      parentRange = range.value;
      range.value = savedRange;
      savedRange = undefined;
      normalization.value = savedTiming;
      normalization.disabled = false;
      savedTiming = undefined;
    }
    const previous =
      platform.value || (initialRecord && dataset(initialRecord));
    const available = catalog.filter(
      (row) => (row.source || "merged") === (source?.value || "merged"),
    );
    platform.replaceChildren();
    for (const capped of [true, false]) {
      const group = document.createElement("optgroup");
      group.label = capped ? "CPU capped" : "Worker requests only";
      const names = new Map(
        available
          .filter((row) => Boolean(row.cpu_capped) === capped)
          .map((row) => [dataset(row), row.platform]),
      );
      for (const [value, name] of [...names].sort(
        ([a], [b]) =>
          Number(a.startsWith("Local /")) - Number(b.startsWith("Local /")) ||
          a.localeCompare(b),
      )) {
        group.append(
          new Option(capped ? name : "No CPU cap \u00b7 " + name, value),
        );
      }
      if (names.size) platform.append(group);
    }
    if (available.some((row) => dataset(row) === previous))
      platform.value = previous;
    selectPlatform();
  }
  source?.addEventListener("change", selectSource);
  platform.addEventListener("change", selectPlatform);
  // Finish one frame while dragging and keep only the latest pending index.
  // A platform/source change or a button click still supersedes the drag.
  let drawingVersion;
  async function slide() {
    if (!options.provider) return selectVersion();
    if (drawingVersion === serial) return;
    while (true) {
      const index = version.value;
      const drawing = selectVersion();
      const submitted = serial;
      drawingVersion = submitted;
      await drawing;
      if (submitted !== serial) return;
      if (version.value === index) {
        drawingVersion = undefined;
        return;
      }
      await new Promise(requestAnimationFrame);
      if (submitted !== serial) return;
    }
  }
  version.addEventListener("input", slide);
  for (const [button, delta] of [
    [previousVersion, -1],
    [nextVersion, 1],
  ])
    button.addEventListener("click", () => {
      version.value = String(Number(version.value) + delta);
      updateVersionControls();
      selectVersion();
    });
  for (const selector of [
    metric,
    order,
    allocations,
    range,
    overflow,
    normalization,
  ])
    selector.addEventListener("change", () => {
      const view = viewOptions(metric.value, range, overflow, normalization);
      if (chart)
        chart.update(order.value, metric.value, selectedFigures(), view);
    });
  root
    .querySelector("[data-reset]")
    .addEventListener("click", () => chart?.reset?.());
  for (const disclosure of root.querySelectorAll("details"))
    disclosure.addEventListener("toggle", (event) => {
      if (event.target.open) requestAnimationFrame(() => chart?.resize());
    });
  if (catalog.length) {
    if (source && initialRecord)
      source.value = initialRecord.source || "merged";
    if (
      source &&
      !catalog.some((row) => (row.source || "merged") === source.value)
    )
      source.value = catalog[0].source || "merged";
    selectSource();
  } else {
    status.hidden = false;
    status.textContent = "No retained reports have comparison landscape data.";
  }
};
