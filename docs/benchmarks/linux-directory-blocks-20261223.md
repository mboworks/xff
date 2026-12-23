# Linux directory blocks for large listings

Reading directory blocks through glibc `getdents64` reduced elapsed time by
**1.6-2.4%** across eight 100,000-file comparisons with the
[portable traversal changes](large-file-listings-20261223.md) already applied.
An extra AVX-512 glob check changed each median by at most 0.3%.
Keep the system allocator and the existing glob implementation.

## Isolating the Linux change

The parent profile attributed 32% of deep `files` user cycle samples to
`__GI___readdir64`. Decode each [Linux directory block](https://man7.org/linux/man-pages/man2/getdents.2.html)
inside the existing read-only VFS adapter on glibc 2.30 or later. Check the
record prefix, length and name terminator before consuming a record. Match
[glibc readdir](https://codebrowser.dev/glibc/glibc/sysdeps/unix/sysv/linux/readdir64.c.html)
when an already open directory disappears. Other systems keep `readdir`.
Both paths construct MBO entries in place.

This saves work between kernel calls. For deep `name-txt` the two xff builds
and GNU find each issued 164 `getdents64` calls. Retired user instructions
increased from 94.0 to 95.6 million for the new reader. The paired elapsed
times and CPU measurements favor the new reader despite that increase.

All three xff images ran in balanced rotations with 16 independent batch
orders and three timed observations per image per batch. Times are milliseconds.
Brackets show pointwise 95% paired bootstrap intervals in percent, using the
same procedure as the parent report. Negative values mean less time.

| Tree  | CPUs | Query    | Parent ms | Reader ms | AVX-512 ms |   Reader vs parent |  AVX-512 vs reader |
| :---- | ---: | :------- | --------: | --------: | ---------: | -----------------: | -----------------: |
| broad |    1 | files    |     34.71 |     34.06 |      33.97 | -2.0% [-2.5, -1.6] | -0.1% [-0.5, +0.5] |
| broad |    1 | name-txt |     34.53 |     34.05 |      33.87 | -1.6% [-1.8, -1.3] | -0.2% [-0.5, +0.7] |
| broad |    3 | files    |     34.57 |     33.82 |      33.92 | -1.7% [-2.9, -1.4] | +0.3% [-0.3, +2.1] |
| broad |    3 | name-txt |     35.25 |     34.43 |      34.46 | -2.0% [-3.2, -1.5] | -0.1% [-0.6, +1.1] |
| deep  |    1 | files    |     42.55 |     41.82 |      41.92 | -1.7% [-1.8, -1.5] | +0.1% [-0.2, +0.3] |
| deep  |    1 | name-txt |     40.61 |     39.98 |      39.85 | -1.8% [-2.0, -1.1] | -0.3% [-0.5, -0.1] |
| deep  |    3 | files    |     36.39 |     35.78 |      35.70 | -1.8% [-2.1, -1.0] | -0.3% [-0.9, +0.3] |
| deep  |    3 | name-txt |     35.93 |     35.14 |      35.22 | -2.4% [-3.0, -1.5] | +0.3% [-0.2, +0.9] |

The `wide` experiment used a Clang function target and runtime AVX-512F/BW
checks for masked validation of up to 64 ASCII bytes. NUL, non-ASCII and
long inputs retained the ordinary behavior. It reduced broad `name-txt` user
instructions from 94.8 to about 91.2 million but never produced a repeatable
1% wall-time saving. `files` exercises no glob and served as a control.
The profile already shows glibc using AVX-512 for copies.

## Both changes against main and GNU find

| Tree  |   Files | CPUs | Query    | Main ms | New ms | Find ms |      vs main (95% CI) | vs find | RSS MiB (main to new) |
| :---- | ------: | ---: | :------- | ------: | -----: | ------: | --------------------: | ------: | --------------------: |
| broad | 100,000 |    1 | files    |   39.50 |  34.08 |   38.19 | -14.1% [-14.4, -13.7] |  -11.0% |        18.20 to 17.59 |
| broad | 100,000 |    1 | name-txt |   39.77 |  33.77 |   39.50 | -15.2% [-15.5, -14.5] |  -14.6% |        18.13 to 17.56 |
| broad | 100,000 |    3 | files    |   40.94 |  33.90 |   38.83 | -15.8% [-18.5, -14.2] |  -12.6% |        18.16 to 17.58 |
| broad | 100,000 |    3 | name-txt |   40.19 |  34.70 |   40.40 | -13.9% [-14.4, -13.7] |  -14.2% |        18.16 to 17.59 |
| deep  | 100,000 |    1 | files    |   47.06 |  41.96 |   41.18 | -11.1% [-11.3, -10.3] |   +1.8% |         12.34 to 5.70 |
| deep  | 100,000 |    1 | name-txt |   45.18 |  39.90 |   42.26 | -10.9% [-11.1, -10.5] |   -5.4% |         12.33 to 5.64 |
| deep  | 100,000 |    3 | files    |   46.27 |  36.01 |   38.44 | -23.0% [-23.7, -21.8] |   -7.2% |         12.31 to 5.70 |
| deep  | 100,000 |    3 | name-txt |   45.37 |  35.56 |   42.36 | -22.1% [-23.1, -20.8] |  -16.6% |         12.30 to 5.69 |
| broad | 100,000 |   10 | files    |   41.73 |  35.86 |   39.95 | -14.1% [-17.8, -11.5] |   -9.8% |        18.12 to 17.61 |
| broad | 100,000 |   10 | name-txt |   40.90 |  35.47 |   41.36 | -13.8% [-15.2, -12.1] |  -14.2% |        18.14 to 17.61 |
| deep  | 100,000 |   10 | files    |   46.77 |  37.56 |   40.58 | -20.2% [-21.1, -18.8] |   -7.8% |         12.29 to 5.71 |
| deep  | 100,000 |   10 | name-txt |   46.33 |  37.47 |   44.59 | -18.8% [-20.9, -18.3] |  -15.9% |         12.30 to 5.74 |

The 100,000-file deep unfiltered walk on a single CPU still took 1.8% longer
than GNU find. At 100 files the process startup cost dominates. GNU find led
by roughly 0.2 ms. The complete 100, 1,000, 10,000, 50,000 and 100,000 file
series, CPU time, first output and resident memory are in the archive.

### Registered local layouts

| Tree   |  Files | CPUs | Query    | Main ms | New ms | Find ms |      vs main (95% CI) | vs find | RSS MiB (main to new) |
| :----- | -----: | ---: | :------- | ------: | -----: | ------: | --------------------: | ------: | --------------------: |
| fanout | 30,000 |    1 | files    |   12.81 |  11.24 |   11.65 |  -11.5% [-14.5, -7.0] |   -2.8% |          5.38 to 5.55 |
| fanout | 30,000 |    1 | name-txt |   11.92 |  10.52 |   11.04 | -15.1% [-19.8, -10.5] |   -9.6% |          5.34 to 5.53 |
| fanout | 30,000 |    3 | files    |    7.58 |   8.02 |   12.88 |   +5.8% [-0.6, +19.4] |  -39.3% |          5.50 to 5.60 |
| fanout | 30,000 |    3 | name-txt |    6.79 |   6.16 |   11.32 |   -1.6% [-14.4, +3.8] |  -47.1% |          5.49 to 5.56 |
| chain  | 30,000 |    1 | files    |   20.24 |  17.38 |   18.26 | -14.5% [-15.1, -13.8] |   -5.7% |          7.66 to 5.47 |
| chain  | 30,000 |    1 | name-txt |   16.63 |  14.21 |   18.41 | -14.4% [-15.3, -13.3] |  -23.2% |          7.59 to 5.47 |
| chain  | 30,000 |    3 | files    |   16.20 |  12.57 |   15.08 | -22.1% [-25.1, -21.2] |  -16.7% |          7.59 to 5.53 |
| chain  | 30,000 |    3 | name-txt |   15.36 |  12.12 |   18.10 | -19.5% [-21.3, -18.2] |  -31.7% |          7.60 to 5.46 |

The 20-batch three-CPU fan-out repeat (`fanout`) compared all four images.
At 30,000 files the combined changes measured -5.5% [-12.0, -0.7] for
`files` and -2.0% [-5.2, +3.1] for `name-txt` against main. At 100,000
files they measured -0.6% [-5.5, +2.7] and -1.7% [-4.0, +0.5].
This scattered layout shows no clear high-count elapsed change. CPU time fell
from 52.07 to 47.51 ms and from 49.30 to 45.17 ms. Run the archived script
with `taskset -c 4-6 python3 fanout.py fanout.json 20 30000,100000 3 base portable candidate find`.

## Allocator and intermediate builds

The `allocator` run compared the combined prototype (`final`), the same
build with `--allocator=mimalloc` (`final-mi`) and main. With three CPUs
and 100,000 flat files, mimalloc reduced elapsed time by 6.3% for `files`
and 5.1% for `name-txt`. Peak RSS rose from 17.6 to 23.8 MiB. On the deep
tree elapsed time changed by +0.9% and +3.3% and RSS rose from about 5.7
to 11.8 MiB. On one CPU the 100,000-file cases favored mimalloc by 2.0-5.8%.
All eight 10,000-file medians went the other way. A global allocator switch
would sacrifice small-tree performance and raise peak memory.

Additional screening samples preserve the development sequence. `second`
adds the prepared evaluator (`eval`), then the block reader (`bulk`), then
stream writes (`stream`). `handoff` compares retained VFS names (`owned`),
path scratch and NUL borrowing (`borrow`) and the first AVX-512 experiment
(`avx`). `ablation` includes the engine alone (`engine`), adding the reader
(`linux-bulk`), adding the stream changes (`borrow`), enabling mimalloc
(`borrow-mi`) or adding AVX-512 (`avx`). `grouped` and `fanoutcheck` are
earlier layout screens. Use `isolate` for attributing changes to the final
reader. Individual screening results cannot be added.

## Reproduction

[Download samples, profiles and scripts](linux-directory-blocks-20261223.json.gz).
Use the [parent setup](large-file-listings-20261223.md#reproduction-and-scope)
on the same warm Linux tmpfs with the same `linux_optimized` profile. The
reader executable is `candidate`. To build `wide`, apply `trial.py` in a
scratch workspace with this revision in `src` and rebuild. The trial script
is specific to the measured x86-64 host. The comparison against main used
12 batches for one and three CPUs and eight batches for ten CPUs. The grouped
repeat used ten batches.

```sh
python3 fixtures.py 100 1000 10000 50000 100000
taskset -c 4-6 python3 runs.py isolate.json 16 100000 1,3 portable candidate wide
taskset -c 4-6 python3 runs.py matched.json 12 100,1000,10000,50000,100000 1,3 base candidate find
taskset -c 0-9 python3 runs.py ten.json 8 100000 10 base candidate find
taskset -c 4-6 python3 layouts.py repeat.json 10 30000 1,3 base candidate find
python3 report.py linux-directory-blocks-20261223.json.gz isolate matched ten repeat
```

Use `cc -std=c11 -O2 -shared -fPIC alloc.c -o alloc.so` and
`bash trace.sh candidate` for the separate allocation, CPU and syscall
diagnostics. `bash profile.sh candidate deep100000 files` records the
repeated-root profile. Instrumentation was disabled during timed trials.
