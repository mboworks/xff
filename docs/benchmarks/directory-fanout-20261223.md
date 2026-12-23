# Scaling Linux directory reads across sibling directories

On the 100,000-file `broad/v2` tree, the Linux walker took **19.6% less
time for `files` and 10.3% less for `name-txt` with three CPUs**. At four
CPUs the reductions were 23.0% and 16.5%. At one, two and ten CPUs the
intervals for both queries included zero. Both queries finished ahead
of GNU find on this tree at all five CPU limits.

## Where time went

The [previous listing comparison](large-file-listings-20261223.md)
found little gain on this layout. Here the parent has 1,563 subdirectories
with up to 64 files apiece. The coordinator has two jobs. It chooses which
directories to read ahead and visits and prints each result in order.
Starting three readers on three CPUs can leave the coordinator competing
for a time slice even when the next result is almost ready.

With three CPUs, the baseline caller profile attributed 18.4% of sampled
user cycles to the vDSO clock under the atomic wait in `ReadPool::Take`.
A separate syscall trace recorded 3,131 directory block reads and 1,438
futex calls. Tracing changes scheduling, so these counts describe the
profiled run only. The elapsed-time measurements below used neither tracer.

A Linux read-only listing in native order can leave a CPU for the
coordinator when the backend supports name-only reads. This applies to
frontiers with at least 256 eligible siblings and four tasks per worker.
The pool starts one reader short when at least three are available.
The limit stays at four outstanding requests per worker per active level.
For each pending directory the coordinator adds the elapsed wait minus
32 microseconds to a running balance,
floored at zero. At 128 microseconds of accumulated excess it starts the
last reader permanently. This handles both a single long wait and a run
of slower reads. A ready result needs no clock read.

There is a second serial cost. A directory hint still requires a stat for
descent, even when regular files need none. On parents consisting entirely
of directory hints, the coordinator can reuse the existing 128-entry stat
tasks from 512 entries up. These tasks can start the pool first, with the
same deferral when there are enough chunks. Their longer work gets a 1 ms
threshold. Results join in input order. Mixed listings keep lazy file
hints. Workers never submit work to their own pool.

## Matched CPU limits

All times are milliseconds. Each row shows medians of batch medians and
the median paired percentage change. The latter can differ from the ratio
of the displayed times. Brackets give pointwise 95% bootstrap intervals
from 10,000 resamples of whole paired batches. Negative changes mean less
elapsed time or less CPU time. CPU time is user plus system time vs main.

| Tree |   Files | CPUs | Query    | Main ms | New ms | Find ms |      vs main (95% CI) | vs find | CPU time | RSS MiB (main to new) |
| :--- | ------: | ---: | :------- | ------: | -----: | ------: | --------------------: | ------: | -------: | --------------------: |
| fan  | 100,000 |    1 | files    |   36.47 |  36.46 |   37.63 |    -0.2% [-1.3, +1.0] |   -2.9% |    -0.1% |          5.78 to 5.78 |
| fan  | 100,000 |    1 | name-txt |   35.62 |  35.65 |   39.88 |    +0.2% [-0.3, +0.9] |  -10.4% |    +0.2% |          5.82 to 5.84 |
| fan  | 100,000 |    2 | files    |   24.09 |  24.31 |   43.10 |    +0.2% [-1.3, +2.2] |  -44.0% |    +1.0% |          5.86 to 5.85 |
| fan  | 100,000 |    2 | name-txt |   23.81 |  23.55 |   42.76 |    -0.3% [-1.5, +1.0] |  -44.4% |    +1.3% |          5.85 to 5.74 |
| fan  | 100,000 |    3 | files    |   24.67 |  19.12 |   43.04 | -19.6% [-26.7, -11.2] |  -55.6% |    -2.1% |          5.96 to 5.75 |
| fan  | 100,000 |    3 | name-txt |   21.23 |  19.16 |   42.59 |  -10.3% [-12.1, -7.7] |  -55.1% |    -0.4% |          5.89 to 5.84 |
| fan  | 100,000 |    4 | files    |   18.03 |  13.71 |   43.11 | -23.0% [-25.7, -20.4] |  -68.3% |    -7.0% |          5.92 to 5.85 |
| fan  | 100,000 |    4 | name-txt |   15.76 |  13.26 |   42.37 | -16.5% [-23.3, -11.6] |  -68.8% |    -4.5% |          5.88 to 5.89 |
| fan  | 100,000 |   10 | files    |   11.21 |  10.93 |   43.31 |   -4.5% [-11.9, +2.0] |  -75.0% |    -0.3% |          6.23 to 5.87 |
| fan  | 100,000 |   10 | name-txt |   10.86 |  10.89 |   42.82 |    +4.4% [-8.7, +9.0] |  -74.8% |    +2.3% |          6.20 to 6.02 |
| fan  | 300,000 |    3 | files    |   74.63 |  55.60 |  130.76 | -24.5% [-29.8, -17.4] |  -57.3% |    -2.8% |          6.85 to 6.46 |
| fan  | 300,000 |    3 | name-txt |   61.17 |  56.51 |  128.91 |    -7.2% [-9.8, -3.5] |  -56.1% |    +2.6% |          6.96 to 6.41 |
| fan  | 300,000 |    4 | files    |   49.85 |  37.98 |  131.39 | -22.6% [-25.7, -19.2] |  -71.0% |    -5.3% |          6.95 to 6.41 |
| fan  | 300,000 |    4 | name-txt |   47.54 |  39.08 |  128.42 |  -15.1% [-21.5, -8.2] |  -69.3% |    -0.4% |          6.92 to 6.50 |
| fan  | 300,000 |   10 | files    |   31.87 |  29.00 |  130.01 |   -1.6% [-17.2, +3.5] |  -77.5% |    +2.7% |          7.27 to 6.84 |
| fan  | 300,000 |   10 | name-txt |   32.08 |  28.82 |  130.64 |  -11.1% [-17.6, -4.8] |  -77.8% |    -0.5% |          7.14 to 6.79 |

The 100,000-file and 300,000-file comparisons used 16 and ten shuffled
batches respectively. `scalerep` independently repeated the 100,000-file
runs without find, and also measured 30,000 files (`fan`) and 4,000
directories of eight files each (`g8`).

At 100,000 files that repeat reduced elapsed time by 21.2% and 13.0% at
three CPUs and 26.0% and 12.7% at four CPUs (`files` and `name-txt`).
At ten CPUs both intervals crossed zero again. The smaller groups showed
the clearest benefit at ten CPUs, saving 16.3% and 16.7% on `g8`. At
30,000 files `files` took 10.1% longer at ten CPUs, with a wide interval
from -3.8% to +30.1%. The data support a gain on busy frontiers and do
not establish a universal speedup.

For the ten-batch controls (`scalectl`), all twelve intervals included zero.
The depth-0 and depth-40 CI fixtures with 100,000 files moved by at most
0.7% at one or three CPUs. The 128 groups of 512 files (`g512`) moved
between -0.6% and +2.3%. The single-CPU deep gap remains a separate question.

The instrumented candidate also made 3,131 directory block reads. It
started a third reader during tracing and recorded 1,574 futex calls.
The vDSO clock still accounted for 19.8% of sampled user cycles. The
evidence for the change comes from the uninstrumented paired times.
There is no claim that the change eliminates waiting.

## Separating causes

- A fixed reduction in readers (`reserve`) saved 16.1% on `files` with
  three CPUs in `screen2`. Widening the queue fourfold saved 11.5%
  there but cost 16.2% for 128 larger directories at ten CPUs.
  Yielding, reusing directory blocks, refilling in bursts under one
  lock and reserving more storage were less consistent.
- `chunks` compared delaying the last reader alone with adding parallel
  directory stats. On `files` at ten CPUs, the former changed elapsed
  time by +0.4% on 1,563 directories and +1.7% on 4,000 smaller ones.
  The combined prototype saved 6.7% and 8.0%. The final version restricts
  the stat shortcut to directory hints and excludes archive members.
- A 64-microsecond threshold gave back the three-CPU gain on `files` in
  `screen5`. At 128 microseconds the same prototype saved 18.2%.
  These cutoffs are scheduling heuristics. A long descheduling can also
  restore the last worker.
- A preliminary Apple Silicon trial of reader deferral alone gave mixed
  results. On 100,000 files it saved 11.2% for `files` at three jobs but
  added 4.0% for `name-txt` and 3.7-4.8% at ten jobs. macOS has no matching
  hard affinity cap here. Its job-count experiment is separate and its
  scheduling policy stays unchanged.

## Recovery on slower reads

A separate interposer slept after each nonempty glibc `getdents64` block.
The requested sleep excludes timer granularity and scheduling delays.
Using one fewer reader took 45.6% longer at three CPUs with a 2 ms delay and
128 small directories. The first adaptive version (`fan`) recovered on
that long delay but could miss repeated shorter stalls. With 512 directories
of eight files each and a requested sleep of 1 microsecond it took 42.1%
longer than main. With 25 microseconds it took 23.1% longer (`moderate1`
and `moderate25`). Both rows used three CPUs.

A separate timing probe recorded pending directory waits with growth
disabled. At three CPUs, the warm 64-file groups had a median wait of
19 microseconds and a 99th percentile near 32. With 25 microseconds of
injected sleep the eight-file groups had a median of 92 microseconds.
The final policy counts sustained excess over 32 microseconds. The
following six-batch checks use the same 512 directories.

| Injected delay | CPUs | Main ms | New ms |    vs main (95% CI) |
| -------------: | ---: | ------: | -----: | ------------------: |
|           1 us |    3 |   14.35 |  14.19 | -0.8% [-14.5, -0.4] |
|           1 us |   10 |    5.86 |   6.04 |  +2.7% [-0.1, +4.7] |
|          25 us |    3 |   18.09 |  18.08 |  -0.1% [-1.4, +0.4] |
|          25 us |   10 |    7.17 |   7.14 |  -0.6% [-2.3, +0.6] |
|         250 us |    3 |   58.02 |  58.14 |  +0.2% [-1.1, +0.4] |
|         250 us |   10 |   19.84 |  19.71 |  -1.5% [-3.2, -0.4] |
|       2,000 us |    3 |  361.98 | 361.92 |  -0.0% [-0.1, +0.0] |
|       2,000 us |   10 |  115.16 | 114.99 |  -0.2% [-0.2, -0.0] |

## Reproduction

[Download raw timings, counters and scripts](directory-fanout-20261223.json.gz).
The main archive contains the first adaptive policy (`fanopt` and `fan`,
identical images), short-delay trials, the final `scale` candidate, and
`trace_wait.json` in `diagnostics`. The trace stores shape, injected delay,
CPU count and pending waits in nanoseconds. An [earlier screening archive](directory-fanout-trials-20261223.json.gz)
contains the alternatives in `screen1` through `screen5`, `chunks`, `delay*`
and the Apple Silicon trial. The scripts check rotation balance and
output lengths. The runner verifies the executable hashes after each batch.

Use merged main `482bc878c49ce436118aa1e5dd7c84fddb001559` and this change.
Build `//xff/cli:xff` and `//tools:process_resources_native` with Bazel 9.3.2,
LLVM 23.1.8 and `--config=linux_optimized` (glibc, system allocator,
`-O3`, x86-64-v3, ThinLTO). Extract the archive's `scripts` mapping
into a scratch directory. Put the repository at `src`, copy the two
executables as `base` and `scale` and the resource helper as `launcher`.
For the earlier variants, save the baseline `walk.cc` and `local_fs.cc`
as `orig-walk.cc` and `orig-local_fs.cc` before running `variant.py`
in that disposable tree.

```sh
SEED=372764 python3 measure.py scale100 16 fan:100000 1,2,3,4,10 files,name-txt base scale find
python3 measure.py scale300 10 fan:300000 3,4,10 files,name-txt base scale find
python3 measure.py scalerep 10 fan:30000,fan:100000,g8:32000 3,4,10 files,name-txt base scale
python3 measure.py scalectl 10 g512:65536,broad:100000,deep:100000 1,3 files,name-txt base scale
cc -O2 -shared -fPIC -o delay.so delay.c -ldl
for us in 1 25 250 2000; do
  python3 delayed.py "$us" "scalewait$us" 6 g8:4096 3,10 files base scale
done
python3 stats.py directory-fanout-20261223.json.gz scale100 scale300 scalerep scalectl
```

The host exposed ten Ryzen 9 9950X logical CPUs, Linux 7.0.0-43-generic,
glibc 2.43 and GNU find 4.10.0. The driver pins itself before launch and
checks its CPU set after every invocation. Children and the output reader
inherit the same limits, including GNU find. Masks start at CPU 4 for
one to four CPUs and use 0-9 for ten. xff also receives the matching
`--jobs`. Each fresh process reads warm tmpfs, with a discarded warm-up
rotation per case and batch. Each binary then runs once per position.
The harness requires successful exit, empty stderr, a complete multiset
match to the fixture oracle and byte-identical xff output in order.
These measurements cover one machine with warm caches. The synthetic delay
does not model every storage system. The viewer history remains unchanged.
