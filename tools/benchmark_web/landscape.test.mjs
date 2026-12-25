// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { test } from "node:test";
import { chromium } from "playwright";
import { figures as databaseFigures } from "./database_figures.js";

const tools = fileURLToPath(new URL("..", import.meta.url));
const bundle = fileURLToPath(new URL("dist/landscape.js", import.meta.url));
const options = {
  headless: true,
  args: ["--enable-webgl", "--ignore-gpu-blocklist"],
};
if (process.env.CHROME_PATH) options.executablePath = process.env.CHROME_PATH;

test("database chart coordinates match the Python renderer for all orders and scales", () => {
  const fixture = JSON.parse(
    execFileSync(
      process.env.PYTHON || "python3",
      [
        "-c",
        `
import json, sys
sys.path.insert(0, sys.argv[1])
import benchmark_landscape as landscape
import benchmark_matrix as matrix
from benchmark_landscape_test import report
r=report((1,3,10))
r['tasks'].pop(4)
rows=matrix.relative_results(r)
order=landscape.common_task_order([rows])
order['pairs'].append(['unmeasured future workload','find'])
model=dict(rows=rows,normalization={},order=order,overview={},counts=r['contract']['file_counts'],
           cpus=r['contract']['cpu_counts'],allocations={str(n):matrix.allocation_label(r,n) for n in r['contract']['cpu_counts']},
           title=matrix.platform_title(r))
print(json.dumps(dict(model=model,expected=landscape.figures(r,{},order))))
`,
        tools,
      ],
      { encoding: "utf8" },
    ),
  );
  const actual = databaseFigures(fixture.model);
  const stats = Object.fromEntries(
    fixture.model.rows.map((row) => [
      [row.task, row.dataset, row.files, row.cpus].join("/"),
      { paired_ratio: 0.96, paired_interval: [0.9, 1.03], rss_ratio: 1.02 },
    ]),
  );
  const comparison = databaseFigures(fixture.model, stats);
  const hover = comparison.similarity.percent.data
    .filter((trace) => trace.type === "surface")
    .flatMap((trace) => trace.text.flat())
    .find((text) => typeof text === "function");
  assert.match(hover(), /0.900 to 1.030/);
  assert.match(hover(), /1.020/);
  function compareViews(actual, expected) {
    for (const order of ["similarity", "average", "alphabetical"])
      for (const scale of ["percent", "factor"]) {
        const source = expected[order][scale].data.filter(
          (row) => row.type === "surface",
        );
        const target = actual[order][scale].data.filter(
          (row) => row.type === "surface",
        );
        assert.equal(target.length, source.length);
        target.forEach((row, index) => {
          for (const axis of ["x", "y", "z", "surfacecolor"])
            assert.deepEqual(
              row[axis],
              source[index][axis],
              `${order}/${scale}/${index}/${axis}`,
            );
        });
      }
  }
  compareViews(actual, fixture.expected);
  assert.equal(actual.allocation_pairs.length, 3);
  actual.allocation_pairs.forEach((pair, index) => {
    assert.equal(pair.value, fixture.expected.allocation_pairs[index].value);
    compareViews(
      pair.figures,
      fixture.expected.allocation_pairs[index].figures,
    );
  });
});

test("series database browser shows loading, reuses data and downloads exact originals", async () => {
  const temporary = mkdtempSync(join(tmpdir(), "xff-database-browser-"));
  execFileSync(process.env.PYTHON || "python3", [
    "-c",
    `
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import benchmark_database as database
import benchmark_extended_records as records
import benchmark_extended_site as site
from benchmark_extended_test_support import ExtendedFixture
fixture=ExtendedFixture()
root=Path(sys.argv[2]);(root/'index.html').write_text('<h1>History</h1>');(root/'catalog.json').write_text('[]')
for revision in fixture.revisions:
 record=records.make_record(fixture.contract,revision,fixture.rows(revision),fixture.builds,'linux','x86_64','synthetic-only','fixed-anchor',retention_reference='synthetic retained executable')
 path=records.retain(root,record)
 path.with_name('proof.json').write_text('{ "proof": "unchanged bytes" }'+chr(10))
fixture.contract['recipe']=site.suite.DENSE_RECIPE
paired=fixture.record(origin='ci',comparison='parent')
records.retain(root,paired,fixture.source())
site.publish(root)
database.publish(root,Path(sys.argv[1])/'benchmark_web/dist',preview_exports=True)
fixture.close()
`,
    tools,
    temporary,
  ]);
  const manifest = JSON.parse(
    readFileSync(join(temporary, "database-manifest.json"), "utf8"),
  );
  const first = manifest.catalog.find((row) =>
    row.platform.includes("Traditional tools"),
  );
  const requests = [];
  let staleManifest = false;
  const server = createServer((request, response) => {
    try {
      const name = new URL(request.url, "http://localhost").pathname;
      requests.push(name);
      let file = readFileSync(
        join(temporary, name === "/" ? "index.html" : name),
      );
      if (name === "/database-manifest.json" && staleManifest) {
        staleManifest = false;
        const stale = structuredClone(manifest);
        stale.series.forEach((series) => {
          (series.preview ?? series).file = "data/superseded.sqlite.zst";
        });
        file = JSON.stringify(stale);
      }
      response.setHeader(
        "Content-Type",
        name.endsWith(".js")
          ? "text/javascript"
          : name.endsWith(".json")
            ? "application/json"
            : name.endsWith(".wasm")
              ? "application/wasm"
              : name.endsWith(".css")
                ? "text/css"
                : "application/octet-stream",
      );
      if (name === "/" || name.endsWith(".html"))
        response.setHeader("Content-Type", "text/html");
      if (name.endsWith(".sqlite.zst"))
        setTimeout(() => response.end(file), 300);
      else response.end(file);
    } catch {
      response.writeHead(404);
      response.end();
    }
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const browser = await chromium.launch(options);
  try {
    const page = await browser.newPage({ acceptDownloads: true });
    await page.addInitScript(() => {
      const postMessage = Worker.prototype.postMessage;
      Worker.prototype.postMessage = function (message, ...args) {
        if (window.holdReport && message.action === "report") {
          window.releaseReport = () => postMessage.call(this, message, ...args);
          return;
        }
        return postMessage.call(this, message, ...args);
      };
    });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const url = `http://127.0.0.1:${server.address().port}/?report=${first.record_id}`;
    let releaseDatabase;
    const heldDatabase = new Promise((resolve) => {
      releaseDatabase = resolve;
    });
    await page.route("**/*.sqlite.zst", async (route) => {
      await heldDatabase;
      return route.continue();
    });
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.locator("#database-loading").waitFor({ state: "visible" });
    assert.ok(await page.locator(".loading-spinner").isVisible());
    releaseDatabase();
    await page.locator("#database-loading").waitFor({ state: "hidden" });
    assert.equal(
      await page.locator("[data-control=platform]").inputValue(),
      first.platform,
    );
    assert.equal(await page.locator("#report-table tbody tr").count(), 8);
    assert.ok(
      requests.some(
        (path) =>
          path.startsWith("/downloads/") && path.endsWith(".sqlite.zst"),
      ),
    );
    assert.equal(
      requests.some((path) => path.startsWith("/data/")),
      false,
    );
    const fetches = requests.filter((path) =>
      path.endsWith(".sqlite.zst"),
    ).length;
    await page.evaluate(() => {
      window.loaderShown = false;
      new MutationObserver(() => {
        if (!document.getElementById("database-loading").hidden)
          window.loaderShown = true;
      }).observe(document.getElementById("database-loading"), {
        attributes: true,
        attributeFilter: ["hidden"],
      });
    });
    const initialReport = new URL(page.url()).searchParams.get("report");
    await page.locator("[data-control=version]").evaluate((el) => {
      el.value = "1";
      el.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await page.waitForFunction(
      (previous) =>
        new URL(location.href).searchParams.get("report") !== previous,
      initialReport,
    );
    await page.locator("#database-loading").waitFor({ state: "hidden" });
    assert.equal(await page.evaluate(() => window.loaderShown), false);
    // Multiple inputs in one turn must finish the first chart and then draw
    // the newest selection, even when intermediate requests would be stale.
    const drawn = await page.evaluate(async () => {
      const slider = document.querySelector("[data-control=version]");
      const chart = document.querySelector("[data-chart]");
      const original = chart.dataset.commit;
      const commits = [];
      const observer = new MutationObserver(() => {
        commits.push(chart.dataset.commit);
      });
      observer.observe(chart, {
        attributes: true,
        attributeFilter: ["data-commit"],
      });
      for (const index of [0, 1, 0, 1]) {
        slider.value = String(index);
        slider.dispatchEvent(new Event("input", { bubbles: true }));
      }
      for (let i = 0; i < 60 && commits.length < 2; ++i)
        await new Promise(requestAnimationFrame);
      observer.disconnect();
      return { original, commits };
    });
    assert.equal(drawn.commits.length, 2);
    assert.notEqual(drawn.commits[0], drawn.original);
    assert.equal(drawn.commits[1], drawn.original);
    const other = manifest.catalog.find(
      (row) => row.local && row.platform !== first.platform,
    );
    await page.evaluate(() => {
      window.holdReport = true;
    });
    await page.locator("[data-control=platform]").selectOption(other.platform);
    await page.waitForFunction(
      () => typeof window.releaseReport === "function",
    );
    await page.waitForTimeout(1200);
    assert.equal(await page.locator("#database-loading").isVisible(), false);
    await page.locator("#database-loading").waitFor({ state: "visible" });
    await page.evaluate(() => {
      window.holdReport = false;
      window.releaseReport();
    });
    await page.locator("#database-loading").waitFor({ state: "hidden" });
    assert.equal(
      requests.filter((path) => path.endsWith(".sqlite.zst")).length,
      fetches,
    );
    const downloadPromise = page.waitForEvent("download");
    await page
      .getByRole("button", { name: "Download original JSON", exact: true })
      .click();
    const download = await downloadPromise;
    const path = join(temporary, "download.json");
    await download.saveAs(path);
    const value = JSON.parse(readFileSync(path, "utf8"));
    assert.equal(value.kind, "extended-production");
    assert.equal(value.origin, "local");
    const proof = page
      .locator("#report-actions option")
      .filter({ hasText: "proof.json" })
      .first();
    await page
      .getByLabel("Original observation document")
      .selectOption(await proof.getAttribute("value"));
    const proofDownloadPromise = page.waitForEvent("download");
    await page
      .getByRole("button", { name: "Download original JSON", exact: true })
      .click();
    const proofDownload = await proofDownloadPromise;
    await proofDownload.saveAs(path);
    assert.equal(
      readFileSync(path, "utf8"),
      '{ "proof": "unchanged bytes" }\n',
    );
    assert.equal(errors.length, 0, errors.join("\n"));
    assert.equal(
      requests.some(
        (path) =>
          path.endsWith("/report.json") || path.endsWith("landscape.json"),
      ),
      false,
    );
    const paired = manifest.catalog.find((row) => row.source === "parent");
    const source = page.locator("[data-control=source]");
    const timing = page.locator("[data-control=normalization]");
    const range = page.locator("[data-control=range]");
    await range.selectOption("0.5");
    await timing.selectOption("reference");
    await source.selectOption("parent");
    await page.waitForFunction(
      (id) => new URL(location.href).searchParams.get("report") === id,
      paired.record_id,
    );
    assert.equal(await range.inputValue(), "0.1");
    await range.selectOption("0.05");
    assert.equal(await timing.inputValue(), "raw");
    assert.ok(await timing.isDisabled());
    assert.match(
      await page.locator("[data-overview]").textContent(),
      /100.00%/,
    );
    assert.match(
      await page.locator("[data-comparison-role]").textContent(),
      /Parent PR #2/,
    );
    assert.equal(await page.locator("#report-table tbody tr").count(), 8);
    assert.equal(
      await page.locator("#report-table tbody td").nth(4).innerText(),
      "xff-parent",
    );
    const transfers = requests.filter((path) =>
      path.endsWith(".sqlite.zst"),
    ).length;
    await source.selectOption("merged");
    await page.waitForFunction(
      () =>
        document.querySelector("#report-table tbody td:nth-child(5)")
          ?.textContent === "find",
    );
    assert.equal(await range.inputValue(), "0.5");
    assert.equal(await timing.inputValue(), "reference");
    assert.ok(await timing.isEnabled());
    assert.equal(
      requests.filter((path) => path.endsWith(".sqlite.zst")).length,
      transfers,
    );
    staleManifest = true;
    const freshPage = await browser.newPage();
    freshPage.on("pageerror", (error) => errors.push(error.message));
    await freshPage.goto(url, {
      waitUntil: "domcontentloaded",
      timeout: 60000,
    });
    await freshPage
      .locator("#database-loading")
      .waitFor({ state: "hidden", timeout: 60000 });
    assert.equal(await freshPage.locator("#report-table tbody tr").count(), 8);
    assert.ok(requests.includes("/data/superseded.sqlite.zst"));

    // Stage a real public copy with the same renderer, including the parent
    // report. No detailed samples or file index are available to the worker.
    execFileSync(process.env.PYTHON || "python3", [
      join(tools, "benchmark_database_storage.py"),
      "stage-deployment",
      temporary,
      "--renderer-dir",
      join(tools, "benchmark_web/dist"),
      "--repository",
      "mboworks/xff",
      "--revision",
      "c".repeat(40),
    ]);
    const deployed = await browser.newPage();
    deployed.on("pageerror", (error) => errors.push(error.message));
    await deployed.goto(url);
    await deployed.locator("#database-loading").waitFor({ state: "hidden" });
    assert.equal(await deployed.locator("#report-table tbody tr").count(), 8);
    assert.equal(await deployed.locator("#report-actions button").count(), 0);
    assert.equal(
      await deployed
        .getByRole("link", { name: "Retained measurements" })
        .getAttribute("href"),
      "https://github.com/mboworks/xff/tree/" + "c".repeat(40) + "/benchmarks",
    );
    await deployed.getByLabel("Filter measured cases").fill("unmatched");
    assert.equal(await deployed.locator("#report-table tbody tr").count(), 0);
    await deployed.getByLabel("Filter measured cases").fill("");
    assert.equal(await deployed.locator("#report-table tbody tr").count(), 8);
    await deployed.locator("[data-control=source]").selectOption("parent");
    await deployed.waitForFunction(
      (id) => new URL(location.href).searchParams.get("report") === id,
      paired.record_id,
    );
    assert.match(
      await deployed.locator("[data-overview]").textContent(),
      /Same-job comparison/,
    );
    assert.ok(await deployed.locator("[data-chart] canvas").count());
    assert.equal(errors.length, 0, errors.join("\n"));
  } finally {
    await browser.close();
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
    rmSync(temporary, { recursive: true, force: true });
  }
});

test("offline chart: picking, highlights, sorting, scale, orbit, resize and collapse", async () => {
  const temporary = mkdtempSync(join(tmpdir(), "xff-landscape-"));
  const browser = await chromium.launch(options);
  try {
    const output = join(temporary, "report.html");
    execFileSync(process.env.PYTHON || "python3", [
      "-c",
      `
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from benchmark_landscape import render
from benchmark_landscape_test import report
data = report()
for task in data['tasks']:
    task['name'] = 'z-fast' if task['name'] == 'fast' else 'a-slow'
    task['participants']['rg']['samples'][0]['elapsed_seconds'] *= (1 + task['files'] / 10000 + task['cpus'] / 100 + (0.01 if task['dataset'] == 'deep' else 0))
Path(sys.argv[3]).write_text(render(data, Path(sys.argv[2]).read_text()))
`,
      tools,
      bundle,
      output,
    ]);
    const page = await browser.newPage({
      viewport: { width: 1400, height: 1200 },
    });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => {
      if (message.type() === "error") errors.push(message.text());
    });
    const network = [];
    await page.route(/^https?:/, (route) => {
      network.push(route.request().url());
      return route.abort();
    });
    await page.goto(pathToFileURL(output).href);
    await page.waitForFunction(() => typeof chart !== "undefined");
    assert.equal(await page.locator("#landscape canvas").count(), 1);
    assert.equal(await page.locator("#range").inputValue(), "1");
    assert.equal(
      await page.locator("#landscape").getAttribute("data-range"),
      "100",
    );
    await page.selectOption("#metric", "factor");
    assert.equal(
      await page.locator("#landscape").getAttribute("data-range"),
      "1",
    );
    await page.selectOption("#range", "auto");
    await page.selectOption("#normalization", "raw");
    for (const order of ["similarity", "average", "alphabetical"]) {
      for (const metric of ["percent", "factor"]) {
        await page.selectOption("#task-order", order);
        await page.selectOption("#metric", metric);
        if (metric === "factor") {
          assert.deepEqual(
            await page
              .locator(".landscape-legend-ticks span")
              .allTextContents(),
            await page.evaluate(
              (order) => figures[order].factor.layout.scene.yaxis.ticktext,
              order,
            ),
          );
        }
        const point = await page.evaluate(() => {
          const root = document.getElementById("landscape");
          for (let y = 100; y < root.clientHeight - 100; y += 12) {
            for (let x = 100; x < root.clientWidth - 100; x += 12) {
              const point = chart.pick(x, y);
              if (point) return { x, y, ...point, position: undefined };
            }
          }
          return null;
        });
        assert.ok(point, `pick in ${order}/${metric}`);
        const matches = await page.evaluate(
          ({ order, metric, point }) => {
            const surface = figures[order][metric].data.find(
              (surface) => surface.name === point.surface,
            );
            return surface.text[point.row][point.column];
          },
          { order, metric, point },
        );
        assert.equal(point.text, matches);
        await page.locator("#landscape").scrollIntoViewIfNeeded();
        const box = await page.locator("#landscape canvas").boundingBox();
        await page.mouse.move(box.x + point.x, box.y + point.y);
        assert.equal(await page.locator(".hover-axis-value").count(), 1);
        const hoverTable = page.locator(".landscape-hover-table");
        assert.equal(await hoverTable.isVisible(), true);
        const hoverPanel = page.locator(".landscape-hover-panel");
        const hoverBounds = await hoverPanel.boundingBox();
        assert.equal(hoverBounds.x + hoverBounds.width, box.x + box.width - 12);
        assert.equal(hoverBounds.y, box.y + 12);
        assert.equal(
          await hoverPanel.evaluate(
            (element) => getComputedStyle(element).pointerEvents,
          ),
          "none",
        );
        assert.deepEqual(
          (await hoverTable.locator("th").allTextContents()).slice(0, 5),
          ["Task", "Tree", "Allocation", "File count", "Reference tool"],
        );
        assert.equal(
          await hoverTable
            .locator("th")
            .first()
            .evaluate((element) => getComputedStyle(element).textAlign),
          "left",
        );
        assert.equal(
          await hoverTable
            .locator("td")
            .first()
            .evaluate((element) => getComputedStyle(element).textAlign),
          "right",
        );
        const indicator = page.locator(".landscape-legend-marker");
        assert.equal(await indicator.isVisible(), true);
        const expectedPosition = await page.evaluate(
          ({ point, order, metric }) => {
            const figure = figures[order][metric];
            const extent = Math.max(
              ...(
                figure.layout.scene.yaxis.range ||
                figure.data.flatMap((surface) => surface.y.flat())
              ).map(Math.abs),
              0.01,
            );
            return ((point.value + extent) / (2 * extent)) * 100;
          },
          { point, order, metric },
        );
        assert.ok(
          Math.abs(
            (await indicator.evaluate((element) =>
              Number.parseFloat(element.style.left),
            )) - expectedPosition,
          ) < 0.001,
        );
        assert.ok(
          await page
            .locator("#landscape span")
            .evaluateAll(
              (elements) =>
                elements.filter(
                  (element) => element.style.fontWeight === "bold",
                ).length >= 2,
            ),
        );
        await page.mouse.move(0, 0);
        assert.equal(await page.locator(".hover-axis-value").count(), 0);
        assert.equal(await indicator.isVisible(), false);
      }
    }
    const originalFigures = await page.evaluate(() => JSON.stringify(figures));
    for (const metric of ["percent", "factor"]) {
      await page.selectOption("#metric", metric);
      for (const range of ["0.2", "0.5", "1", "2"]) {
        await page.selectOption("#range", range);
        const extent = Number(range) * (metric === "percent" ? 100 : 1);
        assert.equal(
          await page.locator("#landscape").getAttribute("data-range"),
          String(extent),
        );
        assert.deepEqual(
          await page.locator(".landscape-legend-ticks span").allTextContents(),
          [-extent, -extent / 2, 0, extent / 2, extent].map(
            (value) =>
              `${metric === "factor" && value > 0 ? "+" : ""}${value}${metric === "percent" ? "%" : ""}`,
          ),
        );
      }
      await page.selectOption("#range", "0.2");
      const scan = async () =>
        page.evaluate(() => {
          const root = document.getElementById("landscape");
          for (let y = 40; y < root.clientHeight; y += 12)
            for (let x = 40; x < root.clientWidth; x += 12) {
              const point = chart.pick(x, y);
              if (point)
                return {
                  value: point.value,
                  y: point.position.y,
                  text: point.text,
                };
            }
          return null;
        });
      const capped = await scan();
      assert.ok(capped);
      assert.equal(Math.abs(capped.y), 2);
      assert.ok(capped.text.includes("Capped at"));
      await page.selectOption("#overflow", "cut");
      assert.equal(await scan(), null);
      await page.selectOption("#overflow", "cap");
    }
    await page.selectOption("#range", "auto");
    await page.selectOption("#metric", "percent");
    const threshold = page.locator(".landscape-threshold-slider");
    assert.equal(await threshold.isVisible(), true);
    assert.equal(await threshold.inputValue(), "0");
    assert.equal(
      await page.getByLabel("Lower performance threshold").isDisabled(),
      true,
    );
    await threshold.fill("50");
    assert.ok(
      Math.abs(
        Number(await page.locator("#landscape").getAttribute("data-minimum")),
      ) < 0.001,
    );
    const filtered = await page.evaluate(() => {
      const result = [];
      for (let y = 100; y < 800; y += 20)
        for (
          let x = 100;
          x < document.querySelector("#landscape").clientWidth;
          x += 20
        ) {
          const point = chart.pick(x, y);
          if (point) result.push(point.value);
        }
      return result;
    });
    assert.ok(filtered.length > 0);
    assert.ok(filtered.every((value) => value >= 0));
    await page.getByLabel("Raise performance threshold").click();
    assert.equal(await threshold.inputValue(), "51");
    await page.mouse.move(0, 0);
    assert.notEqual(
      await page.locator("#landscape").getAttribute("data-minimum"),
      null,
    );
    const captureCanvas = () =>
      page.evaluate(() => {
        chart.resize();
        return document.querySelector("#landscape canvas").toDataURL();
      });
    assert.equal(
      await page.locator(".landscape-preview-opacity").inputValue(),
      "0.5",
    );
    assert.deepEqual(
      await page.locator(".landscape-preview-opacity option").allTextContents(),
      ["50% transparent", "75% transparent", "Hide"],
    );
    assert.equal(
      await page.locator(".landscape-preview-plane").isChecked(),
      true,
    );
    await page.locator(".landscape-preview-plane").uncheck();
    assert.equal(await threshold.isVisible(), true);
    assert.notEqual(
      await page.locator("#landscape").getAttribute("data-minimum"),
      null,
    );
    await threshold.fill("0");
    const unfilteredImage = await captureCanvas();
    const legendBox = await page
      .locator(".landscape-legend-scale")
      .boundingBox();
    await threshold.fill("25");
    const savedMinimum = await page
      .locator("#landscape")
      .getAttribute("data-minimum");
    const previews = [];
    for (const value of ["0", "0.5", "0.25"]) {
      await page.selectOption(".landscape-preview-opacity", value);
      await page.mouse.move(0, 0);
      const sliderImage = await captureCanvas();
      await page.mouse.move(
        legendBox.x + legendBox.width / 2,
        legendBox.y + legendBox.height / 2,
      );
      assert.equal(await threshold.inputValue(), "25");
      previews.push(await captureCanvas());
      await page.mouse.move(0, 0);
      assert.equal(await threshold.inputValue(), "25");
      assert.equal(
        await page.locator("#landscape").getAttribute("data-minimum"),
        savedMinimum,
      );
      assert.equal(await captureCanvas(), sliderImage);
    }
    assert.equal(
      new Set(previews).size,
      3,
      "hide and both transparency levels render differently",
    );
    await page.locator(".landscape-preview-plane").check();
    assert.equal(await threshold.isVisible(), true);
    await threshold.fill("50");
    assert.notEqual(
      await captureCanvas(),
      previews[2],
      "threshold plane is rendered",
    );
    assert.equal(await page.locator(".hover-axis-value").textContent(), "0%");
    for (const metric of ["percent", "factor"]) {
      await page.selectOption("#metric", metric);
      await page.selectOption("#range", "1");
      await page.locator(".landscape-threshold-slider").fill("63");
      assert.equal(
        await page.locator(".hover-axis-value").textContent(),
        metric === "percent" ? "26%" : "0.26",
      );
      const beforeOrbit = await page.locator(".hover-axis-value").boundingBox();
      await page.locator("#landscape canvas").focus();
      await page.keyboard.press("ArrowRight");
      assert.equal(await page.locator(".hover-axis-value").isVisible(), true);
      assert.notDeepEqual(
        await page.locator(".hover-axis-value").boundingBox(),
        beforeOrbit,
      );
      await page.keyboard.press("Home");
      await page.mouse.move(0, 0);
      assert.notEqual(
        await page.locator("#landscape").getAttribute("data-minimum"),
        null,
      );
    }
    await page.locator(".landscape-preview-plane").uncheck();
    await page.selectOption("#metric", "percent");
    await page.selectOption("#range", "auto");
    await threshold.fill("0");
    await page.selectOption(".landscape-preview-opacity", "0.5");
    await page.mouse.move(0, 0);
    assert.equal(await captureCanvas(), unfilteredImage);
    await page.locator(".landscape-preview-plane").uncheck();
    await page.selectOption("#metric", "factor");
    assert.equal(
      await page.locator(".landscape-preview-opacity").inputValue(),
      "0.5",
    );
    assert.equal(
      await page.locator(".landscape-preview-plane").isChecked(),
      false,
    );
    assert.equal(
      await page.evaluate(() => JSON.stringify(figures)),
      originalFigures,
    );
    // Small-extent color scales have fewer stops and must still compile on the GPU.
    await page.evaluate(() => {
      const figure = structuredClone(figures.similarity.percent);
      figure.layout.coloraxis.colorscale = [
        [0, "#ff3030"],
        [0.25, "#24477b"],
        [0.5, "#3269b5"],
        [0.75, "#24477b"],
        [1, "#35ef69"],
      ];
      figures.small = { percent: figure };
      chart.update("small", "percent");
    });
    await page.locator("#landscape canvas").focus();
    for (let index = 0; index < 55; index++)
      await page.keyboard.press("ArrowRight");
    await page.keyboard.press("Home");
    await page.setViewportSize({ width: 700, height: 1000 });
    await page.waitForFunction(
      () =>
        document.querySelector("#landscape canvas").clientWidth ===
        document.getElementById("landscape").clientWidth,
    );
    await page.locator("#landscape-panel > summary").click();
    assert.equal(await page.locator("#landscape canvas").isVisible(), false);
    await page.locator("#landscape-panel > summary").click();
    assert.equal(await page.locator("#landscape canvas").isVisible(), true);
    assert.deepEqual(network, []);
    assert.deepEqual(errors, []);
    await page.evaluate(() => chart.dispose());
    assert.equal(await page.locator("#landscape canvas").count(), 0);
    const fallback = await browser.newPage();
    await fallback.addInitScript(() => {
      const getContext = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (type, ...args) {
        return type.startsWith("webgl")
          ? null
          : getContext.call(this, type, ...args);
      };
    });
    await fallback.goto(pathToFileURL(output).href);
    assert.match(
      await fallback.locator("#landscape").innerText(),
      /requires WebGL2/,
    );
    assert.ok((await fallback.locator("table").count()) > 0);
    await fallback.selectOption("#metric", "factor");
  } finally {
    await browser.close();
    rmSync(temporary, { recursive: true, force: true });
  }
});

test("history platform/version controls preserve selection and recover from loading errors", async () => {
  const temporary = mkdtempSync(join(tmpdir(), "xff-explorer-"));
  execFileSync(process.env.PYTHON || "python3", [
    "-c",
    `
import sys, json, hashlib, io
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from benchmark_landscape import publish, history_panel
from benchmark_landscape_test import report, preview_report
from benchmark_provenance import verify_retention
root = Path(sys.argv[3])
(root / 'index.html').write_text('<h1>Benchmark history</h1><table><tr><td>Original</td></tr></table>')
(root / 'version-links.json').write_text(json.dumps({'a' * 40: [dict(label='PR #12', href='https://github.com/owner/project/pull/12')], 'b' * 40: [dict(label='Release v1.0.0', href='https://github.com/owner/project/releases/tag/v1.0.0')]}))
for run, platform, commit in [(1, 'linux', 'a'), (2, 'linux', 'b'), (3, 'macos', 'a'), (5, 'linux', 'e')]:
    folder = root / 'runs' / str(run) / '1' / platform
    folder.mkdir(parents=True)
    source = dict(id=run, run_attempt=1, head_sha=commit * 40, head_branch='main', created_at=f'2026-09-{run:02d}T00:00:00Z')
    data = dict(tool_comparisons=report(), platform=platform, source=source)
    if platform == 'linux' and run != 5:
        data['tool_comparisons']['contract']['affinity_by_cpu_count'] = {'1': [0], '4': [0, 1, 2, 3]}
    if platform == 'macos':
        data.update(kind='backfill', purpose='ci-replacement', head=commit * 40,
                    revision={'date': source['created_at']}, completed_at='2026-10-02T12:00:00Z')
    (folder / 'report.json').write_text(json.dumps(data))
    (folder / 'index.html').write_text('<h1>Report</h1>')
folder = root / 'local/macos-test/batch' / ('c' * 40)
folder.mkdir(parents=True)
local_report = report(cpus=(1, 3, 10))
local_report['contract']['machine'] = 'arm64'
binary_hash = hashlib.sha256(b'original executable').hexdigest()
local_report['tools'] = {'xff': {'sha256': binary_hash}}
# Sort the uncapped record first so selecting Linux must use CPU policy, regardless of timezone.
local_record = dict(tool_comparisons=local_report,
    platform='macos', kind='backfill', purpose='local-addition', series='macos-test', head='c' * 40,
    build={'revision': 'c' * 40, 'sha256': binary_hash},
    revision=dict(date='2026-08-31T00:00:00Z'), completed_at='2026-10-02T00:00:00Z')
local_record['binary_verification'] = verify_retention(local_record, io.BytesIO(b'original executable'), 'original test retention')
(folder / 'report.json').write_text(json.dumps(local_record))
(folder / 'index.html').write_text('<h1>Local report</h1>')
folder = root / 'previews/952/4/1/linux'
folder.mkdir(parents=True)
(folder / 'report.json').write_text(json.dumps(dict(tool_comparisons=preview_report(), platform='linux',
    kind='pr-preview', pull_number=952, head='d' * 40, branch_head='e' * 40, base='b' * 40,
    source=dict(id=4, run_attempt=1, head_branch='feature', event='pull_request',
                pull_requests=[{'number': 952}], created_at='2026-10-03T00:00:00Z'))))
publish(root, Path(sys.argv[2]).read_text(), [folder / 'report.json'])
experiments = [dict(row, source='experiment', source_label='Unmerged experiments', comparison_role='Candidate')
               for row in json.loads((root / 'catalog.json').read_text()) if row.get('source') == 'pr-952']
(root / 'experiments.html').write_text(history_panel(experiments, include_overview=False))
`,
    tools,
    bundle,
    temporary,
  ]);
  const server = createServer((request, response) => {
    try {
      const file = new URL(request.url, "http://localhost").pathname;
      response.setHeader(
        "Content-Type",
        file.endsWith(".js")
          ? "text/javascript"
          : file.endsWith(".json")
            ? "application/json"
            : "text/html",
      );
      response.end(
        readFileSync(join(temporary, file === "/" ? "index.html" : file)),
      );
    } catch {
      response.writeHead(404);
      response.end();
    }
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const browser = await chromium.launch(options);
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let releaseInitial;
    const initialResponse = new Promise((resolve) => {
      releaseInitial = resolve;
    });
    await page.route("**/landscape.json", async (route) => {
      await initialResponse;
      await route.continue();
    });
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    const foldControl = page.locator("h1 [data-history-chart-toggle]");
    assert.equal(await foldControl.count(), 1);
    assert.equal(await foldControl.getAttribute("aria-expanded"), "true");
    assert.equal(await foldControl.textContent(), "Hide chart");
    assert.equal(
      await page
        .getByText("Comparison landscape history", { exact: true })
        .count(),
      0,
    );
    assert.equal(
      await page
        .getByText("3D comparison chart (show/hide)", { exact: true })
        .count(),
      0,
    );
    const titleBox = await page.locator("h1").boundingBox();
    const foldBox = await foldControl.boundingBox();
    assert.ok(foldBox.x > titleBox.x + titleBox.width / 2);
    await foldControl.focus();
    await page.keyboard.press("Enter");
    assert.equal(await foldControl.getAttribute("aria-expanded"), "false");
    assert.equal(await foldControl.textContent(), "Show chart");
    assert.equal(await page.locator("[data-chart]").isVisible(), false);
    assert.equal(
      await page.getByText("Original", { exact: true }).isVisible(),
      true,
    );
    await page.keyboard.press("Space");
    assert.equal(await foldControl.getAttribute("aria-expanded"), "true");
    assert.equal(await page.locator("[data-chart]").isVisible(), true);
    assert.equal(
      await page
        .locator("[data-chart]")
        .evaluate((element) => element.clientHeight),
      850,
    );
    assert.equal(await page.locator("[data-chart] canvas").count(), 0);
    releaseInitial();
    await page.waitForFunction(() =>
      document.querySelector("[data-chart] canvas"),
    );
    await page.unroute("**/landscape.json");
    const waitCommit = (commit) =>
      page.waitForFunction(
        (commit) =>
          document.querySelector("[data-chart]").dataset.commit === commit &&
          !document.querySelector("[data-chart]").hasAttribute("aria-busy"),
        commit.repeat(40),
      );
    const datasets = page.locator('[data-control="platform"]');
    assert.equal(await datasets.inputValue(), "linux");
    assert.deepEqual(
      await datasets
        .locator("optgroup")
        .evaluateAll((groups) => groups.map((group) => group.label)),
      ["CPU capped", "Worker requests only"],
    );
    await waitCommit("b");
    assert.equal(
      await page.locator('[data-control="range"]').inputValue(),
      "1",
    );
    assert.equal(
      await page.locator("[data-chart]").getAttribute("data-range"),
      "100",
    );
    assert.equal(
      await page.locator("[data-version-links] a").getAttribute("href"),
      "https://github.com/owner/project/releases/tag/v1.0.0",
    );
    const slider = page.locator('[data-control="version"]');
    const host = page.locator("[data-chart]");
    const versionPanel = page.locator("[data-version-panel]");
    const legendPanel = page.locator(".landscape-legend-panel");
    const panelBox = await versionPanel.boundingBox();
    const legendBox = await legendPanel.boundingBox();
    const chartBox = await host.boundingBox();
    assert.equal(
      await versionPanel.locator(":scope > summary").textContent(),
      "Version",
    );
    assert.equal(
      await legendPanel.locator("summary").textContent(),
      "Performance: %",
    );
    for (const name of ["metric", "range", "overflow"])
      assert.equal(
        await legendPanel.locator(`[data-control="${name}"]`).count(),
        1,
      );
    assert.equal(panelBox.x, chartBox.x + 12);
    const viewBox = await page.locator("[data-view-panel]").boundingBox();
    assert.ok(panelBox.y >= viewBox.y + viewBox.height + 8);
    assert.equal(legendBox.x, panelBox.x);
    assert.ok(legendBox.y >= panelBox.y + panelBox.height + 8);
    assert.equal(
      await versionPanel.locator('[data-control="version"]').count(),
      1,
    );
    const versionControl = versionPanel.locator(".landscape-version-control");
    const versionControlBox = await versionControl.boundingBox();
    assert.ok(versionControlBox.width >= panelBox.width - 18);
    assert.equal(await page.getByLabel("Next version").isDisabled(), true);
    assert.equal(await page.getByLabel("Previous version").isDisabled(), false);
    assert.equal(
      await page.locator("[data-version-count]").textContent(),
      "2 of 2",
    );
    assert.equal(await page.locator("[data-platform]").textContent(), "linux");
    assert.equal(
      await page.locator("[data-binary-state]").textContent(),
      "Not recorded",
    );
    assert.equal(
      await page.locator("[data-binary-hash]").textContent(),
      "Not recorded",
    );
    assert.equal(await page.locator("[data-measured-row]").isVisible(), true);
    assert.equal(
      await page.locator("[data-measured]").textContent(),
      "Not recorded",
    );
    assert.equal(
      await page
        .locator(".landscape-version-table tr:last-child th")
        .textContent(),
      "Details",
    );
    assert.equal(
      (await page.locator("[data-platform-details]").boundingBox()).height,
      48,
    );
    for (const panel of [versionPanel, legendPanel])
      assert.equal(
        await panel.evaluate(
          (element) => getComputedStyle(element).borderTopWidth,
        ),
        "1px",
      );
    for (const panel of [versionPanel, legendPanel]) {
      const expanded = await panel.boundingBox();
      await panel.locator(":scope > summary").click();
      assert.equal(await panel.locator(":scope > summary").isVisible(), true);
      assert.ok((await panel.boundingBox()).height < expanded.height);
      await panel.locator(":scope > summary").click();
      assert.deepEqual(await panel.boundingBox(), expanded);
    }
    for (const tick of await page
      .locator(".landscape-legend-ticks span")
      .all()) {
      const bounds = await tick.boundingBox();
      assert.ok(bounds.x >= legendBox.x);
      assert.ok(bounds.x + bounds.width <= legendBox.x + legendBox.width);
    }
    const originalBox = await host.boundingBox();
    const size = ({ width, height }) => ({ width, height });
    const originalCanvas = await host.locator("canvas").elementHandle();
    await page.selectOption(".landscape-preview-opacity", "0.5");
    await page.locator(".landscape-preview-plane").uncheck();
    const inactiveLegendBox = await legendPanel.boundingBox();
    let releaseResponse, requestStarted;
    const heldResponse = new Promise((resolve) => {
      releaseResponse = resolve;
    });
    const loading = new Promise((resolve) => {
      requestStarted = resolve;
    });
    await page.route("**/runs/1/1/linux/landscape.json", async (route) => {
      requestStarted();
      await heldResponse;
      await route.continue();
    });
    await page.getByLabel("Previous version").click();
    await loading;
    assert.equal(await host.isVisible(), true);
    assert.equal(await host.getAttribute("data-commit"), "b".repeat(40));
    assert.deepEqual(size(await host.boundingBox()), size(originalBox));
    assert.deepEqual(size(await versionPanel.boundingBox()), size(panelBox));
    assert.deepEqual(
      size(await legendPanel.boundingBox()),
      size(inactiveLegendBox),
    );
    assert.ok(
      (await page.locator("[data-report]").textContent()).includes(
        "b".repeat(10),
      ),
    );
    releaseResponse();
    await waitCommit("a");
    assert.equal(
      await page.locator(".landscape-preview-opacity").inputValue(),
      "0.5",
    );
    assert.equal(
      await page.locator(".landscape-preview-plane").isChecked(),
      false,
    );
    assert.equal(
      await page.locator("[data-version-links] a").getAttribute("href"),
      "https://github.com/owner/project/pull/12",
    );
    await page.unroute("**/runs/1/1/linux/landscape.json");
    assert.deepEqual(size(await host.boundingBox()), size(originalBox));
    assert.deepEqual(size(await versionPanel.boundingBox()), size(panelBox));
    assert.deepEqual(
      size(await legendPanel.boundingBox()),
      size(inactiveLegendBox),
    );
    assert.equal(
      await originalCanvas.evaluate(
        (canvas) => canvas === document.querySelector("[data-chart] canvas"),
      ),
      true,
    );
    await page.selectOption('[data-control="platform"]', "macos");
    assert.match(
      await page.locator("[data-view-platform]").textContent(),
      /No CPU cap/,
    );
    await page.waitForFunction(
      () =>
        document.querySelector("[data-version-count]").textContent === "1 of 1",
    );
    assert.equal(await slider.isDisabled(), true);
    assert.equal(
      await page.locator("[data-measured]").textContent(),
      "2026-10-02",
    );
    await page.selectOption('[data-control="platform"]', "linux");
    await page.waitForFunction(
      () =>
        document.querySelector("[data-version-count]").textContent === "1 of 2",
    );
    assert.equal(await slider.inputValue(), "0");
    await page.selectOption('[data-control="metric"]', "factor");
    await page.selectOption('[data-control="order"]', "alphabetical");
    const beforeFailurePanel = await versionPanel.boundingBox();
    const beforeFailureLegend = await legendPanel.boundingBox();
    await page.route("**/runs/2/1/linux/landscape.json", (route) =>
      route.fulfill({ status: 503, body: "unavailable" }),
    );
    await page.getByLabel("Next version").click();
    await page.waitForFunction(() =>
      document
        .querySelector('[role="status"]')
        .textContent.includes("Unable to load"),
    );
    assert.equal(await page.locator("[data-chart]").isVisible(), true);
    assert.equal(await slider.isVisible(), true);
    assert.equal(await host.getAttribute("data-commit"), "a".repeat(40));
    assert.equal(
      await page.locator("[data-version-count]").textContent(),
      "1 of 2",
    );
    assert.equal(
      await page.locator("[data-report]").textContent(),
      "a".repeat(10),
    );
    assert.deepEqual(
      size(await versionPanel.boundingBox()),
      size(beforeFailurePanel),
    );
    assert.deepEqual(
      size(await legendPanel.boundingBox()),
      size(beforeFailureLegend),
    );
    assert.equal(
      await host.evaluate((element) => element.clientHeight),
      originalBox.height,
    );
    await slider.fill("0");
    await waitCommit("a");
    assert.equal(
      await page.locator("[data-chart]").getAttribute("data-metric"),
      "factor",
    );
    await page.selectOption(
      '[data-control="platform"]',
      "Local / macos-test / arm64 / broad/v1 + deep/v1",
    );
    await waitCommit("c");
    assert.equal(
      await page.locator("[data-binary-state]").textContent(),
      "Verified against Retention",
    );
    await page.locator("[data-binary-hash]").click();
    assert.match(
      await page.locator("[data-binary-sha256]").textContent(),
      /^[0-9a-f]{64}$/,
    );
    assert.match(
      await page.locator("[data-binary-evidence]").textContent(),
      /original test retention/,
    );
    await page.locator("[data-binary-hash]").click();
    assert.equal(await page.locator("[data-links-row]").isVisible(), true);
    assert.equal(
      await page.locator("[data-version-links]").textContent(),
      "Not available",
    );
    for (const value of ["1/10", "3/10", "1/3"]) {
      await page.selectOption('[data-control="allocations"]', value);
      assert.equal(
        await page.locator('[data-control="allocations"]').inputValue(),
        value,
      );
      assert.equal(
        await page.locator("[data-chart]").getAttribute("data-metric"),
        "factor",
      );
    }
    assert.equal(
      await page.locator("[data-measured]").textContent(),
      "2026-10-02",
    );
    assert.equal(await page.locator("[data-measured-row]").isVisible(), true);
    assert.equal(await page.locator('[role="status"]').isVisible(), false);
    const localPanelBox = await versionPanel.boundingBox();
    const localViewBox = await page.locator("[data-view-panel]").boundingBox();
    assert.ok(localPanelBox.y >= localViewBox.y + localViewBox.height + 8);
    assert.ok(
      (await legendPanel.boundingBox()).y >=
        localPanelBox.y + localPanelBox.height + 8,
    );
    assert.equal(
      await page
        .locator("[data-report]")
        .textContent()
        .then((text) => text.includes("run undefined")),
      false,
    );
    await page.selectOption('[data-control="source"]', "pr-952");
    await waitCommit("d");
    assert.equal(await datasets.inputValue(), "linux (worker only)");
    assert.match(
      await page.locator("[data-view-platform]").textContent(),
      /No CPU cap/,
    );
    assert.equal(await slider.isDisabled(), true);
    assert.match(
      await page.locator("[data-version-links]").textContent(),
      /PR #952 preview/,
    );
    assert.match(
      await page.locator("[data-overview]").textContent(),
      /WARNING/,
    );
    assert.match(
      await page.locator("[data-overview]").textContent(),
      /Largest regressions/,
    );
    assert.equal(await host.evaluate((element) => element.clientHeight), 850);
    assert.equal(
      await originalCanvas.evaluate(
        (canvas) => canvas === document.querySelector("[data-chart] canvas"),
      ),
      true,
    );
    await page.selectOption('[data-control="source"]', "merged");
    await page.unroute("**/runs/2/1/linux/landscape.json");
    await page.selectOption('[data-control="platform"]', "macos");
    await waitCommit("a");
    assert.match(
      await page.locator("[data-overview]").textContent(),
      /regression status is unknown/,
    );
    await datasets.selectOption("linux (worker only)");
    await waitCommit("e");
    assert.equal(await slider.isDisabled(), true);
    assert.equal(
      await page.locator("[data-version-count]").textContent(),
      "1 of 1",
    );
    await page.goto(
      `http://127.0.0.1:${server.address().port}/experiments.html`,
    );
    await waitCommit("d");
    assert.equal(
      await page.locator('[data-control="source"]').inputValue(),
      "experiment",
    );
    assert.equal(await page.locator("[data-comparison-row]").isVisible(), true);
    assert.equal(
      await page.locator("[data-comparison-role]").textContent(),
      "Candidate",
    );
    assert.equal(
      await page.locator('[data-control="platform"]').inputValue(),
      "linux",
    );
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
    await new Promise((resolve) => server.close(resolve));
    rmSync(temporary, { recursive: true, force: true });
  }
});

test("packed site: charts, observations, coverage links and expiration", async () => {
  const temporary = mkdtempSync(join(tmpdir(), "xff-packed-site-"));
  const browser = await chromium.launch(options);
  let server;
  try {
    execFileSync(process.env.PYTHON || "python3", [
      "-c",
      `
import datetime, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from benchmark_landscape import render
from benchmark_landscape_test import report
from compact_site import compact
root=Path(sys.argv[3]); folder=root/'benchmarks/runs/1/1/linux'; folder.mkdir(parents=True)
data=report()
(folder/'index.html').write_text(render(data,Path(sys.argv[2]).read_text()))
(folder/'report.json').write_text(json.dumps(data))
for target, age in [('runs/2/1',0),('runs/1/1',8)]:
    directory=root/'coverage'/target; (directory/'lcov').mkdir(parents=True)
    (directory/'coverage-meta.json').write_text(json.dumps({'source':{'completed_at':(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(days=age)).isoformat()}}))
    (directory/'coverage-summary.json').write_text('{"aggregate":42}')
    (directory/'index.html').write_text('<html><head></head><body>Retained aggregate: 42</body></html>')
    (directory/'lcov/index.html').write_text('<html><body><a href="file.cc.gcov.html#L2">Source</a></body></html>')
    (directory/'lcov/file.cc.gcov.html').write_text('<html><body><span id="L1"><span class="lineNum">1</span>first</span>\\n<span id="L2"><span class="lineNum">2</span>return 42;</span>\\n</body></html>')
compact(root,datetime.datetime.now(datetime.timezone.utc))
`,
      tools,
      bundle,
      temporary,
    ]);
    server = createServer((request, response) => {
      const path = new URL(request.url, "http://localhost").pathname;
      try {
        const file = join(
          temporary,
          path.endsWith("/") ? path + "index.html" : path,
        );
        response.setHeader(
          "Content-Type",
          path.endsWith(".js")
            ? "text/javascript"
            : path.endsWith(".wasm")
              ? "application/wasm"
              : path.endsWith(".gz") || path.endsWith(".zst")
                ? "application/octet-stream"
                : "text/html",
        );
        response.end(readFileSync(file));
      } catch {
        response.writeHead(404).end();
      }
    });
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const base = `http://127.0.0.1:${server.address().port}`;
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(base + "/benchmarks/runs/1/1/linux/");
    await page.waitForSelector("#landscape canvas");
    await page.selectOption("#metric", "factor");
    assert.equal(
      await page.locator("#landscape").getAttribute("data-range"),
      "1",
    );
    const data = await page.evaluate(async () =>
      window.XffSiteStorage.gzip("report.json.gz"),
    );
    assert.equal(data.tasks.length > 0, true);
    await page.goto(base + "/coverage/view.html?report=runs%2F2%2F1");
    await page
      .frameLocator("iframe")
      .getByText("Source", { exact: true })
      .click();
    await page.waitForURL(/file=file.cc.gcov.html/);
    assert.equal(
      await page.frameLocator("iframe").locator("#L2").textContent(),
      "       2return 42;",
    );
    // The same links and anchors must survive projection of the retained
    // gzip inputs into independently addressable zstd source files.
    execFileSync(process.env.PYTHON || "python3", [
      "-c",
      `
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import coverage_projection
coverage_projection.publish(Path(sys.argv[2])/'coverage', Path(sys.argv[1])/'benchmark_web/dist')
`,
      tools,
      temporary,
    ]);
    const files = [];
    page.on("request", (request) => {
      if (request.url().endsWith(".json.zst")) files.push(request.url());
    });
    const latest = base + "/coverage/view.html?report=runs%2F2%2F1";
    await page.goto(latest);
    await page
      .frameLocator("iframe")
      .getByText("Source", { exact: true })
      .click();
    await page.waitForURL(/file=file.cc.gcov.html#L2/);
    assert.equal(
      await page.frameLocator("iframe").locator("#L2").textContent(),
      "       2return 42;",
    );
    assert.equal(new Set(files).size, 2);
    await page.route("**/*.json.zst", (route) =>
      route.fulfill({ status: 200, body: "corrupt" }),
    );
    await page.goto(latest);
    await page.waitForFunction(() =>
      document
        .getElementById("status")
        .textContent.includes("checksum mismatch"),
    );
    assert.equal(await page.locator("iframe").isHidden(), true);
    await page.goto(base + "/coverage/view.html?report=runs%2F1%2F1");
    await page.waitForFunction(() =>
      document.getElementById("status").textContent.includes("seven days"),
    );
    await page.locator("#summary").click();
    await page.waitForFunction(() =>
      document.body.textContent.includes("Retained aggregate: 42"),
    );
    assert.deepEqual(errors, []);
  } finally {
    if (server) await new Promise((resolve) => server.close(resolve));
    await browser.close();
    rmSync(temporary, { recursive: true, force: true });
  }
});
