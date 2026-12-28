<!-- SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Training the optimized Linux release

**Keep ThinLTO and train both Linux x86-64 optimized binaries on every
release build.** Use the profile to optimize the code and to put
functions called together at startup near each other. Run the ThinLTO
backend at `-O3`, split cold blocks and keep hot and cold text separate.
Tests and the other three release pairs keep their current settings.

The deciding comparison was elapsed time against the tools used by
the 3D viewer. The new pair took **6.48% less time** than the current
release and beat the native tool in **55 additional comparisons** on
the same host. Peak resident memory fell 18.42%. The gain carried over
to the 270-case suite (4.33%) and to a million files (3.69%). The
stripped `xff` and `xff_full` binaries shrank by 1.30% and 8.57%.
The measured release build took 195 seconds, up from 102 seconds.

**Leave BOLT out of the release.** The proposed pair used 0.29% less
time than the BOLT candidate on the viewer grid. BOLT led by 0.24%
in the standard suite and the million-file result was close to a tie.
The proposed pair also retained packed relocations, used less memory
and avoided the unresolved BOLT relocation warnings.

The decision concerns the two x86-64-v3 glibc executables. The reference is
the [#1225 merge](https://github.com/mboworks/xff/commit/9bfea54f886073376d8bbca0aee1990ff296ba7c)
with libc++, the system allocator, Clang `-O3`, ThinLTO, LLD and packed
relative relocations. The [#1226](https://github.com/mboworks/xff/pull/1226)
report and [#1227](https://github.com/mboworks/xff/pull/1227) CI reordering
left the release sources, flags and benchmark workloads unchanged.
Both `xff` and `xff_full` ran as stripped, staged executables. Elapsed
time includes startup and draining the output. A negative change against
the current release means less time or memory. Positive viewer scores
mean xff finished ahead of the reference tool.

See the [viewer comparison](#against-the-tools-in-the-3d-viewer),
[longer commands](#longer-commands-and-trade-offs),
[training steps](#feedback-and-training), [build costs](#build-and-distribution-costs)
and [replay instructions](#reproducing-and-checking-the-measurements).

## Against the tools in the 3D viewer

In the last run, the proposed release won
**1,406 of 1,794** comparisons, up from 1,351.
It gained 55 wins and lost none. It beat the native tool
by at least 20% in 1,108 cells, up from 965.
Wins repeated in both passes rose from 1,326 to 1,389.
Of the changes, 26 went from losing both passes to winning
both, and none moved the other way. Elapsed time fell by
6.48% on the geometric mean. The two passes estimated
-6.46% and -6.50% separately.

The [viewer](../../tools/benchmark_landscape.py) plots
`100 * (1 - xff time / reference time)`. A positive score is a win.
The color scale is blue within ten points of a tie. It reaches dark
green at +20 and dark red at -20. A faster xff can improve a score
without changing the winner or the color.

### Which build should go forward?

Each row counts measurements from the same interleaved run. Wins use the
strict zero threshold. The Both column counts cells won on both passes. The three
threshold columns use percentage points against the native tool. Gained
and lost compare to the current release. Time and RSS compare xff builds,
so smaller is better. Near parity, a handful of crossings are often
sensitive to order.

| Build                            | Wins | Both |  >10 | >=20 | <-10 | Gained | Lost |   Time |     RSS |
| :------------------------------- | ---: | ---: | ---: | ---: | ---: | -----: | ---: | -----: | ------: |
| Current release / ThinLTO        | 1353 | 1333 | 1238 |  981 |  368 |      0 |    0 | +0.00% |  +0.00% |
| ThinLTO + PGO                    | 1392 | 1373 | 1300 | 1095 |  310 |     42 |    3 | -5.27% | -14.54% |
| Full LTO + PGO                   | 1394 | 1382 | 1303 | 1103 |  307 |     42 |    1 | -5.46% | -17.16% |
| Full LTO                         | 1356 | 1338 | 1241 |  988 |  368 |     10 |    7 | -0.16% |  -0.45% |
| ThinLTO + PGO / First training   | 1389 | 1377 | 1292 | 1086 |  315 |     37 |    1 | -5.20% | -14.55% |
| Full LTO / ThinLTO profile       | 1394 | 1377 | 1292 | 1100 |  308 |     41 |    0 | -5.35% | -17.17% |
| ThinLTO + PGO / Backend O3       | 1394 | 1380 | 1299 | 1097 |  306 |     42 |    1 | -5.38% | -14.16% |
| ThinLTO + PGO / Split functions  | 1395 | 1377 | 1302 | 1110 |  303 |     43 |    1 | -5.64% | -10.83% |
| ThinLTO + PGO / Sections         | 1403 | 1387 | 1301 | 1113 |  292 |     50 |    0 | -6.10% | -18.83% |
| ThinLTO + PGO + BOLT             | 1403 | 1391 | 1311 | 1121 |  283 |     53 |    3 | -6.54% | -17.95% |
| Full LTO + PGO / Backend O3      | 1388 | 1373 | 1298 | 1089 |  314 |     36 |    1 | -5.43% | -17.10% |
| Full LTO + PGO / Split functions | 1394 | 1376 | 1291 | 1078 |  319 |     41 |    0 | -4.92% | -10.60% |
| Context-sensitive PGO            | 1393 | 1378 | 1300 | 1098 |  303 |     41 |    1 | -5.44% | -15.78% |
| Native link + PGO                | 1383 | 1369 | 1286 | 1077 |  331 |     32 |    2 | -4.34% | -15.84% |
| ThinLTO + BOLT                   | 1391 | 1373 | 1277 | 1103 |  269 |     40 |    2 | -5.92% | -21.41% |

### Can a different layout or training mix do better?

The first screen had a tie at 1,403 wins. PGO with preserved sections
gained 50 and lost none. PGO with BOLT gained 53 and lost three.
BOLT was 0.47% faster on the geometric mean. Preserving sections without
BOLT used less peak memory. PGO with preserved sections was 0.95%
faster than its own PGO input, with a 95% interval of 0.81-1.05%.

The next comparison covered 690 cells at 20, 200, 2,000, 10,000 and
50,000 files. It used fresh builds and repeated some controls from the
first screen. Each layout variation used the same compiled objects as
its corresponding control. For both LTO modes I reproduced the original
unstripped program byte for byte before changing the link.

- **Sections** uses `-Wl,-z,keep-text-section-prefix`. **Split** also
  uses `-fsplit-machine-functions` at link time to move infrequent blocks
  out of hot functions. **Backend O3** passes `-Wl,--lto-O3`. In all
  cases the compile step already uses `-O3`.
- **Short queries** adds 144 commands to the 148 regular ones, using
  23 archive entries, 37 native files, 31 core files and a 64-file flat
  directory. There is no extra large-content pass. The two treatments
  [weight each extra raw profile](https://llvm.org/docs/CommandGuide/llvm-profdata.html)
  by 32 or 256 before merging. With ThinLTO and preserved sections,
  the lean link map shows 196,857 hot input bytes for ordinary training,
  640,086 at 32x and 762,722 at 256x. Neither weight improved on
  ordinary PGO with preserved sections.
- **Temporal profile** measures the first call to each function using
  [`-ftemporal-profile`](https://clang.llvm.org/docs/UsersManual.html)
  during C and C++ instrumentation. It cannot be applied to uninstrumented
  assembly inputs. [`llvm-profdata order`](https://llvm.org/docs/CommandGuide/llvm-profdata.html#order)
  produced an order of 2,139 symbols. **Startup order** feeds the
  corresponding indexed profile directly to LLD with `--irpgo-profile`
  and `--bp-startup-sort=function`. The runs without ordering keep the
  same compile profile and let LLD choose its usual order.

| Build                                          | Wins | Both | >10 | >=20 | <-10 | Gained | Lost |   Time |     RSS |
| :--------------------------------------------- | ---: | ---: | --: | ---: | ---: | -----: | ---: | -----: | ------: |
| Current release / ThinLTO                      |  527 |  520 | 486 |  373 |  124 |      0 |    0 | +0.00% |  +0.00% |
| ThinLTO + PGO                                  |  545 |  533 | 507 |  425 |  104 |     18 |    0 | -5.01% | -14.56% |
| Full LTO + PGO                                 |  542 |  534 | 509 |  429 |  107 |     15 |    0 | -5.28% | -17.15% |
| ThinLTO + PGO / Sections                       |  549 |  537 | 508 |  430 |  100 |     22 |    0 | -5.67% | -18.70% |
| ThinLTO + PGO + BOLT                           |  551 |  542 | 510 |  438 |   95 |     24 |    0 | -6.29% | -17.83% |
| ThinLTO + PGO / New training                   |  544 |  535 | 511 |  414 |  107 |     17 |    0 | -4.91% | -14.45% |
| ThinLTO + PGO / New training + sections        |  546 |  536 | 508 |  429 |  101 |     19 |    0 | -5.48% | -18.78% |
| ThinLTO + PGO / Backend O3 + sections          |  546 |  536 | 511 |  430 |  101 |     19 |    0 | -5.47% | -17.99% |
| ThinLTO + PGO / Split + sections               |  548 |  539 | 511 |  436 |   98 |     21 |    0 | -5.97% | -18.94% |
| ThinLTO + PGO / Backend O3 + split + sections  |  547 |  540 | 510 |  435 |   91 |     20 |    0 | -6.18% | -18.24% |
| ThinLTO + PGO / Short queries x32              |  544 |  533 | 508 |  423 |  106 |     17 |    0 | -4.80% | -14.32% |
| ThinLTO + PGO / Short queries x32 + sections   |  544 |  536 | 508 |  423 |  104 |     17 |    0 | -5.10% | -16.41% |
| ThinLTO + PGO / Short queries x256             |  540 |  537 | 507 |  421 |  105 |     13 |    0 | -4.78% | -12.92% |
| ThinLTO + PGO / Short queries x256 + sections  |  544 |  538 | 510 |  428 |  106 |     17 |    0 | -5.13% | -15.90% |
| Full LTO + PGO / New training                  |  544 |  538 | 509 |  427 |  105 |     17 |    0 | -5.20% | -17.13% |
| Full LTO + PGO / Sections                      |  550 |  538 | 508 |  435 |  107 |     23 |    0 | -5.67% | -18.51% |
| Full LTO + PGO / Backend O3 + sections         |  545 |  538 | 509 |  424 |  106 |     18 |    0 | -5.42% | -18.22% |
| Full LTO + PGO / Split + sections              |  553 |  537 | 512 |  433 |   99 |     26 |    0 | -5.95% | -18.44% |
| Full LTO + PGO / Backend O3 + split + sections |  549 |  540 | 512 |  429 |  100 |     22 |    0 | -5.62% | -18.17% |
| Full LTO + PGO / Short queries x32             |  543 |  535 | 508 |  431 |  103 |     16 |    0 | -5.40% | -16.90% |
| Full LTO + PGO / Short queries x32 + sections  |  545 |  538 | 510 |  426 |  104 |     18 |    0 | -5.23% | -17.58% |
| Full LTO + PGO / Short queries x256            |  543 |  537 | 506 |  426 |  104 |     16 |    0 | -5.23% | -15.60% |
| Full LTO + PGO / Short queries x256 + sections |  544 |  539 | 508 |  426 |  102 |     17 |    0 | -5.42% | -17.22% |
| Temporal profile                               |  543 |  535 | 509 |  423 |  106 |     16 |    0 | -4.96% | -14.58% |
| Temporal profile + sections                    |  544 |  537 | 508 |  428 |  105 |     17 |    0 | -5.23% | -18.53% |
| Startup order                                  |  546 |  542 | 505 |  426 |  103 |     19 |    0 | -5.36% | -17.80% |
| Startup order + sections                       |  553 |  542 | 510 |  428 |   98 |     26 |    0 | -5.79% | -19.62% |

Full LTO with splitting and the temporal startup layout each won 553
comparisons. ThinLTO with splitting, backend O3 and preserved sections
won 547, with 540 repeated wins, the fewest losses over 10% and the
lowest elapsed time among builds without BOLT. Its elapsed change was
-6.18% against the release and +0.12% against PGO with BOLT, with
a 95% interval of -0.06% to +0.35% for the latter. Six extra wins
at the zero crossing were within timing variation. I took the three
candidates forward, retrained the fastest one from scratch in the
proposed release script and also tried temporal ordering with its
other linker settings.

### Does ordering functions by first use help?

The next full comparison added two layouts combining the temporal
profile with splitting and backend O3. All section names were preserved
in these two layouts.

| Build                                                        | Wins | Both |  >10 | >=20 | <-10 | Gained | Lost |   Time |     RSS |
| :----------------------------------------------------------- | ---: | ---: | ---: | ---: | ---: | -----: | ---: | -----: | ------: |
| Current release / ThinLTO                                    | 1351 | 1333 | 1223 |  966 |  372 |      0 |    0 | +0.00% |  +0.00% |
| ThinLTO + PGO / First training                               | 1393 | 1375 | 1291 | 1073 |  314 |     43 |    1 | -5.00% | -14.57% |
| ThinLTO + PGO / Sections                                     | 1393 | 1375 | 1290 | 1089 |  300 |     43 |    1 | -5.68% | -18.86% |
| ThinLTO + PGO + BOLT                                         | 1397 | 1378 | 1293 | 1106 |  279 |     47 |    1 | -6.16% | -18.01% |
| ThinLTO + PGO / New training + Split + sections              | 1399 | 1378 | 1285 | 1083 |  294 |     48 |    0 | -5.63% | -19.06% |
| ThinLTO + PGO / New training + Backend O3 + split + sections | 1397 | 1376 | 1291 | 1093 |  291 |     48 |    2 | -5.83% | -18.37% |
| Full LTO + PGO / New training + Split + sections             | 1397 | 1380 | 1286 | 1092 |  291 |     47 |    1 | -5.84% | -18.52% |
| Startup order + sections                                     | 1400 | 1386 | 1291 | 1088 |  301 |     50 |    1 | -5.71% | -19.72% |
| Temporal profile + split + O3 + sections                     | 1394 | 1379 | 1296 | 1088 |  298 |     44 |    1 | -5.73% | -18.78% |
| Startup order + split + O3 + sections                        | 1401 | 1386 | 1296 | 1112 |  285 |     51 |    1 | -6.25% | -18.41% |
| PGO + split functions / Default order                        | 1399 | 1374 | 1286 | 1086 |  289 |     49 |    1 | -5.85% | -18.44% |

The ordinary PGO release script produced 1,399 wins and 1,086 wins by
at least 20%. Startup ordering improved those counts by 2 and 26.
The first difference was within timing uncertainty. The second had a
95% interval of 4 to 29 additional cells. The ordered build used 0.43%
less time. This result came from choosing among several candidates on
the same observations. It needed an independent repeat.

### Repeating the comparison with fresh profiles

The last run retained both ordinary PGO builds, the current release
and the BOLT control. It left out the earlier ordered build. The two
rows marked "Second temporal profile" use the very same objects and
profile. Only the order at link time changes. The temporal release
script uses a third independent profile with the same training commands.
All three temporal builds recorded 2,139 symbols in first-use order.

| Build                                                        | Wins | Both |  >10 | >=20 | <-10 | Gained | Lost |   Time |     RSS |
| :----------------------------------------------------------- | ---: | ---: | ---: | ---: | ---: | -----: | ---: | -----: | ------: |
| Current release / ThinLTO                                    | 1351 | 1326 | 1235 |  965 |  371 |      0 |    0 | +0.00% |  +0.00% |
| PGO + split functions / Default order                        | 1402 | 1385 | 1295 | 1086 |  294 |     52 |    1 | -5.86% | -18.43% |
| ThinLTO + PGO / New training + Backend O3 + split + sections | 1396 | 1390 | 1289 | 1091 |  299 |     46 |    1 | -5.76% | -18.38% |
| ThinLTO + PGO + BOLT                                         | 1400 | 1386 | 1297 | 1090 |  277 |     50 |    1 | -6.20% | -18.00% |
| Second temporal profile, default order                       | 1401 | 1385 | 1291 | 1105 |  296 |     50 |    0 | -5.94% | -18.76% |
| Second temporal profile + startup order                      | 1401 | 1384 | 1294 | 1101 |  288 |     50 |    0 | -6.08% | -18.38% |
| Proposed Linux release / PGO + first-use order               | 1406 | 1389 | 1300 | 1108 |  266 |     55 |    0 | -6.48% | -18.42% |

**Use first-call order.** Holding the objects and profile fixed, asking
LLD to order the functions reduced elapsed time by 0.55% on the first
profile and 0.15% on the second. The central 95% of resampled reductions
were 0.44% to 0.69% and 0.01% to 0.28%. The effect varies by training
run. The second ordered pair still took 0.24% less time than ordinary
split PGO, with a resampled range of 0.12% to 0.38%.

Over all cells, the proposed release took 0.66% less time than ordinary
split PGO and 0.29% less than the PGO binary rewritten by BOLT. The
difference from ordinary split PGO reached 1.17% at 10 to 100 files.
At 10,000 files and above it was only 0.11%, with a range spanning a
tie. First-call ordering uses the profile we already collect. It needs
no additional training run, recompile or post-link rewrite. These small
differences in time give better evidence than the exact count of extra
wins near a tie.

| Subset                       | Cells | Old wins | New wins | Both | >=20 | <-10 |   Time |     RSS |
| :--------------------------- | ----: | -------: | -------: | ---: | ---: | ---: | -----: | ------: |
| Nested core + extended       |  1092 |      757 |      797 |  787 |  605 |  211 | -6.71% | -19.31% |
| Independent core + extended  |  1092 |      776 |      819 |  805 |  636 |  192 | -6.66% | -19.18% |
| Main sizes and CPUs          |   728 |      520 |      541 |  535 |  422 |  132 | -6.90% | -19.36% |
| PR core sizes and CPUs       |   360 |      293 |      299 |  295 |  255 |   38 | -7.33% | -17.80% |
| Main core sizes and CPUs     |   468 |      398 |      407 |  403 |  332 |   38 | -6.37% | -17.26% |
| Main extended sizes and CPUs |   260 |      122 |      134 |  132 |   90 |   94 | -7.86% | -23.01% |
| 1 CPU                        |   598 |      466 |      477 |  472 |  360 |   78 | -6.65% | -18.87% |
| 3 CPUs                       |   598 |      447 |      464 |  461 |  378 |   94 | -6.64% | -18.37% |
| 10 CPUs                      |   598 |      438 |      465 |  456 |  370 |   94 | -6.15% | -18.02% |
| 10-100 files                 |   552 |      360 |      360 |  360 |  338 |  171 | -7.77% | -19.53% |
| 10,000+ files                |   552 |      504 |      524 |  519 |  357 |   13 | -4.64% | -16.65% |
| 100,000 files                |   138 |      122 |      127 |  127 |   92 |    6 | -3.97% | -14.88% |
| Files and name-txt vs find   |   312 |      110 |      126 |  117 |   42 |  119 | -5.59% | -16.97% |
| Same two at 10,000+ files    |    96 |       95 |       96 |   94 |   42 |    0 | -2.57% | -15.91% |

Across the 156 additional `files-safe` cases, elapsed time changed
by -5.43% and RSS by -16.53% against the current xff.

### Does selecting the fastest seven matter?

The viewer takes each tool's seven fastest elapsed times and uses
those runs for peak RSS (resident set size). RSS measures memory
resident in RAM at the child's peak. I repeated the comparison
using all nine observations and then using the median of each metric.
Each row still averages the two passes. Old and new wins count results
against the native tools. Faster and Less RSS compare xff to its
previous release across all 1,794 cells.

| Each pass     | Old wins | New wins | Gained | Lost | Faster | Less RSS |   Time |     RSS |
| :------------ | -------: | -------: | -----: | ---: | -----: | -------: | -----: | ------: |
| Fastest seven |     1351 |     1406 |     55 |    0 |   1741 |     1794 | -6.48% | -18.42% |
| All nine      |     1352 |     1411 |     59 |    0 |   1719 |     1794 | -6.34% | -18.41% |
| Median        |     1350 |     1405 |     57 |    2 |   1740 |     1794 | -6.57% | -18.60% |

### Did any searches slow down?

The columns marked twice count changes in the same direction on both
passes. These comparisons use the current xff as the baseline.
Every slower cell in the viewer took less than 65 ms. Peak RSS was lower
in every cell when averaged over the runs in the viewer estimate.

| CPUs | Cells | Faster | Faster twice | Slower twice | Over 1% slower twice |
| :--- | ----: | -----: | -----------: | -----------: | -------------------: |
| 1    |   598 |    583 |          564 |            3 |                    1 |
| 3    |   598 |    585 |          552 |            1 |                    0 |
| 10   |   598 |    573 |          526 |           10 |                    3 |
| All  |  1794 |   1741 |         1642 |           14 |                    4 |

Four cells each took over 1% longer in both passes. The same name query
counts against two different reference tools. I repeated the three distinct
commands on fresh fixtures with [four more pairs of passes](linux-release-pgo-20261227/repeat.jsonl.gz).
Each pair used a different interleaved order and its reverse. All three
CPU limits and native tools ran in each repeat. The table shows the
affected CPU limit and the number of pairs in which the new release was
faster. These targeted checks stay separate from the original grid.

| Command               | Tree  |   Files | CPUs | First result | Base ms | New ms | Repeat | Faster pairs |
| :-------------------- | :---- | ------: | ---: | -----------: | ------: | -----: | -----: | -----------: |
| content-regex         | broad | 100,000 |   10 |       +5.26% |   63.42 |  61.50 | -3.03% |          3/4 |
| content-absent_marker | deep  |  10,000 |    1 |       +1.45% |   19.84 |  19.27 | -2.86% |          3/4 |
| name-txt              | deep  |  20,000 |   10 |       +3.87% |    7.03 |   6.87 | -2.37% |          3/4 |

Each of these three searches finished sooner in three of four pairs.
The repeated estimates reversed the original slowdowns. Their variation
across orders makes them poor estimates of any lasting gain or loss.

### The remaining gap

For the two core discovery tasks against `find`, xff won all 96
comparisons at 10,000 files and above. It won 94 on both passes.
Smaller trees account for the remaining losses in these two series.
Metadata filtering still trails `find` even on some large trees.

The Never won column counts losses in both passes. The column against the tool
uses the geometric mean time ratio, with positive percentages favoring
xff. The last column compares the two xff builds.

| Task / tool                     | Cells | Old wins | New wins | Both | Never won | >=20 | vs tool |   Time |
| :------------------------------ | ----: | -------: | -------: | ---: | --------: | ---: | ------: | -----: |
| metadata-time / find            |    78 |        9 |       22 |   18 |        55 |    1 |  -6.55% | -9.75% |
| files / find                    |   156 |       53 |       59 |   56 |        94 |   18 |  +0.14% | -5.38% |
| files-exact / find              |    78 |       23 |       30 |   29 |        48 |    6 |  -2.65% | -6.55% |
| name-txt / find                 |   156 |       57 |       67 |   61 |        88 |   24 |  +2.94% | -5.79% |
| name-native / find              |    78 |       30 |       34 |   33 |        42 |   13 |  +1.63% | -6.81% |
| archive-tar / tar               |    78 |       42 |       46 |   45 |        31 |   40 | +25.33% | -8.54% |
| content-absent_marker / rg      |   156 |      139 |      139 |  139 |        14 |  102 | +29.25% | -4.83% |
| fuzzy-discovery-zzzz / find+fzf |   156 |      147 |      154 |  154 |         1 |  127 | +35.05% | -7.85% |
| name-txt / rg                   |   156 |      153 |      154 |  154 |         2 |  142 | +38.76% | -5.79% |
| files / rg                      |   156 |      153 |      155 |  154 |         1 |  122 | +37.28% | -5.38% |
| content-regex / rg              |    78 |       78 |       78 |   78 |         0 |   73 | +42.65% | -6.50% |
| content-needle / rg             |   156 |      156 |      156 |  156 |         0 |  143 | +41.94% | -4.82% |
| fuzzy-discovery-hdn / find+fzf  |   156 |      155 |      156 |  156 |         0 |  141 | +39.19% | -7.80% |
| fuzzy-discovery-itm / find+fzf  |   156 |      156 |      156 |  156 |         0 |  156 | +55.07% | -7.65% |

### What the current hosted history shows

The [#1227 Linux run](https://github.com/mboworks/xff/actions/runs/52107793577)
is a separate reference. Its [728 estimates](linux-release-pgo-20261227/ci-1227.jsonl.gz)
cover one and three CPUs. The core result pools shards 0, 2 and 3 as selected by
the [adaptive merge](../../tools/benchmark_shards.py). The extended result uses the
same release pair. Each tool contributes its fastest seven of nine observations.

The current release won 519 comparisons, 330 by at least 20%. It won
308 of 504 below 10,000 files and 211 of 224 at or above that count. In
the larger group, `files` and `name-txt` each beat `find` on all 16 cells.
The main remaining gap was `metadata-time` against `find`. At 100,000
files on three CPUs, xff took 102 ms against 113 ms on the broad tree
and 143 ms against 122 ms on the deep tree. The local experiment uses
its own reference timings for every comparison.

### How the viewer comparisons were measured

These runs used the viewer's [core commands](../../tools/benchmark_compare.py)
and [extended commands](../../tools/benchmark_extended.py), with real reference
programs running alongside the candidates in the same shuffled schedule.

The reference programs were find (GNU findutils) 4.10.0, fzf 0.67.0 (debian), ripgrep 15.1.0, tar (GNU tar) 1.35.

- `xff` ran the core tasks and `xff_full` ran the extended tasks. Each
  comparison fixes the reference, operation, shape, file count and CPU
  limit. We used all 13 file counts from 10 through 100,000, both broad
  and deep trees and hard limits of 1, 3 and 10 CPUs, including every
  process in the `find | fzf` pipeline. The `--jobs`, `--threads` and
  `GOMAXPROCS` settings supplement those limits. All ran on the same Linux
  machine. The 10-CPU runs extend the hosted workflow's CPU range.
- Each core layout gives 702 comparisons. The independent trees reproduce
  the CI-style fixtures. The other set uses the [nested local v2 roots](../../tools/benchmark_layouts.py).
  Adding 390 dense extended comparisons to either produces a 1,092-cell
  grid. Totals across both count the extended cells once, giving 1,794.
  File and name queries appear twice against different tools. Each uses
  the same xff observation for both comparisons. We compare `files-safe`
  only to the current release. Standalone filtering of an existing list
  by `fzf` has no xff discovery counterpart.
- Every participant and budget ran once per round, one command or
  pipeline at a time. Each pass started with a warmup and used nine
  timed rounds. Orders alternate direction in pairs. The second pass
  reverses every round, including the ninth, and changes the order of
  trees, sizes and queries. CI pools three rounds from each of three
  selected runners. This study keeps all nine on one host so every
  candidate sees the same machine and fixtures. Every invocation checks complete record
  multisets, including multiplicity, separators, diagnostics and exit
  status, after the timer stops.
- For each pass we used the [viewer estimator](../../tools/benchmark_matrix.py)
  separately for each participant and budget, averaging its fastest seven
  of nine. We compared the averages of the two pass estimates and also
  counted wins in both passes. Elapsed and peak RSS changes versus the current
  release are geometric means of cell ratios. Counts describe this grid,
  with no weighting for real-world invocation frequencies.
- A block covers all budgets and participants for one operation and
  fixture in one pass. We discarded and reran the whole block if swap
  activity occurred or estimated other CPU time exceeded the larger of
  250 ms and 30% of one core over the block. No result was rejected
  based on which program won.

The compressed index for each run lists the binaries, tool and driver
hashes and observation files. Per-operation records have
one shared command template per CPU limit, with `thin` standing for the
xff under test. Samples retain execution order, the warmup (round 0),
the remaining nine rounds, times in nanoseconds, CPU times in microseconds
and RSS in bytes. The participant number indexes that operation's list.
Quiet counts accepted blocks below 0.1 estimated background CPUs.
The timings column excludes warmups and discarded blocks.

| Run     | Evidence                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | Blocks | Retries | Quiet | Timings |
| :------ | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -----: | ------: | ----: | ------: |
| screen  | [Index](linux-release-pgo-20261227/screen-index.jsonl.gz) / Nested [1](linux-release-pgo-20261227/screen-v2-broad-1-1.jsonl.gz) [2](linux-release-pgo-20261227/screen-v2-broad-1-2.jsonl.gz) [3](linux-release-pgo-20261227/screen-v2-broad-2-1.jsonl.gz) [4](linux-release-pgo-20261227/screen-v2-broad-2-2.jsonl.gz) [5](linux-release-pgo-20261227/screen-v2-deep-1-1.jsonl.gz) [6](linux-release-pgo-20261227/screen-v2-deep-1-2.jsonl.gz) [7](linux-release-pgo-20261227/screen-v2-deep-2-1.jsonl.gz) [8](linux-release-pgo-20261227/screen-v2-deep-2-2.jsonl.gz) / Independent [1](linux-release-pgo-20261227/screen-legacy-broad-1-1.jsonl.gz) [2](linux-release-pgo-20261227/screen-legacy-broad-1-2.jsonl.gz) [3](linux-release-pgo-20261227/screen-legacy-broad-2-1.jsonl.gz) [4](linux-release-pgo-20261227/screen-legacy-broad-2-2.jsonl.gz) [5](linux-release-pgo-20261227/screen-legacy-deep-1-1.jsonl.gz) [6](linux-release-pgo-20261227/screen-legacy-deep-1-2.jsonl.gz) [7](linux-release-pgo-20261227/screen-legacy-deep-2-1.jsonl.gz) [8](linux-release-pgo-20261227/screen-legacy-deep-2-2.jsonl.gz) / Extended [1](linux-release-pgo-20261227/screen-extended-broad-1-1.jsonl.gz) [2](linux-release-pgo-20261227/screen-extended-broad-1-2.jsonl.gz) [3](linux-release-pgo-20261227/screen-extended-broad-2-1.jsonl.gz) [4](linux-release-pgo-20261227/screen-extended-broad-2-2.jsonl.gz) [5](linux-release-pgo-20261227/screen-extended-deep-1-1.jsonl.gz) [6](linux-release-pgo-20261227/screen-extended-deep-1-2.jsonl.gz) [7](linux-release-pgo-20261227/screen-extended-deep-2-1.jsonl.gz) [8](linux-release-pgo-20261227/screen-extended-deep-2-2.jsonl.gz) |   1092 |      39 |  1069 | 474,552 |
| blend   | [Index](linux-release-pgo-20261227/blend-index.jsonl.gz) / Nested [1](linux-release-pgo-20261227/blend-v2-broad-1-1.jsonl.gz) [2](linux-release-pgo-20261227/blend-v2-broad-1-2.jsonl.gz) [3](linux-release-pgo-20261227/blend-v2-broad-2-1.jsonl.gz) [4](linux-release-pgo-20261227/blend-v2-broad-2-2.jsonl.gz) [5](linux-release-pgo-20261227/blend-v2-deep-1-1.jsonl.gz) [6](linux-release-pgo-20261227/blend-v2-deep-1-2.jsonl.gz) [7](linux-release-pgo-20261227/blend-v2-deep-2-1.jsonl.gz) [8](linux-release-pgo-20261227/blend-v2-deep-2-2.jsonl.gz) / Independent [1](linux-release-pgo-20261227/blend-legacy-broad-1-1.jsonl.gz) [2](linux-release-pgo-20261227/blend-legacy-broad-1-2.jsonl.gz) [3](linux-release-pgo-20261227/blend-legacy-broad-2-1.jsonl.gz) [4](linux-release-pgo-20261227/blend-legacy-broad-2-2.jsonl.gz) [5](linux-release-pgo-20261227/blend-legacy-deep-1-1.jsonl.gz) [6](linux-release-pgo-20261227/blend-legacy-deep-1-2.jsonl.gz) [7](linux-release-pgo-20261227/blend-legacy-deep-2-1.jsonl.gz) [8](linux-release-pgo-20261227/blend-legacy-deep-2-2.jsonl.gz) / Extended [1](linux-release-pgo-20261227/blend-extended-broad-1.jsonl.gz) [2](linux-release-pgo-20261227/blend-extended-broad-2.jsonl.gz) [3](linux-release-pgo-20261227/blend-extended-deep-1.jsonl.gz) [4](linux-release-pgo-20261227/blend-extended-deep-2.jsonl.gz)                                                                                                                                                                                                                                                                                                        |    420 |       1 |   412 | 318,600 |
| confirm | [Index](linux-release-pgo-20261227/confirm-index.jsonl.gz) / Nested [1](linux-release-pgo-20261227/confirm-v2-broad-1-1.jsonl.gz) [2](linux-release-pgo-20261227/confirm-v2-broad-1-2.jsonl.gz) [3](linux-release-pgo-20261227/confirm-v2-broad-2-1.jsonl.gz) [4](linux-release-pgo-20261227/confirm-v2-broad-2-2.jsonl.gz) [5](linux-release-pgo-20261227/confirm-v2-deep-1-1.jsonl.gz) [6](linux-release-pgo-20261227/confirm-v2-deep-1-2.jsonl.gz) [7](linux-release-pgo-20261227/confirm-v2-deep-2-1.jsonl.gz) [8](linux-release-pgo-20261227/confirm-v2-deep-2-2.jsonl.gz) / Independent [1](linux-release-pgo-20261227/confirm-legacy-broad-1-1.jsonl.gz) [2](linux-release-pgo-20261227/confirm-legacy-broad-1-2.jsonl.gz) [3](linux-release-pgo-20261227/confirm-legacy-broad-2-1.jsonl.gz) [4](linux-release-pgo-20261227/confirm-legacy-broad-2-2.jsonl.gz) [5](linux-release-pgo-20261227/confirm-legacy-deep-1-1.jsonl.gz) [6](linux-release-pgo-20261227/confirm-legacy-deep-1-2.jsonl.gz) [7](linux-release-pgo-20261227/confirm-legacy-deep-2-1.jsonl.gz) [8](linux-release-pgo-20261227/confirm-legacy-deep-2-2.jsonl.gz) / Extended [1](linux-release-pgo-20261227/confirm-extended-broad-1.jsonl.gz) [2](linux-release-pgo-20261227/confirm-extended-broad-2.jsonl.gz) [3](linux-release-pgo-20261227/confirm-extended-deep-1.jsonl.gz) [4](linux-release-pgo-20261227/confirm-extended-deep-2.jsonl.gz)                                                                                                                                                                                                                                                              |   1092 |       7 |  1085 | 356,616 |
| stable  | [Index](linux-release-pgo-20261227/stable-index.jsonl.gz) / Nested [1](linux-release-pgo-20261227/stable-v2-broad-1.jsonl.gz) [2](linux-release-pgo-20261227/stable-v2-broad-2.jsonl.gz) [3](linux-release-pgo-20261227/stable-v2-deep-1.jsonl.gz) [4](linux-release-pgo-20261227/stable-v2-deep-2.jsonl.gz) / Independent [1](linux-release-pgo-20261227/stable-legacy-broad-1.jsonl.gz) [2](linux-release-pgo-20261227/stable-legacy-broad-2.jsonl.gz) [3](linux-release-pgo-20261227/stable-legacy-deep-1.jsonl.gz) [4](linux-release-pgo-20261227/stable-legacy-deep-2.jsonl.gz) / Extended [1](linux-release-pgo-20261227/stable-extended-broad-1.jsonl.gz) [2](linux-release-pgo-20261227/stable-extended-broad-2.jsonl.gz) [3](linux-release-pgo-20261227/stable-extended-deep-1.jsonl.gz) [4](linux-release-pgo-20261227/stable-extended-deep-2.jsonl.gz)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |   1092 |       9 |  1085 | 238,680 |

Retries count the blocks discarded before a completed checkpoint. During
the first comparison another build occupied the machine and the guard
stopped one fixture after four additional rejected blocks. I resumed at
the last completed fixture after waiting for the machine to become idle.

The connection dropped during the final repeat. I kept 105 completed
fixtures and resumed the other 51. A block with two swap reads was
discarded. No accepted block recorded swap traffic. As a check, I
excluded both passes of the local v2 deep trees with 500 and 50,000
files, covering all 54 cells that might have overlapped reconnection.
Across the remaining 1,740 cells, the proposed release used 6.50% less
time, gained 53 wins and gained 138 wins by at least 20%.

### How stable are the results?

In the final repeat, the first column identifies the build being
compared with the proposed release. The time column is the relative change
from that control to the proposed release. Negative means faster. The
last two columns give changes in the count of comparisons won.

| Control                                       | Subset                     | Cells |             Time (%) |           Wins |     Wins by >=20% |
| :-------------------------------------------- | :------------------------- | ----: | -------------------: | -------------: | ----------------: |
| Current release / ThinLTO                     | All                        |  1794 | -6.48 [-6.58, -6.33] | +55 [+48, +67] | +143 [+113, +140] |
| Current release / ThinLTO                     | Main sizes and CPUs        |   728 | -6.90 [-7.05, -6.67] | +21 [+18, +29] |    +66 [+47, +66] |
| Current release / ThinLTO                     | 1 CPU                      |   598 | -6.65 [-6.81, -6.39] |  +11 [+8, +16] |    +93 [+70, +90] |
| Current release / ThinLTO                     | 3 CPUs                     |   598 | -6.64 [-6.83, -6.43] | +17 [+14, +25] |    +22 [+18, +30] |
| Current release / ThinLTO                     | 10 CPUs                    |   598 | -6.15 [-6.34, -5.89] | +27 [+20, +32] |    +28 [+17, +29] |
| Current release / ThinLTO                     | 10-100 files               |   552 | -7.77 [-7.93, -7.51] |    +0 [+0, +2] |    +45 [+34, +46] |
| Current release / ThinLTO                     | 10,000+ files              |   552 | -4.64 [-4.83, -4.40] | +20 [+15, +26] |    +39 [+27, +44] |
| Current release / ThinLTO                     | Files and name-txt vs find |   312 | -5.59 [-5.86, -5.29] | +16 [+12, +23] |      +8 [+2, +12] |
| Current release / ThinLTO                     | One reference per command  |  1482 | -6.66 [-6.75, -6.52] | +52 [+47, +64] |  +104 [+81, +104] |
| PGO + split functions / Default order         | All                        |  1794 | -0.66 [-0.79, -0.52] |   +4 [-2, +14] |     +22 [-3, +22] |
| PGO + split functions / Default order         | Main sizes and CPUs        |   728 | -0.73 [-0.93, -0.53] |    +2 [-1, +8] |     +12 [-2, +14] |
| PGO + split functions / Default order         | 1 CPU                      |   598 | -0.56 [-0.76, -0.31] |    +0 [-3, +5] |     +18 [-3, +16] |
| PGO + split functions / Default order         | 3 CPUs                     |   598 | -0.87 [-1.10, -0.68] |    +4 [+0, +8] |       +2 [-2, +8] |
| PGO + split functions / Default order         | 10 CPUs                    |   598 | -0.56 [-0.76, -0.31] |    +0 [-4, +7] |       +2 [-5, +6] |
| PGO + split functions / Default order         | 10-100 files               |   552 | -1.17 [-1.38, -0.92] |    +0 [-1, +1] |     +10 [-1, +10] |
| PGO + split functions / Default order         | 10,000+ files              |   552 | -0.11 [-0.31, +0.13] |    +1 [-3, +5] |       +1 [-7, +9] |
| PGO + split functions / Default order         | Files and name-txt vs find |   312 | -0.85 [-1.12, -0.54] |    +2 [-3, +8] |       -1 [-5, +5] |
| ThinLTO + PGO / Backend O3 + split + sections | All                        |  1794 | -0.76 [-0.87, -0.61] |  +10 [-1, +15] |     +17 [-5, +19] |
| ThinLTO + PGO + BOLT                          | All                        |  1794 | -0.29 [-0.41, -0.15] |   +6 [-4, +12] |     +18 [-7, +17] |
| ThinLTO + PGO + BOLT                          | 10-100 files               |   552 | -0.72 [-0.91, -0.44] |    +0 [-1, +1] |       +7 [-4, +7] |
| ThinLTO + PGO + BOLT                          | 10,000+ files              |   552 | +0.07 [-0.15, +0.29] |    +1 [-3, +5] |       +6 [-6, +9] |
| Second temporal profile, default order        | All                        |  1794 | -0.57 [-0.68, -0.42] |   +5 [-2, +13] |      +3 [-9, +16] |
| Second temporal profile + startup order       | All                        |  1794 | -0.42 [-0.54, -0.27] |   +5 [-3, +12] |     +7 [-10, +14] |

The [first comparison](linux-release-pgo-20261227/screen-intervals.jsonl.gz) uses ThinLTO + PGO with preserved text prefixes as the candidate. The [five-size comparison](linux-release-pgo-20261227/blend-intervals.jsonl.gz) uses the strongest shortlisted configuration. The [first full confirmation](linux-release-pgo-20261227/confirm-intervals.jsonl.gz) uses the new ordinary PGO release pair. The repeat measures both the [temporal release](linux-release-pgo-20261227/stable-intervals.jsonl.gz) and [ordinary PGO release](linux-release-pgo-20261227/stable-chosen-intervals.jsonl.gz) as candidates. For the isolated ordering effect, see the [first profile](linux-release-pgo-20261227/confirm-order-intervals.jsonl.gz) and [second profile](linux-release-pgo-20261227/stable-order-intervals.jsonl.gz).

These intervals describe timing noise on the measured grid. They hold
the trees, binaries, commands and CPU budgets fixed. They do not include
uncertainty from training, hardware or the choice of operations. The
10,000 resamples each draw nine round numbers with replacement within
a task, tree and size. Each draw applies to both passes, every CPU
budget, all xff builds and their reference programs. This preserves the
reversed execution order. Recompute the fastest seven for each pass and
the score for each comparison, then take the 2.5th and 97.5th percentiles.
A win change counts net crossings over the indicated threshold.
The brackets show the middle 95% of the resampled results. Selecting
the fastest seven again and applying a hard cutoff can shift the
whole distribution of counts. For example, the observed gain of 143
wins by at least 20% lies above the resampled range of 113 to 140.
Use these ranges to judge sensitivity to timing variation.

For exact replay, omit `files-safe` and sort by study, tree shape,
numeric size and task. Start with `state = 20261227`. Within each group
generate all 10,000 draws, then continue the sequence for the next
group. Each round number is `1 + (state - 1) % 9` after updating
`state = 48271 * state % 2147483647`. Use the 250th and 9,750th values
in sorted order. The compressed records also include median estimates,
the two green thresholds and a check counting each xff invocation once.
The latter keeps `find` for operations shared with `rg`.

## What changes for a search?

| Candidate vs reference         |   Standard time [95%] |     RSS |    Million time [95%] |    RSS |
| :----------------------------- | --------------------: | ------: | --------------------: | -----: |
| Proposed vs current release    | -4.33% [-4.49, -4.22] | -16.07% | -3.69% [-3.85, -3.42] | -8.86% |
| Proposed vs first PGO build    | +0.01% [-0.13, +0.16] |  -3.74% | -0.25% [-0.46, +0.01] | -1.60% |
| Proposed vs PGO with BOLT      | +0.24% [+0.11, +0.33] |  -0.77% | -0.13% [-0.35, +0.05] | -0.89% |
| Temporal vs ordinary split PGO | +0.08% [-0.04, +0.23] |  -0.01% | -0.22% [-0.42, +0.00] | +0.08% |

The **standard suite** covers both generations of broad and deep 100,000-file
trees, content hits and misses, ordered subsequences, file and name queries,
metadata, regex searches, archive traversal and explicit hash and line output.
The larger fixtures have 120,000 files per tree, 300,000 archive entries or
192 files of 8 MiB each. Only `xff_full` handles the archive cases.
The **million-file suite** measures listing and matching `*.txt`. Half the
names end in `.txt`. Name lengths range from 12 to 48 bytes. The flat tree
puts every file in one directory. The other tree has 1,000 directories with
1,000 files each. Both default sorting and `--sort=none` are represented.

The following tables compare the proposed release to the current release.
The last two columns count case estimates in each direction, including small changes.

| Suite    | CPUs | Cases |   Time | 95% interval (%) | Peak RSS | CPU time | Faster | Slower |
| :------- | ---: | ----: | -----: | ---------------: | -------: | -------: | -----: | -----: |
| Standard |    1 |    90 | -3.93% |   [-4.04, -3.86] |  -16.95% |   -4.16% |     89 |      1 |
| Standard |    3 |    90 | -3.93% |   [-4.15, -3.74] |  -15.73% |   -4.38% |     80 |     10 |
| Standard |   10 |    90 | -5.13% |   [-5.49, -4.84] |  -15.52% |   -4.55% |     86 |      4 |
| Million  |    1 |    16 | -2.41% |   [-2.57, -2.22] |  -11.41% |   -2.44% |     16 |      0 |
| Million  |    3 |    16 | -3.19% |   [-3.42, -2.90] |   -8.36% |   -2.91% |     15 |      1 |
| Million  |   10 |    16 | -5.44% |   [-5.90, -4.72] |   -6.74% |   -2.58% |     16 |      0 |

### File listing and name filtering

| Workload                   | Cases |   Time | 95% interval (%) | Peak RSS | CPU time |
| :------------------------- | ----: | -----: | ---------------: | -------: | -------: |
| Standard, files            |    24 | -1.41% |   [-1.82, -1.12] |  -18.11% |   -2.17% |
| Standard, name-txt         |    24 | -2.10% |   [-2.44, -1.82] |  -18.18% |   -2.59% |
| Million, sorted files      |    12 | -5.69% |   [-5.94, -5.03] |   -8.07% |   -4.46% |
| Million, sorted name-txt   |    12 | -3.09% |   [-3.53, -2.79] |   -8.86% |   -1.78% |
| Million, unsorted files    |    12 | -2.55% |   [-2.97, -2.10] |   -9.13% |   -1.98% |
| Million, unsorted name-txt |    12 | -3.40% |   [-3.68, -2.87] |   -9.36% |   -2.35% |
| Million, flat sorted       |    12 | -4.50% |   [-4.62, -4.36] |   -1.50% |   -4.54% |
| Million, flat unsorted     |    12 | -2.44% |   [-2.58, -2.30] |   -2.03% |   -2.44% |
| Million, fan-out sorted    |    12 | -4.29% |   [-4.76, -3.57] |  -14.94% |   -1.70% |
| Million, fan-out unsorted  |    12 | -3.50% |   [-3.99, -2.79] |  -15.93% |   -1.89% |

### How much memory is that?

**RSS** means resident set size. Peak RSS is the most physical memory
resident for one process at any point during the run. It includes
resident code and shared pages as well as heap and stack. A smaller
peak need not mean fewer heap allocations. Here we use the median
of the 24 child peaks for each build and CPU limit, in MiB (1,048,576
bytes). The paired percentage tables summarize ratios, so they may
differ from ratios of the two medians.

| Operation                    | Tool | Old 1 | New 1 | Old 3 | New 3 | Old 10 | New 10 |
| :--------------------------- | :--- | ----: | ----: | ----: | ----: | -----: | -----: |
| Files, 100k deep             | lean |  5.53 |  4.59 |  5.58 |  4.65 |   5.66 |   4.75 |
| Name-txt, 100k deep          | lean |  5.58 |  4.51 |  5.50 |  4.51 |   5.62 |   4.76 |
| Metadata and date, 120k deep | full | 13.85 | 12.37 | 13.73 | 12.24 |  13.89 |  12.34 |
| Archive, 300k broad          | full | 56.64 | 55.04 | 56.64 | 55.05 |  56.69 |  55.04 |
| Sorted, 1M flat              | lean | 76.04 | 75.14 | 76.14 | 75.17 |  76.14 |  75.25 |
| Unsorted, 1M flat            | lean | 60.94 | 59.93 | 60.73 | 59.93 |  60.95 |  59.97 |
| Sorted, 1M in 1,000 dirs     | lean |  5.63 |  4.69 |  6.72 |  5.94 |   8.86 |   8.35 |

### Longer commands and trade-offs

Long means that at least one median in the pair reaches 0.5 seconds.
Each row's elapsed estimate gives every case equal weight. The duration
column instead compares the sums of the two sets of median times. This
gives more influence to the longer commands. Time to first output covers
only commands with output. It can move differently from total time.

| Suite          | Cases |   Time | 95% interval (%) | Baseline s |  PGO s | Duration | First output |
| :------------- | ----: | -----: | ---------------: | ---------: | -----: | -------: | -----------: |
| Standard, all  |   270 | -4.33% |   [-4.49, -4.22] |     35.295 | 34.289 |   -2.85% |       -2.90% |
| Standard, long |     8 | -0.39% |   [-0.54, -0.27] |     13.721 | 13.646 |   -0.55% |       -0.47% |
| Million, all   |    48 | -3.69% |   [-3.85, -3.42] |     17.670 | 17.065 |   -3.42% |       -1.69% |
| Million, long  |    12 | -4.50% |   [-4.62, -4.36] |      8.217 |  7.855 |   -4.41% |       -0.91% |

| Workload                | Cases |   Time | 95% interval (%) | Peak RSS | CPU time |
| :---------------------- | ----: | -----: | ---------------: | -------: | -------: |
| Standard, lean          |   132 | -4.03% |   [-4.25, -3.85] |  -13.36% |   -4.13% |
| Standard, full          |   138 | -4.62% |   [-4.82, -4.47] |  -18.57% |   -4.59% |
| Million, lean           |    24 | -3.57% |   [-3.88, -3.38] |   -6.92% |   -2.66% |
| Million, full           |    24 | -3.80% |   [-3.99, -3.29] |  -10.76% |   -2.63% |
| Standard without hashes |   252 | -4.39% |   [-4.56, -4.27] |  -16.66% |   -4.42% |
| Large hash and lines    |     6 | -0.50% |   [-0.69, -0.36] |   -5.63% |   -0.50% |
| Large regex             |     6 | +0.18% |   [-0.58, +0.55] |   -3.24% |   +0.08% |
| Archives                |     6 | -7.05% |   [-7.64, -6.66] |   -2.44% |   -7.30% |

In 205 of the 318 cases, the entire time interval favored the new
build by over 1%. No case cleared that threshold in the opposite
direction. The only million-file case with a slower point estimate
was unsorted listing with the lean build and three CPUs in the tree of
1,000 directories. Its change was +0.44% with an interval of -2.56%
to +1.90%. The table shows the three least favorable estimates from
each suite for longer commands. Times in milliseconds are medians.

| Case                          | Build | CPUs | Base ms |  PGO ms |   Time | 95% interval (%) |
| :---------------------------- | :---- | ---: | ------: | ------: | -----: | ---------------: |
| large / content-regex         | full  |    1 | 1,025.7 | 1,025.0 | +0.06% |   [-0.17, +0.27] |
| large / hash-lines            | lean  |    3 | 1,941.9 | 1,936.7 | +0.06% |   [-0.51, +0.64] |
| large / hash-lines            | lean  |   10 | 1,945.2 | 1,933.6 | -0.18% |   [-0.59, +0.09] |
| scale-flat / default-name-txt | lean  |   10 |   674.9 |   668.3 | -1.19% |   [-1.90, -0.25] |
| scale-flat / default-name-txt | lean  |    1 |   685.6 |   674.7 | -1.24% |   [-1.93, -1.05] |
| scale-flat / default-name-txt | full  |    1 |   684.5 |   672.3 | -1.65% |   [-2.16, -1.18] |

### Queries outside the training mix

Six extra queries use a new 240,000-file tree with mixed case, hidden
names, spaces, long basenames and variable file sizes. These combine
a filename regular expression, a case-insensitive glob with a path
exclusion, empty-file detection, a size filter with formatted output,
a Boolean expression and content matching after a disjunction. No such
command runs during training. The same flags and independent record
oracles apply to both tools.

| Workload                 | Cases |   Time | 95% interval (%) | Peak RSS | CPU time |
| :----------------------- | ----: | -----: | ---------------: | -------: | -------: |
| Filename regex           |     6 | -3.11% |   [-3.69, -2.64] |  -16.01% |   -1.93% |
| Case and path            |     6 | -3.79% |   [-4.27, -3.30] |  -15.33% |   -2.24% |
| Empty files              |     6 | -3.75% |   [-4.19, -3.13] |  -16.50% |   -3.16% |
| Size and format          |     6 | -3.88% |   [-4.31, -3.25] |  -16.68% |   -3.34% |
| Boolean filter           |     6 | -6.82% |   [-7.59, -6.44] |  -17.14% |   -3.60% |
| Content and alternatives |     6 | -5.81% |   [-6.69, -5.41] |  -18.10% |   -4.36% |
| Additional queries       |    36 | -4.54% |   [-4.79, -4.34] |  -16.63% |   -3.11% |
| Checkout MIME suffixes   |     6 | -3.59% |   [-3.82, -3.11] |   -9.39% |   -3.33% |
| Mixed MIME suffixes      |    12 | -2.41% |   [-2.68, -2.16] |   -8.43% |   -2.26% |

The two MIME distributions use a million empty files each. The checkout
case repeats the 1,552 tracked basenames with unique prefixes and
searches for `text/*` with default sorting. Mixed uses all 1,239
built-in suffixes, known and unknown names, and varying case. It searches
for `IMAGE/*` with `--sort=none`. Training used only the small flat
fixture and a separate override.


Full LTO with PGO led on the additional queries and both MIME tests.
Compared with full LTO plus PGO, the proposed build took 0.95% longer
on the six queries, 1.19% longer on checkout MIME and 1.16% longer
on mixed MIME. It used less peak memory on all three. These are good
reasons to retest full LTO if the workload shifts toward longer
searches. The viewer covers a broader mix, including short searches,
and favored ThinLTO with first-use order.

The table compares the proposed build directly with each control in the
same run. The two plain PGO controls used a fresh profile for their
own LTO mode. The full-LTO controls do not include first-use ordering.

| Workload           | Control             | Cases |   Time | 95% interval (%) | Peak RSS | CPU time |
| :----------------- | :------------------ | ----: | -----: | ---------------: | -------: | -------: |
| Additional queries | current release     |    36 | -4.54% |   [-4.79, -4.34] |  -16.63% |   -3.11% |
| Additional queries | plain ThinLTO + PGO |    36 | -0.20% |   [-0.43, +0.03] |   -4.62% |   -0.11% |
| Additional queries | full LTO + PGO      |    36 | +0.95% |   [+0.70, +1.14] |   -2.05% |   +0.57% |
| Additional queries | ordinary split PGO  |    36 | +0.23% |   [-0.01, +0.49] |   -0.14% |   +0.12% |
| Checkout MIME      | current release     |     6 | -3.59% |   [-3.82, -3.11] |   -9.39% |   -3.33% |
| Checkout MIME      | plain ThinLTO + PGO |     6 | +0.29% |   [-0.15, +0.62] |   -1.52% |   +0.32% |
| Checkout MIME      | full LTO + PGO      |     6 | +1.19% |   [+0.68, +1.43] |   -0.55% |   +1.09% |
| Checkout MIME      | ordinary split PGO  |     6 | +0.23% |   [-0.03, +0.55] |   -0.25% |   +0.12% |
| Mixed MIME         | current release     |    12 | -2.41% |   [-2.68, -2.16] |   -8.43% |   -2.26% |
| Mixed MIME         | plain ThinLTO + PGO |    12 | +0.36% |   [+0.01, +0.57] |   -2.06% |   +0.38% |
| Mixed MIME         | full LTO + PGO      |    12 | +1.16% |   [+1.01, +1.36] |   -0.78% |   +1.13% |
| Mixed MIME         | ordinary split PGO  |    12 | +0.38% |   [+0.23, +0.59] |   -0.50% |   +0.34% |

### Startup

Each order of the binaries occurs equally often on one CPU. The two
seed medians are averaged here. The time column is the geometric mean
of the two median ratios. These short operations are descriptive.

| Build | Flag        | Timings per build | Base us | PGO us |   Time |
| :---- | :---------- | ----------------: | ------: | -----: | -----: |
| lean  | `--version` |               240 |   815.3 |  815.2 | -0.01% |
| lean  | `--help`    |               240 |   946.0 |  954.3 | +0.88% |
| full  | `--version` |               240 |   883.5 |  872.3 | -1.27% |
| full  | `--help`    |               240 |  1007.1 | 1007.0 | -0.01% |

## Where does find still win?

Two gaps remain worth investigating. One shows up when a deep tree
requires a metadata lookup per match. The other shows up when the
whole search does very little work.

### Metadata on deep paths

I repeated `metadata-time` in five steps, keeping the same 50,000
matching files in each 100,000-file tree. Filtering by `*.txt` already
selects only files larger than 128 bytes. Adding `-size +128c` therefore
forces metadata lookups without changing the result set. Each later
step adds output. The complete command prints the path, size and date.

The [interleaved records](linux-release-pgo-20261227/metadata.jsonl.gz)
contain 1,620 measured invocations and 180 warmups. Each figure averages
the seven shortest elapsed times in each pass and then the two passes.
User and system CPU times come from those same invocations and sum
across threads. All times are milliseconds. The percentage compares
proposed `xff_full` elapsed time with `find`. Positive means slower.

| Tree  | CPU | Operation           | Base ms | New ms | Find ms | Vs find | New user | Find user | New sys | Find sys |
| :---- | :-- | :------------------ | ------: | -----: | ------: | ------: | -------: | --------: | ------: | -------: |
| broad | 1   | Filename            |   32.98 |  32.25 |   45.56 | -29.21% |     2.73 |      8.83 |   27.13 |    33.21 |
| broad | 1   | Also test size      |   87.32 |  85.20 |   88.16 |  -3.36% |    11.81 |     13.63 |   70.11 |    70.11 |
| broad | 1   | Also print size     |   90.46 |  86.71 |   91.32 |  -5.05% |    13.42 |     17.23 |   69.97 |    69.51 |
| broad | 1   | Also print year     |   96.91 |  89.07 |   98.53 |  -9.61% |    14.59 |     24.92 |   71.45 |    69.20 |
| broad | 1   | Print complete date |  104.99 |  95.95 |  109.78 | -12.60% |    20.12 |     33.00 |   72.18 |    71.68 |
| broad | 3   | Print complete date |  112.94 | 101.52 |  111.38 |  -8.85% |    21.16 |     36.64 |   79.29 |    73.64 |
| broad | 10  | Print complete date |  101.76 |  92.32 |  112.06 | -17.61% |    17.93 |     33.90 |   73.27 |    77.01 |
| deep  | 1   | Filename            |   42.79 |  42.10 |   53.58 | -21.43% |     2.46 |     10.09 |   34.50 |    35.94 |
| deep  | 1   | Also test size      |  109.45 | 105.82 |   89.71 | +17.97% |     9.51 |     14.79 |   90.45 |    66.31 |
| deep  | 1   | Also print size     |  111.96 | 108.97 |   93.51 | +16.54% |    13.27 |     18.08 |   89.91 |    67.01 |
| deep  | 1   | Also print year     |  118.84 | 111.87 |  101.65 | +10.06% |    15.93 |     25.82 |   90.02 |    67.08 |
| deep  | 1   | Print complete date |  126.95 | 116.89 |  110.40 |  +5.87% |    20.19 |     34.19 |   90.61 |    67.16 |
| deep  | 3   | Print complete date |  141.78 | 128.94 |  115.50 | +11.64% |    26.23 |     40.13 |  101.51 |    74.24 |
| deep  | 10  | Print complete date |  120.73 | 112.91 |  115.73 |  -2.44% |    18.75 |     40.94 |   93.04 |    73.58 |

On one CPU the deep search goes from **21% ahead** on filenames to
**18% behind** when it starts checking file sizes. That step adds 56 ms
of kernel work to xff and 30 ms to find. Formatting the date narrows
the gap again. On the broad tree both programs spend around 70 ms
in the kernel once they need file sizes.

A separate `strace` check on 1,000 files found no per-file metadata
calls for the filename-only search. Both tools made exactly 500
`newfstatat` calls for the 500 matches in each tree with the size
predicate, including when printing dates. On the deep tree xff
passed absolute paths of 85 to 313 bytes (median 199). Find passed
15-byte basenames relative to an open directory descriptor. All
outputs matched. No timed command ran under `strace`.

Test descriptor-relative metadata access in the [local filesystem
adapter](../../xff/vfs/local_fs.cc#L435-L462). The call counts suggest
that avoiding repeated path traversal could help. The trace alone
cannot establish the saving. Check symlink policy, concurrent renames,
descriptor lifetimes and limits, and the cost on broad trees before
adopting this change.

### User-space costs

The [counter records](linux-release-pgo-20261227/counters.jsonl.gz)
include the syscall summaries, command arguments, binary digests and
user-mode counters. Each cell below gives median **millions of user
cycles** over 18 interleaved measurements on one CPU. Two warmups
are excluded. I checked each result against the fixture. The first
two queries use `xff` on a broad tree and the metadata commands use
`xff_full` on a deep tree. Here `metadata-names` includes the size test.

| Tree  | Operation      |   Files |    Base | Proposed |    Find |
| :---- | :------------- | ------: | ------: | -------: | ------: |
| broad | files          |      10 |   1.353 |    1.094 |   0.659 |
| broad | name-txt       |      10 |   1.451 |    1.129 |   0.683 |
| broad | files          | 100,000 |  14.842 |   12.537 |  31.883 |
| broad | name-txt       | 100,000 |  18.370 |   14.214 |  42.726 |
| deep  | metadata-time  |      10 |   1.707 |    1.337 |   0.762 |
| deep  | metadata-time  | 100,000 | 159.602 |  107.476 | 236.078 |
| deep  | metadata-year  | 100,000 | 120.944 |   85.020 | 181.977 |
| deep  | metadata-size  | 100,000 |  90.736 |   67.830 | 128.893 |
| deep  | metadata-names | 100,000 |  75.925 |   54.767 |  95.634 |

The proposed build used 15.5% fewer user cycles for `files` and 22.6%
fewer for `name-txt` than the base at 100,000 files. It also used
less than half the user cycles of find for the deep date query. A
further speedup in date formatting would still leave the kernel cost
of resolving the path.

On ten files the proposed build saved about a fifth of the base
cycles. Both xff programs still require more user cycles than find
on these small inputs.

To locate startup work I also sampled user cycles in separate runs.
The short commands ran 1,150 times each, the large ones 60 times.
I varied the counter phase before each exec, ignored shell samples
and checked for throttling and lost records. Each sample represents
822,239 cycles. I checked the outputs before and after profiling.
During sampling stdout went to `/dev/null`. Percentages include
unattributed samples in the denominator. They are approximate and
do not measure elapsed time.

| Operation     | Files | Program  | Samples | Loader | C library | Program text |
| :------------ | :---- | :------- | ------: | -----: | --------: | -----------: |
| files         | 10    | Base     |   1,347 |  39.3% |     20.6% |        24.1% |
| files         | 10    | Proposed |   1,202 |  41.4% |     23.6% |        17.6% |
| files         | 10    | find     |     760 |  61.2% |     18.6% |         5.0% |
| metadata-time | 10    | Base     |   1,709 |  35.6% |     21.7% |        30.1% |
| metadata-time | 10    | Proposed |   1,520 |  38.5% |     20.6% |        24.8% |
| metadata-time | 10    | find     |     930 |  49.6% |     23.2% |        10.0% |

The loader accounts for about two fifths of the short xff samples.
Find also pays substantial loader costs. Compare the absolute counts
across equal numbers of invocations. The proposed lean binary has
498 loader samples against find's 465. Its total is 1,202 against
760. Focusing exclusively on the loader would miss much of the
remaining difference. Measure command setup, configuration and
allocations before starting traversal, and keep the loaded libraries
and relocation count visible in that comparison.

## What does LTO actually do here?

Linux development links normally use mold. This release already uses
**LLD**. The [earlier comparison](linux-stdlib-lto-20261226.md) checked the
compiler invocations and replayed the links. A Linux
[fat object](https://llvm.org/docs/FatLTO.html) contains native code and
bitcode. The linker can use either. [ThinLTO](https://clang.llvm.org/docs/ThinLTO.html)
can import selected definitions across modules. Full LTO combines modules.
The Clang front end uses `-O3`. The ThinLTO backend defaults to `-O2`.
LLD's own `-O2` is a separate setting.

### Is full LTO by itself an alternative?

To compare the one-pass options I also ran the untrained #1225
release script with the full-LTO settings. These rows come from the
same rounds as the standalone BOLT runs below. They measure the two
untrained options and trained ThinLTO side by side.

| Candidate vs reference    |   Standard time [95%] |     RSS |    Million time [95%] |    RSS |
| :------------------------ | --------------------: | ------: | --------------------: | -----: |
| Full LTO vs ThinLTO       | -0.01% [-0.13, +0.11] |  -0.68% | +0.15% [-0.07, +0.35] | -0.59% |
| ThinLTO + PGO vs ThinLTO  | -4.29% [-4.42, -4.16] | -12.74% | -3.48% [-3.65, -3.32] | -7.42% |
| ThinLTO + PGO vs full LTO | -4.28% [-4.41, -4.16] | -12.11% | -3.57% [-3.77, -3.41] | -6.89% |

| Build                       | Cases |   Time | 95% interval (%) | Peak RSS | CPU time |
| :-------------------------- | ----: | -----: | ---------------: | -------: | -------: |
| Full LTO, excluding digests |   252 | -0.26% |   [-0.39, -0.12] |   -0.69% |   -0.33% |
| Full LTO, large digest      |     6 | +7.43% |   [+7.29, +7.57] |   -0.51% |   +7.44% |
| Full LTO, long              |     8 | +5.55% |   [+5.42, +5.70] |   -0.58% |   +5.55% |

The two untrained builds were effectively tied overall. Switching to
full LTO alone reduced time by 0.26% without the digest commands,
but increased it by 7.43% in the large digest test and 5.55% across
the eight longer commands. Training the ThinLTO build gave a larger
and more consistent improvement.

### How much does ordinary PGO alone change?

These are the first trained ThinLTO builds with the current section layout.

| Candidate vs reference            |   Standard time [95%] |     RSS |    Million time [95%] |    RSS |
| :-------------------------------- | --------------------: | ------: | --------------------: | -----: |
| ThinLTO + PGO vs ThinLTO          | -4.43% [-4.57, -4.31] | -12.68% | -3.82% [-4.05, -3.57] | -7.46% |
| Independent repeat vs ThinLTO     | -4.39% [-4.52, -4.22] | -12.64% | -3.63% [-3.85, -3.47] | -7.31% |
| Repeat vs first PGO               | +0.16% [-0.00, +0.27] |  +0.06% | +0.08% [-0.08, +0.31] | +0.17% |
| Native link vs ThinLTO with PGO   | +1.17% [+1.05, +1.31] |  -0.47% | +1.47% [+1.25, +1.71] | -0.19% |
| Full LTO vs ThinLTO with PGO      | +0.04% [-0.11, +0.17] |  -1.34% | -0.02% [-0.17, +0.19] | -1.33% |
| Context-sensitive vs ordinary PGO | -0.03% [-0.14, +0.14] |  -0.86% | -0.25% [-0.45, +0.01] | -0.57% |

### Do full LTO or native links improve PGO?

The native and full-LTO controls below use the **same indexed
profile** as the trained ThinLTO reference. The native link uses
machine code from the fat objects. Full LTO uses the corresponding
full-LTO objects via [the merged selective fat-LTO feature](https://github.com/bazel-contrib/toolchains_llvm/commit/597ba191e89592d3c8c4188787137f4977010b8d).
Of the eight recorded compile actions, the only difference for full LTO
was `-flto=full` in place of `-flto=thin`. The newer rules also
pass an explicit path to LLD and let the driver forward the fat-object
selection. All three used the same Clang, LLD and C++ library.

| Build                               | Cases |   Time | 95% interval (%) | Peak RSS | CPU time |
| :---------------------------------- | ----: | -----: | ---------------: | -------: | -------: |
| Native machine code, without hashes |   252 | +1.18% |   [+1.05, +1.33] |   -0.49% |   +1.28% |
| Native machine code, large digest   |     6 | +0.83% |   [+0.68, +1.11] |   -0.04% |   +0.83% |
| Native machine code, long           |     8 | +0.57% |   [+0.43, +0.80] |   -0.08% |   +0.57% |
| Full LTO, without hashes            |   252 | +0.05% |   [-0.10, +0.19] |   -1.41% |   +0.06% |
| Full LTO, large digest              |     6 | -0.04% |   [-0.23, +0.11] |   -0.33% |   -0.04% |
| Full LTO, long                      |     8 | -0.08% |   [-0.32, +0.04] |   -0.58% |   -0.08% |

The untrained full-LTO regression previously reported for large files
came from a deliberately expensive `-printf` request for both SHA-256
and line counts. Only the two explicit digest commands among the first
136 training commands entered the SHA-2 routines. Ordinary file
discovery does no such work. In a one-CPU check on 768 MiB, 95.8% of
user-cycle samples for `xff` under ThinLTO landed in the block routine.
The full-LTO version used fewer instructions per byte (54.07 vs 55.54)
but more cycles per byte (12.60 vs 11.53). Preventing inlining at the xff
call changed the ThinLTO cycle count by less than 0.1%. The VM counters
locate the cost without identifying a unique hardware cause.

### Can tests share objects and avoid LTO links?

Yes, if the compile flags match. In a separate build I enabled the existing
`xff_production_lto` feature on just the two CLI targets. The hash, walk
and parallel-walk tests passed with native links. Both CLI files matched
the untrained controls byte for byte before and after staging. This worked
with the repository pins and with Bazel 10.0.0rc5 and
[toolchains_llvm at 3f02fbbe](https://github.com/bazel-contrib/toolchains_llvm/commit/3f02fbbe329a79ce82891294253babbec3872382),
including [#1009](https://github.com/bazel-contrib/toolchains_llvm/pull/1009).
Bazel 9.4.0 also accepted the release and FDO queries.
The upstream selective fat-LTO option uses full LTO. Neither the option
nor a Bazel upgrade is needed for the release experiment. Generic `-O2`
tests and instrumented `-O3` release objects have different compile flags,
so their compilations cannot be shared.

## Feedback and training

[Bazel FDO](https://bazel.build/reference/command-line-reference#flag--fdo_instrument)
drives [Clang's profile-guided optimization](https://clang.llvm.org/docs/UsersManual.html#profile-guided-optimization)
here. Treating FDO and PGO as independent speedups would double-count
one change. The measured pipeline uses instrumentation so release builders
can train without hardware branch tracing or an uploaded profile.

1. Build both programs with `--config=linux_optimized --config=xff_full`,
   `--fdo_instrument` and atomic counter updates. Add `-ftemporal-profile`
   for C and C++ files to record first calls. Keep ThinLTO on.
2. Run 72 lean and 76 full commands, with a unique raw profile per process.
   The extra four full commands read TAR archives. The trainer checks the
   exit code, diagnostics and complete output multiset, including duplicate
   counts and final separators. It rejects missing or empty profiles.
3. Merge the counters with the toolchain's `llvm-profdata merge --failure-mode any`.
   The tools share this profile. Execution counts weight the functions.
   The same indexed file also carries first-call ordering information.
4. Rebuild both programs with `--fdo_optimize`. For both split PGO builds,
   pass `-Wl,--lto-O3`, `-fsplit-machine-functions` and
   `-Wl,-z,keep-text-section-prefix` at the final link. The proposed build
   also passes the indexed file to LLD with `--irpgo-profile` and
   [`--bp-startup-sort=function`](https://github.com/llvm/llvm-project/commit/0154dce8d39d2688b09f4e073fe601099a399365).
   A temporary Bazel repository provides a [declared link input](https://bazel.build/reference/be/c-cpp#cc_binary.additional_linker_inputs)
   through the `//xff/cli:startup_profile` label on both executables.
   Without that setting the label supplies no files or link options.
5. Stage and smoke-test both files. Check for `-fprofile-use` in the
   compiler action and ThinLTO, the profile filename and startup ordering
   at link time. Require `.text.hot`, `.text.unlikely` and `.text.split` in
   both staged ELF files and reject profiling counters.

The disposable training corpus includes 6,144-file source trees, broad and
deep 24,680-file trees, a 32,768-file flat directory, 8,192-entry archives,
long text and three MIME operations. Training uses one and three workers.
The evaluation has different inputs and includes ten CPUs. Some queries
are intentionally common to both. The mix is synthetic and gives no
estimate of the frequency of operations in user sessions.

### Does retraining change the result?

I ran the ordinary PGO release procedure twice, using separate temporary
directories. Each run produced 8,562 functions and 127,927 counters
from the same 148 commands. `llvm-profdata overlap` reported 99.995%
overlap for edge counts, 99.922% for indirect calls and 99.986% for
memory operations. The indexed profiles and resulting program hashes
differ. Each stripped program differed by 16 bytes in size. Both builds
participated in the same timed orders, so the retrained row includes
variation from training as well as measurement. Two builds cannot bound
all possible variation across build machines.

### Other sources of feedback

The VM recorded user cycles for the study executable. The same
`perf record` command with `-j any,u` failed because the virtual
CPU could not sample branch stacks. That rules out a direct test of
[LLVM's x86 last-branch-record workflow](https://llvm.org/docs/CommandGuide/llvm-profgen.html)
on this host. The cycle samples above help explain the digest results.
I used fresh instrumentation for both compiler and BOLT feedback.

For the [context-sensitive pass](https://clang.llvm.org/docs/UsersManual.html#profile-guided-optimization),
I used the first profile with `-fcs-profile-generate` on compilation
and linking and repeated the same 148 commands. LLVM reported 8,047
post-inlining functions. Supplying the combined profile to the native
half of the fat objects caused a control-flow mismatch in a third-party
C file. The diagnostic estimated zero discarded counts for that function.
I kept the ordinary profile for compilation and passed the combined
one to LLD through `--linkopt=-fprofile-use=...`. This kept all warnings
enabled and left all eight sampled compile commands unchanged.
The driver showed `cs-profile-path` on both executable links. Removing
only this argument and replaying the links reproduced both ordinary
PGO executables byte for byte. With the argument present both text
sections changed.

### Build and distribution costs

[Build receipts and file identities](linux-release-pgo-20261227/artifacts.jsonl.gz) give the profile digests, action differences and BOLT diagnostics.
All sizes are bytes. Code is the sum of executable ELF
sections. Archive sizes include the split debug file. I checked the staged
executables against the archived copies, verified the debug file checksums
and checked that the final binaries contained no instrumentation runtime.

| Build                    |      Lean |      Full | Lean code | Full code | Lean archive | Full archive |
| :----------------------- | --------: | --------: | --------: | --------: | -----------: | -----------: |
| ThinLTO                  | 3,937,384 | 8,193,400 | 2,620,378 | 5,743,370 |    3,635,180 |    5,595,767 |
| Ordinary split PGO       | 3,892,040 | 7,498,032 | 2,485,523 | 4,948,025 |    3,629,115 |    5,392,494 |
| Temporal release         | 3,886,288 | 7,491,344 | 2,479,776 | 4,941,328 |    3,622,842 |    5,385,258 |
| Full LTO                 | 3,892,544 | 8,096,792 | 2,591,314 | 5,678,002 |    3,631,262 |    5,568,269 |
| PGO                      | 3,823,336 | 7,414,568 | 2,438,697 | 4,889,961 |    3,550,555 |    5,302,267 |
| Repeated PGO             | 3,823,352 | 7,414,552 | 2,438,713 | 4,889,945 |    3,550,241 |    5,301,946 |
| Native + PGO             | 3,796,536 | 7,376,888 | 2,405,377 | 4,844,401 |    3,981,288 |    5,777,748 |
| Full LTO, shared profile | 3,780,104 | 7,311,216 | 2,410,639 | 4,824,447 |    3,534,038 |    5,250,473 |
| ThinLTO, trained         | 3,823,272 | 7,414,488 | 2,438,633 | 4,889,881 |    3,550,266 |    5,302,284 |
| Full LTO, trained        | 3,779,992 | 7,311,088 | 2,410,543 | 4,824,319 |    3,534,191 |    5,250,939 |
| Context-sensitive        | 3,818,520 | 7,410,408 | 2,433,441 | 4,885,153 |    3,548,645 |    5,300,461 |
| Backend O3               | 3,860,712 | 7,462,104 | 2,475,929 | 4,937,385 |    3,583,381 |    5,340,129 |
| Section prefixes         | 3,824,416 | 7,415,888 | 2,439,093 | 4,890,437 |    3,552,881 |    5,305,191 |
| Split functions          | 3,853,768 | 7,449,464 | 2,447,817 | 4,900,217 |    3,592,558 |    5,349,689 |
| PGO BOLT input           | 4,077,968 | 7,712,800 | 2,438,697 | 4,889,961 |    3,789,563 |    5,688,072 |
| PGO + BOLT               | 4,386,456 | 8,227,824 | 2,408,977 | 4,841,621 |    3,791,263 |    5,617,455 |
| Untrained BOLT input     | 4,194,544 | 8,500,016 | 2,620,378 | 5,743,370 |    3,848,071 |    5,963,623 |
| BOLT alone               | 4,443,224 | 8,940,400 | 2,562,598 | 5,598,758 |    3,912,527 |    5,964,572 |

The original packaging script reproduced both #1225 staged binaries
byte for byte. For ordinary PGO, eight sampled compilations gained the
Bazel FDO marker and the profile-use flag. Both link commands were
unchanged. The ordinary split PGO build adds the three final link
options described above. The temporal build also supplies first-use
ordering to LLD. For each pair, relinking from the same objects and
inputs reproduced the unstripped files byte for byte. The final shell
formatting and quoting changes to the ordinary split build produced
identical argument arrays.

| Packaging run          | Instrumented build | Final build | Total |
| :--------------------- | -----------------: | ----------: | ----: |
| #1225                  |                n/a |        95 s | 102 s |
| PGO                    |               93 s |        80 s | 187 s |
| PGO, retrained         |              107 s |        79 s | 200 s |
| ThinLTO, new training  |               93 s |        80 s | 187 s |
| Full LTO, new training |              151 s |       110 s | 274 s |
| Ordinary split PGO     |               89 s |        79 s | 183 s |
| Temporal release       |               90 s |        91 s | 195 s |

The last four runs used the same trainer with LLVM's strict merge mode
spelled as two arguments. Each had its own profile, with its LTO mode
kept constant across both passes. The [training receipts](linux-release-pgo-20261227/training.jsonl.gz)
list the instrumented, profile and shipped executable hashes along with
the flags for eight compile actions and both link actions in each pass.
The ThinLTO profiles cover 8,562 functions and full LTO covers 8,559. Preparing the
inputs, executing the 148 commands, verifying them and producing the
merged profile took 7.2, 6.5, 6.7 and 6.6 seconds respectively. Most of the additional time
went into compilation and linking.

These observations are a cost estimate. Builds used five Bazel jobs,
cached dependencies and separate private output from other work.
The totals include training where applicable, staging, packaging,
smoke checks and diagnostic action queries. The first and second passes
have different flags and each compiles the product. Every optimized
release creates a new temporary profile. Budget for roughly a second
build on this setup. The builds ran one at a time. Other work on the machine could affect those totals.
Only the runtime trials used repeated interleaved orders.

### Do the release bytes reach the measurements?

The PR builds one pair for the smoke checks and the viewer. The main
benchmark also checks the full application's ThinLTO link and a
profile-use compilation of the directory walker. In the recorded
action graphs, all eight sampled compiles and both CLI links of the
proposed release declare the profile path used in their arguments.
The training receipt
identifies each instrumented binary and the merged profile. I exercised
the benchmark verifier against both new pairs, using the actual build
arguments, action graphs, binaries and training receipts. The test
substituted a local source identity and replayed the captured build.
It rejected a byte change in either staged executable.

I replayed the previous main run's retained archives on the four
release platforms through the new download and verification path.
The archive digests, Git trees and executable hashes checked out.
No downloaded binary was executed. Rebuilding a missing optimized
parent uses the parent's own builder so this change cannot accidentally
train a historical release.

## Does post-link optimization add anything?

[LLVM BOLT](https://github.com/llvm/llvm-project/tree/main/bolt) optimizes a
linked binary. I kept an unstripped copy for rewriting, instrumented each
program separately, collected the counts and checked the rewritten programs
again. I used `ext-tsp` for blocks, `cdsort` for functions, cold splitting
and updated debug sections. The PGO layout reused the original text
space with 64-byte text alignment and four-byte function alignment.

The BOLT input keeps relocations and disables relaxation. Instrumented
images with packed relative relocations crashed on the first command in
both LLVM BOLT 22.1.2 and 23.1.9 in the pilot. Relinking without packing
allowed training to finish. The exact cause remains open. The comparisons
against the BOLT input isolate rewriting, while the comparisons to the
ordinary release include the cost of the altered link.

| Candidate vs reference            |   Standard time [95%] |    RSS |    Million time [95%] |    RSS |
| :-------------------------------- | --------------------: | -----: | --------------------: | -----: |
| Backend O3 vs PGO                 | +0.03% [-0.09, +0.14] | +0.37% | +0.02% [-0.16, +0.19] | +0.18% |
| Keep text prefixes vs PGO         | -0.12% [-0.23, +0.04] | -4.13% | -0.09% [-0.24, +0.13] | -1.63% |
| Machine function splitting vs PGO | +0.02% [-0.10, +0.16] | +3.64% | +0.00% [-0.14, +0.19] | +1.56% |
| BOLT input vs PGO                 | +0.15% [+0.04, +0.28] | +4.78% | +0.09% [-0.06, +0.28] | +2.76% |
| BOLT vs its input                 | -0.23% [-0.39, -0.13] | -7.48% | +0.01% [-0.20, +0.19] | -3.27% |
| Complete BOLT step vs PGO         | -0.04% [-0.17, +0.11] | -3.06% | +0.09% [-0.08, +0.25] | -0.58% |

Each of the first three rows changes one setting on ordinary PGO. No
individual time change cleared 0.2% in either suite. Keeping the text
prefixes reduced peak memory by 4.13% in the standard suite and 1.63%
on a million files. Splitting without keeping those prefixes increased
peak memory. The viewer comparison above tests the combined settings.

BOLT saved 0.23% against its unmodified input on the standard suite.
Preparing that input also had a cost. Counting both steps, the
difference from ordinary PGO was -0.04% on the standard suite and
+0.09% on a million files. Both intervals include a tie.

BOLT 23.1.9 collected nonzero counts in 666 lean and 934 full functions.
It reordered blocks in 358 and 450 functions respectively. In each
executable, it skipped 11 profiled functions and warned that it could
not analyze two relocations. Both warnings concern the C++ runtime's
`eh_globals` variable. In discarded copies, ignoring either
`R_X86_64_TLSLD` or `R_X86_64_DTPOFF32` in non-loaded relocation
metadata reduced the count to one. Ignoring both eliminated it. This
diagnostic left every loaded byte unchanged. The timed rewrites used the
original relocation data and passed all 148 training checks on replay.
These checks do not establish that every runtime path survived rewriting.

### Can BOLT replace compiler training?

For a direct comparison I replayed both untrained #1225 links, verified
their byte identity, then rebuilt them with relocations for BOLT.
This independent experiment interleaves the untrained, relinked and
rewritten executables with the two trained variants and the separate
full-LTO control. The five builds in this table use ThinLTO.
Both rewrites have the same layout settings.

| Candidate vs reference   |   Standard time [95%] |     RSS |    Million time [95%] |     RSS |
| :----------------------- | --------------------: | ------: | --------------------: | ------: |
| BOLT input vs ThinLTO    | +0.04% [-0.08, +0.18] |  +4.25% | +0.13% [-0.06, +0.42] |  +2.59% |
| BOLT vs its input        | -1.33% [-1.43, -1.22] | -21.27% | -0.59% [-0.75, -0.38] | -12.13% |
| BOLT vs ThinLTO          | -1.21% [-1.32, -1.08] | -17.88% | -0.46% [-0.62, -0.22] |  -9.78% |
| PGO vs ThinLTO           | -4.29% [-4.42, -4.16] | -12.74% | -3.48% [-3.65, -3.32] |  -7.42% |
| BOLT alone vs PGO alone  | +3.23% [+3.11, +3.33] |  -5.90% | +3.28% [+3.02, +3.44] |  -2.60% |
| PGO + BOLT vs PGO        | -0.14% [-0.27, -0.00] |  -3.08% | +0.07% [-0.11, +0.27] |  -0.63% |
| PGO + BOLT vs BOLT alone | -3.21% [-3.36, -3.09] |  +3.02% | -3.00% [-3.19, -2.82] |  +1.96% |
| PGO + BOLT vs ThinLTO    | -4.49% [-4.59, -4.36] | -15.42% | -3.35% [-3.60, -3.13] |  -8.04% |

Without PGO, BOLT reduced elapsed time by 1.21% on the standard
suite and 0.46% at a million files. In the same rounds PGO alone
saved 4.29% and 3.48%. BOLT used less peak memory than plain PGO,
but took over 3% longer on both suites. Adding BOLT to PGO changed
time by -0.14% and +0.07%. The two experiments agree that the
incremental benefit of a rewrite after training is small.


### Hot and cold text

LLD normally merges the input text sections into `.text`. Preserving
section names with `-z keep-text-section-prefix`, splitting individual
functions and creating separate executable load segments are three
different changes. The link maps below count input code bytes before
padding.

| Build              | Tool     |     Hot |  Unlikely | Startup |   Split |     Other | Executable loads |
| :----------------- | :------- | ------: | --------: | ------: | ------: | --------: | ---------------: |
| ThinLTO            | xff      |       0 |     5,700 |   5,756 |       0 | 2,577,777 |                1 |
| ThinLTO            | xff_full |       0 |     6,458 |  20,129 |       0 | 5,666,164 |                1 |
| Ordinary split PGO | xff      |  99,292 | 1,329,345 |   4,999 | 466,944 |   544,243 |                1 |
| Ordinary split PGO | xff_full | 121,344 | 3,634,212 |  15,853 | 530,312 |   579,774 |                1 |
| Temporal release   | xff      |  95,571 | 1,329,984 |   4,999 | 467,513 |   541,184 |                1 |
| Temporal release   | xff_full | 117,616 | 3,634,567 |  15,853 | 530,858 |   576,007 |                1 |
| PGO                | xff      | 196,881 | 1,326,255 |   4,999 |       0 |   870,111 |                1 |
| PGO                | xff_full | 247,291 | 3,624,787 |  15,853 |       0 |   935,675 |                1 |
| Keep prefixes      | xff      | 196,881 | 1,326,378 |   4,999 |       0 |   870,261 |                1 |
| Keep prefixes      | xff_full | 247,291 | 3,624,966 |  15,853 |       0 |   935,880 |                1 |
| Split functions    | xff      |  94,233 | 1,326,370 |   4,999 | 440,179 |   541,738 |                1 |
| Split functions    | xff_full | 115,932 | 3,624,948 |  15,853 | 502,246 |   575,017 |                1 |
| Backend O3         | xff      | 228,033 | 1,329,688 |   4,999 |       0 |   872,575 |                1 |
| Backend O3         | xff_full | 278,868 | 3,634,499 |  15,853 |       0 |   941,600 |                1 |

## Why repeat after #1225?

The pilot used [#1222](https://github.com/mboworks/xff/commit/a54421e060e2537081ee2f0b05b904cc8cba8b04)
and 136 training commands. The profile contained 8,524 functions.
It omitted MIME operations. #1225 compiled in the MIME table and removed
startup work. Applying the old percentages to that new binary would give
a misleading release estimate. These are direct paired measurements from
the earlier tree.

| Candidate vs reference |   Standard time [95%] |     RSS |    Million time [95%] |     RSS |
| :--------------------- | --------------------: | ------: | --------------------: | ------: |
| BOLT input vs ThinLTO  | -0.09% [-0.23, +0.00] |  +4.13% | -0.40% [-0.59, -0.16] |  +2.36% |
| BOLT vs ThinLTO        | -1.37% [-1.45, -1.25] | -17.05% | -1.23% [-1.43, -1.03] |  -9.82% |
| BOLT vs its input      | -1.22% [-1.33, -1.11] | -20.35% | -0.81% [-0.99, -0.65] | -11.97% |
| PGO vs ThinLTO         | -4.12% [-4.27, -4.04] |  -7.43% | -4.15% [-4.35, -3.98] |  -4.07% |
| PGO + BOLT vs ThinLTO  | -4.44% [-4.54, -4.32] | -11.19% | -4.20% [-4.37, -3.99] |  -5.75% |
| PGO + BOLT vs PGO      | -0.28% [-0.35, -0.14] |  -4.07% | +0.18% [-0.02, +0.28] |  -1.69% |

The pilot interleaved binaries within each CPU limit. I read a status log
during one large-file block. Omitting the entire block moved every overall
estimate by less than 0.001 percentage points and each long-case estimate
by less than 0.032 points. The original results include it.

## Measurement and uncertainty

All comparisons ran on one Linux x86-64 Ryzen 9 9950X VM with ten logical
CPUs, glibc 2.43 and warm memory-backed storage. The toolchain used Clang
and LLD 23.1.8. A launcher constrained the process and its threads to
the same 1, 3 or 10 logical CPUs across programs. Each query also set the
matching `--jobs`. Commands ran one at a time. The launcher recorded wall
time, user and system CPU time and child peak RSS. The latter includes the
native pre-exec footprint. The output oracle ran outside the timed
command. In the new runs it compares exact bytes for ordered flat output and sorted record lists
otherwise. Warmups also pass the original multiset validator.

- Each case is a query, corpus, program and CPU budget. For each of two
  seeds, each of two batches starts with a warmup round. Three measured
  orders each run forward and in reverse, giving 24 timings per build per
  case. In the release experiments each round interleaves **all builds
  and CPU budgets** for one workload. The first member of a pair runs
  last on reversal. Timestamp checks reject overlaps and order changes.
- Average the two log ratios in a reversed pair. Take the median over the
  12 pairs in each case. Average those results with equal weight on the
  log scale and convert back to percentages. Peak RSS and CPU time use
  the same estimator. Comparing two variants directly matters because
  separate medians against a third build need not subtract cleanly.
- The 95% intervals use 10,000 resamples of the pairs within each seed
  and batch. For a joint order, resampling preserves the common pair
  across CPU limits. Intervals cover timing variation on this workload
  mix. They do not cover other CPUs, cold disks or different workloads.
  Individual cases are exploratory, without a multiple-testing correction.
  To replay the joint intervals, sort blocks by seed and batch. For each
  case seed Python's `random.Random` with
  `repr((phase, flavor, task, shape, files, 20261225))`. For each draw
  sample three pairs with replacement from each block using `choices`
  and compute the case median over the 12 pairs. Use the same draw
  number across cases and take the inclusive 2.5th and 97.5th percentiles
  of the mean log ratios before converting to percentages.

The first standard run of the proposed pair stopped while creating
an archive fixture because of a temporary storage quota. No timing
had started for that fixture. After reclaiming private build cache
space I verified the preceding block by hash and resumed with a new
fixture. The timing guard rejected 12 complete blocks on this run
because of background activity or swap traffic. Each retry repeated
the whole order with every build and CPU limit.

I lowered the driver's scheduling priority to nice +15 during the second
seed of this run to give other users priority. The remaining runs
in this study inherit that priority, including the native tools. For the
standard suite, discarding the four whole blocks that could overlap
reconnection, status checks or the priority change moved the estimated
time saving from 4.332% to 4.335%. This also omits the one block that
straddled the priority change. Restricting the comparison to quiet blocks
gave 4.343%. For the remaining large workload runs the guard also checks
between invocations roughly every two seconds and yields for a minute
of quiet before retrying a disturbed block.

The separate comparison of standalone BOLT, full LTO and PGO also
encountered unrelated CPU bursts on the shared host. The guard discarded
41 incomplete or disturbed blocks and repeated them. The two study logs
were on memory-backed storage. A host logging problem caused additional
CPU activity during this experiment. It was resolved before the last
phase. No accepted block overlapped the investigation or repair.

As a check I dropped the seven accepted blocks that could overlap
reconnections or status reads. The estimated savings with BOLT moved
from 1.21% to 1.19%. The rounded results for PGO (4.29%) and full LTO
(0.01%) stayed the same. None of the ten comparisons
moved by more than 0.04 percentage points. On a million files I also
omitted the one block that overlapped a progress check. The largest
shift was 0.011 percentage points. The
[omitted blocks and paired estimates](linux-release-pgo-20261227/interruptions.jsonl.gz)
identify each block by phase, program, command, tree, seed and batch.
An omission covers all builds and CPU limits in the block. The reported
results keep every accepted block.

The standard and million-file checks compare PGO to untrained
ThinLTO. Where the proposed release is present it is the PGO build
used for this check. The layout checks compare BOLT on top of PGO with PGO alone.
Standalone checks compare BOLT alone with untrained ThinLTO.
Quiet blocks exclude swap activity and estimated background use of
0.10 CPU or more. A joint block has one shared observation window
across all CPU limits. The no-turn column omits pairs in which either
member runs twice at the reversal. Before and after use only the
invocations in which the candidate ran before or after its reference.

| Set                | Quiet blocks | Swap pages |    Seeds (%) |    All |  Quiet | No turn | Before |  After |
| :----------------- | -----------: | ---------: | -----------: | -----: | -----: | ------: | -----: | -----: |
| pilot              |    1049/1080 |          2 | -4.04, -4.21 | -4.12% | -4.11% |  -4.15% | -4.21% | -4.23% |
| pilot-million      |      188/192 |          1 | -4.12, -4.23 | -4.15% | -4.15% |  -4.24% | -4.18% | -4.35% |
| release            |      356/360 |          0 | -4.43, -4.42 | -4.43% | -4.42% |  -4.43% | -4.42% | -4.44% |
| million            |        62/64 |          5 | -3.88, -3.71 | -3.82% | -3.87% |  -3.78% | -3.78% | -3.70% |
| optimized          |      345/360 |          0 | -4.44, -4.34 | -4.33% | -4.34% |  -4.38% | -4.31% | -4.39% |
| optimized-million  |        64/64 |          0 | -3.67, -3.70 | -3.69% | -3.69% |  -3.69% | -3.81% | -3.66% |
| layout             |      359/360 |          0 | -0.03, -0.07 | -0.04% | -0.03% |  -0.04% | +0.03% | -0.16% |
| layout-million     |        64/64 |          0 | +0.22, -0.00 | +0.09% | +0.09% |  +0.11% | -0.00% | +0.21% |
| unseen             |        48/48 |          0 | -4.54, -4.57 | -4.54% | -4.54% |  -4.51% | -4.52% | -4.68% |
| checkout           |          8/8 |          0 | -3.54, -3.70 | -3.59% | -3.59% |  -3.59% | -3.68% | -3.55% |
| extensions         |        16/16 |          0 | -2.19, -2.64 | -2.41% | -2.41% |  -2.43% | -2.50% | -2.31% |
| standalone         |      359/360 |          0 | -1.18, -1.27 | -1.21% | -1.21% |  -1.21% | -1.27% | -1.20% |
| standalone-million |        64/64 |          0 | -0.48, -0.34 | -0.46% | -0.46% |  -0.44% | -0.46% | -0.46% |

## Other work worth tracking

- The [MIME lookup study](linux-mime-lookup-20261227.md) recommends a
  single reverse trie that finds the extension boundary as it matches.
  This is a separate change. These results use #1225's original lookup.
- The directory walker already [sorts references](../../xff/engine/walk.cc#L1127-L1144).
  Test a smaller record when no per-entry observation is needed, then
  measure cache misses across filename lengths and fan-outs. A 32-bit
  index would need a checked fallback before narrowing.
- [Root ordering](../../xff/engine/walk.cc#L610-L620) uses a signed `int`
  seed for `std::iota`. Use a size-based seed to avoid overflow at extreme
  root counts. This is separate from the number of files in one directory.
- Forcing inlining inside MBO saved about 1.2% of cycles in the isolated
  ThinLTO digest diagnostic. Check other users and longer workloads
  before changing a shared library. Changing the xff call alone had
  no convincing benefit.
- Revisit the profile when a change removes work from a frequent path.
  Rebuild and compare whole staged binaries against the then-current
  release on the same machine.

## Reproducing and checking the measurements

Run the untrained release on the #1225 checkout, save the pair
and run the same command on the candidate checkout. Use clean native
Linux worktrees and distinct output directories. Staging checks both
binaries. The third argument captures the target, final build command,
action evidence and the training receipt for a trained revision.

```bash
evidence="$(mktemp -d)"
tools/build_release.sh optimized 0.0.0 "$evidence"
ls -l "$evidence"/dist/
```

The profiles are local to a build and are discarded. The script in
[tools/release_pgo.py](../../tools/release_pgo.py) specifies the input
sizes, operations and independent expected records. The evaluation uses
[the native benchmark launcher](../../tools/process_resources.py),
[core](../../tools/benchmark_compare.py) and
[extended](../../tools/benchmark_extended.py) fixture generators.
The study is separate from the published 3D history.

For the longer runs the measurement harness kept the original #1222
checkout identifier. The executables were built in a separate step.
I applied the merged changes through #1225 before building the later
comparisons. Replaying those changes in a clean Git index produced
the exact #1225 tree, `42e79ba86ee1e4aa10b5096b3cc14a3c06869fb1`. For each comparison I checked the
hashes captured at measurement time against the staged files. The
public records identify this build base separately from the binary
hashes.

The [binary inventory](linux-release-pgo-20261227/binaries.jsonl.gz) identifies each
staged file by hash. The [grouped estimates](linux-release-pgo-20261227/summaries.jsonl.gz) include every comparison by CPU limit,
workload and program with the two seed estimates and the intervals for
time and RSS. Each sample stream starts with a header naming the
columns. The first number in a sample is an index into the labels. The
labels `thin`, `chosen` and `startup-release` denote the original
release, ordinary split PGO and proposed first-use order respectively.
The ordinal gives execution order within a block. In joint blocks merge the
three CPU limits by ordinal to see the actual order. `$FIXTURE` replaces
the temporary directory in command arguments. Elapsed time is in nanoseconds,
CPU time in microseconds and memory in bytes. Warmups are included in the
files and excluded from the counts and estimates. The totals count a case
again when the comparison group changes.

| Suite                           | Compressed records                                                                                                                                                                                                                                                                                                                   | Cases | CLI timings | Startup timings |
| :------------------------------ | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----: | ----------: | --------------: |
| Pilot                           | [Core](linux-release-pgo-20261227/pilot-core.jsonl.gz) / [Core v2](linux-release-pgo-20261227/pilot-v2.jsonl.gz) / [Extended](linux-release-pgo-20261227/pilot-extended.jsonl.gz) / [Startup](linux-release-pgo-20261227/pilot-startup.jsonl.gz)                                                                                     |   270 |      32,400 |           4,800 |
| Pilot, million files            | [Samples](linux-release-pgo-20261227/pilot-million.jsonl.gz)                                                                                                                                                                                                                                                                         |    48 |       5,760 |               0 |
| Release                         | [Core](linux-release-pgo-20261227/release-core.jsonl.gz) / [Core v2](linux-release-pgo-20261227/release-v2.jsonl.gz) / [Extended](linux-release-pgo-20261227/release-extended.jsonl.gz) / [Cases](linux-release-pgo-20261227/release-cases.jsonl.gz) / [Startup](linux-release-pgo-20261227/release-startup.jsonl.gz)                |   270 |      38,880 |          34,560 |
| Release, million files          | [Samples](linux-release-pgo-20261227/million.jsonl.gz) / [Cases](linux-release-pgo-20261227/million-cases.jsonl.gz)                                                                                                                                                                                                                  |    48 |       6,912 |               0 |
| Proposed release                | [Core](linux-release-pgo-20261227/optimized-core.jsonl.gz) / [Core v2](linux-release-pgo-20261227/optimized-v2.jsonl.gz) / [Extended](linux-release-pgo-20261227/optimized-extended.jsonl.gz) / [Cases](linux-release-pgo-20261227/optimized-cases.jsonl.gz) / [Startup](linux-release-pgo-20261227/optimized-startup.jsonl.gz)      |   270 |      32,400 |           4,800 |
| Proposed release, million files | [Samples](linux-release-pgo-20261227/optimized-million.jsonl.gz) / [Cases](linux-release-pgo-20261227/optimized-million-cases.jsonl.gz)                                                                                                                                                                                              |    48 |       5,760 |               0 |
| Layout                          | [Core](linux-release-pgo-20261227/layout-core.jsonl.gz) / [Core v2](linux-release-pgo-20261227/layout-v2.jsonl.gz) / [Extended](linux-release-pgo-20261227/layout-extended.jsonl.gz) / [Cases](linux-release-pgo-20261227/layout-cases.jsonl.gz) / [Startup](linux-release-pgo-20261227/layout-startup.jsonl.gz)                     |   270 |      38,880 |          34,560 |
| Layout, million files           | [Samples](linux-release-pgo-20261227/layout-million.jsonl.gz) / [Cases](linux-release-pgo-20261227/layout-million-cases.jsonl.gz)                                                                                                                                                                                                    |    48 |       6,912 |               0 |
| Additional queries              | [Samples](linux-release-pgo-20261227/unseen.jsonl.gz) / [Cases](linux-release-pgo-20261227/unseen-cases.jsonl.gz)                                                                                                                                                                                                                    |    36 |       5,184 |               0 |
| Checkout names                  | [Samples](linux-release-pgo-20261227/checkout.jsonl.gz) / [Cases](linux-release-pgo-20261227/checkout-cases.jsonl.gz)                                                                                                                                                                                                                |     6 |         864 |               0 |
| Mixed suffixes                  | [Samples](linux-release-pgo-20261227/extensions.jsonl.gz) / [Cases](linux-release-pgo-20261227/extensions-cases.jsonl.gz)                                                                                                                                                                                                            |    12 |       1,728 |               0 |
| Standalone BOLT                 | [Core](linux-release-pgo-20261227/standalone-core.jsonl.gz) / [Core v2](linux-release-pgo-20261227/standalone-v2.jsonl.gz) / [Extended](linux-release-pgo-20261227/standalone-extended.jsonl.gz) / [Cases](linux-release-pgo-20261227/standalone-cases.jsonl.gz) / [Startup](linux-release-pgo-20261227/standalone-startup.jsonl.gz) |   270 |      38,880 |          34,560 |
| Standalone BOLT, million files  | [Samples](linux-release-pgo-20261227/standalone-million.jsonl.gz) / [Cases](linux-release-pgo-20261227/standalone-million-cases.jsonl.gz)                                                                                                                                                                                            |    48 |       6,912 |               0 |
| Total                           |                                                                                                                                                                                                                                                                                                                                      | 1,644 |     221,472 |         113,280 |

For example, this Python 3 snippet recomputes the paired time change for
the million-file cases from the repository root. It uses the samples
with matching CPU limits and ignores each warmup.

```python
from collections import defaultdict
import gzip
import json
import math
import statistics

groups = defaultdict(list)
path = "docs/benchmarks/linux-release-pgo-20261227/optimized-million.jsonl.gz"
with gzip.open(path) as stream:
    labels = json.loads(next(stream))["labels"]
    width = len(labels)
    for line in stream:
        block = json.loads(line)
        samples = block["samples"]
        key = block["phase"], block["flavor"], block["task"], block["cpus"]
        for start in (1, 3, 5):
            ratios = []
            for j in (start, start + 1):
                runs = samples[width * j:width * (j + 1)]
                times = {labels[s[0]]: s[1] for s in runs}
                ratios.append(math.log(times["startup-release"] / times["thin"]))
            groups[key].append(statistics.mean(ratios))
assert len(groups) == 48 and all(len(pairs) == 12 for pairs in groups.values())
for budget in (1, 3, 10, None):
    cases = [statistics.median(v) for k, v in groups.items() if not budget or k[-1] == budget]
    print(budget or "all", f"{100 * math.expm1(statistics.mean(cases)):+.2f}%")
```

This second example checks the raw viewer timings, then reproduces
the win counts for the proposed release and its controls. Set
`phase` to `screen` for the first comparison or `blend` for
the five-size comparison. Use `confirm` to check the first full
confirmation and `stable` to check the independent repeat.

```python
from collections import defaultdict
from pathlib import Path
import gzip
import hashlib
import json
from statistics import fmean

folder = Path('docs/benchmarks/linux-release-pgo-20261227')
phase = 'stable'
with gzip.open(folder / (phase + '-index.jsonl.gz')) as f:
    index = json.loads(next(f))
    totals = {s['build']: s for s in map(json.loads, f) if s['view'] == 'all'}
points = defaultdict(dict)
for item in index['captures']:
    path = folder / item['file']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256']
    with gzip.open(path) as f:
        h = json.loads(next(f))
        for block in map(json.loads, f):
            times = defaultdict(list)
            for who, cpus, order, elapsed, *_ in block['samples']:
                if order:
                    times[block['participants'][who], cpus].append(elapsed)
            assert all(len(v) == 9 for v in times.values())
            for cpus in (1, 3, 10):
                entry = {who: fmean(sorted(v)[:7]) for (who, c), v in times.items() if c == cpus}
                for tool in entry.keys() - index['labels']:
                    k = h['study'], h['shape'], block['files'], block['task'], cpus, tool
                    assert h['run'] not in points[k]
                    points[k][h['run']] = entry
for build in index['labels']:
    ratios = []
    for key, runs in points.items():
        assert set(runs) == {1, 2}
        ratios.append(sum(v[build] for v in runs.values()) / sum(v[key[-1]] for v in runs.values()))
    wins = sum(v < 1 for v in ratios)
    assert totals[build]['faster'] == wins and totals[build]['points'] == len(ratios)
    print(build, wins, 'of', len(ratios), 'ahead,', sum(v <= 0.8 for v in ratios), 'by at least 20%')
```
