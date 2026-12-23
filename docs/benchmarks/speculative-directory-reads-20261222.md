# Cancelling queued reads and limiting retained listings

Cancel a speculative directory read when its consumer goes away and it is still
queued. Keep the existing per-level window. An 8 MiB retention limit saves memory
on deep trees but makes the walker reread directories and can change which observation
it publishes.

These are independent trials of the remaining ideas from #997. Neither changes
the executor, visitor order, command-line interface or worker budget.

## Cancellation on abandonment

[Earlier experiments](queued-read-cancellation-20261107.md) added a check on every
dispatch or stopped the pool explicitly. Here only the consumer discarding a request
checks for queued work. A pending state alone is insufficient because a worker may
have claimed the index and started a read.

The consumer searches the dispatch deque under the existing mutex. If it finds the
index, it erases it before recycling the slot. This costs a linear search and possible
movement within the pending queue on abandonment. The normal submission and dispatch
operations remain push-back and pop-front. A worker that wins the race completes its
read and the existing abandonment protocol releases the payload. Already running
operations can still determine shutdown latency.

A test blocks both workers before pruning an unreadable queued sibling. The next
refill can reuse the slot before either worker resumes. The test checks that the
backend never sees the discarded directory, every other path is read once, and the
walker publishes no error. The test uses condition variables with bounded failure
timeouts. The separate early-stop test compares all visits against serial execution.

## Linux recheck with one CPU per job

The [earlier three batches](#final-cancellation-check) suggested a 5.80% slowdown
listing the wide tree with four jobs. That size of regression did not recur.
Pruning 100 of 128 directories saved 46% to 62% at two to four CPUs in the new
comparison. Every one of the 24 batches favored cancellation at each of those
counts. One job skips speculative reads and serves as a control.

The [December 23 measurements and scripts](cancellation-20261223.json.gz) compare
the optimized Linux x86-64 `xff` release builds from
[main after #1201](https://github.com/mboworks/xff/actions/runs/51199927202)
(`afedff4c3f`) and [#1203](https://github.com/mboworks/xff/actions/runs/51316393999)
(`79f7f42dbd`). On drogon (Ryzen 9 9950X, tmpfs), `--jobs=N` and the verified
Linux affinity mask both used N CPUs, starting at CPU 4. The same mask covered
the launcher, walker and output reader. The previous four-job run already had
four CPUs, so the new cap cannot explain a change in that case.

The broad tree has 128 directories with 512 files each. The wide tree has six
with 8,192 each. Each invocation uses `--sort=tree`. Negative changes mean less
elapsed time. Each cell reports the median of paired batch ratios. The intervals
use 10,000 bootstrap resamples of whole batches, separately for each case.

| CPUs | Broad prune | Broad stop | Wide stop | Broad list | Wide list | Broad stat | Wide stat |
| ---: | ----------: | ---------: | --------: | ---------: | --------: | ---------: | --------: |
|    1 |      +1.18% |     +2.65% |    +2.16% |     +0.41% |    +0.97% |     -0.98% |    -1.03% |
|    2 |     -61.80% |     -6.17% |   -11.99% |     +0.38% |    +1.59% |     -0.80% |    -0.71% |
|    3 |     -57.19% |     -7.55% |    -5.65% |     +1.21% |    +2.40% |     -0.09% |    -0.07% |
|    4 |     -46.37% |     +2.12% |    +1.29% |     +3.77% |    +2.51% |     -0.77% |    -0.03% |

The first pass balanced main, a repeat, a byte-identical copy and the candidate
across all four run positions after warmup. Each batch used four timed runs per
label, raised to 16 for the disputed four-CPU wide listing. Its +2.51% interval
ran from -0.04% to +4.80%. The identical copy measured +1.90%. The four-CPU
broad listing also warranted a second look at +3.77% (+1.23% to +7.09%).

Two further tests balanced **two copies of each build**. Each batch ran main,
candidate, candidate, main or the reverse, rotating copies through all positions.
The one-root test used 128 batches. The sustained test listed the same root
80 times per process for 16 batches. Median times ranged from 0.52 to 1.32 seconds.
All runs drained stdout and checked its length. The short runs and sustained
warmups also verified its SHA-256 against independently generated paths.

| Tree  | CPUs | One root (95% interval) | 80 roots (95% interval) |
| ----- | ---: | ----------------------: | ----------------------: |
| Broad |    1 | +0.21% (-0.14 to +1.03) | -1.59% (-3.14 to +1.25) |
| Broad |    2 | -1.01% (-1.87 to +0.62) | -0.83% (-1.55 to +0.69) |
| Broad |    3 | +1.18% (-0.41 to +3.03) | -0.40% (-1.38 to +0.08) |
| Broad |    4 | -0.66% (-2.24 to +1.95) | -0.43% (-1.35 to +0.69) |
| Wide  |    1 | -0.76% (-1.87 to +0.74) | -0.86% (-1.94 to +1.66) |
| Wide  |    2 | -1.20% (-2.84 to +1.02) | +0.09% (-1.23 to +0.69) |
| Wide  |    3 | +0.14% (-1.51 to +2.14) | -0.62% (-1.89 to +0.54) |
| Wide  |    4 | +0.60% (-0.62 to +2.19) | -0.46% (-0.81 to +0.21) |

Neither replication established a consistent full-listing penalty. Small changes
remain possible. These warm tmpfs tests include startup and cannot isolate its
cost or predict cold storage performance. Early exit still depends on how many
reads have begun. Extract the archive's `scripts/analysis.py` and run
`python3 analysis.py cancellation-20261223.json.gz` for timings, controls, CPU
time and peak RSS.

## Retaining completed listings

The limit trial charges completed speculative listings across all active recursion
levels of one walker. It estimates vector storage, names, paths, metadata and errors,
including error payloads. Required and in-flight work is exempt. The estimate excludes
other walkers and does not bound process RSS.

When a listing exceeds the remaining allowance, the worker drops it. A later consumer
reissues the read on demand. A large-error fixture demonstrates two reads and one
published error. On a changing filesystem the two reads could observe different
contents. A future design should restrict admission before reading and preserve the
original observation, including its errors.

Linux deep metadata RSS fell from 40.69 to 12.25 MiB. Elapsed time rose 5.49%.
Deep listing time rose 78.10%. On macOS the metadata scan fell from
44.36 to 11.55 MiB and took 4.23% longer. Listing took 84.27% longer. The memory
reduction is real, but each additional read can be much more expensive on slow storage.

## Final cancellation check

This December 22 comparison predates the Linux recheck above. It used a fixed
four-CPU Linux mask at every job count. macOS job counts only set worker limits.

The initial cancellation trial checked the task kind. Every submitted metadata chunk
already has a consumer that takes its result. The final change removes that redundant
condition and checks only whether a discarded request is pending and still queued.
The production test also extends the fixture past the first read-ahead window.

The [final measurements](cancellation-20261222.json.gz) cover the resulting walker
separately. Linux reused the original base. On macOS the comparison rebuilds both
images in the same worktree at `5503e206bb` after the optional PCRE2 update.
The new baseline has a different digest. Each host runs the candidate, base,
repeat and copy in three batches with
one warmup and four balanced rotations per case. Prune uses
`-name 'd0*' -prune -o -type f -print` on the broad fixture. It skips 100 of 128
directories, continues through the last 28 and must emit all 14,336 expected paths.
Sixteen jobs on Linux share the same four CPUs. Extract `scripts/verify.py` and run
`python3 verify.py cancellation-20261222.json.gz` for all case and batch results.

Pruning was 52% to 64% faster across all six host and job combinations. At two
jobs the wide stop took 6.17 ms instead of 8.50 ms on Linux and 24.85 ms instead
of 32.44 ms on macOS. With four jobs on macOS the same stop saved only 0.29 ms.

Do not infer a general speedup on complete walks. The worst listing change was
+5.80% on Linux with four jobs, ranging from -7.47% to +6.46% across batches.
The largest macOS metadata cost (+3.26%) was smaller than both identical-image
controls. These short runs include startup. A separate single-threaded static
analysis was running during the macOS confirmation. The initial three-way screen
below retains the larger deep cases and independent controls.

| Host  | Tree  | Task  | Jobs | Base ms | Trial ms |    Time | Repeat |   Copy |     RSS | Batch 1 | Batch 2 | Batch 3 |
| ----- | ----- | ----- | ---: | ------: | -------: | ------: | -----: | -----: | ------: | ------: | ------: | ------: |
| Linux | broad | list  |    2 |   11.02 |    10.89 |  +1.80% | -0.09% | -0.82% |  +1.37% |  +1.80% |  -1.52% |  +2.62% |
| Linux | broad | list  |    4 |   10.79 |    10.15 |  -1.81% | -0.20% | +1.06% |  -2.39% |  -1.81% | +17.37% |  -6.10% |
| Linux | broad | prune |    2 |    9.94 |     3.52 | -64.24% | -0.05% | +4.33% |  -1.37% | -67.66% | -64.24% | -63.37% |
| Linux | broad | prune |    4 |    8.49 |     3.71 | -53.26% | -3.24% | +1.27% |  -4.86% | -50.64% | -56.53% | -53.26% |
| Linux | broad | prune |   16 |    9.91 |     4.16 | -57.99% | -9.48% | -6.02% | -16.26% | -59.19% | -57.04% | -57.99% |
| Linux | broad | stat  |    2 |   52.62 |    53.13 |  +1.26% | +2.25% | +2.79% |  +0.44% |  +1.26% |  -1.09% |  +9.05% |
| Linux | broad | stat  |    4 |   58.99 |    62.01 |  +1.86% | +1.52% | -1.52% |  -1.16% |  +0.47% |  +5.13% |  +1.86% |
| Linux | broad | stop  |    2 |    1.53 |     1.53 |  +0.02% | +0.80% | +2.61% |  +0.41% |  +0.02% |  +3.07% |  -1.71% |
| Linux | broad | stop  |    4 |    1.77 |     1.82 |  +1.88% | -1.20% | +3.53% |  -0.43% |  -3.54% |  +4.46% |  +1.88% |
| Linux | wide  | list  |    2 |   10.73 |    10.78 |  +0.46% | -0.18% | +0.50% |  +0.81% |  +0.46% |  +0.50% |  -0.26% |
| Linux | wide  | list  |    4 |    9.89 |     9.83 |  +5.80% | +1.00% | -7.93% |  +5.22% |  +5.80% |  -7.47% |  +6.46% |
| Linux | wide  | stat  |    2 |   49.50 |    49.79 |  +0.46% | -0.87% | -0.85% |  -1.08% |  -3.05% |  +0.46% |  +1.59% |
| Linux | wide  | stat  |    4 |   51.21 |    50.55 |  -0.78% | -2.58% | +0.06% |  +0.03% |  -0.78% |  -3.43% |  +0.19% |
| Linux | wide  | stop  |    2 |    8.50 |     6.17 | -25.38% | -2.62% | -5.69% |  +1.93% | -21.60% | -25.38% | -31.16% |
| Linux | wide  | stop  |    4 |    6.94 |     6.76 |  -4.41% | -8.24% | -1.45% |  +0.97% |  -4.41% |  -6.21% |  -0.64% |
| macOS | broad | list  |    2 |   41.44 |    41.08 |  -0.88% | +0.70% | -0.12% |  -0.58% |  -0.88% |  -2.18% |  +2.07% |
| macOS | broad | list  |    4 |   33.66 |    33.68 |  -0.11% | +0.53% | +0.38% |  -2.40% |  -0.15% |  -0.11% |  +0.60% |
| macOS | broad | prune |    2 |   40.91 |    16.48 | -60.10% | -0.09% | -0.46% |  -1.53% | -57.64% | -60.10% | -60.75% |
| macOS | broad | prune |    4 |   33.67 |    15.16 | -55.57% | -0.79% | -0.64% |  -3.67% | -55.60% | -55.57% | -54.49% |
| macOS | broad | prune |   16 |   34.47 |    16.37 | -52.28% | -1.39% | -0.48% |  -4.34% | -50.25% | -52.28% | -52.52% |
| macOS | broad | stat  |    2 |   98.35 |    98.83 |  +0.49% | -1.38% | +0.32% |  -0.53% |  -0.10% |  +0.49% |  +1.06% |
| macOS | broad | stat  |    4 |   98.60 |    99.33 |  +0.74% | -3.73% | +0.19% |  -2.11% |  +0.35% |  +0.74% |  +0.74% |
| macOS | broad | stop  |    2 |   10.06 |     9.11 |  -8.71% | -0.24% | +0.24% |  -0.82% |  -9.81% |  -8.71% |  -8.18% |
| macOS | broad | stop  |    4 |   10.99 |     9.75 | -11.10% | +7.20% | +6.24% |  -1.88% | -10.57% | -11.10% | -15.16% |
| macOS | wide  | list  |    2 |   35.59 |    35.63 |  +0.18% | +0.26% | +0.59% |  +1.38% |  +1.09% |  -1.11% |  +0.18% |
| macOS | wide  | list  |    4 |   32.02 |    32.12 |  -1.56% | +0.51% | +1.11% |  -0.98% |  -1.56% |  -3.09% |  +0.79% |
| macOS | wide  | stat  |    2 |   80.85 |    83.48 |  +3.26% | +3.67% | +4.02% |  +1.99% |  +6.23% |  +0.64% |  +3.26% |
| macOS | wide  | stat  |    4 |   87.80 |    87.82 |  -0.52% | -2.17% | -0.29% |  +0.91% |  -1.20% |  +3.68% |  -0.52% |
| macOS | wide  | stop  |    2 |   32.44 |    24.85 | -23.41% | -0.24% | -0.35% |  +1.27% | -20.67% | -24.50% | -23.41% |
| macOS | wide  | stop  |    4 |   29.10 |    28.81 |  -0.74% | -0.49% | -0.88% |  +1.91% |  +0.13% |  -0.74% |  -0.99% |

The remaining tables use the original independent prototypes. Cancel removes queued
requests and Limit applies the 8 MiB retention policy.

## Native CLI results

The following percentages are changes relative to main. Negative time means faster.
Repeat runs the same executable again. Copy runs a byte-identical file at a separate path.
RSS is the change in peak child resident memory. Each row gives equal weight to the twelve
ordinary tree and command combinations for that host and worker count.

| Variant | Host  | Jobs |   Time | Repeat |   Copy |    RSS |
| ------- | ----- | ---: | -----: | -----: | -----: | -----: |
| Cancel  | Linux |    1 | +1.08% | -0.20% | +0.69% | -0.95% |
| Cancel  | Linux |    2 | -3.10% | -0.10% | +0.66% | -0.64% |
| Cancel  | Linux |    4 | +0.12% | +0.16% | -0.28% | -0.85% |
| Limit   | Linux |    1 | +0.43% | -0.20% | +0.69% | -0.24% |
| Limit   | Linux |    2 | -0.38% | -0.10% | +0.66% | +0.27% |
| Limit   | Linux |    4 | +0.53% | +0.16% | -0.28% | +0.08% |
| Cancel  | macOS |    1 | -0.33% | +0.59% | +0.20% | -0.47% |
| Cancel  | macOS |    2 | -3.48% | -0.68% | -0.68% | -1.33% |
| Cancel  | macOS |    4 | -1.51% | -1.41% | -0.26% | -0.72% |
| Limit   | macOS |    1 | +0.15% | +0.59% | +0.20% | -0.47% |
| Limit   | macOS |    2 | +0.40% | -0.68% | -0.68% | -0.21% |
| Limit   | macOS |    4 | -0.36% | -1.41% | -0.26% | -0.77% |

### Deep tree

The larger stress case uses 48 levels and 491,520 files. Each level continues down `a`
before processing ten sibling directories with 1,024 empty files each. This keeps
speculative siblings alive across recursion levels. Absolute medians and median ratios
are computed separately.

| Variant | Host  | Task | Jobs | Base ms |    Time | Repeat |   Copy | Base MiB | Trial MiB |     RSS |
| ------- | ----- | ---- | ---: | ------: | ------: | -----: | -----: | -------: | --------: | ------: |
| Cancel  | Linux | list |    2 |  105.25 |  -4.74% | +0.72% | -4.39% |    29.59 |     29.45 |  -0.25% |
| Cancel  | Linux | stat |    4 |  672.44 |  -0.38% | +0.29% | -0.02% |    40.69 |     40.79 |  +0.24% |
| Limit   | Linux | list |    2 |  105.25 | +78.10% | +0.72% | -4.39% |    29.59 |     11.41 | -61.47% |
| Limit   | Linux | stat |    4 |  672.44 |  +5.49% | +0.29% | -0.02% |    40.69 |     12.25 | -69.90% |
| Cancel  | macOS | list |    2 |  250.87 |  -0.69% | -0.21% | -0.17% |    31.40 |     31.36 |  -0.27% |
| Cancel  | macOS | stat |    4 | 4471.64 |  -0.58% | +0.25% | +0.04% |    44.36 |     44.36 |  +0.00% |
| Limit   | macOS | list |    2 |  250.87 | +84.27% | -0.21% | -0.17% |    31.40 |     10.53 | -66.48% |
| Limit   | macOS | stat |    4 | 4471.64 |  +4.23% | +0.25% | +0.04% |    44.36 |     11.55 | -73.95% |

### Selected ordinary cases

The three rightmost columns show the change in elapsed time in each batch. Very short
commands include startup and pipeline costs. See the data below for every case,
including serial controls and adverse observations.

| Variant | Host  | Tree   | Task | Jobs | Base ms |    Time |  Repeat |    Copy |     RSS | Batch 1 | Batch 2 | Batch 3 |
| ------- | ----- | ------ | ---- | ---: | ------: | ------: | ------: | ------: | ------: | ------: | ------: | ------: |
| Cancel  | Linux | broad  | list |    2 |   11.23 |  +1.04% |  -1.74% |  -0.53% |  -0.22% |  +1.04% |  +1.66% |  -0.85% |
| Cancel  | Linux | broad  | list |    4 |    9.58 |  -0.62% |  -1.84% |  -5.73% |  -0.43% |  -0.62% |  +1.34% |  -2.68% |
| Cancel  | Linux | comb   | stat |    4 |   47.93 |  +0.76% |  +0.05% |  +2.51% |  +0.05% |  +1.06% |  -1.04% |  +0.76% |
| Cancel  | Linux | nested | list |    2 |    2.23 |  +1.71% |  +0.67% |  -1.50% |  -0.52% |  -5.15% |  +1.71% |  +5.55% |
| Cancel  | Linux | wide   | stop |    2 |    8.66 | -26.89% |  -0.23% |  +3.63% |  -1.17% | -19.12% | -26.89% | -27.80% |
| Cancel  | Linux | wide   | stop |    4 |    6.80 |  -2.40% |  -1.55% |  -3.23% |  -1.62% | +16.35% |  -3.76% |  -2.40% |
| Limit   | Linux | broad  | list |    2 |   11.23 |  +0.97% |  -1.74% |  -0.53% |  +0.44% |  +0.97% |  +1.13% |  -3.46% |
| Limit   | Linux | broad  | list |    4 |    9.58 |  -3.50% |  -1.84% |  -5.73% |  -1.21% |  +6.03% |  -3.50% | -10.31% |
| Limit   | Linux | comb   | stat |    4 |   47.93 |  -1.03% |  +0.05% |  +2.51% |  +0.87% |  -1.23% |  -1.03% |  +1.74% |
| Limit   | Linux | nested | list |    2 |    2.23 |  +0.78% |  +0.67% |  -1.50% |  +1.29% |  +0.42% |  +2.14% |  +0.78% |
| Limit   | Linux | wide   | stop |    2 |    8.66 |  -0.34% |  -0.23% |  +3.63% |  +1.60% |  +9.96% |  -1.53% |  -0.34% |
| Limit   | Linux | wide   | stop |    4 |    6.80 |  -0.73% |  -1.55% |  -3.23% |  +0.02% | +13.36% |  -2.70% |  -0.73% |
| Cancel  | macOS | broad  | list |    2 |   42.98 |  +1.95% |  +1.39% |  +0.60% |  -0.39% |  +4.00% |  +1.95% |  -0.50% |
| Cancel  | macOS | broad  | list |    4 |   44.05 |  -3.32% |  +3.32% |  +2.72% |  -0.97% |  -6.46% |  -1.75% |  -3.32% |
| Cancel  | macOS | comb   | stat |    4 |  277.62 |  -2.02% | -20.76% | -11.06% |  -0.41% | -14.44% |  -2.02% |  +0.50% |
| Cancel  | macOS | nested | list |    2 |   12.79 |  +2.84% |  +1.68% |  +0.22% |  -0.41% |  +2.84% |  -3.78% |  +3.36% |
| Cancel  | macOS | wide   | stop |    2 |   35.03 | -23.29% |  -0.44% |  -0.19% | -12.25% | -26.64% | -23.29% | -23.08% |
| Cancel  | macOS | wide   | stop |    4 |   31.03 |  -0.22% |  +0.60% |  -0.12% |  -5.47% |  -1.58% |  +0.15% |  -0.22% |
| Limit   | macOS | broad  | list |    2 |   42.98 |  +0.40% |  +1.39% |  +0.60% |  -0.79% |  +3.75% |  +0.40% |  -0.93% |
| Limit   | macOS | broad  | list |    4 |   44.05 |  -3.96% |  +3.32% |  +2.72% |  -2.26% |  -3.96% |  -3.78% |  -4.55% |
| Limit   | macOS | comb   | stat |    4 |  277.62 |  -8.52% | -20.76% | -11.06% |  -0.40% |  -8.52% | -25.68% |  +1.48% |
| Limit   | macOS | nested | list |    2 |   12.79 |  +1.07% |  +1.68% |  +0.22% |  -0.41% |  +2.21% |  +0.45% |  +1.07% |
| Limit   | macOS | wide   | stop |    2 |   35.03 |  +0.08% |  -0.44% |  -0.19% |  -7.79% |  -2.24% |  +0.38% |  +0.08% |
| Limit   | macOS | wide   | stop |    4 |   31.03 |  -0.14% |  +0.60% |  -0.12% |  -2.88% |  -0.14% |  -0.95% |  +0.12% |

## Delayed filesystem

An in-memory filesystem has 65 child directories with four files each. It sleeps inside
each child read. Uniform uses 2 ms throughout. Skewed uses 40 ms for `d1` and 1 ms
elsewhere. Stop uses 1 ms for `d0` and 12 ms elsewhere, ending at the first file.
The test compares the complete visit and error records with serial traversal and checks
that every observed path is read once. Read counts exclude the root.

Each test executable runs once for warmup and eight times in rotating order. The table
shows medians of the timed traversal including worker shutdown. It excludes process
startup and the serial reference. These delays model blocked readers. They do not measure
a particular physical disk, network protocol or server cache.

| Variant | Host  | Delay   | Jobs | Base ms | Trial ms |    Time | Base reads | Trial reads |
| ------- | ----- | ------- | ---: | ------: | -------: | ------: | ---------: | ----------: |
| Cancel  | Linux | Uniform |    2 |   68.55 |    68.53 |  -0.03% |         65 |          65 |
| Cancel  | Linux | Uniform |    4 |   35.42 |    35.39 |  -0.09% |         65 |          65 |
| Cancel  | Linux | Skewed  |    2 |   70.20 |    70.25 |  +0.08% |         65 |          65 |
| Cancel  | Linux | Skewed  |    4 |   53.25 |    53.25 |  -0.01% |         65 |          65 |
| Cancel  | Linux | Stop    |    2 |   48.40 |    13.24 | -72.65% |          8 |           3 |
| Cancel  | Linux | Stop    |    4 |   48.50 |    13.27 | -72.63% |         16 |           5 |
| Limit   | Linux | Uniform |    2 |   68.55 |    68.55 |  +0.00% |         65 |          65 |
| Limit   | Linux | Uniform |    4 |   35.42 |    35.42 |  -0.02% |         65 |          65 |
| Limit   | Linux | Skewed  |    2 |   70.20 |    70.25 |  +0.07% |         65 |          65 |
| Limit   | Linux | Skewed  |    4 |   53.25 |    53.25 |  -0.01% |         65 |          65 |
| Limit   | Linux | Stop    |    2 |   48.40 |    48.42 |  +0.03% |          8 |           8 |
| Limit   | Linux | Stop    |    4 |   48.50 |    48.51 |  +0.02% |         16 |          16 |
| Cancel  | macOS | Uniform |    2 |   82.12 |    82.64 |  +0.63% |         65 |          65 |
| Cancel  | macOS | Uniform |    4 |   42.64 |    42.30 |  -0.80% |         65 |          65 |
| Cancel  | macOS | Skewed  |    2 |   80.09 |    80.37 |  +0.36% |         65 |          65 |
| Cancel  | macOS | Skewed  |    4 |   60.16 |    60.12 |  -0.07% |         65 |          65 |
| Cancel  | macOS | Stop    |    2 |   57.96 |    16.32 | -71.85% |          8 |           3 |
| Cancel  | macOS | Stop    |    4 |   58.96 |    15.29 | -74.07% |         16 |           5 |
| Limit   | macOS | Uniform |    2 |   82.12 |    82.33 |  +0.25% |         65 |          65 |
| Limit   | macOS | Uniform |    4 |   42.64 |    42.50 |  -0.31% |         65 |          65 |
| Limit   | macOS | Skewed  |    2 |   80.09 |    80.28 |  +0.23% |         65 |          65 |
| Limit   | macOS | Skewed  |    4 |   60.16 |    60.11 |  -0.09% |         65 |          65 |
| Limit   | macOS | Stop    |    2 |   57.96 |    58.41 |  +0.78% |          8 |           8 |
| Limit   | macOS | Stop    |    4 |   58.96 |    58.34 |  -1.05% |         16 |          16 |

## Method and reproduction

All three experiments start independently at `78cf3c3b2733cb76537980c39ff9336409c8876d`.
Linux x86-64 used `--config=linux_optimized` on a Ryzen 9 9950X VM with affinity limited
to four available CPUs and fixtures in shared memory. macOS arm64 used
`--config=clang_release` on an M5 Pro with local APFS and normal scheduling.
The tests cover warm trees and the lean `//xff/cli:xff`. They do not qualify cold storage,
archive backends or `xff_full`.

- Broad has 128 directories of 512 files. Nested has eight groups of eight directories
  of 64 files. Comb uses the deep layout with 16 levels and 256 files per sibling.
  Wide has six directories of 8,192 files.
- Each command starts with `xff --sort=tree --jobs=N TREE -type f`. List appends
  `-print`, stat appends `-size 0c -print` and stop appends `-print -quit`.
  Ordinary cases use one, two and four jobs. The deep tree adds two targeted cases.
- Each batch shuffles the 38 cases. For each case all six participants run once for
  warmup and six more times in rotated order so each occupies every position. They
  all run under the basename `xff`. All 4,788 invocations per host had to exit
  successfully with empty stderr and stdout matching a digest derived from the fixture.
- The native resource launcher records child RSS and CPU time. Elapsed time includes
  launching and collecting stdout. Divide each participant's median of six measurements
  by main's median in that batch. Take the median ratio across three batches, then
  the geometric mean across cases for the overview. Same-image variation helps
  interpret small differences. The batches share one host per platform.

The [shared evidence archive](directory-reads-20261222.json.gz) contains exact patches,
binary identities, drivers, expected digests, sample order and raw measurements.
`native` and `delayed` supply the tables. Earlier separate trials with different
executable names remain in a [diagnostic archive](directory-diagnostics-20261222.json.gz). Their data stay separate, including an
initial run whose memory accounting could include the Python parent.

To inspect every case, extract `scripts/analyze.py` from the decompressed JSON and
run `python3 analyze.py directory-reads-20261222.json.gz cancel bounds`. For a new run,
apply each patch separately to the base, build the CLI in the host configuration
and save the executables. The Linux CLI images were stripped. Place
`//tools:process_resources_native` in the working directory as `launcher` and put
the repository's `tools` directory on `PYTHONPATH`. Run
`python3 stress.py BASE CLAIM CANCEL BOUNDS FIXTURE_PARENT output.json`.

For the delay test, add `scripts/slow.txt` before the first `EagerStats` test in the
base `walk_parallel_test.cc`. Build `//xff/engine:walk_parallel_test` with
`--dynamic_mode=off` for the original walker and each patched `walk.cc`. Save them
as `test-original`, `test-claim`, `test-cancel` and `test-bounds` beside `delayed.py`.
Run `python3 delayed.py` to collect timings and backend counts.
