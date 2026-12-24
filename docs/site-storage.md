# Published site storage

The complete Pages deployment shares one storage budget across coverage, benchmarks, release
sites, and assets. `storage-report.json` reports each section's file count and byte total.
Publication emits a warning at **200 MB**, so we can review growth before it disrupts deployment.
The retained-tree safety guard is 9 GB; the final public deployment additionally enforces the
1,000,000,000-byte Pages site limit. Git history is not part of the deployed site; publishers
restore the site with a shallow checkout and do not rewrite old publication commits. Source
checkouts that need complete commit history use `blob:none` filtering to avoid fetching historical
report contents.

## Retention

- Coverage history, category totals, patch results, policy thresholds, and original run metadata
  are retained indefinitely. The overview still prefers post-merge results when available and
  retains the separate pre/post-merge history.
- Detailed coverage source, function, and branch pages are retained for **seven days**, based on
  the original report completion time. Republishing does not restart that clock. Older reports
  explicitly explain that details expired and still link their aggregate summary.
- Benchmark observations for releases and merges to main are retained indefinitely, including
  original measurements superseded by backfills. There is no report-count eviction. Local data,
  provenance, invocation contracts, and normalization inputs are preserved as well.

## Representation

The retained branch stores gzip coverage manifests and shared source-page bases. Each changed
page stores edits against one base. The original completion date controls the seven-day cutoff.
After applying that cutoff, Pages groups the surviving versions by file path. Each path gets a
zstd file with a shared line dictionary and an ordered list of line numbers for each version.
Only referenced lines enter the dictionary. The small gzip index records which files exist in
each report. Historical URLs, line anchors, CSS and image links still resolve in the shared viewer.

The browser verifies each selected file's compressed SHA-256 before decoding and reuses the
benchmark viewer's pinned zstd WebAssembly module. A coverage-only preview carries its own copy.
The retained gzip reports remain readable without the deployment conversion.

Benchmarks use [one compact SQLite database per series](benchmark-series-databases.md) and
a shared renderer. Deployment reads the current verified archive and exports typed comparison
rows, normalization inputs, display metadata and navigation links. Original observations and
proof sidecars remain on the retained branch along with a rollback generation. The report table
links to the pinned snapshot. Local discovery verifies and reads only the relevant retained
series. See the [December replay](benchmark-series-databases.md#qualification-and-limits).

Coverage summaries and legacy reports use gzip and the browser's built-in `DecompressionStream`
reader. The database viewer uses locally served SQL.js and zstd WebAssembly in a worker, with a
loading spinner through decompression and chart preparation. Historical links route through
the shared viewer.

All publishers compact the retained `coverage-pages` branch **before committing**, then inspect
and deploy the complete site. Benchmark publication expands its stored inputs in the disposable
checkout before regenerating views. CI baseline selection and backfill revision discovery read
both expanded and compressed observations. This keeps storage changes independent of coverage
policy and benchmark compatibility decisions.

## 2026-11-05 review

The 200 MB warning fired in the successful publication of PR #1102's exact post-merge coverage.
The publisher reported **669,113,099 bytes**, about 669 MB. This is a review point, not a failed
publication or permission to delete retained observations. The 9 GB packaging guard is unchanged.

The retained snapshot is coverage-pages commit
[`5df110799d3a50df1194e515dece5711eed93d8b`](https://github.com/mboworks/xff/commit/5df110799d3a50df1194e515dece5711eed93d8b),
with its original [storage report](https://github.com/mboworks/xff/blob/5df110799d3a50df1194e515dece5711eed93d8b/storage-report.json).
The recursive GitHub tree response was not truncated. Its blob sizes reproduce the reported total
plus the 978-byte storage report itself; Git history and Actions caches/artifacts are excluded.

| Section                              |  Files |       Bytes |
| :----------------------------------- | -----: | ----------: |
| Benchmarks                           |  4,466 | 479,375,677 |
| Coverage                             |  9,658 | 162,259,518 |
| Release sites                        |    442 |  16,899,029 |
| Legacy release reference pages       |     29 |   6,916,561 |
| Other site files                     |    444 |   3,662,314 |
| Total before the accounting document | 15,039 | 669,113,099 |

Benchmark storage is primarily distinct compressed report data and generated presentation, rather
than repeated JavaScript assets:

| Benchmark representation              | Files |       Bytes |
| :------------------------------------ | ----: | ----------: |
| Raw `report.json.gz`                  |   633 | 288,380,459 |
| Packed `page.html.gz`                 |   633 |  94,611,160 |
| Preview `artifact.json.gz`            |   114 |  39,213,605 |
| Interned `landscape.json.gz`          |   614 |  34,950,127 |
| `normalization.json.gz`               |   614 |  12,367,197 |
| Other metadata, navigation and assets | 1,858 |   9,853,129 |
| All benchmarks                        | 4,466 | 479,375,677 |

Grouped by provenance, local measurements use 182,764,050 bytes, main/run reports 168,455,434,
previews 97,005,338 and backfills 21,780,648. These groups overlap the representation table;
they are a different view of the same files and must not be added to it.

Exact Git blob identity found only **2,250,560 redundant benchmark bytes** across identical files.
The two shared renderer scripts together use 5,403,829 bytes. Asset deduplication alone therefore
cannot return this site to 200 MB. Nor does the 97 MB preview total establish that those reports
can be deleted: the existing retention policy and provenance still apply.

A representative current Linux report is 493,485 compressed bytes and 8,628,704 expanded bytes.
It retains raw samples, tool comparisons, measurement-shard provenance and derived summaries.
Dropping that report or rounding its numeric observations would change the historical record.
The next reduction should target redundant _representation_ while preserving lossless recovery.
No report, measurement, coverage aggregate or retained source detail was deleted by this review.

## 2026-12-24 coverage replay

After [benchmark projection](benchmark-series-databases.md#qualification-and-limits), the
[retained snapshot](https://github.com/mboworks/xff/tree/cb3efb1675aaee788b87b1041a01b652ce1d451f/coverage)
had 117 active coverage archives. The per-file projection reduced the coverage section from
92,793,366 to 15,037,673 bytes and the whole deployed site from 154,582,781 to 76,827,088 bytes.
The 723 zstd files totaled 5,912,434 bytes. The largest transfer was 597,813 bytes. Level 12
captured most of the savings measured at level 16 on the trial representation.

For all 84,591 file versions, the reconstructed contents, source-line numbering flag, MIME type
and report membership matched the gzip originals. All summaries and the 1,712 expired or
unavailable detail records remained unchanged. Chromium opened the main index, the function
index and both large source pages with line anchors. These sizes describe the deployment copy.
The retained tree and historical Git objects are unaffected.

## Priorities after the 200 MB review

- Completed: replace packed benchmark summary/table HTML with a shared renderer and generate chart
  order, scale and CPU-pair views from one numeric matrix. See the
  [2026-11-19 qualification](benchmark-series-databases.md#qualification-and-limits).
- Evaluate column-oriented benchmark observations and shared invocation/tool dictionaries. Keep
  original observations and provenance recoverable; never evict release or merged-PR data to
  meet a size target.
- [Completed the coverage comparison](#2026-12-24-coverage-replay) across all active reports.
- Consolidate duplicate historical release documentation and old renderer assets only after
  checking all retained links.
- Report deployment bytes separately from the Git object database and Actions artifact/cache
  usage. A smaller current tree does not erase historical Git objects; any history rewrite needs
  a separate, explicit decision.
