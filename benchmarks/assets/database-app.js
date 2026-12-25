// database_figures.js
var escape = (s) => String(s).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
var table = (rows) => '<table class="landscape-hover-table"><tbody>' + rows.map(
  ([k, v]) => `<tr><th scope="row">${escape(k)}</th><td>${escape(v)}</td></tr>`
).join("") + "</tbody></table>";
var key = (parts) => JSON.stringify(parts);
var signed = (n, digits = 2) => (n >= 0 ? "+" : "") + n.toFixed(digits);
function pairs(model, rows, mode) {
  const compare = (a, b) => a < b ? -1 : a > b ? 1 : 0;
  const comparePair = (a, b) => compare(a[0], b[0]) || compare(a[1], b[1]);
  const all = new Map(
    rows.map((r) => [key([r.task, r.reference]), [r.task, r.reference]])
  );
  if (mode === "similarity" && model.order.pairs?.length) {
    const known = new Set(model.order.pairs.map(key));
    return [
      ...model.order.pairs,
      ...[...all].filter(([k]) => !known.has(k)).map(([, v]) => v).sort(comparePair)
    ];
  }
  const result = [...all.values()].sort(comparePair);
  if (mode === "average") {
    const means = /* @__PURE__ */ new Map();
    for (const row of rows) {
      const k = key([row.task, row.reference]), values = means.get(k) || [0, 0];
      values[0] += 100 * (1 - row.xff_over_reference);
      values[1]++;
      means.set(k, values);
    }
    result.sort((a, b) => {
      const x = means.get(key(a)) || [0, 1], y = means.get(key(b)) || [0, 1];
      return y[0] / y[1] - x[0] / x[1] || comparePair(a, b);
    });
  }
  result.push(
    ...(model.order.pairs || []).filter((pair) => !all.has(key(pair))).sort(comparePair)
  );
  if (mode === "alphabetical") result.sort(comparePair);
  return result;
}
function figure(model, groups, mode, metric, allocatorStats) {
  const rows = model.rows.filter((r) => groups.includes(r.cpus));
  const order = pairs(model, rows, mode), counts = [...new Set(model.counts)].sort((a, b) => a - b);
  const lookup = new Map(
    rows.map((r) => [
      key([r.dataset, r.cpus, r.files, r.task, r.reference]),
      r
    ])
  );
  const norm = new Map(
    Object.entries(model.normalization).map(([k, v]) => [
      key(JSON.parse(k)),
      v
    ])
  );
  const extent = Math.max(
    20,
    ...rows.map((r) => Math.abs(100 * (1 - r.xff_over_reference)))
  );
  const stops = /* @__PURE__ */ new Map([
    [-extent, "#ff3030"],
    [-20, "#84202a"],
    [-10, "#24477b"],
    [0, "#3269b5"],
    [10, "#24477b"],
    [20, "#12572d"],
    [extent, "#35ef69"]
  ]);
  const colorscale = [...stops].sort((a, b) => a[0] - b[0]).map(([v, c]) => [(v + extent) / (2 * extent), c]);
  const traces = [], ticks = [], labels = [];
  groups.forEach((cpu, sideIndex) => {
    const side = sideIndex ? 1 : -1, ordered = sideIndex ? counts : [...counts].reverse();
    const xs = ordered.map((n) => side * (0.3 + Math.log10(n / counts[0])));
    ticks.push(...xs);
    labels.push(...ordered.map((n) => n.toLocaleString("en-US")));
    for (const [dataset, direction] of [
      ["broad", -1],
      ["deep", 1]
    ]) {
      const x = [], y = [], z = [], text = [], normalized_text = [], surfacecolor = [];
      order.forEach(([task, reference], index) => {
        const heights = [], colors = [], hover = [], normalized = [];
        for (const files of ordered) {
          const row = lookup.get(key([dataset, cpu, files, task, reference]));
          if (!row) {
            heights.push(null);
            colors.push(null);
            hover.push("Missing measurement");
            normalized.push("Missing measurement");
            continue;
          }
          const percent = 100 * (1 - row.xff_over_reference);
          heights.push(
            metric === "factor" ? -Math.log10(1 - percent / 100) : percent
          );
          colors.push(percent);
          const describe = (withNormalization) => {
            const details = [
              ["Task", task],
              ["Tree", dataset[0].toUpperCase() + dataset.slice(1)],
              [
                "Allocation",
                row.workload?.allocation || model.allocations[cpu]
              ],
              ["File count", files.toLocaleString("en-US")],
              ["Reference tool", reference],
              ["Relative performance", signed(percent) + "%"],
              [
                "Performance factor",
                (1 / row.xff_over_reference).toFixed(2) + "x (reference/xff)"
              ],
              ["xff/reference", row.xff_over_reference.toFixed(2)],
              ["XFF time", (row.xff_seconds * 1e3).toFixed(3) + " ms"],
              [
                "Reference time",
                (row.reference_seconds * 1e3).toFixed(3) + " ms"
              ]
            ];
            for (const [label, k] of [
              ["Workload recipe", "recipe"],
              ["Production target", "target"],
              ["XFF SHA-256", "sha256"],
              ["Sampling", "sampling"],
              ["Measured", "measured"],
              ["Platform", "platform"]
            ])
              if (row.workload?.[k]) details.push([label, row.workload[k]]);
            const comparison = allocatorStats?.[[task, dataset, files, cpu].join("/")];
            if (comparison) {
              const [low, high] = comparison.paired_interval;
              details.push(
                ["Paired time ratio", comparison.paired_ratio.toFixed(3)],
                [
                  "95% bootstrap interval",
                  low.toFixed(3) + " to " + high.toFixed(3)
                ],
                ["Peak RSS / system", comparison.rss_ratio.toFixed(3)]
              );
            }
            if (!withNormalization) return table(details);
            const value = norm.get(key([dataset, task, cpu, files, reference]));
            const extra = value?.status === "available" ? [
              [
                "Reference-normalized XFF",
                (value.xff_seconds * 1e3).toFixed(3) + " ms"
              ],
              [
                "Window reference mean",
                (value.reference_mean_seconds * 1e3).toFixed(3) + " ms"
              ],
              ["Correction factor", value.factor.toFixed(4)],
              ["Reference window", value.window.length + " measurements"],
              ["Window start", value.window[0].date.slice(0, 10)],
              ["Window end", value.window.at(-1).date.slice(0, 10)]
            ] : [
              [
                "Reference window",
                "Unavailable: " + (value?.reason || "No compatible reference history is available.")
              ]
            ];
            return table([...details, ...extra]);
          };
          hover.push(() => describe(false));
          normalized.push(() => describe(true));
        }
        x.push(xs);
        y.push(heights);
        z.push(xs.map(() => direction * (index + 1)));
        text.push(hover);
        normalized_text.push(normalized);
        surfacecolor.push(colors);
      });
      traces.push({
        type: "surface",
        x,
        y,
        z,
        text,
        normalized_text,
        surfacecolor,
        name: dataset[0].toUpperCase() + dataset.slice(1) + " / " + model.allocations[cpu]
      });
    }
  });
  const taskTicks = order.map((_, i) => -order.length + i).concat(order.map((_, i) => i + 1));
  const taskLabels = [...[...order].reverse(), ...order].map(
    ([a, b]) => a + " / " + b + "   "
  );
  const yaxis = {
    title: { text: "Relative performance (%)" },
    zeroline: true,
    ticksuffix: "%"
  };
  const colorbar = {
    title: { text: "Relative performance %" },
    ticksuffix: "%"
  };
  if (metric === "factor") {
    const maximum = Math.max(
      0.01,
      ...rows.map((r) => Math.abs(Math.log10(r.xff_over_reference)))
    );
    const target = maximum / 4, decade = Math.floor(Math.log10(target));
    const step = [1, 2, 5, 10].map((n2) => n2 * 10 ** decade).find((n2) => n2 >= target), n = Math.ceil(maximum / step);
    const powers = Array.from({ length: 2 * n + 1 }, (_, i) => (i - n) * step);
    Object.assign(yaxis, {
      title: { text: "Relative performance (log10 ratio)" },
      tickvals: powers,
      ticktext: powers.map(
        (v) => v ? signed(v, Math.max(0, -decade)).replace(/\.0+$/, "") : "0"
      ),
      range: [-n * step, n * step]
    });
    const ct = powers.map((p, i) => [100 * (1 - 10 ** -p), yaxis.ticktext[i]]).filter(([p]) => p >= -extent && p <= extent);
    Object.assign(colorbar, {
      title: { text: "log10 ratio" },
      tickvals: ct.map((v) => v[0]),
      ticktext: ct.map((v) => v[1])
    });
  }
  return {
    data: traces,
    layout: {
      title: { text: model.title },
      coloraxis: { cmin: -extent, cmax: extent, colorscale, colorbar },
      scene: {
        xaxis: {
          title: {
            text: model.allocations[groups[0]] + " \u2190 File count \u2192 " + model.allocations[groups[1]]
          },
          tickvals: ticks,
          ticktext: labels
        },
        yaxis,
        zaxis: {
          title: { text: "Broad FS \u2190 Task \u2192 Deep FS" },
          tickvals: taskTicks,
          ticktext: taskLabels
        }
      }
    }
  };
}
function figures(model, allocatorStats) {
  const cpus = [...new Set(model.cpus)].sort((a, b) => a - b);
  const modes = (groups) => Object.fromEntries(
    ["similarity", "average", "alphabetical"].map((mode) => [
      mode,
      {
        get percent() {
          return figure(model, groups, mode, "percent", allocatorStats);
        },
        get factor() {
          return figure(model, groups, mode, "factor", allocatorStats);
        }
      }
    ])
  );
  const result = {
    ...modes(cpus.slice(0, 2)),
    overview: model.overview,
    task_order: model.order
  };
  if (cpus.length > 2)
    result.allocation_pairs = cpus.flatMap(
      (a, i) => cpus.slice(i + 1).map((b) => ({
        value: a + "/" + b,
        label: model.allocations[a] + " / " + model.allocations[b],
        figures: modes([a, b])
      }))
    );
  return result;
}

// database_app.js
async function start() {
  const response = await fetch(
    new URL("../database-manifest.json", import.meta.url)
  );
  if (!response.ok)
    throw new Error("Benchmark manifest: HTTP " + response.status);
  function viewerManifest(manifest2) {
    manifest2.series = manifest2.series.map((series2) => series2.preview ?? series2);
    return manifest2;
  }
  const manifest = viewerManifest(await response.json());
  const series = new Map(manifest.series.map((s) => [s.id, s]));
  function resolveRecord(id) {
    const seen = /* @__PURE__ */ new Set();
    while (manifest.aliases?.[id] && !seen.has(id)) {
      seen.add(id);
      id = manifest.aliases[id];
    }
    return id;
  }
  const worker = new Worker(new URL("database-worker.js", import.meta.url));
  const pending = /* @__PURE__ */ new Map(), loaded = /* @__PURE__ */ new Map(), metrics = /* @__PURE__ */ new Map();
  let sequence = 0, tableTimer, urlTimer, selection = 0;
  let activeSeries;
  let initialLoad = true, loadingTimer;
  const loading = document.getElementById("database-loading");
  function loadingState(stage, label = "") {
    loading.querySelector("[data-loading-stage]").textContent = stage;
    loading.querySelector("[data-loading-label]").textContent = label;
  }
  function beginLoading(stage, label) {
    clearTimeout(loadingTimer);
    loadingState(stage, label);
    loading.hidden = !initialLoad;
    if (!initialLoad)
      loadingTimer = setTimeout(() => {
        loading.hidden = false;
      }, 2e3);
    document.getElementById("benchmark-explorer").setAttribute("aria-busy", "true");
  }
  function loadedState() {
    clearTimeout(loadingTimer);
    initialLoad = false;
    loading.hidden = true;
    document.getElementById("benchmark-explorer").setAttribute("aria-busy", "false");
  }
  const mb = (v) => (v / 1e6).toFixed(1) + " MB";
  const ms = (v) => Math.round(v) + " ms";
  function storage() {
    const total = manifest.series.reduce(
      (sum, s) => sum + s.compressed_bytes,
      0
    );
    document.getElementById("storage-summary").textContent = `${manifest.series.length} databases \xB7 ${mb(total)} current data${manifest.storage ? ` \xB7 ${manifest.storage.files} site files` : ""}`;
    const body = document.getElementById("storage-body");
    body.replaceChildren();
    const explanation = document.createElement("p");
    explanation.textContent = "Only the selected dataseries is downloaded and decoded. Revision and view changes query its local SQLite database. Full measurements are kept in the archive.";
    body.append(explanation);
    const table2 = document.createElement("table");
    for (const s of manifest.series) {
      const m = metrics.get(s.id) || {}, tr = document.createElement("tr");
      for (const value of [
        s.label,
        `${s.reports} reports`,
        mb(s.compressed_bytes) + " transferred",
        mb(s.expanded_bytes) + " SQLite",
        m.stage || "Not loaded",
        m.downloadMs !== void 0 ? ms(m.downloadMs) + " download" : "",
        m.decodeMs !== void 0 ? ms(m.decodeMs) + " decode" : "",
        m.openMs !== void 0 ? ms(m.openMs) + " verify/open" : "",
        m.queryMs !== void 0 ? ms(m.queryMs) + " query" : ""
      ]) {
        const td = document.createElement("td");
        td.textContent = value;
        tr.append(td);
      }
      table2.append(tr);
    }
    body.append(table2);
    if (manifest.storage) {
      const retained = document.createElement("p");
      retained.textContent = `${manifest.catalog.length} selectable reports share one renderer. Only current databases are downloaded by the viewer.`;
      body.append(retained);
    }
    const notes = document.createElement("p");
    notes.textContent = "Series databases use zstd. At most two series databases remain open in the worker. Timings describe this browser\u2019s loading, not the measured workloads.";
    body.append(notes);
  }
  storage();
  worker.onmessage = ({ data }) => {
    if (data.progress) {
      metrics.set(data.series, { ...metrics.get(data.series), ...data });
      storage();
      if (data.series === activeSeries)
        loadingState(data.stage, series.get(data.series)?.label);
      return;
    }
    const promise = pending.get(data.id);
    if (!promise) return;
    pending.delete(data.id);
    promise.cleanup?.();
    if (data.error) promise.reject(new Error(data.error));
    else promise.resolve(data.value);
  };
  worker.onerror = (error) => {
    for (const p of pending.values()) {
      p.cleanup?.();
      p.reject(new Error(error.message));
    }
    pending.clear();
  };
  function request(action, entry, document2, signal) {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) {
        reject(new DOMException("Selection changed", "AbortError"));
        return;
      }
      const id = ++sequence;
      const abort = () => {
        pending.delete(id);
        worker.postMessage({ action: "cancel", id });
        reject(new DOMException("Selection changed", "AbortError"));
      };
      pending.set(id, {
        resolve,
        reject,
        cleanup: () => signal?.removeEventListener("abort", abort)
      });
      signal?.addEventListener("abort", abort, { once: true });
      worker.postMessage({
        id,
        action,
        series: series.get(entry.database),
        record: entry.record_id,
        document: document2
      });
    });
  }
  function downloads(actions, catalog, documents) {
    const selector = document.createElement("select");
    selector.setAttribute("aria-label", "Original observation document");
    documents.forEach(
      (doc, index) => selector.add(
        new Option(
          `${doc.paths?.[0] || "Original document " + (index + 1)} \xB7 ${doc.sha.slice(0, 12)} \xB7 ${mb(doc.original_bytes)}`,
          doc.sha
        )
      )
    );
    const download = document.createElement("button");
    download.textContent = "Download original JSON";
    download.onclick = async () => {
      download.disabled = true;
      download.textContent = "Reading original observations\u2026";
      try {
        const { data, sha } = await request(
          "document",
          catalog,
          selector.value
        );
        const url = URL.createObjectURL(
          new Blob([data], { type: "application/json" })
        );
        const a = document.createElement("a");
        a.href = url;
        a.download = `xff-${catalog.commit.slice(0, 10)}-${sha.slice(0, 12)}.json`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1e3);
      } catch (error) {
        document.getElementById("report-status").textContent = error.message;
      } finally {
        download.disabled = false;
        download.textContent = "Download original JSON";
      }
    };
    actions.append(selector, download);
  }
  function report(result) {
    clearTimeout(tableTimer);
    const { catalog, model, documents } = result;
    document.getElementById("report-status").textContent = `${catalog.platform} \xB7 ${catalog.label} \xB7 ${model.rows.length.toLocaleString()} measured comparisons \xB7 ${catalog.binary?.state || "Not recorded"}`;
    if (catalog.source === "parent")
      document.getElementById("report-status").textContent += " \xB7 " + catalog.comparison_role;
    const actions = document.getElementById("report-actions");
    actions.replaceChildren();
    if (documents) {
      downloads(actions, catalog, documents);
    } else if (manifest.retained) {
      const archive = document.createElement("a");
      const { repository, revision } = manifest.retained;
      archive.href = `https://github.com/${repository}/tree/${revision}/benchmarks`;
      archive.textContent = "Retained measurements";
      archive.target = "_blank";
      archive.rel = "noopener";
      actions.append(archive);
    }
    const search = document.createElement("input");
    search.type = "search";
    search.placeholder = "Filter measured cases";
    search.setAttribute("aria-label", "Filter measured cases");
    actions.append(search);
    const host = document.getElementById("report-table");
    function renderRows() {
      host.replaceChildren();
      const table2 = document.createElement("table"), thead = document.createElement("thead"), heading = document.createElement("tr");
      for (const value of [
        "Task",
        "Tree",
        "Workers",
        "Files",
        "Reference",
        "XFF (ms)",
        "Reference (ms)",
        "Reference / XFF"
      ]) {
        const th = document.createElement("th");
        th.textContent = value;
        heading.append(th);
      }
      thead.append(heading);
      table2.append(thead);
      const tbody = document.createElement("tbody"), filter = search.value.toLowerCase();
      for (const row of model.rows) {
        if (filter && !`${row.task} ${row.dataset} ${row.reference} ${row.files} ${row.cpus}`.toLowerCase().includes(filter))
          continue;
        const tr = document.createElement("tr");
        for (const value of [
          row.task,
          row.dataset,
          row.cpus,
          row.files.toLocaleString("en-US"),
          row.reference,
          (row.xff_seconds * 1e3).toFixed(3),
          (row.reference_seconds * 1e3).toFixed(3),
          (1 / row.xff_over_reference).toFixed(3) + "\xD7"
        ]) {
          const td = document.createElement("td");
          td.textContent = String(value);
          tr.append(td);
        }
        tbody.append(tr);
      }
      table2.append(tbody);
      host.append(table2);
    }
    search.oninput = () => {
      clearTimeout(tableTimer);
      renderRows();
    };
    if (initialLoad) renderRows();
    else {
      host.replaceChildren();
      tableTimer = setTimeout(renderRows, 120);
    }
  }
  const provider = {
    async load(entry, signal) {
      const selected = ++selection;
      activeSeries = entry.database;
      beginLoading(
        "Preparing measurement view\u2026",
        series.get(entry.database)?.label
      );
      const id = entry.record_id;
      try {
        let result = loaded.get(id);
        if (!result) {
          try {
            result = await request("report", entry, void 0, signal);
          } catch (error) {
            if (signal?.aborted || !error.message.includes("Database download: HTTP 404"))
              throw error;
            const response2 = await fetch(
              new URL("../database-manifest.json", import.meta.url),
              { cache: "reload", signal }
            );
            if (!response2.ok) throw error;
            const latest = viewerManifest(await response2.json());
            Object.assign(manifest, latest);
            series.clear();
            latest.series.forEach((value) => series.set(value.id, value));
            loaded.clear();
            const updated = latest.catalog.find(
              (value) => value.record_id === resolveRecord(id)
            );
            if (!updated)
              throw new Error(
                "This report was superseded. Reload the history to choose a current report."
              );
            result = await request("report", updated, void 0, signal);
          }
          result.figures = figures(
            result.model,
            result.catalog.allocator_stats
          );
          if (result.catalog.source === "parent") {
            const { rows } = result.model;
            result.figures.overview = {
              parent: result.catalog.comparison_role,
              identical: !!result.catalog.parent_sha256 && result.catalog.binary?.sha256 === result.catalog.parent_sha256,
              cells: rows.length,
              ratio: Math.exp(
                rows.reduce(
                  (sum, row) => sum + Math.log(row.xff_over_reference),
                  0
                ) / rows.length
              )
            };
          }
          if (result.catalog.allocator_summary)
            result.figures.overview = {
              allocator: result.catalog.allocator_summary
            };
          loaded.set(id, result);
          while (loaded.size > 4) loaded.delete(loaded.keys().next().value);
        }
        if (selected !== selection) return result.figures;
        Object.assign(entry, result.catalog);
        report(result);
        const url = new URL(location.href);
        url.searchParams.set("series", entry.database);
        url.searchParams.set("report", id);
        clearTimeout(urlTimer);
        const updateURL = () => history.replaceState(null, "", url);
        if (initialLoad) updateURL();
        else urlTimer = setTimeout(updateURL, 120);
        return result.figures;
      } catch (error) {
        if (selected === selection && error.name !== "AbortError")
          document.getElementById("report-status").textContent = "Could not load measurements: " + error.message;
        throw error;
      } finally {
        if (selected === selection)
          requestAnimationFrame(
            () => requestAnimationFrame(() => {
              if (selected === selection) loadedState();
            })
          );
      }
    }
  };
  const requested = new URL(location.href).searchParams.get("report");
  const legacy = new URL(location.href).searchParams.get("path");
  const initial = resolveRecord(requested || manifest.legacy_paths?.[legacy]);
  if (legacy && !initial)
    document.querySelector("header p").textContent = "This historical URL has no active report. Showing the latest available history; select a dataset and version below.";
  window.XffBenchmarkHistory(
    document.getElementById("benchmark-explorer"),
    manifest.catalog,
    { provider, initialRecord: initial }
  );
}
start().catch((error) => {
  const panel = document.getElementById("database-loading");
  panel.hidden = false;
  panel.querySelector(".loading-spinner").remove();
  panel.querySelector("[data-loading-stage]").textContent = "Unable to load benchmark history";
  panel.querySelector("[data-loading-label]").textContent = error.message;
});
