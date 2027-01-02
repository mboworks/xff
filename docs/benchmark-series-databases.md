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

The current archive uses schema 4. Its viewer tables have the same definitions as schema 2.
The additional tables preserve the data used to compute the charts and the exact original
inputs needed to verify a measurement.

- The `sample` view returns one observation per position within a trial, including wall time, first
  output, CPU use, RSS and validation details. `pipeline_child` adds exit status and memory
  for the second and subsequent processes. `trial` identifies the workload and tool.
  `invocation` and `argument` separate the working directory from the reusable command.
- `observation` joins samples to the source document, workload and output hash. A preview
  artifact and its annotated report can refer to the same sample set. Filter by document
  or use `sample` directly when counting stored rows. The `role` column distinguishes
  `tasks` (tool comparisons), `rows` and `controls` (extended runs), `measurements` (resource
  trials) and `logical_read_run` (the separate VFS read counter). For a read counter,
  `parent_trial` points to the timed trial in the same section. A resource trial uses its own
  shape and scenario, with the job count and files per root from its fixture.
- `recorded_result`, `recorded_baseline` and `coordinate` keep the reported results and
  normalization inputs, including historical windows. The current viewer's `comparison` and
  `normalization` can change independently as new observations arrive.
- `section` shares repeated task definitions, command lines, build configurations, reference
  windows and sample sets. The ordered `attribute` view describes supplementary data such as
  environment snapshots, contracts, proof sidecars and fields added by other collectors.
  `record_field` preserves the field order and distinguishes an absent field from null.
- `documents` records the original SHA-256, byte count, root section and text formatting.
  The few inputs with unusual indentation use whitespace-only adjustments. The publisher
  reconstructs every original and checks its hash. An unsupported spelling fails publication.
- `files` maps each path to its current document. `paths` also keeps previous versions and
  source associations. `report_document` links a chart to its input documents. `aliases`
  preserves old report links. `metadata` records cache fingerprints and migration state.

For example, after unpacking a series, this query inspects the raw samples for a particular
revision. Bind `:hash` to the report's `record_id` in the manifest.

```sql
SELECT o.document, o.dataset, o.cpus, o.files, o.tool,
       count(*) AS repetitions, avg(o.elapsed_seconds) AS mean_seconds,
       max(o.peak_child_rss_bytes) AS peak_bytes
  FROM report AS r
  JOIN report_document AS rd ON rd.report_id = r.id
  JOIN observation AS o ON o.document = rd.document
 WHERE r.report_hash = :hash AND o.task = 'files'
   AND o.role = 'tasks' AND o.tool IN ('xff', 'find')
 GROUP BY o.document, o.dataset, o.cpus, o.files, o.tool
 ORDER BY o.dataset, o.cpus, o.files, o.tool;
```

This example includes every repetition. The chart uses its own retention recipe.

### Compact evidence in schema 4

The `sample` and `observation` views work with stock SQLite. Each timing, CPU counter, byte
count and RSS value remains in its own column in `sample_data`. Phase and label IDs reference
`sample_name`. Canonical UTC timestamps such as `2026-12-31T23:59:59.123456+00:00` use signed
integer microseconds since the Unix epoch in `sample_data.utc`. The views restore the original
spelling using integer arithmetic for fractional seconds. Diagnostic `utc` fields use the
same encoding. Other spellings, including `Z`, explicit zero fractions and other offsets,
stay as text. Dates in the navigation catalog and build metadata keep their original format.
The conversion never rounds a measured duration.

Use `sample` for queries shared with schema 3. For a full scan of numeric columns,
`sample_data` skips both name lookups. For example, this query resolves each name once.
The IDs are local to a series and can differ between databases.

```sql
SELECT count(*) AS samples, sum(elapsed_seconds) AS measured_seconds
  FROM sample_data
 WHERE phase_id = (SELECT id FROM sample_name WHERE name = 'measured')
   AND label_id = (SELECT id FROM sample_name WHERE name = 'xff');
```

Each `attribute_data` row has its original section and position. Its tag identifies a field
and type in `attribute_tag`. When packing a series or offline import, the writer shares text
of at least six UTF-8 bytes that occurs at least three times across the database. Subsequent
occurrences reuse the same `attribute_text` ID. The `attribute` view resolves the dictionaries.

The only compressed column in a retained series is `diagnostic_block.frame`. It stores the
original text of Linux memory, CPU and pressure readings and macOS VM and memory pressure
readings from extended `rows` and `controls`. Each `diagnostic` attribute marks a reading in
that section. The evidence reader restores the readings in order when reconstructing a source
document. SQL queries on samples and chart data never decompress these blocks.
To inspect the original readings, use Python 3.13 with the pinned
[`zstandard` binding](../tools/benchmark-requirements.txt). Run
`python3.13 tools/benchmark_database_storage.py expand PATH/TO/benchmarks --prefix=extended/observations/ID/`
on a private copy, replacing the prefix with a path from `files`. An empty prefix expands all
available inputs and can require tens of gigabytes of disk space.

Each block is a checksummed zstd level 9 frame with at most 4 MiB of uncompressed data.
It contains a sequence of UTF-8 readings, each preceded by its attribute position and byte
length as two little-endian unsigned 32-bit integers. A block stays within one section.
A single reading too large for a block stays inline. The reader checks the frame size,
boundaries, positions and complete consumption before accepting the original document hash.

### Retention and transport

The retained branch keeps the current archive and one verified rollback generation per
series. Current archives include historical evidence even when a newer report supersedes an
old selection. Git history remains intact. A deployment reads only the current generation.

When two local batches cover the same revision, dataset and source, the latest completed
measurement supplies the chart, normalization and task order. Completion times include their
UTC offsets. The report path breaks exact ties. Both original reports remain recoverable,
and links to a superseded report open the selected measurement. Different layout versions
remain separate datasets.

Large retained databases use immutable 48 MiB transport parts, below the
[100 MiB Git file limit](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github).
The publisher streams newly changed archives through zstd level 17 with two compression
threads. Public databases and offline imports use level 9 to keep staging quick. The reader
checks the compressed files and expected expanded size before decompressing to a temporary
file. It verifies the expanded hash before replacing a working copy. A retained series can
expand to 8 GiB on disk to accommodate the original samples for both sides of each comparison.
Compressed transfers, offline packages, legacy databases, in-memory reads and viewer databases
keep the 2 GiB limit. The browser fetches one compact `.sqlite.zst` file per selected series.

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
The explicit local preview also exports exact original JSON and adjacent proof sidecars to
a private `downloads/` directory. The worker fetches a zstd file only on request and checks
its SHA-256. Neither the retained publisher nor the Pages deployment ships these exports.
Historical report, PR and release URLs route through the shared viewer.

Local discovery reads the archive location and manifest SHA-256 from `datasets.json`.
It verifies the commit-pinned manifest on GitHub, fetches only the series containing the selected
machine's observations, verifies each transport part and the assembled file, then applies the
existing dataset identity checks. `--no-fetch --history-ref=origin/coverage-pages` works with a
locally available retained ref. Local collection in progress and the Git upload protocol are
independent of Pages deployment. Recovery checks the same comparison rows as the public chart.
The reader accepts retained schemas 1, 3 and 4 and public viewer schema 2.

## Offline SQLite collection and import

`benchmark backfill` stores all of its local batches in
`~/xff-benchmarks/measurements.sqlite` (or `--root=PATH/measurements.sqlite`). A standalone
`benchmark_backfill.py` run keeps one database in its output directory. The extended local
collectors also use one `measurements.sqlite` per collection. They commit checked samples,
completion checkpoints and failures after the measured interval. Retained executables and their
independently verifiable build sidecars remain beside the database.

New checkpoints use the same typed observation tables as the archive. Extended collection
commits each checked sample to an ordered event index, so an interrupted cell keeps its
attempted samples without claiming completion. Older JSON and gzip batches and SQLite
schemas 1 and 3 remain readable. Reading or staging an upload leaves the collection
database alone. When a collector resumes an older SQLite database, its first new write
converts the saved rows and events in the same transaction. A failed conversion or write
rolls back the entire transaction. Wait for a running collector to finish before resuming
with updated code.
Frozen measurement contracts and build proof requirements still apply.

The uploader stages an immutable SQLite import under `benchmarks/imports/` after validating
the original contract. Each part is at most 48 MiB. The publisher accepts pending imports
from schemas 1 and 3 and new schema 4 packages. It verifies inputs as it transfers them
into the matching series. New completions extend a partial batch, including its earlier
checkpoints. Conflicting observations fail. Identical uploads are idempotent. The publisher
removes an import only after checking the resulting aggregate. The new uploader refuses
to push until the retained manifest advertises `offline_sqlite_imports: 4`.
Once schema 4 is active, use the updated client for discovery and uploads, including
uploads from older collectors.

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
2. Make an independent working copy from that verified backup. For schema 1, read the old
   database in read-only mode and convert all documents, reports and associations into a
   new schema 4 database. For schema 3, convert the attribute, sample and pipeline child tables
   in one transaction per working copy. Reclaim the superseded tables' pages before opening
   the next series. Apply imports and refresh the comparison models in the working copies.
   The existing generations stay immutable.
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

### Compact archive qualification

The 2027-01-02 replay used a private copy of
[snapshot 798c814db4](https://github.com/mboworks/xff/tree/798c814db4d6e5815862ecfe14772d824edf42e9/benchmarks)
after publication and deployment completed. The replay kept the input selection and
numeric models fixed. These are bytes per current generation, excluding the separately
retained rollback. The replay used SQLite 3.46.1 with `secure_delete` enabled and the publisher's
two-thread zstd level 17.

| Series                         | Reports | Schema 3 SQLite | Schema 4 SQLite | Schema 3 zstd | Schema 4 zstd |
| :----------------------------- | ------: | --------------: | --------------: | ------------: | ------------: |
| Local Linux Zen 5, v1 datasets |     299 |     535,887,872 |     469,745,664 |   124,531,074 |   123,725,936 |
| Local Linux Zen 5, v2 datasets |     299 |     514,523,136 |     475,955,200 |   123,841,141 |   123,796,593 |
| Local macOS M5 Pro             |     299 |     476,872,704 |     447,643,648 |   113,350,752 |   113,739,910 |
| CI macOS ARM64                 |     416 |   1,092,091,904 |     750,108,672 |   224,483,548 |   210,488,392 |
| CI Linux x86-64                |     713 |   3,801,792,512 |   1,906,442,240 |   646,988,938 |   574,866,782 |
| CI Linux portable x86-64       |      96 |     468,729,856 |     211,664,896 |    70,283,742 |    61,200,268 |
| CI Linux ARM64                 |      90 |     395,509,760 |     198,033,408 |    63,177,344 |    55,392,320 |
| Total                          |   2,212 |   7,285,407,744 |   4,459,593,728 | 1,366,656,539 | 1,263,210,201 |

The SQLite files shrank by 38.8% and the packed archives by 7.6%. The largest file,
CI Linux x86-64, fits below 2 GB again. The local series contain no diagnostic blocks.
Their SQLite files also shrank. After packing, local Linux saved less than 1% per series
and local macOS grew by 389,158 bytes (0.34%). Keeping the schema 3 archives for rollback
brings the combined packed size of both generations to 2,629,866,740 bytes.

SQLite page counts attribute 2.36 GB of the reduction to ordered attributes and diagnostics
and 464 MB to samples, including each group's dictionaries. The 2,387,840 diagnostic
readings contained 1,537,803,365 bytes of text. Their 1,024 frames occupy 51,973,154 bytes.
The conversion also encoded 13,592,800 sample and diagnostic timestamps as integer microseconds.

All 10,287 document records (10,177 distinct hashes) restored 30,749,722,593 original bytes.
The replay checked 35,506,080 samples, 3,345,840 pipeline children and 52,480,436 ordered
attributes against the old databases, including SQL types, positions and decoded diagnostic
text. All seven rollback generations matched the source databases. Recovery decisions
agreed across the old archive, new archive and viewer for all four CI platforms.

Both generations reproduced all seven deployed viewer files byte for byte, including
the zstd transport (43,412,514 bytes total).
SQLite 3.53.4 gave identical projections before and after conversion on the same host.
Page layout differed from the deployed files. All tables and views matched the deployed
contents, including the 1,259,718 measurements.

The first publication also refreshes the numeric models because the benchmark code
fingerprint changes. On a separate 2,048-report snapshot, a full refresh reassigned
1,942 internal report IDs. Comparing by stable report hash confirmed that all 1,174,776
comparisons and the rest of the viewer contents were unchanged.

During migration, the largest sampled total for SQLite working files and their rollback
journals was 10.32 GB. This excludes the independent backup, temporary SQLite work
space, restored inputs and packed archives. Allow room for all of them on the publisher.
Only the compact viewer projections go to Pages.

#### Reading the retained data

The timing check used the Linux x86-64 CI archive on an Apple M5 Pro with Python 3.13.14,
SQLite 3.46.1 and 16 MiB of SQLite cache per connection. After a warm-up it shuffled the
queries and alternated which schema ran first in eight pairs. The table gives median wall
times. The change column is the median of the eight paired percentage changes. A negative
change means a faster read. All queries returned identical results.

| Operation                                       | Schema 3 (s) | Schema 4 (s) | Change |
| :---------------------------------------------- | -----------: | -----------: | -----: |
| Export extended reports                         |        0.738 |        0.782 |  +5.5% |
| Export core reports                             |        0.450 |        0.431 |  -1.7% |
| Query one report for `files` 12 times           |        0.100 |        0.100 |  +1.0% |
| Numeric scan through `sample`                   |        1.758 |        2.125 | +21.0% |
| Numeric scan through `sample_data` in schema 4  |        1.755 |        1.608 |  -8.1% |
| Filtered scan through `sample`                  |        1.552 |        1.392 | -11.0% |
| Filtered scan through `sample_data` in schema 4 |        1.546 |        1.349 | -12.9% |

Each export restored and checked the three largest documents of that type. The `files`
query above returned 104 groups for report `1b0b84d72f39`. The numeric scan counted
13,776,480 samples, summed elapsed time and stdout bytes, and found the largest child RSS.
The filtered scan counted measured `xff` samples and summed elapsed time. Both used
`sample` on schema 3. On schema 4 the compatibility view looks up two names for each row
in the full aggregation. Use `sample_data` for that scan. These timings cover local archive
access. The public viewer reads a separate projection.

#### Binary counter trial

A separate experiment grouped each diagnostic block by reading format and stored the
differences between consecutive numeric fields in each column as signed variable-length
integers. It preserved field widths, leading zeros, literal text and positions. The test
repacked the four CI databases and decoded every reading from the resulting archives.
The extra saving was 25.71 MB across all series (2.04% of the schema 4 archive), including
18.14 MB for CI Linux x86-64. Schema 4 keeps the original UTF-8 readings in zstd blocks.
The smaller format would require a second decoder, versioning and a fallback for unfamiliar
counter formats. It would save no bytes on Pages.

### Public viewer qualification

The 2026-12-24 replay of
[snapshot cb3efb1675](https://github.com/mboworks/xff/tree/cb3efb1675aaee788b87b1041a01b652ce1d451f/benchmarks)
reduced the seven databases from 903,721,741 to 23,201,168 compressed bytes. The benchmark
section used 34,311,276 bytes and the entire site used 154,582,781 bytes. The check covered
all 663,644 comparisons in 1,215 reports, 12,234 rendered chart variants, 90,656 hover strings,
2,248 legacy URL mappings and the core and extended coverage decisions for 547 merged CI
reports. Chromium exercised all seven series. A real local discovery run recovered and verified
72 Linux observations from the pinned GitHub snapshot.

### Typed archive qualification

The archive replay used the later
[0a0da58b11 snapshot](https://github.com/mboworks/xff/tree/0a0da58b11451487e32eac1e78461c2dfacdee35/benchmarks).
It contained 5,266 document records (5,166 distinct SHA-256 hashes), 1,223 selectable
reports and 667,596 comparisons. Conversion restored all 16,182,994,470 original bytes
with matching sizes and hashes. Each series retained its prior generation. The same
viewer projection produced byte-identical SQLite databases before and after conversion.
The sizes below are compressed bytes for the current generation on disposable copies.

| Series                         |    Schema 1 |    Schema 3 | Public viewer |
| :----------------------------- | ----------: | ----------: | ------------: |
| Local Linux Zen 5, v1 datasets | 165,142,684 | 104,360,953 |     6,953,063 |
| Local Linux Zen 5, v2 datasets |  41,550,696 |  25,276,256 |     1,913,757 |
| Local macOS M5 Pro             |  42,329,611 |  27,078,692 |     1,891,660 |
| CI macOS ARM64                 | 254,126,812 | 194,632,156 |     4,208,634 |
| CI Linux x86-64                | 336,793,097 | 265,145,935 |     6,737,944 |
| CI Linux portable x86-64       |  38,412,086 |  36,650,140 |       865,795 |
| CI Linux ARM64                 |  32,336,140 |  30,670,700 |       764,653 |
| Total                          | 910,691,126 | 683,814,832 |    23,335,506 |

The compressed archives shrank by 24.9%. The expanded SQLite files grew from
2,492,293,120 to 3,254,583,296 bytes. The largest series at that point occupied 1,263,239,168
bytes. Publisher scratch space also includes the restored inputs, verified
backup, working databases and staged transports. These files stay off Pages.

A separate pass parsed each source and matched the coordinate, participant, role,
measurement and repetition fields against the SQL `observation` view. The 2,152 inputs
with measurements contained 20,009,040 observations. Shared sections stored them in
18,036,240 sample rows. Of the observations, 60,480 were logical read counts associated
with a timed trial. A scan of all 52,105,298 rows across the seven archives found no
BLOB values or embedded JSON objects or arrays.

On three trial databases, zstd levels 9, 12 and 15 had similar sizes. Moving from level 9
to 17 saved 9% to 12% on each. Level 19 saved another 2% to 3% and took nearly twice as long
to compress in the single-threaded trial. Two compression threads reduced the level 17
ARM64 database packaging time from 28.4 to 16.6 seconds with a 13 kB size difference.
These are local timings for compressing the databases, independent of the xff measurements.

Rebuilding the chart models separately on macOS matched all comparison cells, reference
windows and classifications. Thirteen cached geometric means differed from a fresh
calculation by at most 2.23e-16 percentage points. The previous publisher reproduced
each new value exactly on the same host. The migration preserves the cached values
until a normal model refresh. The publisher checks the original proof and identity
before keeping only the sample times needed for reference windows and task order.

A private copy of a macOS checkpoint with 119 completed reports preserved 239 documents
through the first write and resume. Both uploader versions staged the same 121 files,
including the batch and status. Compressed size fell from 58,218,537 to 42,781,416 bytes.
Combining either package with 72 existing reports produced the same document identities,
paths and 134,082 comparisons. Repeating the import and running the publisher again
kept the same transports. The combined archive occupied 72,565,831 bytes and its public
viewer occupied 5,010,708 bytes. No live collector, Git upload or deployment was involved.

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

The publisher still reconstructs a temporary working set of JSON files for reconciliation
and comparison. Public projection copies only the viewer tables defined by the trusted
source checkout. Schema 1 archives can also be projected directly during rollout. The December replay
qualified the browser on Chromium. Safari and Firefox remain untested.
