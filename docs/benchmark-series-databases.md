# Benchmark databases and shared viewer

The publisher keeps full measurements on `coverage-pages`. Deployment projects one compact
SQLite database per series for the public viewer. Switching versions, workloads, order, scale
or worker allocation queries the selected database. While the slider moves, the viewer finishes
the current frame and then draws the latest requested version. It builds only the selected
chart and formats hover details when a point is picked. The comparison table and URL update
after 120 ms without a new result.

## Retained and deployed files

Both trees have a `benchmarks/database-manifest.json` with a navigation catalog, dataseries
identities, hashes, sizes, aliases and historical URL mappings. Content-addressed names make
browser caching independent of publication timing.

### Public viewer

Schema 2 uses typed SQLite rows. `measurement` stores elapsed times and the main baseline
ratio. `dimension` identifies each dataset, task, CPU count, file count and reference.
The `comparison` view calculates differences, ratios and normalized changes from those values.
The report and position preserve order, including repeated points. Tables for workloads,
binary evidence, task order, reference windows, normalization, regression summaries, allocator
comparisons and links provide the remaining chart and hover data.

Deployment checks the inputs against the retained manifest. It compares every projected
coordinate and metric with the corresponding retained result before compressing the viewer
database. A missing selection, inconsistent ratio, invalid foreign key or corrupt transport
stops the deployment. No sample files, JSON models, rollback generations or pending imports
are included in the viewer databases.

### Retained measurements

The schema 1 archive additionally indexes canonical input paths and source associations.

- `documents` stores each original JSON document once by its byte SHA-256, compressed with zstd.
- `files` maps canonical input paths to the current document. `paths` retains source/path/document
  associations, including earlier document versions.
- `reports` stores disposable numeric comparison models, catalog metadata and source document IDs.
  Chart coordinates are generated in the browser from these rows using the existing conventions.
- `aliases` preserves report selection when a combined or newer view supersedes a read model.
- `metadata` records storage migrations. It is separate from measurement contracts.

The retained branch keeps the current archive and one verified rollback generation per
series. Current archives include historical evidence even when a newer report supersedes an
old selection. Git history remains intact. A deployment reads only the current generation.

Large retained databases use immutable 48 MiB transport parts, below the
[100 MiB Git file limit](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github).
The public viewer fetches one compact `.sqlite.zst` file per selected series. Generated
database binaries stay outside the source-code PR.

## Publishing and reading

The existing `Publish benchmarks` workflow remains the sole benchmark publisher. It restores
retained inputs into a disposable checkout and reconciles every available valid artifact.
It refreshes PR and tag links with `benchmark_history.py refresh --links-only`, then runs
`tools/benchmark_database.py --refresh-pulls=pulls.json`. This path passes task order directly
to the database writer and skips standalone HTML and chart generation for core, preview,
extended and combined reports. The standalone rendering commands remain available for previews.

Each report stores a fingerprint of its source bytes, component reports and the Python code
that computes its numeric model. The first refresh seeds these fingerprints. Later refreshes
reuse unchanged rows and overview scores. When inputs change, the publisher checks the full population for
changes to normalization windows and task order, including changes caused by older backfills.
PR previews share merged reference candidates while remaining isolated from one another.

Repeated jobs can skip comparison processing when the repository, Python version, benchmark
code, selected previews, catalogs and expanded inputs match the previous verified publication.
Pending offline imports force processing. Reconciliation checkpoints are archived independently
even when comparisons are unchanged. Every job still backs up and verifies the databases.

Packing completes before the manifest is replaced and before any redundant input files are removed. The existing shared
writer lock and push/reconcile retry remain in force.

`Deploy retained site` runs `benchmark_database_storage.py stage-deployment` on its public copy.
It builds the renderer from the same trusted source checkout as the converter. This supports
a rollout from an existing retained snapshot without waiting for another measurement job.
The complete public copy must pass the 1,000,000,000-byte site check before artifact upload.
A failure leaves the last successful deployment in place. Completed imports and newly collected
observations on the retained branch are independent of this size check.

The shared viewer uses locally served SQL.js and zstd WebAssembly in a worker. A spinner covers
download, decompression, integrity checking, database opening and chart preparation. It appears
immediately for the initial load; subsequent selections show it only after two seconds of loading.
Download progress and measured load timings are visible under **Storage & loading**. The worker keeps at
most two open databases with a combined 384 MiB cache budget; a single larger selected series is
allowed and evicts other open series. Downloads may also use browser Cache Storage. Switching a
selection discards obsolete results. A stale database URL causes a manifest refresh and retry.

The public report table supports filtering and links to the immutable retained snapshot.
The standalone archive preview also offers exact original JSON downloads, including adjacent
proof sidecars. Historical report, PR and release URLs route through the shared viewer.

Local discovery reads the archive location and manifest SHA-256 from `datasets.json`.
It verifies the commit-pinned manifest on GitHub, fetches only the series containing the selected
machine's observations, verifies each transport part and the assembled file, then applies the
existing dataset identity checks. `--no-fetch --history-ref=origin/coverage-pages` works with a
locally available retained ref. Local collection in progress and the Git upload protocol are
unchanged. Recovery checks the same comparison rows as the public chart. Both readers also
support the previous deployment format.

## Offline SQLite collection and import

`benchmark backfill` stores all of its local batches in
`~/xff-benchmarks/measurements.sqlite` (or `--root=PATH/measurements.sqlite`). A standalone
`benchmark_backfill.py` run keeps one database in its output directory. The extended local
collectors also use one `measurements.sqlite` per collection. They commit checked samples,
completion checkpoints and failures after the measured interval. Retained executables and their
independently verifiable build sidecars remain beside the database.

The database retains exact original JSON bytes by SHA-256 and compresses document payloads
with zstd. Its canonical file index keeps the existing batch/revision identities; a history
index retains earlier checkpoint versions. Extended collection commits each checked sample to
an ordered event table, so an interrupted cell keeps its attempted samples without claiming
completion. Completed cells resume without measuring them again. Existing JSON/gzip batches
remain readable and also upload through SQLite imports. A storage change does not waive frozen measurement-contract
checks or manufacture missing build proofs.

Uploads validate the complete original measurement contract and stage an immutable compressed
SQLite import under `benchmarks/imports/`. Large imports use the existing 48 MiB transport parts.
The publisher copies verified document, file and source-association rows directly into the
matching per-series aggregate. Original bytes and hashes survive the merge. Additional completions from an already uploaded
partial batch extend that batch; completion checkpoints merge monotonically, and existing
measurements cannot be replaced. The current renderer
still restores a disposable JSON working set to regenerate normalization and chart models;
that scratch representation is temporary. Identical
imports are idempotent; conflicting observations fail. Import transports are removed only after
the aggregate passes verification. The original offline database is preserved. The uploader requires the retained publisher to
advertise `offline_sqlite_imports: 1` before pushing these imports, so using the new collector
against an older publisher fails clearly instead of submitting data it cannot ingest. Merge
this support and allow one publisher to finish before uploading from the new tool. Older JSON
producers and running backfills remain compatible.

To create a local preview from a collected batch, first build the pinned renderer, then run:

```sh
bazel run //tools:benchmark_local -- --batch=/path/to/batch \
  --root=/path/to/preview/benchmarks --preview \
  --renderer-dir="$PWD/tools/benchmark_web/dist"
python3 -m http.server 8000 --bind=127.0.0.1 --directory=/path/to/preview
```

Open `http://127.0.0.1:8000/benchmarks/`. This preview uses the shared SQLite viewer.

## Update and rollback sequence

Every aggregate update follows the same sequence:

1. Copy the current compressed databases and manifest into a backup, verify the copied bytes,
   expanded database hashes and SQLite integrity.
2. Make an independent working copy from that verified backup. Apply imports and regenerate
   comparison models in this copy; the current database files remain immutable.
3. Verify the updated transports and SQLite integrity, every original document checksum,
   report dependencies and navigation links. Require all earlier original documents and source
   associations, every dataseries and every merged history selection to survive. Active original
   measurement identities must remain unchanged; retaining an old document while pointing its
   canonical path at altered timings also fails verification. Reject an
   update that loses evidence before replacing the current manifest.
4. Publish the new database generation and atomically switched manifest. CI checks that the
   verified Git commit reached `coverage-pages`.
5. After that remote check, remove older database files and publish the cleanup. The former
   current generation remains as the one rollback backup per series. A failed push or check
   leaves additional backups in place. Pages derives the public databases from the verified
   current generations.

Standalone local publication verifies the updated copy before activating its local manifest
and cleaning older generations. CI uses `--defer-cleanup` to wait for the remote commit check.
The publisher retains a verification artifact with the backup hashes, verified database and
original-document counts, and confirmed remote commit. Pages waits for its newly uploaded
artifact to become visible before deployment and verifies the live index and manifest afterward.
The initial legacy migration backs up the original files because there is no earlier SQLite
aggregate. This operates in addition to the independently archived pre-rollout production backup.

## Backfill transition

1. Preserve the currently running backfill, its frozen plan and successful platform artifacts.
   Do not cancel jobs or rerun successful measurements for this representation change.
2. Merge the storage PR. The next trusted main-branch publisher migrates the latest retained
   snapshot, including any results published while this PR was under review. No manual seed push
   to `coverage-pages` is needed.
3. Verify successful publication and deployment, the live database manifest and selection of both
   CI platforms. The publisher retains original reports and collection/reconciliation checkpoints.
4. Resume `benchmark_extended_backfill.yml` on `main`, initially with `batch_size=10` and
   `platform=both`. Its planner restores only `extended/` and `reconciliation/` before recovering
   unexpired successful artifacts and freezing missing work. Inspect the plan to ensure already
   successful revision/platform pairs were excluded.
5. Retry only failed work when needed. Original artifact names, proof validation, frozen plans,
   measurement recipes and 30-day artifact retention are unchanged. Old in-flight runs remain
   valid inputs to the new publisher.

Continuous extended measurements and extended backfills download their uploaded build through a
shared retry action. It makes at most three attempts, waiting 15 then 30 seconds after failures
to allow artifact indexing to catch up. A final failure still fails the job. Measurements always
use the downloaded retained executable; successful builds or measurements are not restarted by
the download retry.

Core reconciliation also restores successful reports from earlier attempts after a failed-job
retry. It assigns them their original trusted attempt metadata, and keeps reports from a newer
core rerun under the newer attempt. Retrying an unrelated extended job does not hide or relabel
successful core measurements.

The core backfill planner similarly restores `runs/`. These compatibility changes concern input
storage and discovery; they do not append samples, change measured commands or require a new
benchmark population. See [the extended history procedure](benchmark-dense-history-20261115.md).

## Qualification and limits

The 2026-12-24 replay of
[snapshot cb3efb1675](https://github.com/mboworks/xff/tree/cb3efb1675aaee788b87b1041a01b652ce1d451f/benchmarks)
reduced the seven databases from 903,721,741 to 23,201,168 compressed bytes. The benchmark
section used 34,311,276 bytes and the entire site used 154,582,781 bytes. The check covered
all 663,644 comparisons in 1,215 reports, 12,234 rendered chart variants, 90,656 hover strings,
2,248 legacy URL mappings and the core and extended coverage decisions for 547 merged CI
reports. Chromium exercised all seven series. A real local discovery run recovered and verified
72 Linux observations from the pinned GitHub snapshot.

### Historical archive checks

The initial [real-data qualification](benchmarks/series-databases-20261119.json) uses retained snapshot
`03bd081a292526df117cfcae8160d833e941d508`, including the first completed extended backfill.
All 3,110 input JSON paths, totaling 8,168,894,339 expanded bytes, were checked after migration.
There were no mismatches; the catalog was preserved byte-for-byte and `datasets.json` was compared
after excluding its new storage descriptor. The resulting viewer has 620 selectable reports in
five current databases totaling 447,536,030 compressed bytes and 17 deployed benchmark files.
The prior benchmark section occupied 700,456,771 bytes, a reduction of about 36%. Rollback copies
are additional retained-branch storage, excluded from that deployed total.

Focused tests cover exact restoration, document deduplication, numeric rows, repeatable imports,
generation rotation, new-upload precedence, integrity failures, safe paths, local download,
CI checkpoint recovery and transport assembly. Browser tests compare all six chart variants with
the Python renderer and exercise loading, caching, original downloads and existing controls.
The two latest real CI reports also loaded 728 comparisons each in Chrome without JavaScript
errors. Comparing all six variants against their retained charts checked 34,944 numeric coordinate
values: the largest difference was 1.12e-16 from the Python/JavaScript logarithm implementations.
Both continuous and PR aggregation jobs fetch database-backed baselines; their workflow guards and
baseline/shard tests pass.

The full 2026-12-15 audit, recorded in the same qualification JSON, freezes published snapshot
`f9230a4218ee78b1284e6236a8c11d30922b87bf`. An independently restored, hash-verified backup
contains all 20,735 original files. Both schema 1 databases in that audit restore all 3,490
non-chart JSON inputs (9,407,934,296 expanded bytes), including every original observation,
normalization input and proof sidecar. All 3,115 stored documents pass independent byte checks.

All 638 selectable reports pass exhaustive comparisons across every order, scale and worker pair:
136,387,078 checks, with exact raw comparison rows and normalization inputs. The audit caught and
fixed historical report ordering and absent-task average ordering. Derived cross-runtime math has
a 1e-12 bound; the largest observed difference is 2.22e-16. Both actual viewers passed 21 browser
scenarios. The unchanged old publisher also regenerates matching outputs from original and
recovered inputs. Old chart copies for 182 closed or superseded previews are excluded by that
publisher's current PR selection; their raw evidence remains byte-identical, and the separate
638-report comparison covers every selection in the frozen published viewer.

Incremental publication was checked with real measurements: withhold three recent merged
revisions, build the older history, then append their Linux/macOS results in two batches
(632 -> 636 -> 638 reports). Every prior evidence/model row survives unchanged. The final SQL
contents equal the separately qualified full import, rollback generations restore, and repeated
imports are stable. Both retained and deployed results recover every original input. An invalid
incoming report fails without replacing the committed manifest or aggregates. Focused regression
tests also cover later extended results combining with an existing core result while preserving
its timings, original bytes and old report link.

The offline SQLite followup was qualified by staging 11 original documents from retained snapshot
`60f94e7fa35a6a49c5b937601ec5aedfa5c429c8` as SQLite imports into the audited aggregate. Actual
model regeneration and publication increased selectable reports from 638 to 640. Every prior
document and source association survived, all 11 incoming hashes matched, and both original
snapshots remained untouched. The final update verifier independently checked this result again.
That audit used the previous HTML and chart regeneration path, which took about 19 minutes. Both
macOS and Linux passed 302 focused Python checks. A real rerun-artifact recovery check also retained
both successful core platforms under their original attempt after an extended-only retry.

The schema 1 publisher still restores a temporary working set of JSON for reconciliation
and comparison. Public projection reads only the comparison models. The December replay
qualified the browser on Chromium. Safari and Firefox remain untested.
