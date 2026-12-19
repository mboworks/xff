# macOS release optimization on Apple Silicon

**Keep `-O2` for both `xff` and `xff_full`.** On this Apple M5 Pro, neither level
achieved a repeatable 1% speed advantage across the longer workloads. Memory was
close enough for binary size to decide. At `-O2` the stripped executables save
32,176 and 64,832 bytes respectively, and both have smaller machine-code sections.

## Decision

We compared `-O3` against the existing `-O2` release. All percentage changes below
are `100 * (O3 / O2 - 1)`. Negative means `-O3` took less time or used less memory.
Only cases where the slower of the two medians reached 0.5 seconds count toward the
speed decision. We looked for a 1% advantage supported by both runs and their 95%
intervals, then considered peak resident memory and stripped size.

The trees have 120,000 native files per shape. The large-file runs search or hash
96 text files of 8 MiB each. The two populations stay separate so neither file
count nor input bytes determine the weight of the other.

| Run     | Binary | Cases |   Wall | Wall 95% interval | Peak RSS | RSS 95% interval |
| :------ | :----- | ----: | -----: | ----------------: | -------: | ---------------: |
| trees-1 | both   |    16 | +0.01% |  -0.18% to +0.17% |   +0.01% | -0.02% to +0.04% |
| trees-1 | lean   |     8 | -0.08% |  -0.42% to +0.16% |   +0.02% | +0.00% to +0.07% |
| trees-1 | full   |     8 | +0.10% |  -0.10% to +0.31% |   -0.01% | -0.06% to +0.02% |
| trees-2 | both   |    16 | -0.05% |  -0.19% to +0.09% |   +0.01% | -0.02% to +0.04% |
| trees-2 | lean   |     8 | -0.03% |  -0.19% to +0.22% |   +0.01% | -0.01% to +0.06% |
| trees-2 | full   |     8 | -0.06% |  -0.30% to +0.07% |   +0.00% | -0.05% to +0.04% |
| large-1 | both   |     8 | +0.17% |  -0.01% to +0.31% |   +0.08% | +0.03% to +0.29% |
| large-1 | lean   |     4 | -0.17% |  -0.28% to +0.03% |   +0.15% | +0.08% to +0.20% |
| large-1 | full   |     4 | +0.51% |  +0.14% to +0.71% |   +0.01% | -0.05% to +0.45% |
| large-2 | both   |     8 | +0.24% |  +0.08% to +0.38% |   -0.02% | -0.16% to +0.05% |
| large-2 | lean   |     4 | -0.23% |  -0.47% to +0.01% |   -0.01% | -0.08% to +0.12% |
| large-2 | full   |     4 | +0.71% |  +0.51% to +0.88% |   -0.03% | -0.28% to +0.02% |

The largest repeatable difference was in `xff_full` hashing with line counts on
large files. Here `-O3` took 0.93% and 1.64% longer with one requested worker, and
1.14% and 1.42% longer with three. Lean hashing sometimes benefited from `-O3`.
The per-binary results above include regex searches as well. The small aggregate
differences make a separate optimization policy for each binary hard to justify.

## Stripped executables

Mach-O `__TEXT,__text` measures compiled instructions. Total file size also
includes constants, other sections, layout padding and the signature. These sizes
measure code footprint. Source complexity is unchanged.

| Binary | Bytes        |        O2 |        O3 |  Change | Change (%) |
| :----- | :----------- | --------: | --------: | ------: | ---------: |
| lean   | Stripped     | 3,422,144 | 3,454,320 | +32,176 |     +0.94% |
| lean   | Instructions | 2,184,436 | 2,189,116 |  +4,680 |     +0.21% |
| full   | Stripped     | 7,318,976 | 7,383,808 | +64,832 |     +0.89% |
| full   | Instructions | 5,025,600 | 5,080,708 | +55,108 |     +1.10% |

## Per-workload results

Each entry shows the median for each binary across 12 measured invocations in
the first run, plus the relative change for both independent runs. Peak RSS uses
MiB (1,048,576 bytes). `Jobs` is the requested worker count. The actual parallelism
depends on the task. `hash-lines` prints the path, SHA-256 and line count for every
text file. `content-regex` searches text files for an error or warning with a 5xx
status using RE2.

### Native trees at or above 0.5 seconds

| Binary | Task          | Tree  | Jobs |   O2 ms |   O3 ms |  Run 1 |  Run 2 | O2 MiB | O3 MiB |
| :----- | :------------ | :---- | ---: | ------: | ------: | -----: | -----: | -----: | -----: |
| full   | content-regex | broad |    1 | 1284.49 | 1284.14 | -0.03% | -0.17% |  28.66 |  28.61 |
| full   | content-regex | broad |    3 |  624.18 |  624.39 | +0.03% | -0.05% |  29.40 |  29.38 |
| full   | content-regex | deep  |    1 | 1718.38 | 1716.67 | -0.10% | -0.02% |  14.52 |  14.54 |
| full   | content-regex | deep  |    3 | 1143.21 | 1143.67 | +0.04% | -0.11% |  18.87 |  18.84 |
| full   | hash-lines    | broad |    1 | 1508.20 | 1512.69 | +0.30% | +0.32% |  44.60 |  44.58 |
| full   | hash-lines    | broad |    3 | 1492.74 | 1499.92 | +0.48% | -0.20% |  44.61 |  44.59 |
| full   | hash-lines    | deep  |    1 | 1960.63 | 1964.20 | +0.18% | -0.08% |  30.55 |  30.58 |
| full   | hash-lines    | deep  |    3 | 1976.88 | 1974.14 | -0.14% | -0.17% |  30.55 |  30.59 |
| lean   | content-regex | broad |    1 | 1298.92 | 1293.34 | -0.43% | -0.10% |  27.30 |  27.33 |
| lean   | content-regex | broad |    3 |  622.89 |  624.82 | +0.31% | +0.50% |  28.03 |  28.07 |
| lean   | content-regex | deep  |    1 | 1719.45 | 1715.91 | -0.21% | +0.32% |  13.24 |  13.22 |
| lean   | content-regex | deep  |    3 | 1145.67 | 1143.36 | -0.20% | +0.06% |  17.59 |  17.60 |
| lean   | hash-lines    | broad |    1 | 1521.85 | 1514.84 | -0.46% | -0.13% |  43.30 |  43.33 |
| lean   | hash-lines    | broad |    3 | 1501.71 | 1513.06 | +0.76% | +0.34% |  43.31 |  43.34 |
| lean   | hash-lines    | deep  |    1 | 1970.44 | 1960.27 | -0.52% | -0.84% |  29.30 |  29.29 |
| lean   | hash-lines    | deep  |    3 | 1961.95 | 1964.86 | +0.15% | -0.42% |  29.30 |  29.28 |

### Large files

| Binary | Task          | Tree  | Jobs |   O2 ms |   O3 ms |  Run 1 |  Run 2 | O2 MiB | O3 MiB |
| :----- | :------------ | :---- | ---: | ------: | ------: | -----: | -----: | -----: | -----: |
| full   | content-regex | broad |    1 | 1549.94 | 1550.02 | +0.01% | -0.18% |  21.13 |  21.11 |
| full   | content-regex | broad |    3 |  513.56 |  513.51 | -0.01% | -0.02% |  53.47 |  53.53 |
| full   | hash-lines    | broad |    1 | 3140.66 | 3169.78 | +0.93% | +1.64% |  27.17 |  27.15 |
| full   | hash-lines    | broad |    3 | 3128.13 | 3163.70 | +1.14% | +1.42% |  27.17 |  27.20 |
| lean   | content-regex | broad |    1 | 1552.79 | 1550.35 | -0.16% | -0.09% |  20.01 |  20.06 |
| lean   | content-regex | broad |    3 |  512.92 |  513.06 | +0.03% | -0.02% |  54.22 |  54.21 |
| lean   | hash-lines    | broad |    1 | 3122.79 | 3104.90 | -0.57% | -0.57% |  26.12 |  26.16 |
| lean   | hash-lines    | broad |    3 | 3118.07 | 3118.72 | +0.02% | -0.22% |  26.12 |  26.16 |

### Shorter operations

These rows summarize the remaining tree and TAR cases across both shapes and both
worker counts. The times are ranges of case medians from the first run. The relative
changes are geometric means of the case ratios. The full build traversed TARs
containing 300,000 members each.

| Binary | Task          |       O2 ms |       O3 ms |  Run 1 |  Run 2 |
| :----- | :------------ | ----------: | ----------: | -----: | -----: |
| lean   | files-exact   |   33.4-37.3 |   33.4-37.7 | +0.58% | +0.54% |
| lean   | metadata-time | 140.6-202.6 | 141.2-203.3 | +0.37% | +0.13% |
| lean   | name-native   |   38.6-39.2 |   39.0-39.4 | +0.51% | +0.07% |
| full   | files-exact   |   34.2-37.7 |   34.1-37.5 | -0.28% | -0.12% |
| full   | metadata-time | 140.2-203.4 | 141.1-205.2 | +0.38% | +0.56% |
| full   | name-native   |   39.4-40.2 |   39.4-40.0 | -0.22% | +0.06% |
| full   | archive-tar   | 201.0-252.9 | 201.3-250.8 | -0.09% | +0.04% |

Each run also alternated 60 measured invocations per optimization level of each
startup command. The following values are medians of the four run medians.

| Binary | Command     | O2 ms | O3 ms |
| :----- | :---------- | ----: | ----: |
| lean   | `--version` | 7.273 | 7.328 |
| lean   | `--help`    | 8.622 | 8.683 |
| full   | `--version` | 7.708 | 7.710 |
| full   | `--help`    | 9.343 | 9.343 |

## Measurement design

- One Apple M5 Pro with 64 GiB unified memory, macOS 27.3 (26C62) and
  Clang 23.1.5. Both builds used native arm64, libc++, libSystem, the system
  allocator, ThinLTO, no PGO and the normal stripping and signing steps.
  The last optimization flag in the compile action was `-O2` or `-O3`.
- The measured checkout was `821a0209dc`. We rebuilt and smoke-tested all four
  executables on the merged `e61c621255`. The files matched the measured builds
  after excluding only the Mach-O UUID and code signature. The raw data records
  the actual measured SHA-256 values.
- Each run used a fresh, case-sensitive HFS+ RAM disk and a new random seed.
  Power changed from battery to AC during the investigation. We did not log
  the exact switch time. We repeated the tree grid on AC and checked AC
  power again after the large-file runs. There was no
  CPU pinning, frequency control or cold-storage test.
- The [extended fixtures](../../tools/benchmark_extended.py) supply paths,
  timestamps, contents and independent output oracles. The large-file workload
  pads each text file with nonmatching log entries before the normal suffix,
  so even a successful regex search must reach the last line. The hash oracle
  uses Python SHA-256 and newline counts. Every measured run and warmup checked
  the exit status, stderr and the complete multiset of output records.
- Two separately shuffled passes visit each case. Each pass discards one warmup
  per binary, then runs three blocks of two paired rounds, one in each order.
  This gives 12 measured invocations per level and case per run, or 2,496 total
  workload invocations plus 416 warmups across all four runs. Startup samples
  are separate. The native launcher records monotonic wall time including
  output draining, user and system CPU time, first output and peak RSS via `wait4`.
- For each case we divide the `-O3` median by the `-O2` median and take the
  equally weighted geometric mean across cases. For the 95% intervals we resample
  paired two-round blocks within each pass and case 10,000 times, recomputing
  the estimate and taking the 2.5th and 97.5th percentiles. Intervals describe
  repeatability on this fixed grid and machine. Other Macs and real disks
  may give different results.

## Replay the evidence

The compressed JSON Lines files contain the build hashes, fixture identities,
startup data and individual workload samples. Temporary machine paths are replaced
by placeholders. Each run uses the same four binaries.

- [trees-1](macos-optimization-20261219/trees-1.jsonl.gz) uses seed `20261219`.
- [trees-2](macos-optimization-20261219/trees-2.jsonl.gz) uses seed `20261220`.
- [large-1](macos-optimization-20261219/large-1.jsonl.gz) uses seed `20261221`.
- [large-2](macos-optimization-20261219/large-2.jsonl.gz) uses seed `20261222`.

Run the following from the repository root to recompute every aggregate without
running xff. Report ratios use `1.0` for equal performance.

```sh
for run in docs/benchmarks/macos-optimization-20261219/*.jsonl.gz; do
  python3 tools/benchmark_optimization.py --summarize "$run"
done
```

## Repeat on Apple Silicon

Use a clean development checkout. The commands keep the staged binaries and
observations outside the source tree. Each measurement temporarily uses a
4 GiB RAM disk and releases it at the end.

```bash
set -euo pipefail
work="$(mktemp -d)"
bazel build --config=clang_opt //tools:process_resources_native
cp bazel-bin/tools/process_resources_native "$work/launcher"
for level in 2 3; do
  flags=(--config=clang_release --config=xff_full)
  if [[ "$level" = 3 ]]; then
    flags+=(--copt=-O3)
  fi
  bazel build "${flags[@]}" //xff/cli:xff //xff/cli:xff_full
  dist="$work/dist-O$level"
  tools/stage_release_artifacts.sh macos arm64 bazel-bin/xff/cli/xff bazel-bin/xff/cli/xff_full "$dist"
  for binary in xff xff_full; do
    python3 tools/release_smoke.py "$dist/$binary-macos-arm64" --profile=macos --expected-version=0.0.0
  done
  cp "$dist/xff-macos-arm64" "$work/lean-O$level"
  cp "$dist/xff_full-macos-arm64" "$work/full-O$level"
done
for seed in 20261219 20261220 20261221 20261222; do
  options=(--seed="$seed")
  if ((seed >= 20261221)); then
    options+=(--large-files)
  fi
  python3 tools/benchmark_optimization.py --binaries="$work" --launcher="$work/launcher" \
    --output="$work/$seed" "${options[@]}"
  python3 tools/benchmark_optimization.py --summarize "$work/$seed/samples.jsonl.gz"
done
```
