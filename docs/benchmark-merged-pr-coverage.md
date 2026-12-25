# Missing merged PR benchmark inventory

This snapshot covers the 282 PRs merged directly into `main` from September 19 through
December 20, 2026 at 23:18 UTC, ending at #1195. The published SQLite catalog also contains
#923 and #930, which merged into development branches and fall outside this inventory.

## Current coverage at the snapshot

- 236 PRs have core results on the two original platforms. Both platforms
  lack published core results for the same 45 historical merges. Neither
  backfill workflow had an active or queued campaign at the snapshot.
- The [#1195 main run](https://github.com/mboworks/xff/actions/runs/50691550549)
  was measuring. The recovery planner deferred this merge on all four series.
- The [#1194 main run](https://github.com/mboworks/xff/actions/runs/50682689804)
  succeeded. The [publisher](https://github.com/mboworks/xff/actions/runs/50690704558)
  deployed four merged and four first-parent selections. The live slider moved
  from #1192 through #1193 to #1194 on all four CI series. Each #1194 report
  had 468 core comparisons and 260 extended comparisons. All 2,912 matched
  the raw samples. The eight measured binaries matched the retained artifacts.
  All 118 first-parent grids matched the paired timings.
- The new snapshot contains 883 selections. Across seven SQLite databases,
  all 875 prior selections, 458,520 original rows, 4,080 source documents and
  4,784 source associations survived the update.
- The [#1193 main run](https://github.com/mboworks/xff/actions/runs/50665094103)
  succeeded. A truncated GitHub commit response initially left the original Linux
  series at 468 comparisons. The other three series had 728 each. A local retry
  validated the [retained report](https://github.com/mboworks/xff/actions/runs/50665094103/artifacts/17383925378)
  without repeating any measurements.
- By 22:13 UTC the deployed SQLite history included the missing 260 comparisons
  in the original Linux entry, with its existing ID and core measurements intact.
  Chrome selected #1193 after #1192 on all four series. Each displayed 728
  comparisons. All 2,912 timings and ratios matched the raw samples. All eight
  executable hashes matched the retained production artifacts.
- Across seven series the update preserved all 761 previous selections, 428,620
  prior rows, 4,000 raw documents and 4,645 source associations. The viewer gained
  114 first-parent selections with 29,640 rows, bringing the total to 875
  selections. Each parent comparison matched the original same-job samples.
  Parent selections count separately from the merged revisions.
- The [#1192 main run](https://github.com/mboworks/xff/actions/runs/50656438843)
  succeeded. Its eight measured binaries matched their retained production artifacts.
  The live slider moved from #1191 to the exact #1192 merge on all four CI series. Each
  displayed 468 core comparisons and 260 extended comparisons. All 2,912 rows
  matched the raw measurements. Across seven series the update preserved
  423,056 prior rows and all 3,920 earlier raw documents. The Linux v1 local
  database changed only its version links. All 49,140 measurements stayed intact.
- A local replay of #1192 on top of the 18:53 UTC backup with
  [#1194](https://github.com/mboworks/xff/pull/1194) and
  [#1195](https://github.com/mboworks/xff/pull/1195) preserved all 753 earlier
  selections and 423,056 comparison rows across seven series. It added four
  merged reports and 110 same-job parent views. The browser selected all 110
  parent views and their 28,600 comparisons matched the recorded sample times.
  The new merged rows and source document hashes matched production exactly.
  Parent views reuse observations and do not count as additional merges.
- The [#1191 main run](https://github.com/mboworks/xff/actions/runs/50639486883)
  succeeded. All four platform reports passed the publisher's checks. Each has
  468 core comparisons, 260 extended comparisons and 260 first-parent controls.
  The measured SHA-256 values matched all eight retained executables. The lean
  binaries in both build archives matched byte for byte on each platform, for
  both the head and parent. The [publisher](https://github.com/mboworks/xff/actions/runs/50651056466)
  succeeded. Sliding from #1190 to #1191 selected the exact merge and rendered
  728 comparisons in each of the four production series. All 2,912 comparisons
  matched the raw samples and a local replay from retained reports. The replay
  used abbreviated workflow metadata, so its workload identity hashes differed.
  At 17:17 UTC production preserved all 264,012 earlier CI rows and all three local database
  hashes from 15:45 UTC. The replay preserved all 414,240 rows across seven series.
- After [publication of #1190](https://github.com/mboworks/xff/actions/runs/50631825084),
  the production slider moved from #1189 to the exact #1190 commit on all four CI
  series. Each report had 468 core and 260 extended comparisons. All eight workload
  binaries showed Verified against Retention.
- All eight [backfill jobs for #894-897](https://github.com/mboworks/xff/actions/runs/50617593903)
  succeeded. The [automatic publisher](https://github.com/mboworks/xff/actions/runs/50628649660)
  finished at 13:23 UTC. The live slider selected all eight exact merge commits and
  rendered 468 rows each. All 3,744 comparisons matched the retained timing samples.
- The [second campaign](https://github.com/mboworks/xff/actions/runs/50631608937)
  recovered #898, #899, #901 and #906 on both platforms. The catalog lacked them at
  15:35 UTC. By 15:45 UTC [publication](https://github.com/mboworks/xff/actions/runs/50643115203)
  had added all eight entries and preserved the previous 727. The live slider selected
  each exact merge and rendered 468 rows. All 3,744 comparisons matched the retained
  artifacts and the raw documents in the published databases.
- The [third campaign](https://github.com/mboworks/xff/actions/runs/50646054060)
  finished at 17:55 UTC for #903, #905, #904 and #902 in merge order. All
  eight retained reports passed plan, revision, build and sample checks. The
  [publisher](https://github.com/mboworks/xff/actions/runs/50659671021)
  added all eight reports between the 18:15 and 18:23 UTC snapshots. The
  catalog grew from 745 to 753 selections. All 419,312 previous rows across
  seven series were unchanged. On the live site and in a local replay from a
  verified backup, Chrome selected each exact commit with the version slider.
  All eight reports displayed 468 rows each. All 3,744 comparisons matched
  the retained timings and the raw documents in the published SQLite files.
- Of the 69 gaps on November 9, 25 now load on both platforms. These are #881-888,
  #890-899, #901-906 and #1154. The remaining 44 appear below alongside #1164.

### What counts as coverage

Count a core report only for the exact merge SHA, platform and merged source. For a combined
viewer entry, use its original `core_entry`. A selectable version can contain only the extended
suite. For example, #1164 has all 260 extended comparisons on each platform and none of the
468 core comparisons. Preserve those extended measurements when recovering the core reports.
Local measurements, PR previews and artifacts awaiting publication do not count as published CI.

The following counts use each series' introduction as its lower bound. The
pending column contains only #1195, which was still measuring.

| CI series             | Core only | Core and extended | Extended only | Neither | Pending |
| :-------------------- | --------: | ----------------: | ------------: | ------: | ------: |
| Linux x86-64          |       186 |                50 |             1 |      44 |       1 |
| macOS arm64           |       187 |                49 |             1 |      44 |       1 |
| Linux portable x86-64 |         0 |                10 |             0 |       0 |       1 |
| Linux ARM64           |         0 |                 7 |             0 |       0 |       1 |

The dense `extended-production-v2` grid has 51 published Linux x86-64 entries and 50
macOS arm64 entries through #1194. Within #1141-1194, #1143 and #1144 lack both extended
grids. Linux also lacks #1171. macOS lacks #1172 and #1176. The portable Linux
x86-64 and Linux ARM64 series have separate histories. Both suites are present for
all ten portable versions (#1185-1194) and all seven ARM64 versions (#1188-1194).

### Extended checkpoints and recovery, December 20

On top of the merged #1195 code, the backfill changes validated 114 published
checkpoints in a local copy of the seven SQLite databases. The replay then
recovered the four retained #1194 observations before selecting work.
All 1,040 measurements and 1,040 controls matched the original reports.
The resulting 118 checkpoints include 51 Linux x86-64, 50 macOS arm64,
ten Linux portable x86-64 and seven Linux ARM64 observations. A second
import added nothing. With #1195 active, the first eight historical revisions
still required exactly 13 platform jobs.

Removing the #1194 checkpoint for each newer Linux series independently
selected just that platform. The ARM64 retry used `ubuntu-24.04-arm` and
the portable x86-64 retry used `ubuntu-24.04`. A separate replay used
synthetic workflow metadata around the four retained #1194 reports.
It preserved all 1,040 measurements and 1,040 controls. Replanning the
same revision selected no additional jobs. On the real #1194 retained
releases, the recovery code matched all lean and full hashes. In disposable
copies a one-byte change to any of the 16 head or parent executables
failed verification before timing. No new hosted measurements ran for
these checks.

Before publication, the planner had selected both #1193 jobs while the main run
was still measuring. Passing active main SHAs to the planner deferred both jobs
without counting them as checkpoints. Check for active runs before dispatching
with a planner that lacks this guard.

The missing extended configurations since #1141 include the following download failures.
Each failed in the step immediately after uploading the retained production builds. The
builds were present in Actions when checked on December 20. The matching measurement
reports were absent. The build alone cannot supply timing data.

- Linux [#1171](https://github.com/mboworks/xff/actions/runs/47663445037/job/146125971063)
- macOS [#1172](https://github.com/mboworks/xff/actions/runs/48023972984/job/147331828786)
- macOS [#1176](https://github.com/mboworks/xff/actions/runs/49573697425/job/152645829275)

Use the [extended backfill](benchmark-dense-history-20261115.md) with retained-download retries.
Refresh retained checkpoints first. The historical main workflows attempted a single
download. Replaying those jobs would rebuild the executables and repeat that same step.
The first-parent order places #1140 before #1144 and #1139 before #1143 when moving
backwards. The eight-revision dry run selected 13 historical jobs. These include the
three missing platforms listed above, followed by both platforms for #1140, #1144,
#1139, #1143 and #1138. The planner skipped every verified checkpoint.

## Missing core results at the snapshot

Each row lacks both published core reports. Historical workflow conclusions record what was observed.
A successful workflow alone cannot establish that a usable report was published or retained.
At 23:00 UTC the recovery planner matched every PR and merge SHA below.
All 45 historical gaps lacked usable retained core reports on both platforms.
The four newest core gaps were #1164, #1136, #1132 and #1130.
Recheck retention and the live catalog before scheduling additional measurements.

| PR                                                 | Merged (UTC) | Merge commit   | Observed state                                                                                                                               |
| -------------------------------------------------- | ------------ | -------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| [#1164](https://github.com/mboworks/xff/pull/1164) | 2026-11-17   | `fa2e4e30e5e6` | Extended only. [Main aggregation failed](https://github.com/mboworks/xff/actions/runs/43997572377/job/133793496904) and no artifacts remain. |
| [#1136](https://github.com/mboworks/xff/pull/1136) | 2026-11-07   | `1f25ba6d4ae0` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42398990564))                                                         |
| [#1132](https://github.com/mboworks/xff/pull/1132) | 2026-11-07   | `5d413a35cbec` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42378502027))                                                         |
| [#1130](https://github.com/mboworks/xff/pull/1130) | 2026-11-07   | `ae8c5af3eb11` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42367122125))                                                         |
| [#1128](https://github.com/mboworks/xff/pull/1128) | 2026-11-07   | `1278c8943a6a` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42354657340))                                                         |
| [#1121](https://github.com/mboworks/xff/pull/1121) | 2026-11-06   | `d9bf84b04784` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42265512655))                                                         |
| [#1118](https://github.com/mboworks/xff/pull/1118) | 2026-11-06   | `c7bb70cc6f3e` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42234848791))                                                         |
| [#1115](https://github.com/mboworks/xff/pull/1115) | 2026-11-06   | `ab909839da7d` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42218900004))                                                         |
| [#1113](https://github.com/mboworks/xff/pull/1113) | 2026-11-06   | `5729026a8482` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42200480427))                                                         |
| [#1111](https://github.com/mboworks/xff/pull/1111) | 2026-11-06   | `5cade08b6701` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42184472882))                                                         |
| [#1106](https://github.com/mboworks/xff/pull/1106) | 2026-11-06   | `e7e42d01e067` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42146475737))                                                         |
| [#1099](https://github.com/mboworks/xff/pull/1099) | 2026-11-05   | `76185cb37fa2` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41999670147))                                                            |
| [#1098](https://github.com/mboworks/xff/pull/1098) | 2026-11-05   | `7c8cd64e02a8` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41986760505))                                                            |
| [#1097](https://github.com/mboworks/xff/pull/1097) | 2026-11-05   | `910e2a7bbae5` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41977457900))                                                         |
| [#1095](https://github.com/mboworks/xff/pull/1095) | 2026-11-05   | `6792b5030de7` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41962227281))                                                         |
| [#1092](https://github.com/mboworks/xff/pull/1092) | 2026-11-04   | `a89459ed819a` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41920310179))                                                         |
| [#1088](https://github.com/mboworks/xff/pull/1088) | 2026-11-04   | `9bd70fc9b460` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41851695947))                                                            |
| [#1084](https://github.com/mboworks/xff/pull/1084) | 2026-11-04   | `f06cea15f5b1` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41798644066))                                                         |
| [#1082](https://github.com/mboworks/xff/pull/1082) | 2026-11-04   | `6e6b25ffc869` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41783344161))                                                            |
| [#1080](https://github.com/mboworks/xff/pull/1080) | 2026-11-04   | `669f68a3e263` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41771864734))                                                            |
| [#1078](https://github.com/mboworks/xff/pull/1078) | 2026-11-03   | `76054b3a9c60` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41711975639))                                                            |
| [#1073](https://github.com/mboworks/xff/pull/1073) | 2026-11-03   | `6db2de9e49f1` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41628320126))                                                         |
| [#1067](https://github.com/mboworks/xff/pull/1067) | 2026-11-03   | `fb726c946063` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41573418793))                                                         |
| [#1059](https://github.com/mboworks/xff/pull/1059) | 2026-11-03   | `22702c34a0bc` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41559497818))                                                         |
| [#1057](https://github.com/mboworks/xff/pull/1057) | 2026-11-02   | `6bebe940ba36` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41524744291))                                                         |
| [#1053](https://github.com/mboworks/xff/pull/1053) | 2026-11-02   | `dc4e70237eff` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41451327523))                                                         |
| [#1050](https://github.com/mboworks/xff/pull/1050) | 2026-11-02   | `2d615ea1e447` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41425575717))                                                            |
| [#1044](https://github.com/mboworks/xff/pull/1044) | 2026-11-02   | `d546fcb3d864` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41378115229))                                                         |
| [#1042](https://github.com/mboworks/xff/pull/1042) | 2026-11-02   | `2b21790502fd` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41367091220))                                                         |
| [#1027](https://github.com/mboworks/xff/pull/1027) | 2026-10-29   | `d406f4132d06` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/40816218296))                                                         |
| [#1011](https://github.com/mboworks/xff/pull/1011) | 2026-10-23   | `801087f3e9a8` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/39886813900))                                                            |
| [#1007](https://github.com/mboworks/xff/pull/1007) | 2026-10-14   | `33a01e13d7cd` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/38653097649))                                                         |
| [#1006](https://github.com/mboworks/xff/pull/1006) | 2026-10-14   | `20095dd53c31` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/38644322359))                                                            |
| [#994](https://github.com/mboworks/xff/pull/994)   | 2026-10-10   | `88d4facd15eb` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/38049489783))                                                            |
| [#993](https://github.com/mboworks/xff/pull/993)   | 2026-10-10   | `dac3747d63ca` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/38045263735))                                                         |
| [#979](https://github.com/mboworks/xff/pull/979)   | 2026-10-05   | `378d3540691e` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/37388497650))                                                         |
| [#976](https://github.com/mboworks/xff/pull/976)   | 2026-10-06   | `73b2cfcd7101` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/37393233041))                                                         |
| [#973](https://github.com/mboworks/xff/pull/973)   | 2026-10-05   | `dfd5447644f0` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/37388437775))                                                         |
| [#954](https://github.com/mboworks/xff/pull/954)   | 2026-10-03   | `2817247f59cb` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/37138060568))                                                            |
| [#950](https://github.com/mboworks/xff/pull/950)   | 2026-10-03   | `c262c0a71360` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/37114542638))                                                            |
| [#939](https://github.com/mboworks/xff/pull/939)   | 2026-10-01   | `cc01d2edbab6` | No main-push benchmark run found                                                                                                             |
| [#936](https://github.com/mboworks/xff/pull/936)   | 2026-10-01   | `be954012e048` | No main-push benchmark run found                                                                                                             |
| [#935](https://github.com/mboworks/xff/pull/935)   | 2026-10-01   | `481c32aaf2bd` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/36831896372))                                                            |
| [#928](https://github.com/mboworks/xff/pull/928)   | 2026-09-27   | `f0dfc3edefc7` | No main-push benchmark run found                                                                                                             |
| [#916](https://github.com/mboworks/xff/pull/916)   | 2026-09-27   | `ce5ee3c40579` | No main-push benchmark run found                                                                                                             |

## Completed backfill and browser publication in November

[Campaign 42566817872](https://github.com/mboworks/xff/actions/runs/42566817872) measured
PRs #877-880 on Linux and macOS. All eight attempt-1 jobs failed on HTTP 504 dependency
downloads before compiling or measuring. The exact failure logs and download preflights remain.
After downloads recovered, one failed-only rerun was requested. Attempt 2 completed successfully
on every configuration. No successful configuration needs another measurement run.

The first browser check at 08:47 UTC found none of these eight selections. The subsequent
09:35 UTC check loaded all eight exact commits and landscape payloads, without page errors.
Both observations remain. Successful measurement was verified separately from publication.
The publication delay did not require repeating the measurements.

All three subsequent campaigns finished successfully for
[#881-884](https://github.com/mboworks/xff/actions/runs/42589939294),
[#885-888](https://github.com/mboworks/xff/actions/runs/42619659680) and
[#890-893](https://github.com/mboworks/xff/actions/runs/42657136615).
The [original #1154 run](https://github.com/mboworks/xff/actions/runs/42583205104)
also reached the viewer.

## Checking retained SQLite generations

The 19:54 UTC backup includes the current and retained generations for all
seven series. All 14 files matched the compressed and expanded SHA-256 values
and passed SQLite integrity and foreign key checks. Across the seven rolling
predecessors, all 753 report IDs, 423,056 comparison rows and 3,921 source
documents survived in the current databases. The predecessors have different
publication times because an unchanged series can keep its prior generation.

Compared with the 19:27 UTC snapshot, the only new file mapping was the
artifact inventory for run `50656438843` in the Linux v1 local database.
All 757 selections and 425,968 displayed rows were unchanged. A new database
hash by itself does not imply that more benchmarks were published.

## Reproduction and retained evidence

Refresh the read-only planner before choosing another campaign.

    bazel run //tools:benchmark_recovery -- --repository mboworks/xff

The [Linux-only plan](benchmark-backfill.md#recover-only-missing-3d-measurements)
found 45 missing core and 230 missing extended x86-64 reports at this snapshot.
These counts overlap. ARM64 had no historical gaps from #1188 onward.
Of 231 affected x86-64 merges, 44 lack both grids, #1164 lacks only core
and 186 lack only extended. The earlier dry run deferred #1195 and found
the usable retained reports for #1194 before publication.
The first core gap was #1164. The first extended gap was #1171.

The planner checks active main runs and retained artifacts. Check active backfill workflows
separately. With `--dispatch-next --batch-size 4`, it refuses a concurrent campaign and selects
up to four of the newest gaps with identical missing platforms after excluding retained results.
Check the [published viewer](https://mboworks.github.io/xff/benchmarks/) again after publication.

For the December inventory, compare the planner with the deployed `database-manifest.json`.
Match each merged entry by database, source and commit. Check the expanded database SHA-256
against the manifest and run SQLite `PRAGMA quick_check`. Look up `reports.id` by the manifest
`record_id` and inspect `catalog.core_entry` and `model.rows`. The live version slider loaded the
expected commit, canvas and report table for all 21 recovered PRs on both platforms.
The first table row and row count matched the downloaded SQLite report for each selection.

Across all four CI series, the 15:45 UTC snapshot preserved every displayed row from the
13:59 UTC backup, including previews (259,548 rows across 511 reports). For the 471 merged
reports, all 246,012 rows matched a fresh calculation from the linked raw documents. For each
participant, average the seven fastest of nine measured samples and check both elapsed times
and their ratio. Match each task, tree, file count, worker count and reference exactly.
For #1166, use the binary SHA-256 on the displayed extended workload to select the matching
observation on each platform. Each of the two alternate observations remains in SQLite.

### Local replay with same-job parent reports

A local rebuild using [PR #1194](https://github.com/mboworks/xff/pull/1194)
and the 13:59 UTC deployed snapshot added 102 first-parent reports across the
four CI series. These are additional views of existing observations. They do
not increase the number of covered merges. The seven current compressed
databases grew from 616,984,234 to 629,763,034 bytes.

The replay copied and checked all seven current shards before publishing into
an independent directory. After publication, all 725 existing report IDs and
409,776 timing rows matched the backup, including local and preview reports.
All 3,772 original document IDs and 4,360 path associations remained. For
each of the 26,520 new comparisons, the merge time matched the combined
report and the parent time matched the linked observation. The comparison
uses the exact first parent even if its own main job is missing.

Chrome selected all 102 reports through the local version slider, including
#1190 on all four CI series. Each selection loaded its expected commit,
report URL, canvas, comparison label and 260 rows with `xff-parent` as the
sole reference. There was one database transfer per series.

For the identical-binary control, require a matching executable SHA-256 for
the measured merge, its first parent in the same job and that parent's own
earlier measurement. Across 26 Linux pairs, compare three workers and the
four largest sizes in each of the five extended tasks on both trees. The
winner against traditional tools changed in 110 of 1,040 cells. The median
absolute shift was 3.65 percentage points, compared with a median absolute
same-job score of 0.68%. The controls measure variation in the sampled jobs.
They do not establish a universal threshold for other machines.

### November 9 audit trail

The complete 09:37 inventory, request index and raw API responses are under
`/home/marcus/Documents/xff-coverage-refresh-post-backfill-20261109/post-browser-877-880/`
on drogon. The audit rejects non-GET API requests and identifies source revision
`d7dee8aca41fea4c9d287800946a546377e5a85e`. The 94-response index records content hashes.
Document generation independently checked all three main-run response pages against that index.
The complete missing rows and artifact classifications come from the retained inventory.

Earlier snapshots remain separate under the same root's `snapshot/` and
`post-campaign-42566817872/` directories. Failed attempt-1 logs and the rerun receipt remain
under `campaign-42566817872/`. The next dispatch is recorded in
`dispatch-881-884-receipt.json`. Browser evidence for #877-880 is retained as
`xff-recovered-877-880-browser-20261109.{json,png,log}` for 08:47 and
`xff-recovered-877-880-after-publisher-20261109.{json,png,log}` for 09:35.

## Preservation and remaining work

- Preserve all successful reports. Retry only missing or failed configurations after observing
  the original run's terminal state and investigating its failure. Do not cancel active work
  merely because observation timed out.
- The coalescing publisher and six-hour scheduled reconciliation can publish retained reports.
  They do not automatically measure every missing merge. A durable retry queue, pending/failed
  viewer entries and automatic completeness enforcement remain proposed work.
- At this snapshot, historical entries showed Not verified when the workflow driver and
  measured source differed. See [backfill publication](benchmark-backfill.md#publication)
  for how the publisher now checks each commit against its own evidence.
- The 130-revision `extended-production-v1` qualification and the
  [dense follow-up](benchmark-dense-history-20261115.md) use separate measurement contracts.
  The viewer combines compatible workload grids without substituting one suite for the other.

### Earlier historical Linux compatibility and timeouts

The original #914/#986 Linux campaign failed on missing historical linker libraries. Selecting
Ubuntu 22.04 then allowed compilation but produced binaries that required a newer glibc
(`GLIBC_ABI_DT_RELR`). The deployed follow-up uses Ubuntu 24.04 and obtains `libicu70` from signed
Jammy package indexes without changing the runner's configured sources. Runtime receipts record
package and loaded-library hashes, OS, glibc and preparer identity. Historical compiler/source/LTO
configurations remain fixed. See
[the retained runtime smoke proof](benchmarks/historical-runtime-smoke-20261108.json).
The successful [Linux retry](https://github.com/mboworks/xff/actions/runs/42534282665) has now been
published; the obsolete Ubuntu 22.04 campaign requires no further retry.

The original macOS #914 warmup exceeded a 60-second command limit. New backfill plans record a
300-second command limit; [its macOS retry](https://github.com/mboworks/xff/actions/runs/42519073200)
succeeded. Preserve that report and the original successful macOS #986 report. Timeouts terminate
the worker process group, and no timed-out sample is retained. These historical failures are
resolved for those two PRs; the #877-880 attempt-1 HTTP 504 failures occurred before that runtime was exercised.

## November 9 browser verification

The published viewer loaded #914, #986 and #1143 in both CI datasets at 01:14 UTC, and #868 and
#876 on both at 03:58 UTC. Those checks retained exact merge commits, actual loaded landscape
payloads, conservative binary states, screenshots and absence of page errors.

The 09:35 check for #877-880 retained all eight successful selections. Each loaded its own
merge commit and landscape in both `linux / x86_64` and `macos / arm64`. Binary state remained
Not verified. Publication does not manufacture provenance. The catalog had 570 entries, and
the browser reported neither missing selections nor page errors. Future recovered entries
require the same actual selection and payload checks.
