# Single-worker tree comparisons

With **one CPU and one job**, #1201 reduced elapsed time by 4.7% to 9.1% on
the five trees containing many small files. With **four CPUs and four jobs**,
three of those trees showed a clear improvement and two were inconclusive.
The large-file case was inconclusive at both CPU counts.

## Why enforcing one job can increase elapsed time

Previously, `-j1` started the left walk on another thread while the caller
walked the right tree. Both threads could run simultaneously whenever a second
CPU was available. The fix runs both walks in sequence on the caller at one job.
It changes how xff schedules work. It leaves the process CPU affinity alone.

A diagnostic run on the same 96,000-directory tree gave both versions the
same four-CPU mask and requested `-j1` from both. Main used **1.96 CPUs** and
finished in **386 ms**. The revision used **1.00 CPU** and took **707 ms**.
This is the expected cost of enforcing one job when main could use two CPUs.
CPU consumption actually fell from 0.75 to 0.71 CPU seconds. CPU utilization
here is the median of (user + system CPU time) divided by elapsed time.

That diagnostic explains the behavior a user may see with `-j1` on a multicore
host. It is excluded from both performance tables. Use `-j2` or higher to allow
the two walks to overlap.

## Matched CPU limits

Both binaries received the same CPU mask, job count, flags and inputs in each
pair. Times are medians in milliseconds. Change is the median of the paired
elapsed-time ratios minus one, so it can differ from the ratio of the two
medians. Negative means faster. Intervals are 95% percentile bootstrap estimates
from 10,000 resamples of the 16 paired changes per row.

### One CPU and `-j1`

| Tree        | Main (ms) | PR (ms) | Change |         Interval |
| :---------- | --------: | ------: | -----: | ---------------: |
| Disjoint    |    106.44 |   97.17 | -9.06% | -9.79% to -8.67% |
| Equal       |    234.87 |  222.77 | -5.17% | -5.51% to -4.65% |
| Sparse      |    277.18 |  262.64 | -5.01% | -5.81% to -4.65% |
| Large       |    744.59 |  707.76 | -4.66% | -4.94% to -4.26% |
| Many equal  |    637.23 |  586.06 | -6.96% | -7.61% to -6.55% |
| Large files |     56.67 |   57.66 | -0.66% | -4.03% to +3.61% |

On the large tree, both versions used 1.00 CPU. Median peak RSS fell from
68.98 MiB to 45.21 MiB. The revised implementation skips the duplicate index
and final sort for strictly increasing paths. It also evaluates caller-only
batches in order without claiming work through an atomic counter.

### Four CPUs and `-j4`

| Tree        | Main (ms) | PR (ms) | Change |          Interval |
| :---------- | --------: | ------: | -----: | ----------------: |
| Disjoint    |     37.53 |   34.89 | -5.43% | -10.02% to -3.09% |
| Equal       |    166.15 |  164.13 | -1.43% |  -2.32% to -0.62% |
| Sparse      |    158.21 |  153.21 | -2.42% |  -6.74% to +0.15% |
| Large       |    421.57 |  415.60 | -1.50% |  -5.70% to +2.34% |
| Many equal  |    443.39 |  427.96 | -3.47% |  -4.47% to -2.59% |
| Large files |     20.20 |   20.28 | -1.71% |  -5.25% to +9.89% |

## Reproduction

The [compressed JSON](serial-comparison-20261222.json.gz) includes the driver,
analysis script, output summaries, executable hashes and all measured pairs.
The two Linux x86-64-v3 optimized lean binaries came from
[main after #1204](https://github.com/mboworks/xff/actions/runs/51092080254/job/157774199888)
and [#1201](https://github.com/mboworks/xff/actions/runs/51113910797/job/157846853011).
The checked-out source trees matched `e9f11dfd6f` and `7d01b79de0` respectively.
Both builds used Ubuntu 24.04, LLVM 23.1.8 and the same release configuration.

The Linux host exposed 10 logical CPUs. The driver set and verified affinity
before launching each command. CPU 4 was used alone or together with CPUs
5, 6 and 7. Each pair shared the same warm tmpfs trees, working directory,
isolated home, locale and native resource launcher. The first pair warmed each
case. Subsequent pairs alternated which binary ran first and randomized the
order of the CPU settings. All runs had to succeed with byte-identical output
and empty stderr. No timed samples were dropped.

```sh
xff --no-config --no-pager --color=never --jobs=N --compare=summary l r -type f
```

Each side of Disjoint and Equal has 750 directories of 64 files. Disjoint,
Sparse and Large use different directory names on each side. Sparse and Large
have 36,000 and 96,000 single-file directories respectively. Many equal uses
2,000 directories of 64 files. Each of these files has 1 KiB of data. Large
files uses 16 directories of 16 identical 1 MiB files per side. The results
cover warm, local tree comparisons. They do not establish cold-storage or
network-filesystem performance.
