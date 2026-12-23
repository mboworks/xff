# Keeping directory names in MBO segments

For 100,000 files under one directory, removing the final conversion to a
contiguous vector cut Linux elapsed time by **7.5% to 8.3%** for the two
listing queries at one, three and ten CPUs. Peak resident memory fell from
about **17.6 to 8.3 MiB**. On the deep tree with a single CPU, the change
cut `files` time by 4.9%, moving xff from behind GNU find to ahead of it.

These figures isolate storage against merged main
`482bc878c49ce436118aa1e5dd7c84fddb001559`. They exclude the
[sibling scheduling change](directory-fanout-20261223.md).
The integration measurements below use that change as their reference.

## Which copy went away

The local reader built MBO segments of 4,096 full `Entry` objects. It then
allocated a vector large enough for the entire listing and moved each object
into it while the segments were still alive. Even a names-only listing paid
for two sets of empty path fields. A move of a short string also copies its
inline bytes.

For native-order name walks the reader now writes directly into segments of
256 records. Each record contains just the owned name, type hint and source.
The walker consumes the spans in encounter order. It gathers required metadata
before visiting entries and retains only pending descents after releasing the
name segments. Regular files can still rely on type hints. The reader owns
each name before the OS can reuse its directory buffer.

This uses the already pinned MBO `SegmentedVector`, including `segments()`
and `release()`. No MBO changes or allocator switch were needed. The old
listing methods remain available. A backend supporting names-only reads
gets a default adapter. Complete paths, sorted children, postorder and
always-eager listings retain the existing representations. Extensions using
the C++ filesystem interface need to be rebuilt after the virtual method
addition.

## Independent Linux comparison

`broad` is a single directory and `deep` is the comparison fixture with
depth 40. `fan` is the registered `broad/v2` layout with at most 64 files
per directory. `g8` varies that layout to eight. All times are elapsed
milliseconds. Each column shows the median of batch medians. Percentage
changes use the median of paired within-batch ratios, so they can differ
from the ratio of the printed times. Negative changes mean less time.
Brackets give pointwise 95% bootstrap intervals from 10,000 resamples of
whole batches. CPU time is user plus system time relative to the same xff
baseline.

| Tree  |   Files | CPUs | Query    | Main ms | New ms | Find ms |    vs main (95% CI) | vs find | CPU time | RSS MiB (main to new) |
| :---- | ------: | ---: | :------- | ------: | -----: | ------: | ------------------: | ------: | -------: | --------------------: |
| broad | 100,000 |    1 | files    |   33.99 |  31.25 |   37.89 |  -8.1% [-8.4, -6.8] |  -17.1% |    -8.3% |         17.58 to 8.34 |
| broad | 100,000 |    1 | name-txt |   33.83 |  31.30 |   39.11 |  -7.6% [-8.0, -6.5] |  -20.2% |    -7.8% |         17.48 to 8.35 |
| broad | 100,000 |    3 | files    |   33.52 |  30.91 |   38.21 |  -7.8% [-8.5, -7.3] |  -19.7% |    -8.0% |         17.61 to 8.32 |
| broad | 100,000 |    3 | name-txt |   34.59 |  32.02 |   39.81 |  -7.9% [-8.6, -6.3] |  -20.4% |    -8.1% |         17.63 to 8.31 |
| broad | 100,000 |   10 | files    |   33.84 |  31.30 |   38.24 |  -7.5% [-8.3, -5.9] |  -18.6% |    -7.8% |         17.52 to 8.30 |
| broad | 100,000 |   10 | name-txt |   34.73 |  31.78 |   40.14 |  -8.3% [-9.0, -7.4] |  -20.0% |    -8.4% |         17.57 to 8.37 |
| deep  | 100,000 |    1 | files    |   40.81 |  38.83 |   40.21 |  -4.9% [-5.3, -4.4] |   -2.9% |    -5.2% |          5.67 to 5.53 |
| deep  | 100,000 |    1 | name-txt |   39.59 |  37.45 |   41.47 |  -5.2% [-5.8, -4.9] |  -10.1% |    -5.7% |          5.67 to 5.40 |
| deep  | 100,000 |    3 | files    |   34.72 |  34.31 |   37.87 |  -1.4% [-2.1, -0.4] |   -9.5% |    -1.1% |          5.74 to 5.54 |
| deep  | 100,000 |    3 | name-txt |   34.54 |  34.04 |   41.91 |  -2.0% [-2.7, -0.5] |  -18.8% |    -1.5% |          5.74 to 5.49 |
| deep  | 100,000 |   10 | files    |   34.82 |  34.36 |   38.04 |  -1.7% [-2.0, -0.1] |   -9.4% |    -1.7% |          5.70 to 5.49 |
| deep  | 100,000 |   10 | name-txt |   34.81 |  34.25 |   42.15 |  -1.2% [-2.6, -0.7] |  -18.9% |    -1.0% |          5.70 to 5.48 |
| fan   | 100,000 |    1 | files    |   36.49 |  35.96 |   37.98 |  -1.3% [-2.0, -1.0] |   -4.7% |    -1.5% |          5.84 to 5.73 |
| fan   | 100,000 |    1 | name-txt |   35.58 |  35.33 |   39.86 |  -1.1% [-1.7, -0.2] |  -11.7% |    -0.8% |          5.81 to 5.72 |
| fan   | 100,000 |    3 | files    |   22.74 |  23.36 |   43.32 |  -1.0% [-4.9, +8.0] |  -46.7% |    -0.5% |          5.93 to 5.94 |
| fan   | 100,000 |    3 | name-txt |   20.84 |  19.76 |   42.73 | -5.6% [-12.1, +0.8] |  -55.1% |    -1.2% |          5.92 to 5.86 |
| fan   | 100,000 |   10 | files    |   11.89 |  11.72 |   43.19 |  -0.1% [-6.3, +4.6] |  -72.2% |    -2.1% |          6.23 to 6.37 |
| fan   | 100,000 |   10 | name-txt |   11.37 |  11.32 |   42.68 |  -3.0% [-5.5, +4.1] |  -73.2% |    -2.9% |          6.27 to 6.40 |

The 14-batch `names100` series included GNU find. The one-CPU deep
`files` comparison against find was -2.9% [-3.0, -2.4]. In a separate 12-batch repeat
without find (`namesrep`) the flat and deep one-CPU `files` changes
were -8.1% [-10.7, -5.9] and -6.5% [-7.0, -5.3]. Fan-out cases varied more than flat and deep
cases. No scheduling change is attributed to this experiment.

## Counters and scaling

Separate `perf stat` runs redirected stdout to `/dev/null` and averaged
nine executions per binary. For `files` on one CPU the instruction count
fell by about 3.6 million on each layout. Releasing one copy also reduces
the pages first touched in each directory. These profiles exclude the
output reader. The timed comparisons always consume and check the full
output.

| Tree  | User instructions, main | User instructions, new | Page faults, main | Page faults, new |
| :---- | ----------------------: | ---------------------: | ----------------: | ---------------: |
| broad |              74,119,541 |             70,510,753 |             3,368 |            1,006 |
| deep  |              75,168,913 |             71,578,207 |             2,460 |              258 |

The following ten-batch `namesrange` sample shows one-CPU `files` at
smaller counts. The archive also includes `name-txt` and three CPUs.

| Tree  |  Files | CPUs | Query | Main ms | New ms |    vs main (95% CI) | CPU time | RSS MiB (main to new) |
| :---- | -----: | ---: | :---- | ------: | -----: | ------------------: | -------: | --------------------: |
| broad |    100 |    1 | files |    1.14 |   1.08 |  -2.6% [-5.4, -0.5] |    -4.3% |          5.32 to 5.29 |
| deep  |    100 |    1 | files |    1.23 |   1.20 |  -1.8% [-3.8, -0.4] |    -4.1% |          5.40 to 5.48 |
| broad |  1,000 |    1 | files |    1.25 |   1.18 |  -4.3% [-7.1, -2.7] |    -7.5% |          5.39 to 5.38 |
| deep  |  1,000 |    1 | files |    1.34 |   1.29 |  -3.8% [-5.8, -0.1] |    -6.2% |          5.38 to 5.41 |
| broad | 10,000 |    1 | files |    2.42 |   2.20 | -5.3% [-11.0, -2.8] |    -7.6% |          6.46 to 5.63 |
| deep  | 10,000 |    1 | files |    2.67 |   2.66 | -1.8% [-10.7, +0.0] |    -3.1% |          5.39 to 5.39 |
| broad | 50,000 |    1 | files |   16.27 |  14.44 |  -7.4% [-8.4, -5.4] |    -8.1% |         11.37 to 6.81 |
| deep  | 50,000 |    1 | files |   18.14 |  17.86 |  -3.3% [-5.8, -1.2] |    -3.5% |          5.53 to 5.41 |

## Alternatives tested

The initial screens used 100,000 flat files, `files` and a single CPU.
Each row compares binaries measured in the same run. Treat these as
exploratory. The number of comparisons makes a single small difference
weak evidence on its own.

| Screen    | Variant       | Time vs main | Peak MiB |
| :-------- | :------------ | -----------: | -------: |
| `layouts` | `reserve256`  |        -1.4% |    13.41 |
| `layouts` | `reserve4096` |        -2.4% |    13.26 |
| `layouts` | `slim`        |        -3.2% |    14.41 |
| `layouts` | `blocks`      |        -3.4% |    15.17 |
| `layouts` | `upper`       |        -3.2% |    15.22 |
| `segtest` | `reserve4096` |        -1.9% |    13.33 |
| `segtest` | `entry256`    |        -2.9% |    11.39 |
| `segtest` | `tiny256`     |        -7.0% |     8.38 |
| `segtest` | `span256`     |        -6.8% |     8.25 |
| `segtest` | `hint256`     |        -7.4% |     8.34 |
| `compact` | `span256`     |        -7.1% |     8.29 |
| `compact` | `direct256`   |        -7.7% |     8.34 |
| `compact` | `direct2048`  |        -8.2% |     8.33 |
| `compact` | `vectblock`   |        -6.7% |     9.28 |
| `compact` | `vect4096`    |        -6.2% |     9.31 |

- `layouts` includes contiguous vectors with initial reservations, compact
  temporary records converted back to full entries, and holding Linux
  directory blocks for a second pass.
- `segtest` retains segmented listings and passes names through a callback.
  Moving to small records accounted for most of the gain. `span256` walks
  spans directly and `hint256` also tracks whether any hint needs a stat.
- `compact` builds the small records in the reader itself. The larger
  segments helped some cases but cost eight times as much unused space for
  the last block of every listing. The direct vector alternatives still
  needed growth or a reservation estimate.

## Integration

The first combination (`both`) kept the segmented names for files, but
converted wide all-directory parents into ordinary entries for stat jobs.
It helped large directories and exposed a problem in small ones. With
4,000 directories of eight files, `dirrepeat` took **7.1% longer** for
`files` at ten CPUs (95% interval +3.9% to +10.8%). Trying segments of
16, 64 or 128 entries did not consistently recover the loss across the
two queries. Retaining just one result per task also gave mixed results.
Both the slower cases and the discarded alternatives are in the archives.

Three changes address repeated work for short listings. The following
controls use the same 4,000-directory fixture and `files`. Each comparison
is paired within its own experiment. Their percentages do not add up to a
prediction of the combined effect.

| Change                                                     | Series                                  | CPUs | Change, 95% interval |
| :--------------------------------------------------------- | :-------------------------------------- | ---: | -------------------: |
| Recycle consumed requests on coordinator, original storage | `reuse`, `scalereuse` vs `scale`        |   10 |   -5.1% [-7.5, -3.4] |
| Reuse glibc buffer, original storage                       | `cache`, `scalecache` vs `scale`        |    3 |   -3.4% [-7.3, -0.6] |
| Reuse glibc buffer, segmented storage                      | `buffers`, `cache` vs `both`            |    1 |   -4.5% [-5.8, -2.6] |
| Direct stat slots, other changes present                   | `direct`, `directreuse` vs `reusecache` |    3 |   -3.0% [-4.2, -0.4] |

- Only the coordinator consumes results and submits new requests. It can
  reuse those slots without taking the queue lock again. A worker can
  finish an abandoned read, so those slots still go through the lock.
  Consumed slots can retain directory string capacity for the next request.
- The glibc reader now allocates its 32 KiB block once per reading thread.
  The two private appenders both copy the name immediately. They cannot
  call back into the reader. Memory stays allocated until thread exit.
  The non-glibc `readdir` implementation needs no such block.
- With a wide parent of directory hints, workers can stat directly from
  the segments into disjoint ranges of one metadata vector. The original
  order gives the mapping even when a lookup fails or the type has changed.
  Ordinary eager listings use a bounded result slot per pending stat chunk.
  The coordinator joins all stat jobs before it releases borrowed inputs or
  results. The sibling window and the reader recovery thresholds are unchanged.

### Final measurements against the scheduling change

The reference (`scale`) includes the Linux scheduling change. The candidate
(`held`) includes the final integration. Both `heldwide` and `heldfan` used
16 batches. All 30 median elapsed changes favored the candidate. The
intervals excluded zero in 22. The deep one-CPU `files` comparison with
GNU find was -2.2% [-3.1, -0.2]. At ten CPUs the interval for the tiny-directory
`files` case still includes zero. That case warrants a separate repeat.

| Tree  |   Files | CPUs | Query    | Fan-out ms | New ms | Find ms | vs fan-out (95% CI) | vs find | CPU time | RSS MiB (fan-out to new) |
| :---- | ------: | ---: | :------- | ---------: | -----: | ------: | ------------------: | ------: | -------: | -----------------------: |
| broad | 100,000 |    1 | files    |      33.57 |  30.96 |   37.60 |  -7.6% [-8.9, -6.5] |  -17.5% |    -7.9% |            17.57 to 8.35 |
| broad | 100,000 |    1 | name-txt |      33.83 |  31.03 |   39.34 |  -6.7% [-8.1, -5.8] |  -21.1% |    -7.4% |            17.59 to 8.35 |
| broad | 100,000 |    3 | files    |      33.87 |  31.20 |   38.20 |  -7.4% [-8.9, -6.2] |  -18.7% |    -7.8% |            17.57 to 8.34 |
| broad | 100,000 |    3 | name-txt |      34.47 |  31.24 |   40.43 | -9.5% [-10.4, -6.8] |  -22.6% |    -9.7% |            17.58 to 8.37 |
| broad | 100,000 |   10 | files    |      33.88 |  31.01 |   38.32 |  -7.6% [-9.2, -6.9] |  -19.2% |    -8.1% |            17.55 to 8.44 |
| broad | 100,000 |   10 | name-txt |      34.67 |  32.01 |   40.66 |  -6.4% [-9.7, -4.8] |  -21.1% |    -6.8% |            17.64 to 8.44 |
| deep  | 100,000 |    1 | files    |      40.49 |  39.33 |   39.55 |  -4.0% [-5.1, -3.3] |   -2.2% |    -4.2% |             5.66 to 5.39 |
| deep  | 100,000 |    1 | name-txt |      39.28 |  36.85 |   41.00 |  -5.2% [-6.5, -4.6] |  -10.1% |    -5.2% |             5.70 to 5.42 |
| deep  | 100,000 |    3 | files    |      34.64 |  34.25 |   38.31 |  -1.2% [-2.2, -0.2] |   -9.7% |    -1.9% |             5.71 to 5.51 |
| deep  | 100,000 |    3 | name-txt |      34.87 |  33.86 |   41.70 |  -1.8% [-2.7, -0.8] |  -18.6% |    -1.0% |             5.78 to 5.54 |
| deep  | 100,000 |   10 | files    |      34.74 |  34.55 |   38.34 |  -0.2% [-2.3, +0.2] |   -9.6% |    -0.4% |             5.79 to 5.52 |
| deep  | 100,000 |   10 | name-txt |      34.10 |  33.68 |   41.72 |  -1.4% [-1.9, -0.4] |  -19.2% |    -1.4% |             5.71 to 5.60 |

| Tree |   Files | CPUs | Query    | Fan-out ms | New ms | vs fan-out (95% CI) | CPU time | RSS MiB (fan-out to new) |
| :--- | ------: | ---: | :------- | ---------: | -----: | ------------------: | -------: | -----------------------: |
| g8   |  32,000 |    1 | files    |      18.30 |  17.44 |  -4.9% [-5.3, -4.3] |    -5.0% |             6.55 to 6.46 |
| g8   |  32,000 |    1 | name-txt |      18.26 |  17.10 |  -6.3% [-7.2, -4.6] |    -6.7% |             6.52 to 6.46 |
| g8   |  32,000 |    3 | files    |      10.14 |   9.64 |  -5.1% [-8.0, -1.3] |    -7.6% |             6.63 to 6.31 |
| g8   |  32,000 |    3 | name-txt |       9.99 |   9.56 |  -4.8% [-9.3, -3.0] |    -7.2% |             6.28 to 6.27 |
| g8   |  32,000 |   10 | files    |       9.65 |   8.98 |  -2.7% [-8.5, +1.0] |    -7.0% |             6.35 to 6.46 |
| g8   |  32,000 |   10 | name-txt |       9.03 |   8.02 | -7.6% [-14.0, -5.2] |    -9.9% |             6.41 to 6.50 |
| fan  | 100,000 |    1 | files    |      36.46 |  35.82 |  -1.8% [-2.3, -0.9] |    -2.0% |             5.77 to 5.79 |
| fan  | 100,000 |    1 | name-txt |      35.31 |  34.92 |  -1.2% [-1.6, -0.8] |    -1.2% |             5.75 to 5.82 |
| fan  | 100,000 |    3 | files    |      19.48 |  18.76 |  -2.8% [-8.6, +0.0] |    -2.3% |             5.81 to 5.67 |
| fan  | 100,000 |    3 | name-txt |      18.70 |  18.32 |  -2.3% [-3.0, -0.2] |    -2.4% |             5.80 to 5.62 |
| fan  | 100,000 |   10 | files    |      10.38 |  10.60 | -1.8% [-10.2, +6.1] |    -2.4% |             5.90 to 6.11 |
| fan  | 100,000 |   10 | name-txt |       9.93 |   9.73 |  -1.8% [-7.8, +4.0] |    -0.9% |             5.96 to 6.20 |
| fan  | 300,000 |    1 | files    |     108.41 | 107.13 |  -1.1% [-1.4, -0.8] |    -1.0% |             6.90 to 6.87 |
| fan  | 300,000 |    1 | name-txt |     106.68 | 104.55 |  -1.5% [-2.0, -1.3] |    -1.6% |             6.94 to 6.90 |
| fan  | 300,000 |    3 | files    |      56.73 |  54.57 |  -2.7% [-4.9, +2.6] |    -1.8% |             6.54 to 6.33 |
| fan  | 300,000 |    3 | name-txt |      55.54 |  54.74 |  -1.6% [-3.5, +0.5] |    -2.2% |             6.46 to 6.43 |
| fan  | 300,000 |   10 | files    |      27.01 |  26.61 |  -4.8% [-9.4, +0.9] |    -3.0% |             6.85 to 6.88 |
| fan  | 300,000 |   10 | name-txt |      27.20 |  25.49 |  -4.3% [-9.3, -0.6] |    -3.5% |             6.78 to 6.95 |

The independent 13-batch `heldrep` repeat covered 24 cases. Of those, 23
had lower median elapsed time, 16 had intervals entirely below zero and
none had intervals entirely above zero. For one CPU, flat `files` improved
by 8.1% and deep `files` by 4.4%. The ten-CPU `g8` changes were -1.3%
[-10.2, +2.6] and -2.6% [-9.0, +1.1]. The first combination's regression
did not recur. A speedup for those two cases remains uncertain.

The `heldctl` controls switched to a size predicate, tree order, newline
records or implicit output at 10,000 files. Four of the 24 intervals
favored the change. One favored the reference. The one-CPU flat size
predicate took 6.6% longer [+0.7, +13.7]. A fresh 24-batch check
(`statcheck`) gave -2.0% [-6.1, +3.1] for that case and -2.2%
[-2.8, -1.7] at 100,000 files. The smaller slowdown did not reproduce.
Tree sorting took 0.4% longer [+0.1, +0.6] on 100,000 flat files at one
CPU. The corresponding three- and ten-CPU intervals included zero.
The sorted path still builds full entries.

## Apple Silicon control

On native Apple Silicon with `--config=clang_release` and warm APFS, the
13-batch `macheld` run compared the final code to main. With 100,000 flat
files and one job, `files` took 1.2% less time (95% interval -2.5% to
-0.9%) and peak resident memory fell from 16.08 to 7.46 MiB. Across one
and three jobs, both flat queries improved by 1.2% to 1.8%. On the
64-file groups at three jobs the `name-txt` change was +0.3% [-0.7, +0.7].

The earlier `macnames` run of the isolated storage change had much noisier
timings, including +3.3% [-0.0, +13.2] for one-job flat `files`. Its memory
result was consistent. The `macboth` repeat also saved memory. These
controls match job counts only. macOS has no corresponding hard CPU cap
in this harness, so these results stay separate from the Linux comparisons.

## Reproduction

[Download the independent and final measurements](segmented-listings-20261223.json.gz) and
[the alternative storage trials](segmented-listing-trials-20261223.json.gz).
The [integration trials](segmented-listing-integration-20261223.json.gz) record the intermediate builds.
Each gzip file contains JSON. Its `samples` map holds image hashes,
CPU masks, seeds, shuffled execution order, raw measurements including
warm-ups, first output times and resource use. Its `scripts` map contains
the driver and analysis code. Diagnostic profiles are separate from timed
runs. The profile of user cycles repeats the root 36 times to improve
sampling resolution.

Linux used ten Ryzen 9 9950X logical CPUs, kernel 7.0.0-43-generic,
glibc 2.43, GNU find 4.10.0, Bazel 9.3.2 and LLVM 23.1.8. All Linux xff
binaries used `--config=linux_optimized` (x86-64-v3, `-O3`, ThinLTO and
system allocation). Each fresh process reads warm tmpfs. The driver pins
itself before each launch and verifies its affinity afterwards. The xff
process, GNU find and output reader inherit the same mask. Smaller masks
start at logical CPU 4 and the ten-CPU mask uses 0-9. xff receives the
matching `--jobs` as well. After a warm-up rotation each image runs once in
each timed position per case per batch. The driver checks exit status,
empty stderr, the complete output multiset against the fixture and exact
byte order across xff runs. These measurements cover one Linux machine
and do not alter benchmark history.

In a disposable directory place the checkout at `src`. Extract `scripts`
there alongside `src`. At the main revision above, build `//xff/cli:xff`
and `//tools:process_resources_native` and save them as `base` and
`launcher`. Apply `independent.diff` to main for `names`. Use
`73773ea2d3e6689475a92fd9579bd961348b1bfa` for `scale` and apply
`integrated.diff` to it for the first combination, `both`.
Use this change for `held` and `heldverified`. The latter includes a
parentheses-only lint edit. A second lint fix changed the C++ spelling of
the thread-local variable (`heldfinal`). All three Linux binaries compared
byte-for-byte equal after `objcopy -S --remove-section=.note.gnu.build-id`.
Their text sections match as well. See `held-compare.txt` and
`heldfinal-compare.txt` in the diagnostic data. The driver hard-links each
xff image as
`images/LABEL/xff` and uses `/usr/bin/find` for `find`.

```sh
python3 measure.py names100 14 broad:100000,deep:100000,fan:100000 1,3,10 files,name-txt base names find
python3 measure.py namesrep 12 broad:100000,deep:100000,fan:100000,g8:32000 1,3 files,name-txt base names
python3 measure.py namesrange 10 broad:100,deep:100,broad:1000,deep:1000,broad:10000,deep:10000,broad:50000,deep:50000 1,3 files,name-txt base names
SEED=986123 python3 measure.py heldwide 16 broad:100000,deep:100000 1,3,10 files,name-txt scale held find
SEED=784327 python3 measure.py heldfan 16 g8:32000,fan:100000,fan:300000 1,3,10 files,name-txt scale held
SEED=982341 python3 measure.py heldrep 13 g8:32000,fan:100000,broad:100000,deep:100000 1,3,10 files,name-txt scale held
SEED=342809 python3 measure.py heldctl 10 broad:10000,deep:10000,fan:10000 1,3 stat,tree,line,implicit scale held
SEED=922041 python3 measure.py statcheck 24 broad:10000,broad:100000 1,3,10 stat,tree scale heldverified
python3 stats.py segmented-listings-20261223.json.gz names100 namesrep namesrange heldwide heldfan heldrep heldctl statcheck macheld
```

For diagnostic builds, save the original `xff/vfs/local_fs.cc` as
`orig-local_fs.cc` for `layout.py`. Save original source files for
`segments.py` and `compact.py` under `orig` with their relative paths.
Use the files listed in `probe-files.txt`. For `buffers.py` save the
original `local_fs.cc` as `orig-local_fs.cc`. Each script takes the image
label and modifies only the disposable checkout. The later integration trials use
`both.cc` and the first integrated tree. For `directstat` and
`directreuse`, run `python3 buffers.py cache` and copy `dispatch.cc` or
`dr.cc` over `src/xff/engine/walk.cc` before rebuilding. The final code
shares one thread-local block between both listing formats.
