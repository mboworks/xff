# Keeping only pending descents in listing order

When XFF emits a listing before walking its subdirectories, it can remember only
the directories and archives it still needs to enter. After each visit, move any
such entry to the next free slot in the visited prefix. The prefix preserves
encounter order and leaves the rest of the listing available to the visitor.
The batch continues to own metadata and all entry storage until traversal returns.

This removes two per-entry bit vectors and avoids scanning files again to find
work for the read queue and the descent loop. It can move more strings when
directories follow ordinary files. The mixed case checks that tradeoff.

## Independent repeat at 100,000 files and three workers

Values are changes in elapsed time. Negative means XFF took less time.
The two base columns compare the new binary with the unchanged production build,
with 95% bootstrap intervals. The last two compare the new binary with GNU find.
The rows covering both trees give equal weight to each tree.

| Workload           |             Linux vs base |             macOS vs base | Linux vs find | macOS vs find |
| :----------------- | ------------------------: | ------------------------: | ------------: | ------------: |
| List, both trees   | -0.72% (-1.26% to -0.18%) | -1.28% (-1.54% to -1.02%) |        +8.91% |        -3.47% |
| List, broad        | -0.44% (-1.36% to +0.50%) | -1.22% (-1.65% to -0.83%) |        +4.80% |       -16.89% |
| List, deep         | -1.00% (-1.56% to -0.45%) | -1.33% (-1.66% to -1.00%) |       +13.19% |       +12.12% |
| Filter, both trees | -0.69% (-1.16% to -0.21%) | -0.86% (-1.07% to -0.65%) |        +0.22% |       -37.66% |
| Filter, broad      | -0.54% (-1.20% to +0.19%) | -1.03% (-1.35% to -0.73%) |        -2.92% |       -38.36% |
| Filter, deep       | -0.83% (-1.46% to -0.21%) | -0.69% (-0.97% to -0.41%) |        +3.46% |       -36.96% |

The repeat showed a reduction in elapsed time on both platforms across the
two shapes. For Linux broad trees alone, both intervals include zero. Large
deep listings still take longer than GNU find on both systems.

## Initial measurements

| Workload                |               Linux vs base |             macOS vs base | Linux vs find | macOS vs find |
| :---------------------- | --------------------------: | ------------------------: | ------------: | ------------: |
| List, both trees        | -0.66% (-1.348% to -0.004%) | -0.56% (-1.14% to +0.05%) |        +8.64% |        -2.57% |
| Filter, both trees      |   -0.59% (-1.18% to +0.01%) | -1.15% (-1.51% to -0.79%) |        -0.30% |       -37.29% |
| List, 100               |   -0.07% (-2.33% to +2.49%) | -0.01% (-1.43% to +1.46%) |       +37.31% |       +34.76% |
| List, 10k               |   +0.40% (-2.52% to +3.24%) | -0.84% (-1.64% to -0.02%) |       +27.18% |       +26.92% |
| Filter, 10k             |   -2.00% (-5.05% to +0.85%) | -0.44% (-1.51% to +0.62%) |        +9.69% |        +4.76% |
| List, 100k, one worker  |   +0.03% (-0.34% to +0.51%) | -0.37% (-0.79% to +0.10%) |        +8.60% |        -2.50% |
| List, 100k, ten workers |   -0.87% (-1.81% to +0.08%) | -1.05% (-1.50% to -0.58%) |        +9.46% |        -2.83% |
| Long names, 10k         |   -0.70% (-2.40% to +1.12%) | +0.04% (-0.85% to +0.97%) |       +16.09% |       +20.14% |
| Long names, 100k        |   -0.12% (-0.86% to +0.66%) | -0.64% (-0.92% to -0.36%) |       +10.05% |        +1.46% |
| Mixed, 10k              |   -1.19% (-4.68% to +2.38%) | -0.23% (-0.67% to +0.17%) |        -7.28% |       -41.12% |

The screen used three workers unless indicated. The long-name case prepended
180 ASCII characters to each basename. The mixed case had 5,000 files directly
under the root and 5,000 more in individual child directories. The other cases
used both the broad and deep fixtures from the extended suite. Listing uses
`--exact -type f -print0` and filtering selects `*.txt` with native case rules.
The measurements cover unsorted native traversal. They do not estimate archive
speed, sorted output costs or behavior on physical storage.

A separate Linux `perf stat` run counted userspace instructions on listings.
At 100,000 files XFF retired 4.87% fewer on the broad tree and 4.80% fewer on
the deep tree, about 90 fewer per file on each. These counts exclude kernel work.

## Evidence and method

- Compared clean #1190 (`bca15554d534`) with `d974ac3cf091` using the production
  `xff_full` builds on optimized Linux x86-64 and macOS arm64. Verified the
  release manifests and checked the timed copies against the binary hashes.
- Used Linux tmpfs and a 4 GiB case-sensitive HFS+ RAM disk on macOS. Each
  host ran on its own fixture. Linux restricted CPU affinity to the requested
  worker count. macOS used the system scheduler.
- Each round interleaved both XFF binaries and GNU find. Every six measured
  rounds covered all six orders. Each executable path assignment had a warmup,
  followed by 12 measured rounds in the screen and 36 in the repeat. The two
  XFF binaries exchanged equal-length paths for the second assignment.
- Computed geometric mean ratios from paired rounds without discarding slow
  measurements. Resampled whole rounds 4,000 times within each tree and path
  assignment for the intervals. These describe variation in this run only.
  They do not account for host changes or adjustment for multiple comparisons.
- Checked exits, diagnostics and complete output multisets, including warmups.
  The [compressed evidence](pending-descent-20261220.json.gz) includes all 4,844 invocations,
  288,196,400 validated records in aggregate, driver sources, host and fixture
  details, cleanup receipts, statistics and source database digests. The export
  replaces workspace paths with `$WORK`. These experiments stay separate from
  published CI series.
