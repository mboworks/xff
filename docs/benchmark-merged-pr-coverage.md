# Missing merged PR benchmark inventory

This snapshot covers the 277 PRs merged directly into `main` from September 19 through
December 20, 2026 at 11:11 UTC, ending at #1190. The published SQLite catalog also contains
#923 and #930, which merged into development branches and fall outside this inventory.

## Current coverage at the snapshot

- 219 PRs have core results for both Linux x86-64 and macOS arm64. Both platforms lack
  core results for the same 58 merges. Of these, 57 need recovery and #1190 is measuring.
- The [four-PR backfill](https://github.com/mboworks/xff/actions/runs/50617593903) started
  at 11:11 UTC for #894-897 on both platforms. This leaves 53 historical PRs outside the
  campaign. Check for retained reports again before scheduling anything else.
- Of the 69 gaps on November 9, thirteen now load on both platforms. These are #881-888,
  #890-893 and #1154. The remaining 56 appear in the table alongside #1164 and #1190.

### What counts as coverage

Count a core report only for the exact merge SHA, platform and merged source. For a combined
viewer entry, use its original `core_entry`. A selectable version can contain only the extended
suite. For example, #1164 has all 260 extended comparisons on each platform and none of the
468 core comparisons. Preserve those extended measurements when recovering the core reports.
Local measurements, PR previews and artifacts awaiting publication do not count as published CI.

| Original CI series | Core only | Core and extended | Extended only | Neither |
| ------------------ | --------: | ----------------: | ------------: | ------: |
| Linux x86-64       |       174 |                45 |             1 |      57 |
| macOS arm64        |       175 |                44 |             1 |      57 |

The dense `extended-production-v2` grid has 46 verified Linux entries and 45 verified macOS
entries for these direct merges. Within #1141-1189, #1143 and #1144 lack both extended grids.
Linux also lacks #1171 and macOS lacks #1176. The portable Linux x86-64 and Linux ARM64
series have separate histories. Both suites are present for all five portable versions
(#1185-1189) and both ARM64 versions (#1188-1189).

## Missing core results at the snapshot

Each row lacks both core reports. Historical workflow conclusions record what was observed.
A successful workflow alone cannot establish that a usable report was published or retained.
The inventory found no available core artifacts for these gaps.

| PR                                                 | Merged (UTC) | Merge commit   | Observed state                                                                                                                                                 |
| -------------------------------------------------- | ------------ | -------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [#1190](https://github.com/mboworks/xff/pull/1190) | 2026-12-20   | `bca15554d534` | [Main run in progress](https://github.com/mboworks/xff/actions/runs/50616327908). Exclude from backfill.                                                       |
| [#1164](https://github.com/mboworks/xff/pull/1164) | 2026-11-17   | `fa2e4e30e5e6` | Extended only. [Main aggregation failed](https://github.com/mboworks/xff/actions/runs/43997572377/job/133793496904) and no artifacts remain.                   |
| [#1136](https://github.com/mboworks/xff/pull/1136) | 2026-11-07   | `1f25ba6d4ae0` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42398990564))                                                                           |
| [#1132](https://github.com/mboworks/xff/pull/1132) | 2026-11-07   | `5d413a35cbec` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42378502027))                                                                           |
| [#1130](https://github.com/mboworks/xff/pull/1130) | 2026-11-07   | `ae8c5af3eb11` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42367122125))                                                                           |
| [#1128](https://github.com/mboworks/xff/pull/1128) | 2026-11-07   | `1278c8943a6a` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42354657340))                                                                           |
| [#1121](https://github.com/mboworks/xff/pull/1121) | 2026-11-06   | `d9bf84b04784` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42265512655))                                                                           |
| [#1118](https://github.com/mboworks/xff/pull/1118) | 2026-11-06   | `c7bb70cc6f3e` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42234848791))                                                                           |
| [#1115](https://github.com/mboworks/xff/pull/1115) | 2026-11-06   | `ab909839da7d` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42218900004))                                                                           |
| [#1113](https://github.com/mboworks/xff/pull/1113) | 2026-11-06   | `5729026a8482` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42200480427))                                                                           |
| [#1111](https://github.com/mboworks/xff/pull/1111) | 2026-11-06   | `5cade08b6701` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42184472882))                                                                           |
| [#1106](https://github.com/mboworks/xff/pull/1106) | 2026-11-06   | `e7e42d01e067` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/42146475737))                                                                           |
| [#1099](https://github.com/mboworks/xff/pull/1099) | 2026-11-05   | `76185cb37fa2` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41999670147))                                                                              |
| [#1098](https://github.com/mboworks/xff/pull/1098) | 2026-11-05   | `7c8cd64e02a8` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41986760505))                                                                              |
| [#1097](https://github.com/mboworks/xff/pull/1097) | 2026-11-05   | `910e2a7bbae5` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41977457900))                                                                           |
| [#1095](https://github.com/mboworks/xff/pull/1095) | 2026-11-05   | `6792b5030de7` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41962227281))                                                                           |
| [#1092](https://github.com/mboworks/xff/pull/1092) | 2026-11-04   | `a89459ed819a` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41920310179))                                                                           |
| [#1088](https://github.com/mboworks/xff/pull/1088) | 2026-11-04   | `9bd70fc9b460` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41851695947))                                                                              |
| [#1084](https://github.com/mboworks/xff/pull/1084) | 2026-11-04   | `f06cea15f5b1` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41798644066))                                                                           |
| [#1082](https://github.com/mboworks/xff/pull/1082) | 2026-11-04   | `6e6b25ffc869` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41783344161))                                                                              |
| [#1080](https://github.com/mboworks/xff/pull/1080) | 2026-11-04   | `669f68a3e263` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41771864734))                                                                              |
| [#1078](https://github.com/mboworks/xff/pull/1078) | 2026-11-03   | `76054b3a9c60` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41711975639))                                                                              |
| [#1073](https://github.com/mboworks/xff/pull/1073) | 2026-11-03   | `6db2de9e49f1` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41628320126))                                                                           |
| [#1067](https://github.com/mboworks/xff/pull/1067) | 2026-11-03   | `fb726c946063` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41573418793))                                                                           |
| [#1059](https://github.com/mboworks/xff/pull/1059) | 2026-11-03   | `22702c34a0bc` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41559497818))                                                                           |
| [#1057](https://github.com/mboworks/xff/pull/1057) | 2026-11-02   | `6bebe940ba36` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41524744291))                                                                           |
| [#1053](https://github.com/mboworks/xff/pull/1053) | 2026-11-02   | `dc4e70237eff` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41451327523))                                                                           |
| [#1050](https://github.com/mboworks/xff/pull/1050) | 2026-11-02   | `2d615ea1e447` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/41425575717))                                                                              |
| [#1044](https://github.com/mboworks/xff/pull/1044) | 2026-11-02   | `d546fcb3d864` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41378115229))                                                                           |
| [#1042](https://github.com/mboworks/xff/pull/1042) | 2026-11-02   | `2b21790502fd` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/41367091220))                                                                           |
| [#1027](https://github.com/mboworks/xff/pull/1027) | 2026-10-29   | `d406f4132d06` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/40816218296))                                                                           |
| [#1011](https://github.com/mboworks/xff/pull/1011) | 2026-10-23   | `801087f3e9a8` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/39886813900))                                                                              |
| [#1007](https://github.com/mboworks/xff/pull/1007) | 2026-10-14   | `33a01e13d7cd` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/38653097649))                                                                           |
| [#1006](https://github.com/mboworks/xff/pull/1006) | 2026-10-14   | `20095dd53c31` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/38644322359))                                                                              |
| [#994](https://github.com/mboworks/xff/pull/994)   | 2026-10-10   | `88d4facd15eb` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/38049489783))                                                                              |
| [#993](https://github.com/mboworks/xff/pull/993)   | 2026-10-10   | `dac3747d63ca` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/38045263735))                                                                           |
| [#979](https://github.com/mboworks/xff/pull/979)   | 2026-10-05   | `378d3540691e` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/37388497650))                                                                           |
| [#976](https://github.com/mboworks/xff/pull/976)   | 2026-10-06   | `73b2cfcd7101` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/37393233041))                                                                           |
| [#973](https://github.com/mboworks/xff/pull/973)   | 2026-10-05   | `dfd5447644f0` | Main run cancelled ([run](https://github.com/mboworks/xff/actions/runs/37388437775))                                                                           |
| [#954](https://github.com/mboworks/xff/pull/954)   | 2026-10-03   | `2817247f59cb` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/37138060568))                                                                              |
| [#950](https://github.com/mboworks/xff/pull/950)   | 2026-10-03   | `c262c0a71360` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/37114542638))                                                                              |
| [#939](https://github.com/mboworks/xff/pull/939)   | 2026-10-01   | `cc01d2edbab6` | No main-push benchmark run found                                                                                                                               |
| [#936](https://github.com/mboworks/xff/pull/936)   | 2026-10-01   | `be954012e048` | No main-push benchmark run found                                                                                                                               |
| [#935](https://github.com/mboworks/xff/pull/935)   | 2026-10-01   | `481c32aaf2bd` | Main run failed ([run](https://github.com/mboworks/xff/actions/runs/36831896372))                                                                              |
| [#928](https://github.com/mboworks/xff/pull/928)   | 2026-09-27   | `f0dfc3edefc7` | No main-push benchmark run found                                                                                                                               |
| [#916](https://github.com/mboworks/xff/pull/916)   | 2026-09-27   | `ce5ee3c40579` | No main-push benchmark run found                                                                                                                               |
| [#906](https://github.com/mboworks/xff/pull/906)   | 2026-09-21   | `79278f51e63c` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35662475460))                                                                           |
| [#905](https://github.com/mboworks/xff/pull/905)   | 2026-09-21   | `77c00ec8cbea` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35666152368))                                                                           |
| [#904](https://github.com/mboworks/xff/pull/904)   | 2026-09-21   | `80d75576c32b` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35667805574))                                                                           |
| [#903](https://github.com/mboworks/xff/pull/903)   | 2026-09-21   | `9b04999acb79` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35664420733))                                                                           |
| [#902](https://github.com/mboworks/xff/pull/902)   | 2026-09-22   | `be2f400392dc` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35677724823))                                                                           |
| [#901](https://github.com/mboworks/xff/pull/901)   | 2026-09-21   | `f76015ff96f8` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35653591054))                                                                           |
| [#899](https://github.com/mboworks/xff/pull/899)   | 2026-09-21   | `98d31e1616a7` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35564630217))                                                                           |
| [#898](https://github.com/mboworks/xff/pull/898)   | 2026-09-20   | `c0c0b6d39e26` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35538423416))                                                                           |
| [#897](https://github.com/mboworks/xff/pull/897)   | 2026-09-20   | `6e882aea6d2c` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35536193393)). In [backfill](https://github.com/mboworks/xff/actions/runs/50617593903). |
| [#896](https://github.com/mboworks/xff/pull/896)   | 2026-09-20   | `ced00ac473e6` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35529346711)). In [backfill](https://github.com/mboworks/xff/actions/runs/50617593903). |
| [#895](https://github.com/mboworks/xff/pull/895)   | 2026-09-20   | `a185ae12d70d` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35521619198)). In [backfill](https://github.com/mboworks/xff/actions/runs/50617593903). |
| [#894](https://github.com/mboworks/xff/pull/894)   | 2026-09-20   | `42febc0e8d0a` | Main run succeeded ([run](https://github.com/mboworks/xff/actions/runs/35510379808)). In [backfill](https://github.com/mboworks/xff/actions/runs/50617593903). |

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

## Reproduction and retained evidence

Refresh the read-only planner before choosing another campaign.

    bazel run //tools:benchmark_recovery -- --repository mboworks/xff

The planner checks active main runs and retained artifacts. Check active backfill workflows
separately. With `--dispatch-next --batch-size 4`, it refuses a concurrent campaign and selects
up to four of the oldest gaps with identical missing platforms after excluding retained results.
Check the [published viewer](https://mboworks.github.io/xff/benchmarks/) again after publication.

For the December inventory, compare the planner with the deployed `database-manifest.json`.
Match each merged entry by database, source and commit. Check the expanded database SHA-256
against the manifest and run SQLite `PRAGMA quick_check`. Look up `reports.id` by the manifest
`record_id` and inspect `catalog.core_entry` and `model.rows`. The live version slider loaded the
expected commit, canvas and report table for all thirteen recovered PRs on both platforms.
The first table row and row count matched the downloaded SQLite report for each selection.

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
- Historical entries conservatively show Not verified when workflow-driver provenance differs
  from the measured source. Do not retrofit unsupported binary verification.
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
