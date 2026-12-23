# Batching sustained output across worker counts

Use 64 KiB for sustained non-interactive output with one worker or at
least eight. Retain 4 KiB for two through seven workers. On a single
Linux CPU, listing 100,000 files across 41 nested directories took
**35.17 ms** with this change, 38.02 ms on the parent and 39.16 ms
with GNU find. The paired improvements were 7.7% and 10.3%. For
`name-txt` the improvements were 4.1% and 13.5%.

With 1,563 sibling directories, eight through ten CPUs saved 13.0% to
22.6% on `files` and 15.0% to 15.6% on `name-txt` compared with the
parent. Applying the large batch to every worker count slowed down
three-CPU walks on the same tree.

A [separate run against merged main](#all-three-changes-together) checks
the full series, including the [directory scheduling](directory-fanout-20261223.md)
and [name storage](segmented-listings-20261223.md) changes. With one CPU,
deep `files` took 12.6% less time than main and 10.5% less than find.

## Deep listings

The parent is [the segmented listing change](segmented-listings-20261223.md)
at `e8184a0385`. The earlier `deepbase` control also includes merged main
`482bc878c4`. On one CPU at 100,000 files the parent had already closed
the [original gap](large-file-listings-20261223.md) and finished 2.5%
ahead of find. The table measures the additional output change against
that parent and find in the same 18 batches (`budgetdeep`).

Times are medians of per-batch medians. Each percentage is the median
of paired within-batch changes, so it can differ from the ratio of the
printed times. Negative values mean less time. Intervals are pointwise
95% bootstrap estimates from 10,000 whole-batch resamples. CPU time
includes user and system time for the child. RSS is its peak resident
memory in MiB.

| Query    |   Files | Parent ms | New ms | Find ms |   vs parent (95% CI) |      vs find (95% CI) | CPU vs parent |      RSS MiB |
| :------- | ------: | --------: | -----: | ------: | -------------------: | --------------------: | ------------: | -----------: |
| files    |     100 |      1.21 |   1.21 |    0.99 |   +1.0% [-0.6, +2.7] | +21.1% [+18.6, +23.5] |         -0.1% | 5.38 to 5.45 |
| name-txt |     100 |      1.20 |   1.19 |    0.99 |   +0.1% [-1.5, +1.3] | +19.9% [+17.3, +22.5] |         +1.7% | 5.37 to 5.38 |
| files    |   1,000 |      1.31 |   1.30 |    1.10 |   +1.6% [-1.4, +3.0] | +17.3% [+14.2, +19.6] |         -0.5% | 5.42 to 5.40 |
| name-txt |   1,000 |      1.31 |   1.28 |    1.13 |   -0.4% [-2.2, +1.1] |  +12.0% [+9.7, +14.1] |         +1.8% | 5.36 to 5.44 |
| files    |  10,000 |      2.55 |   2.28 |    2.43 | -10.4% [-12.0, -7.5] |    -6.5% [-8.0, -4.3] |         -7.8% | 5.43 to 5.41 |
| name-txt |  10,000 |      2.37 |   2.27 |    2.63 |   -4.4% [-6.3, -2.2] | -14.3% [-15.7, -10.1] |         -2.5% | 5.46 to 5.33 |
| files    |  50,000 |     19.11 |  17.87 |   19.58 |   -7.0% [-7.6, -6.3] |    -9.0% [-9.9, -8.6] |         -3.9% | 5.40 to 5.58 |
| name-txt |  50,000 |     17.78 |  17.21 |   19.74 |   -3.2% [-5.2, -2.2] | -12.7% [-13.4, -11.6] |         -1.5% | 5.44 to 5.59 |
| files    | 100,000 |     38.02 |  35.17 |   39.16 |   -7.7% [-7.9, -7.4] |  -10.3% [-10.5, -9.9] |         -4.4% | 5.41 to 5.47 |
| name-txt | 100,000 |     36.56 |  35.04 |   40.46 |   -4.1% [-4.5, -3.6] | -13.5% [-13.6, -13.4] |         -2.3% | 5.36 to 5.61 |
| files    | 300,000 |    115.43 | 106.50 |  119.73 |   -7.8% [-8.0, -7.6] | -11.1% [-11.3, -10.9] |         -4.4% | 5.65 to 5.67 |
| name-txt | 300,000 |    110.62 | 106.65 |  123.69 |   -3.8% [-4.0, -3.6] | -14.0% [-14.2, -13.8] |         -2.0% | 5.71 to 5.70 |

Small runs start on ordinary stdout in both builds. The
100-file and 1,000-file cases still take about 0.2 ms longer than find.
On 100 files the separate one-process counter runs recorded 230 page
faults for the parent and 111 for find. With 125 fresh starts,
`_dl_relocate_object_no_relro` accounted for 9.5% of sampled user cycles
for xff and 1.8% for find. The optimized build already uses packed relative
relocations. Both system and effective-account configuration checks
remain necessary under `--no-config` because those files can enforce
global settings. The measurements do not isolate a single cause for
the remaining startup cost.

## What changed at the pipe

The [original buffer](bounded-stdout-buffer-20261109.md) starts at the
record that reaches the 16 KiB admission budget. This boundary stays in
place. At that point the CLI uses the walker's job count resolver, including
style defaults and explicit `--jobs` settings. A numeric worker override
no longer forces an initial hardware query for a default it replaces.
An `absl::FixedArray<char, 0>` allocates the chosen number of bytes on
the heap and leaves unused storage untouched. Records of 4 KiB or more
still flush pending data and bypass the buffer. Explicit flushes, tied
diagnostics, errors and restoration of the original stream keep their
existing behavior. Pagers, terminals, terminal-taking expressions and
quiet mode retain their own paths.

On the deep `files` query, 5,727,229 bytes passed through the pipe.
The parent and find each issued 1,399 writes. The candidate issued 180,
including 87 writes of 61,440 bytes. The existing downstream stream can
split a batch. Fewer writes give the producer and consumer fewer occasions
to preempt each other when they share one CPU.

| Sink         | Parent ms | New ms | vs parent (95% CI) | Parent switches |  New switches |
| :----------- | --------: | -----: | -----------------: | --------------: | ------------: |
| Default pipe |     36.84 |  34.02 | -7.5% [-7.6, -7.4] |    2.5 / 1377.5 |   1.5 / 181.5 |
| 8 KiB pipe   |     36.89 |  35.08 | -4.9% [-5.2, -4.6] |    2.5 / 1398.0 | 613.5 / 175.0 |
| 4 KiB reads  |     36.78 |  34.17 | -7.0% [-7.4, -6.7] |    2.0 / 1386.0 |   1.5 / 181.5 |
| Memory file  |     33.66 |  33.48 | -0.5% [-0.7, -0.2] |       1.0 / 1.5 |     1.0 / 1.5 |
| `/dev/null`  |     30.96 |  30.90 | -0.5% [-0.9, -0.1] |       1.0 / 1.0 |     1.0 / 1.5 |

These separate `wait4` diagnostics include voluntary / involuntary
context switches for the child. Each uses 19 balanced batches on logical
CPU 4 with the same input and argument list. The default pipe held
65,536 bytes. The 8 KiB control reduces pipe capacity. The 4 KiB control
changes the size of each read. The memory-file test uses `memfd_create`.
All readable sinks check every byte against the parent's output. The
discard sink checks only process status and diagnostics. These runs use
a separate launcher and do not contribute to the main comparisons.

A stream using the larger batch can now retain up to 60 KiB more data between
writes. The first-output budget is unchanged. Sparse results later in a
long search can arrive later, and a downstream consumer that exits early
can be noticed later. In the 12 one-CPU cases above, the paired
first-byte medians ranged from -1.8% to +1.0% relative to the parent.
The Linux executable gained 144 bytes of text and the data size was
unchanged.

## Selecting a batch size

The first two screens hold the direct-output budget at 16 KiB, vary
storage and the bypass threshold together, and use the parent as a
control. The final implementation keeps the 4 KiB bypass threshold.

| Run         | KiB |   `files` vs 4 KiB | `name-txt` vs 4 KiB |
| :---------- | --: | -----------------: | ------------------: |
| `outcap`    |   8 | -0.5% [-1.4, +1.0] |  -0.4% [-0.7, +0.9] |
| `outcap`    |  16 | -4.3% [-5.9, -3.8] |  -2.6% [-3.2, -0.5] |
| `outcap`    |  32 | -6.5% [-7.0, -4.9] |  -3.9% [-4.5, -2.3] |
| `outcap`    |  64 | -7.5% [-8.8, -7.1] |  -3.9% [-4.7, -2.9] |
| `capacross` |  32 | -6.9% [-7.5, -5.1] |  -3.3% [-6.3, -2.1] |
| `capacross` |  64 | -8.1% [-8.8, -7.3] |  -4.1% [-5.8, -3.5] |
| `capacross` | 128 | -8.2% [-8.7, -7.1] |  -5.1% [-6.9, -3.9] |
| `capacross` | 256 | -9.1% [-9.2, -8.1] |  -5.3% [-6.8, -2.8] |

In a separate 12-batch comparison with 300,000 deep files, both 64 and
128 KiB saved 7.8% on `files`. At 100,000 the gains were 7.6% and 8.2%.
128 KiB won some smaller cases. The 256 KiB screen at 100,000 saved 9.1%
on `files` and 5.3% on `name-txt`. We chose 64 KiB to keep the bound at
one default pipe on this host. The larger sizes increase buffering and
latency for small additional gains on the primary case.

A fixed 64 KiB buffer on all walks caused a repeatable regression on
three CPUs. With 1,563 sibling directories the second run measured
+4.0% [+2.9, +5.2] for `files` and +2.6% [+1.8, +3.4] for `name-txt`.
With eight files per directory, `files` cost 13.5% more. Even 16 KiB
cost 10.0% more in that last case.

The `finelevels` screen used 15 batches per cell. Only the final three rows
show a sustained advantage for both queries on 64-file groups, with
intervals wholly below zero. The eight-file control
at two workers got 3.8% slower [+0.1, +5.5] for `files`. Five through
seven did not uniformly favor a switch. We selected eight as a
conservative crossover on this machine.

| CPUs | 64 files/dir, `files` | 64 files/dir, `name-txt` | 8 files/dir, `files` | 8 files/dir, `name-txt` |
| :--- | --------------------: | -----------------------: | -------------------: | ----------------------: |
| 2    |    -3.0% [-4.2, -1.9] |       -3.2% [-5.1, -1.2] |   +3.8% [+0.1, +5.5] |      +1.1% [-3.5, +6.6] |
| 3    |    +3.5% [+1.5, +4.3] |       +1.7% [+0.3, +3.5] | +10.0% [+1.5, +12.6] |     +3.0% [-2.3, +14.0] |
| 4    |   +2.8% [-14.4, +3.4] |       +3.3% [+1.6, +3.7] |   +1.1% [-9.2, +9.7] |     -8.0% [-15.5, +4.5] |
| 5    |    -4.1% [-8.3, +2.5] |      -4.0% [-14.3, +1.4] | +2.0% [-16.0, +10.0] |     +0.2% [-8.7, +11.8] |
| 6    |  -4.8% [-10.9, +10.3] |      -0.5% [-11.2, +1.7] |  -3.0% [-10.7, +5.6] |     -2.6% [-10.3, +4.3] |
| 7    |  -11.2% [-13.9, -5.9] |      -3.5% [-10.2, +4.3] |  -9.2% [-11.8, -0.2] |     -4.5% [-11.3, -2.2] |
| 8    |  -14.7% [-23.7, -9.1] |    -16.9% [-21.9, -11.1] |   -3.5% [-7.3, +6.7] |     +0.1% [-14.2, +4.1] |
| 9    |  -22.3% [-25.1, -8.6] |     -12.9% [-20.0, -3.9] |   +2.0% [-7.3, +8.6] |     -7.0% [-14.9, +1.4] |
| 10   | -21.3% [-27.6, -10.1] |     -15.9% [-31.3, -8.8] |   -3.6% [-8.1, -0.8] |     -5.9% [-14.0, +3.6] |

The fresh `budgetrange` qualification used the actual policy in 18
batches. On the 64-file groups, `files` took 13.0%, 16.6% and 22.6%
less time at eight, nine and ten CPUs. The corresponding `name-txt`
improvements were 15.6%, 15.0% and 15.5%. All six intervals excluded
zero. At three and seven workers all four intervals included zero.
On the eight-file groups both ten-CPU medians improved 3.9%. Their
intervals at eight and nine included zero.

The `serialcap` control fixed `--jobs=1` while allowing the whole
measurement two, three or ten CPUs. All 24 paired medians favored
64 KiB. Deep `files` saved 1.8% to 2.1% and the 64-file groups saved
13.9% to 15.1%. The `parcap` control held three workers fixed. On the
deep tree, the `files` benefit fell from 4.5% on a single shared CPU
to no clear benefit with two or ten available. These diagnostic slices
separate the job count from the hard cap. In each slice both builds
use the same worker count and the same CPU mask.

## Checking for parallel regressions

`broad` has 100,000 files in a single directory, `deep` has 100,000
at depth 40, `fan` follows the `broad/v2` layout with 100,000 files
in groups of up to 64 and `g8` has 32,000 files in groups of eight.
These comparisons use the production policy and match the worker count
to the CPU limit. Both runs use fresh randomized batch orders.

| Tree  |    Query | CPUs |  16 batches vs parent | 22 new batches vs parent |
| :---- | -------: | ---: | --------------------: | -----------------------: |
| broad |    files |    1 |    -3.1% [-3.5, -2.0] |       -3.2% [-3.4, -2.5] |
| broad | name-txt |    1 |    -1.5% [-2.1, -1.0] |       -1.2% [-1.8, -1.0] |
| broad |    files |    3 |    -0.2% [-1.1, +0.8] |       -0.2% [-0.9, +0.3] |
| broad | name-txt |    3 |    -1.1% [-1.4, +0.9] |       +0.4% [-0.1, +1.1] |
| broad |    files |   10 |    -2.7% [-3.7, -1.2] |       -2.3% [-3.3, -1.7] |
| broad | name-txt |   10 |    -2.6% [-4.4, -1.9] |       -2.5% [-3.2, -1.3] |
| deep  |    files |    1 |    -7.7% [-8.1, -7.3] |       -8.0% [-8.3, -7.8] |
| deep  | name-txt |    1 |    -4.1% [-4.5, -3.7] |       -4.0% [-4.2, -3.6] |
| deep  |    files |    3 |    -0.2% [-0.8, +0.1] |       +0.1% [-0.9, +0.5] |
| deep  | name-txt |    3 |    -0.5% [-0.8, +0.2] |       -0.2% [-1.2, +0.3] |
| deep  |    files |   10 |    +0.5% [+0.2, +0.9] |       +0.3% [+0.0, +1.3] |
| deep  | name-txt |   10 |    +1.1% [-0.3, +2.3] |       -0.1% [-1.0, +0.5] |
| fan   |    files |    1 |    -5.8% [-6.6, -5.2] |       -5.7% [-6.1, -5.3] |
| fan   | name-txt |    1 |    -3.0% [-3.6, -2.5] |       -2.7% [-2.7, -1.8] |
| fan   |    files |    3 |    -0.5% [-1.6, +0.2] |       +0.6% [-1.7, +1.5] |
| fan   | name-txt |    3 |    -0.3% [-1.4, +0.5] |       -0.2% [-0.9, +0.2] |
| fan   |    files |   10 | -19.8% [-25.0, -11.5] |    -22.6% [-25.6, -14.9] |
| fan   | name-txt |   10 | -20.0% [-27.1, -10.8] |    -17.7% [-25.6, -11.3] |
| g8    |    files |    1 |    -3.9% [-5.9, -1.9] |       -4.0% [-5.8, -2.6] |
| g8    | name-txt |    1 |    -2.0% [-3.5, +0.6] |       -0.7% [-2.1, +0.6] |
| g8    |    files |    3 |    +2.1% [-2.5, +4.0] |       +1.1% [-0.8, +2.8] |
| g8    | name-txt |    3 |    -1.2% [-4.1, +0.8] |       +4.7% [-0.7, +7.6] |
| g8    |    files |   10 |    -3.0% [-8.2, -0.4] |       -3.6% [-8.3, +0.3] |
| g8    | name-txt |   10 |    -6.6% [-9.7, -1.6] |       -4.3% [-6.6, -2.2] |

Deep `files` at ten CPUs cost an extra 0.5% and 0.3% in these two
runs. The `budgetten` check interleaved the new build with two builds
of the parent for 31 fresh batches. Deep `files` was within 0.1% of the
parent [-0.7, +0.5] and `name-txt` was 0.1% faster [-0.7, +0.6].
On `fan` the same check confirmed 19.7% less time [-24.6, -14.8] for
`files` and 17.3% less [-21.0, -11.0] for `name-txt`. At three CPUs
the intervals for all eight cases in each run included zero.

The `budgetmodes` controls used 15 batches and 10,000 files. On one
CPU the deep tree took 11.6% less time with tree sorting, 6.9% less
with a size predicate, 12.0% less with newline output and 10.7% less
with implicit printing. The one-CPU deep `--quiet` control took 1.3%
longer [+0.8, +2.0], even though it never creates the extra buffer.
In the 35-batch `budgetquiet` check the median was 1.5% higher
[-1.8, +3.7] at 10,000 files (2.00 to 2.05 ms). Child CPU time rose
1.7% [+0.1, +5.3]. At 100,000 files the elapsed change was -0.2%
[-0.8, +0.5] and CPU time changed by -0.2% [-0.7, +0.3]. A small
quiet-mode cost on shorter searches remains possible.

## All three changes together

The `budgettotal` comparison uses all three changes against merged main
`482bc878c4` and GNU find. Each case uses 100,000 files and 16 fresh
batches. This measures the combined effect directly. All 18 paired
medians improved over main and GNU find. Seventeen intervals against main
and all 18 against find excluded zero. On flat directories the peak RSS
fell from about 17.6 MiB to 8.4 MiB. The small change on deep `files`
at ten CPUs remains uncertain.

| Tree  |    Query | CPUs | Main ms | New ms | Find ms |      vs main (95% CI) |      vs find (95% CI) |       RSS MiB |
| :---- | -------: | ---: | ------: | -----: | ------: | --------------------: | --------------------: | ------------: |
| deep  |    files |    1 |   39.25 |  34.19 |   38.39 | -12.6% [-12.9, -11.6] | -10.5% [-11.0, -10.0] |  5.67 to 5.49 |
| deep  | name-txt |    1 |   36.93 |  33.57 |   38.83 |    -8.8% [-9.9, -8.4] | -13.9% [-14.5, -13.6] |  5.67 to 5.55 |
| deep  |    files |    3 |   33.25 |  32.89 |   36.42 |    -1.3% [-2.7, -0.4] |   -9.7% [-11.0, -8.8] |  5.69 to 5.52 |
| deep  | name-txt |    3 |   32.46 |  32.17 |   40.04 |    -1.4% [-2.3, -0.4] | -19.4% [-21.4, -18.6] |  5.75 to 5.52 |
| deep  |    files |   10 |   33.62 |  33.31 |   36.82 |    -0.6% [-2.0, +0.1] |   -9.7% [-10.6, -8.7] |  5.70 to 5.63 |
| deep  | name-txt |   10 |   32.74 |  32.41 |   39.51 |    -1.4% [-2.6, -0.5] | -19.0% [-19.7, -18.0] |  5.72 to 5.68 |
| broad |    files |    1 |   32.53 |  29.36 |   36.72 |   -9.7% [-11.1, -8.3] | -20.2% [-21.3, -19.7] | 17.60 to 8.44 |
| broad | name-txt |    1 |   32.41 |  29.94 |   37.96 |    -8.3% [-9.4, -7.1] | -21.7% [-22.1, -21.3] | 17.58 to 8.46 |
| broad |    files |    3 |   32.77 |  30.43 |   37.67 |    -7.6% [-8.2, -5.7] | -18.9% [-19.9, -18.0] | 17.56 to 8.45 |
| broad | name-txt |    3 |   33.20 |  30.87 |   39.24 |    -6.1% [-8.0, -4.5] | -21.2% [-21.8, -20.1] | 17.59 to 8.36 |
| broad |    files |   10 |   33.00 |  29.68 |   37.75 |   -9.7% [-10.7, -8.7] | -21.3% [-21.8, -20.9] | 17.54 to 8.44 |
| broad | name-txt |   10 |   33.28 |  30.21 |   39.24 |   -9.6% [-10.2, -8.4] | -23.4% [-24.5, -22.0] | 17.57 to 8.38 |
| fan   |    files |    1 |   33.29 |  30.85 |   35.01 |    -7.6% [-7.9, -6.6] | -11.0% [-11.8, -10.1] |  5.82 to 5.73 |
| fan   | name-txt |    1 |   30.87 |  29.73 |   35.17 |    -3.8% [-4.3, -3.4] | -15.6% [-16.1, -15.1] |  5.78 to 5.79 |
| fan   |    files |    3 |   21.51 |  17.49 |   40.99 | -17.1% [-22.6, -14.8] | -57.5% [-58.1, -56.5] |  5.93 to 5.67 |
| fan   | name-txt |    3 |   18.46 |  16.88 |   39.47 |   -7.5% [-12.8, -6.8] | -57.2% [-58.0, -55.8] |  5.94 to 5.66 |
| fan   |    files |   10 |   11.27 |   7.54 |   40.98 | -29.7% [-33.7, -26.6] | -81.6% [-82.3, -81.1] |  6.15 to 5.92 |
| fan   | name-txt |   10 |   10.27 |   7.97 |   39.54 | -22.8% [-25.9, -18.9] | -80.1% [-81.6, -78.6] |  6.20 to 5.96 |

## Why reuse the stream boundaries

An earlier serial-only policy used 64 KiB at one worker and 4 KiB
at every other count. Its first fixed-array implementation reloaded the
owned array's begin and end on each flush. A 31-batch follow-up showed
24.8% longer elapsed time [+21.3, +31.6] on ten-CPU `fan` for `files`
and 18.5% longer [+15.8, +22.1] for `name-txt`. We rejected that build.

The stream already retains the start and end of its put area. Resetting
the write position with `setp(pbase(), epptr())` preserves the same
boundaries. The storage type, buffer sizes and record policy are unchanged.
With the two implementations interleaved, this reduced the deep one-CPU
`files` median relative to the parent by 8.3% instead of 5.5%. The
corresponding ten-CPU `fan` medians were -1.6% and +16.6%.

On the deep query with stdout redirected to `/dev/null`, those
implementations retired 71.002 and 71.001 million user instructions.
Under `perf stat` the rejected build averaged 21.51 million user
cycles and 393,657 L1 instruction cache load misses. Reusing the
stream boundaries reduced those counts to 16.16 million and 23,505
over 25 fresh runs. The unusually large sensitivity to a small code
change suggests instruction layout matters on this host. The counters
do not identify a unique cause. The remaining serial-only prototype
still cost 4.2% [+1.0, +8.0] on ten-CPU `fan` for `name-txt` in a
31-batch control. Selecting by worker count addressed that case.

## Apple Silicon

The native `--config=clang_release` build on warm APFS used the same
job counts in both arms, without a hard CPU cap. Across 17 batches the
one-job `files` median improved 1.0% [-1.7, -0.4] for the 64-file groups
and 1.8% [-3.6, -0.2] for the eight-file groups. On the latter tree
`name-txt` saved 1.4% [-7.4, -0.5]. The remaining 21 intervals included
zero. All three- and ten-job medians were within 1% of the parent.
No broad macOS speedup is established.

## Evidence and reproduction

The [release data](serial-listing-output-20261223.json.gz) include samples,
scripts, counters, syscall summaries and a patch against the parent. The three supporting downloads
record [capacity and affinity experiments](listing-output-trials-20261223.json.gz),
[the serial-only buffer prototypes](listing-output-prototype-20261223.json.gz) and
[storage and flush controls](listing-output-controls-20261223.json.gz).
The samples include SHA-256 identities, seeds, masks, individual results
and warmups.
These are review data. They leave the historical benchmark series intact.

Linux used one x86-64 host, warm tmpfs, the optimized glibc build
(LLVM 23.1.8, `-O3` and ThinLTO), glibc 2.43 and GNU find 4.10. The harness binds
itself before launching the native runner. That mask covers the reader,
runner, child and its threads. Masks for one through six CPUs start
at logical CPU 4. Larger masks start at CPU 0. After an excluded warmup
each participant appears once in each timed position per batch. The
driver checks status, empty stderr, the expected multiset with duplicates
and byte-for-byte xff order. Measurements include startup and pipe drain.
They describe warm runs on these hosts. Filesystem latency and downstream
processing can change the gains.

Extract the `scripts` object next to a disposable checkout named `src`.
Build `//xff/cli:xff` and `//tools:process_resources_native` with
`--config=linux_optimized` at `e8184a0385`. Save them next to `src`
as `heldfinal` and `launcher`. Apply `budget.diff` to that checkout and
save the new CLI as `outbudget`. The `heldverified` control used an
earlier build of the parent with identical stripped code and data after
removing the build ID. A separate copy of `heldfinal` suffices to repeat
the timing control. Run `bash outbudget.sh` and inspect the samples with
`python3 stats.py serial-listing-output-20261223.json.gz budgetdeep budgetwide budgetagain budgetten`.
For the final controls, save the same release build from `482bc878c4` as
`base` and run `bash lastcheck.sh`. The diagnostics need `perf` and
`strace`. The timed comparisons can run separately without them. The
`deepbase` sample is in the storage and flush controls.

For the screens, run `python3 output.py init` at the parent and then
`python3 output.py out64` or another recorded size before building.
`affinity.py` takes a fixed worker count followed by the usual
`measure.py` arguments. The initial dynamic prototype uses `dynamic.diff`.
For the first fixed array version, apply `serialout.diff` to the parent.
Use `python3 outvariants.py init` on that tree and then supply the label
to regenerate each control. The `outrewind` prototype uses `rewind.diff`.
Only `outbudget` uses the final worker thresholds. On macOS use
`--config=clang_release` and name the parent `outputbase`.
