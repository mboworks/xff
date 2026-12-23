# Large Linux file listings

On 100,000 files, the portable code changes reduced elapsed time by **8.4-22.7%**
against main. With three CPUs, both queries beat GNU find on both trees. The
remaining gap is a deep `files` listing with one CPU, where xff took 3.6% longer
than find. The deep tree's peak memory fell from about 12.3 to 5.7 MiB.

## What changed

The original listing made a second array of traversal objects, kept it alive
during descent, built a general evaluation context for each file and copied
each path into a terminated output record. Costs grew with file count even when
directory entries supplied every type and the expression had no side effects.

- Recognize conjunctions of prepared type and name/path glob tests ending in a
  single `-print` or `-print0`. Reuse the original compiled operands, type masks,
  case handling and glob fallbacks. Keep ambiguous native case, implicit output,
  reductions, control flow and other actions on the general evaluator.
- For unsorted, name-only preorder walks, keep the VFS array and complete required
  stats in encounter order before visiting. Construct one traversal object at a
  time. Save only pending descents and release the array before recursion.
- Reuse the path prefix and borrow the string terminator for `-print0` during
  the visit. Large direct CLI listings write into the installed stream buffer,
  preserving flush ordering and propagating a short write as a stream failure.
- For read-only listings with no pruning filters and multiple workers, overlap
  a single child directory read with a parent of at least 512 entries when only
  one entry needs an eager stat. Check depth, filesystem and ancestor identity
  first. Consume the result at descent. An abandoned read cannot publish errors.
  One job keeps the coordinator as the only reader.

## Matched comparisons

Each time is the median of batch medians in milliseconds. Percentage changes
are medians of **within-batch ratios** minus one. Lower is faster. Because
pairing comes first, dividing displayed time columns can give a different
answer. Brackets give pointwise 95% percentile intervals from 10,000
whole-batch bootstrap resamples. They describe variation on this host.

| Tree  |   Files | CPUs | Query    | Main ms | New ms | Find ms |      vs main (95% CI) | vs find | RSS MiB (main to new) |
| :---- | ------: | ---: | :------- | ------: | -----: | ------: | --------------------: | ------: | --------------------: |
| broad | 100,000 |    1 | files    |   40.86 |  35.26 |   38.80 | -12.7% [-13.4, -11.6] |   -9.4% |        18.16 to 17.61 |
| broad | 100,000 |    1 | name-txt |   40.80 |  34.79 |   39.87 | -13.5% [-15.5, -12.2] |  -12.3% |        18.13 to 17.61 |
| broad | 100,000 |    3 | files    |   42.02 |  34.88 |   39.48 | -16.7% [-17.9, -14.0] |  -10.8% |        18.19 to 17.62 |
| broad | 100,000 |    3 | name-txt |   40.49 |  35.57 |   41.76 | -12.8% [-14.3, -11.8] |  -14.6% |        18.12 to 17.60 |
| deep  | 100,000 |    1 | files    |   47.95 |  43.45 |   42.47 |   -9.6% [-11.4, -7.8] |   +3.6% |         12.34 to 5.67 |
| deep  | 100,000 |    1 | name-txt |   45.65 |  42.42 |   43.47 |    -8.4% [-9.3, -6.1] |   -3.5% |         12.32 to 5.66 |
| deep  | 100,000 |    3 | files    |   46.48 |  37.14 |   40.19 | -19.6% [-23.6, -18.7] |   -7.8% |         12.36 to 5.76 |
| deep  | 100,000 |    3 | name-txt |   47.19 |  36.91 |   42.69 | -22.7% [-24.6, -19.4] |  -13.9% |         12.36 to 5.80 |
| broad | 100,000 |   10 | files    |   41.38 |  34.78 |   39.30 | -15.7% [-17.4, -14.9] |  -11.6% |        18.13 to 17.61 |
| broad | 100,000 |   10 | name-txt |   40.64 |  35.02 |   41.71 | -12.5% [-14.8, -11.8] |  -14.7% |        18.14 to 17.53 |
| deep  | 100,000 |   10 | files    |   46.67 |  36.95 |   39.03 | -20.6% [-22.4, -19.3] |   -5.8% |         12.33 to 5.74 |
| deep  | 100,000 |   10 | name-txt |   47.52 |  37.84 |   44.61 | -20.9% [-23.1, -20.1] |  -15.5% |         12.32 to 5.72 |

### Scaling

| Tree  |  Files | CPUs | Query    | Main ms | New ms | Find ms |      vs main (95% CI) | vs find | RSS MiB (main to new) |
| :---- | -----: | ---: | :------- | ------: | -----: | ------: | --------------------: | ------: | --------------------: |
| broad | 10,000 |    1 | files    |    3.21 |   2.84 |    2.76 |  -13.3% [-16.6, -4.1] |   +1.2% |          6.53 to 6.49 |
| broad | 10,000 |    1 | name-txt |    3.42 |   2.80 |    2.95 | -15.2% [-19.3, -10.4] |   -7.0% |          6.54 to 6.45 |
| broad | 10,000 |    3 | files    |    3.53 |   3.06 |    2.79 | -19.3% [-30.5, -12.1] |   -1.1% |          6.53 to 6.45 |
| broad | 10,000 |    3 | name-txt |    3.19 |   2.73 |    3.00 |  -12.7% [-19.1, -9.8] |   -7.8% |          6.54 to 6.45 |
| broad | 50,000 |    1 | files    |   20.66 |  18.54 |   20.16 |  -10.9% [-16.7, -8.7] |   -7.1% |        11.71 to 11.50 |
| broad | 50,000 |    1 | name-txt |   20.24 |  18.40 |   20.46 |  -10.5% [-13.9, -9.6] |  -10.4% |        11.71 to 11.44 |
| broad | 50,000 |    3 | files    |   21.37 |  18.53 |   19.61 | -13.1% [-14.1, -11.6] |   -7.0% |        11.79 to 11.47 |
| broad | 50,000 |    3 | name-txt |   20.47 |  18.10 |   19.91 |  -11.6% [-14.4, -8.8] |  -10.4% |        11.71 to 11.35 |
| deep  | 10,000 |    1 | files    |    3.45 |   3.05 |    2.81 |  -15.1% [-18.9, -6.4] |   +7.7% |          6.09 to 5.37 |
| deep  | 10,000 |    1 | name-txt |    3.29 |   2.98 |    2.86 |  -13.1% [-17.5, -7.8] |   +2.5% |          6.10 to 5.38 |
| deep  | 10,000 |    3 | files    |    4.42 |   3.59 |    3.25 | -19.1% [-22.3, -18.0] |   +6.7% |          6.13 to 5.34 |
| deep  | 10,000 |    3 | name-txt |    4.38 |   3.48 |    3.61 |  -19.1% [-21.8, -7.2] |   -5.9% |          6.10 to 5.43 |
| deep  | 50,000 |    1 | files    |   24.46 |  21.46 |   21.43 |  -12.5% [-13.6, -9.9] |   +0.5% |          8.96 to 5.54 |
| deep  | 50,000 |    1 | name-txt |   23.71 |  20.59 |   22.29 | -13.1% [-15.5, -11.9] |   -6.8% |          8.93 to 5.53 |
| deep  | 50,000 |    3 | files    |   24.20 |  20.08 |   20.19 | -18.6% [-21.0, -17.1] |   -1.3% |          8.95 to 5.62 |
| deep  | 50,000 |    3 | name-txt |   24.49 |  19.12 |   21.60 | -20.4% [-23.2, -18.6] |  -12.6% |          8.96 to 5.59 |

### Registered local layouts

The viewer's `broad/v2` uses groups of 64 files and `deep/v2` chains groups
of 512 with much longer paths. Each trial used a single 30,000-file anchor.

| Tree   |  Files | CPUs | Query    | Main ms | New ms | Find ms |      vs main (95% CI) | vs find | RSS MiB (main to new) |
| :----- | -----: | ---: | :------- | ------: | -----: | ------: | --------------------: | ------: | --------------------: |
| fanout | 30,000 |    1 | files    |   12.36 |  11.30 |   11.14 |    -7.8% [-9.0, -7.2] |   +1.5% |          5.34 to 5.51 |
| fanout | 30,000 |    1 | name-txt |   11.49 |  10.02 |   10.77 |  -11.8% [-15.3, -9.0] |   -9.0% |          5.37 to 5.51 |
| fanout | 30,000 |    3 | files    |    7.35 |   7.09 |   12.50 |    +2.2% [-7.9, +6.8] |  -40.7% |          5.44 to 5.54 |
| fanout | 30,000 |    3 | name-txt |    6.17 |   6.40 |   11.40 |    +6.1% [+1.1, +8.6] |  -42.4% |          5.47 to 5.54 |
| chain  | 30,000 |    1 | files    |   19.90 |  17.35 |   18.43 | -13.1% [-14.1, -11.8] |   -5.9% |          7.60 to 5.52 |
| chain  | 30,000 |    1 | name-txt |   16.45 |  14.35 |   18.31 | -12.9% [-13.7, -12.2] |  -21.6% |          7.58 to 5.50 |
| chain  | 30,000 |    3 | files    |   15.94 |  12.49 |   14.73 | -21.6% [-23.7, -20.8] |  -15.7% |          7.58 to 5.54 |
| chain  | 30,000 |    3 | name-txt |   14.91 |  12.08 |   17.74 | -18.5% [-19.3, -18.1] |  -32.2% |          7.58 to 5.51 |

In the 20-batch three-CPU fan-out repeat, the initial 6.1% name-filter
slowdown at 30,000 files fell to +1.4% [-1.1, +6.1]. The unfiltered case
cost +4.8% [+0.4, +12.5]. At 100,000 files the changes were +1.0%
[-4.7, +4.9] and +0.2% [-6.0, +2.9] respectively for files and name-txt.
CPU time fell from 52.07 to 48.63 ms and 49.30 to 46.46 ms. The elapsed
improvements seen on flat and chained trees do not generalize to this shape.
The repeat includes a fourth experimental Linux block reader (label
`candidate`). See the `fanout` samples and `fanout.py` in the archive.

## Where the time went

In a separate 30-root cycle profile of deep `files` on main, handling children,
glibc `readdir64` and the run callback each accounted for about 16-17% of samples.
The broad `name-txt` profile spent 26% in the glibc reader. A one-worker
`perf stat` run over one root gave the following mean retired user instructions
in millions across five repetitions. Profiling redirected output to
`/dev/null`. All timed comparisons above captured and verified output.

| Tree  | Query    |  Main |  New | GNU find |
| :---- | :------- | ----: | ---: | -------: |
| broad | files    | 168.2 | 72.5 |    106.4 |
| broad | name-txt | 189.9 | 93.2 |    178.6 |
| deep  | files    | 168.7 | 73.5 |    107.9 |
| deep  | name-txt | 190.3 | 94.0 |    205.5 |

The instruction savings exceed the wall-time savings. Directory reads still
consume substantial kernel time. For deep `files` on one CPU, median CPU time
went from 44.53 to 40.00 ms while find used 39.11 ms. On three CPUs the new
walk used 40.57 ms of CPU in 37.14 ms of elapsed time. A chain offers one
next read to overlap. More available CPUs do little for a single directory.

The glibc allocation probe counted 566 calls on main for broad `files` and
565 after the change. Requested bytes fell from 13,704,265 to 6,504,121.
Deep requests fell from 15,040,745 to 7,840,601 bytes. The probe only wraps
`malloc`, `calloc` and `realloc`. It misses aligned allocation and reports
cumulative requests, so use measured peak RSS for resident memory.

### Component experiments

These shorter development runs guided implementation. Their effects overlap.

- `first` compared main, the prepared evaluator alone (`eval`), main with
  mimalloc and GNU find. The evaluator saved 8.2-11.0% at three CPUs.
- `storage` held an experimental Linux reader, evaluator and stream buffer
  fixed. Reusing the VFS array (`owned`) saved 1.4-3.3% over `stream` and
  cut deep RSS by more than half. Replacing MBO's segmented vector with
  `std::vector` lowered flat RSS from 17.6 to 13.4 MiB but increased deep
  times from 40.14 to 40.99 ms and 39.53 to 40.93 ms. Appending contiguous
  segment spans (`spans`) gave no consistent win. Keep MBO unchanged.
- `overlap-screen` compared two versions with an experimental Linux reader
  and ordinary stream output. Reading the lone child early saved about 10%
  on the 100,000-file chain. Flat trees have no child directory to prefetch.

## Reproduction and scope

[Download samples, counters and scripts](large-file-listings-20261223.json.gz).
The JSON contains `samples`, `scripts` and `diagnostics`. Each run records
batch, case index, rotation and the ordered image measurements with units
in `columns`. Rotation zero is warm-up. The included `report.py` checks
position balance, output lengths and driver hashes. It prints elapsed ms,
CPU ms, peak MiB and first-output ms per image, then paired changes.

The baseline `9405966ab00fec1286a0d407f596a767581a9461` has identical build
inputs to `d6bc06b6c5`, the documentation-only #1202 merge. Build both
revisions with Bazel 9.3.2, LLVM 23.1.8 and `--config=linux_optimized`
(`-O3`, x86-64-v3, ThinLTO, system allocator). Copy `//xff/cli:xff` as
`base` and `portable`. Here `portable` identifies the cross-platform source
change. Both executables use glibc. Copy `//tools:process_resources_native`
as `launcher` and put the repository in `src` alongside the scripts.

```sh
python3 fixtures.py 10000 50000 100000
taskset -c 4-6 python3 runs.py primary.json 10 10000,50000,100000 1,3 base portable find
taskset -c 0-9 python3 runs.py primary10.json 8 100000 10 base portable find
taskset -c 4-6 python3 layouts.py primaryv2.json 8 30000 1,3 base portable find
python3 report.py large-file-listings-20261223.json.gz primary primary10 primaryv2
```

The Linux host exposed ten Ryzen 9 9950X logical CPUs, kernel 7.0.0-43-generic,
glibc 2.43 and GNU find 4.10.0. For each invocation the harness set and
verified affinity to CPU 4, CPUs 4-6 or CPUs 0-9, including GNU find. It
also set the corresponding xff job count. The CI fixture generator used depth
0 or 40, on warm tmpfs. The standard `benchmark_compare.scenarios` selected
regular files and optionally `-name '*.txt'` with NUL output. The harness
checked every complete sorted multiset including duplicates against the fixture
oracle and required success with empty stderr. Within each shuffled batch
each executable ran once in every order position after a warm-up rotation.

These are short, warm-cache measurements. They do not establish cold-storage
speed, performance on another CPU or a speedup for arbitrary expressions.
They do not modify the published viewer history.
