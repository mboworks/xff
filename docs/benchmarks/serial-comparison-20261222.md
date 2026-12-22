# Single-worker tree comparisons

**The revision was faster in every Linux case pinned to one CPU. It was
slower in several cases with `-j1` and multiple CPUs available.** CPU affinity
limits where threads can run. The `-j1` flag controls how xff schedules work. The older
code started a second walk even with `-j1`, so it could use two CPUs.

The same Linux tree with 96,000 directories per side shows both effects.
Both rows run `--compare=summary -j1` against the same two binaries. The revised
binary includes both optimizations. Main refers to `5503e206bb1e`, before the
dependency update in #1204.

| CPUs available to the process | Main (ms) | Revised (ms) | Paired change |
| :---------------------------- | --------: | -----------: | ------------: |
| 1 (pinned)                    |     746.2 |        719.8 |         -3.8% |
| 10 (unrestricted)             |     388.5 |        720.6 |        +85.8% |

The revised walk takes about 720 ms in both cases. Main gets faster when the
scheduler can run the two walks concurrently. Use `-j2` or higher to allow
that overlap in the revised version. This change affects tree comparison.
The ordinary search benchmarks keep their existing `-j1` settings and history.

The revised implementation visits both roots on the calling thread at one job.
It avoids hashing and sorting strictly increasing paths. If ordering breaks,
it indexes the prefix before accepting any further entries, preserving the
first occurrence. Caller-only batches compare file pairs in order without
claiming work through an atomic counter.

## Linux with CPU affinity restricted to one logical CPU and `-j1`

Median elapsed times in milliseconds for Linux x86-64 with both versions pinned
to CPU 4. Changes are medians of paired percentages, so they can differ from
the ratio of the two time columns. Negative means faster. Intervals are 95%
percentile bootstrap estimates over 10,000 resamples of the paired changes.

| Tree               |  Main | Revised | Change |        Interval |
| :----------------- | ----: | ------: | -----: | --------------: |
| Disjoint           | 107.6 |    97.1 |  -9.5% | -10.1% to -8.5% |
| Disjoint, unsorted | 106.9 |   101.4 |  -4.8% |  -5.1% to -4.3% |
| Equal              | 240.2 |   228.9 |  -4.7% |  -4.9% to -4.4% |
| Sparse             | 289.0 |   276.5 |  -4.2% |  -4.4% to -3.9% |
| Large              | 746.2 |   719.8 |  -3.8% |  -4.3% to -3.5% |

On the large tree the initial serial change alone took 734.0 ms. The revised
version improved on it in all 12 rounds. Five separate `/usr/bin/time` samples
on that tree gave median peak RSS of 69.9 MiB on main, 51.3 MiB with the
initial serial change and 46.1 MiB with both optimizations.

## Multiple CPUs available with `-j1` or `-j4`

The jobs column is the requested `-j` value. Every row in this section allows
the process to use all CPUs. The Linux machine has 10 logical
CPUs and the Apple Silicon machine has 18. The Mac four-job equal-tree
measurements were particularly noisy. The interval rules out a precise claim
about that case.

| Host  | Tree     | Requested jobs | Main (ms) | Revised (ms) | Change |          Interval |
| :---- | :------- | -------------: | --------: | -----------: | -----: | ----------------: |
| Linux | Disjoint |              1 |      58.2 |         99.2 | +68.9% |  +67.1% to +72.8% |
| Linux | Equal    |              1 |     191.0 |        233.8 | +22.6% |  +21.9% to +23.4% |
| Linux | Sparse   |              1 |     150.6 |        278.6 | +83.8% |  +81.7% to +85.5% |
| Linux | Large    |              1 |     388.5 |        720.6 | +85.8% |  +83.8% to +87.6% |
| Linux | Disjoint |              4 |      24.4 |         21.9 | -10.6% |   -14.6% to -5.8% |
| Linux | Equal    |              4 |     157.0 |        155.4 |  -0.4% |     -1.4% to 0.0% |
| Linux | Sparse   |              4 |     122.0 |        109.9 |  -5.3% |   -16.7% to -0.2% |
| Linux | Large    |              4 |     298.9 |        313.5 |  -0.2% |    -5.0% to +5.5% |
| macOS | Disjoint |              1 |     239.7 |        239.3 |  -1.8% |    -3.8% to +6.0% |
| macOS | Equal    |              1 |    2263.7 |       2181.8 |  +1.4% |    -6.4% to +3.4% |
| macOS | Sparse   |              1 |    1379.7 |       2160.6 | +50.5% |  +46.0% to +64.1% |
| macOS | Disjoint |              4 |     194.4 |        196.0 |  +1.9% |    -0.7% to +3.4% |
| macOS | Equal    |              4 |    2286.3 |       2596.3 |  +2.1% | -11.2% to +123.1% |
| macOS | Sparse   |              4 |    1148.1 |        991.3 |  -3.5% |   -13.7% to +1.3% |

## Method and data

The [compressed JSON](serial-comparison-20261222.json.gz) contains elapsed
seconds, executable hashes, Linux RSS samples, fixture generation and timing
code. Each round launches a fresh lean CLI for each version in balanced random
order. Every run must succeed with identical stdout and empty stderr. One
warmup per binary and case precedes 24 timed rounds on Linux, 12 on macOS
and 12 for the extra large Linux fixture. All timed rounds count. These are
warm filesystem measurements, using tmpfs on Linux and local storage on macOS.

```sh
xff --no-config --no-pager -j1 --compare=summary TREE/l TREE/r -type f
```

- `only` and `equal` use 750 directories of 64 files per side. The disjoint
  case uses different directory names. Equal trees have identical paths and
  contents. `only-u` adds `--sort=none`.
- `sparse` and `large` use 36,000 and 96,000 disjoint directories per side
  with one file each. For `large` substitute `("large", 96000, 1)` in the
  fixture generator. Each file holds 1,024 bytes.
- `main` and `baseline.bin` are built from `5503e206bb1e`. `orig` is the
  serial implementation at `d002b93101`, `ordered` adds deferred indexing,
  and `inline` adds direct caller evaluation. Mac names end in `.bin`.
  `phase4` compares the three Mac serial builds. `finalmac` compares the
  local main and revised builds. The Linux series use `pinned` and `large1`
  for one CPU, `normal` and `largeall` for unrestricted CPUs.
- Linux used `--config=linux_optimized --config=xff_full` and the same cached
  Clang 23.1.4 installation for every build. The Mac used
  `--config=clang_release --config=xff_full` with Clang 23.1.5, stripping
  and signing each binary as for release. The CPU limit and worker count
  are independent. Use `taskset -c 4` on Linux to reproduce the pinned runs.
