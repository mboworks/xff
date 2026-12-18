# Comparing CLI allocators

The default is the system allocator. The alternative builds are experiments. The allocator
setting applies to the lean and full CLIs and their test entry points. It is independent of
the optional backends.

Sanitizers take precedence over `--allocator`, regardless of flag order. ASan, LSan,
MSan, TSan, standalone UBSan and combinations such as ASan with UBSan use Bazel's
standard malloc target. This also applies to the fuzz engine's sanitizer setting
and explicit `-fsanitize=...` options passed via `--copt`, `--conlyopt`, `--cxxopt`
or `--linkopt`. The sanitizer runtime can then manage allocation itself.

Use `--allocator=mimalloc` or, on Linux, `--allocator=tcmalloc`. Omit the flag or
use `--allocator=system` for the default. The workspace defines `--allocator` as a
Bazel alias for `--//xff:xff_allocator`. To build the extended CLI with mimalloc, run

```sh
bazel build --config=clang_release --config=xff_full --allocator=mimalloc //xff/cli:xff_full
```

The static mimalloc build on macOS registers its malloc zone. Direct malloc symbol
replacement can hand libc++ an allocation before that zone is registered, aborting during
initialization of the embedded MIME data. The Darwin patch leaves libSystem in charge of
dispatching frees to the owning zone. Linux uses the upstream overrides.

## Run the comparison

Use a clean checkout and a quiet machine with at least ten available cores. The collector
uses a new directory in Linux tmpfs or creates and detaches an owned 4 GiB case-sensitive
HFS+ RAM volume on macOS. Run the Python entry point outside Bazel so it can invoke Bazel
to build each configuration. The viewer exporter uses the benchmark Python environment
with `zstandard` from `tools/benchmark-requirements.txt`.

```sh
work=$(mktemp -d)
bazel build --config=clang_opt //tools:process_resources_native
cp bazel-bin/tools/process_resources_native "$work/launcher"
python3 tools/benchmark_allocator.py --checkout "$PWD" --launcher "$work/launcher" --output "$work/run"
npm --prefix tools/benchmark_web ci --ignore-scripts --no-audit --no-fund
npm --prefix tools/benchmark_web run build
python3 tools/benchmark_allocator_report.py "$work/run/allocator.sqlite" \
  --renderer tools/benchmark_web/dist --output "$work/site"
python3 -m http.server 8000 --bind 127.0.0.1 --directory "$work/site/benchmarks"
```

The collector builds each production `xff_full` with ThinLTO, queries its exact output, freezes
the executable immediately and checks its hash and allocator identity. The run directory
contains the build commands, link actions, hashes, storage receipts and SQLite observations.
Pass multiple machines' completed SQLite files to the exporter for a shared local preview.
It creates a new viewer and a sibling `summary.json`. These experiments stay separate from
the merged history. No historical benchmark needs to be remeasured.

## Read the results

Each candidate competes against the system build of the same revision. All candidates share
one system observation per round. The experiment uses the extended workloads for exact
listing, native name matching, metadata formatting, content regex and TAR traversal. Each
covers broad and deep trees, all 13 sizes from 10 to 100,000 files and 1, 3 and 10 workers.
Every invocation must pass the output oracle. Linux pins the processes to corresponding
physical cores. On macOS worker counts are requests without affinity.

The collector shuffles the 390 cells and warms every binary once per cell. Within each
block it randomizes all permutations of participant order. Twelve measured rounds cover
every ordering equally. Startup uses 60 rounds each for `--version` and `--help`.
Use a fresh output directory and another `--seed` for an independent repetition.

- Select a candidate in Dataset. Positive heights mean less elapsed time than system XFF.
  The initial range is +/- 10%. Use +/- 5% for small differences or Auto to see the tails.
- Heights use the ratio of median wall times including process startup. Hover shows the
  paired geometric time ratio and its 95% bootstrap interval, plus the median peak RSS
  ratio. A ratio below one favors the candidate. Intervals describe within-cell variation
  and have no multiple-comparison correction.
- The summary weights each cell equally. Inspect the 10,000+ file subset separately to
  distinguish throughput from fixed startup costs. Compare the two balanced halves and
  repeat promising results on other machines. Raw samples retain CPU time and peak RSS.
- Before switching defaults, look for a repeatable large-workload speedup of at least 5%,
  peak RSS growth below 5% and less than 0.2 ms added startup time. Check executable size
  and sustained FUSE use separately. This grid measures warm CLI processes with fresh
  address spaces. It does not establish long-running fragmentation or cold-disk behavior.

## Initial measurements on 2026-12-18

Keep the system allocator on both platforms. The [measurement summary](benchmarks/allocators-20261218.json)
records the binary and database SHA-256 values, worker breakdown, task breakdown and two
balanced halves. Each comparison covers 390 cells including 120 at 10,000 files and above.
Positive values in this table mean more time or memory. The chart inverts elapsed time
changes to show speedups above zero.

| Host         | Candidate | Wall time | 10k+ wall time | Peak RSS | Added version startup | Added stripped bytes |
| :----------- | :-------- | --------: | -------------: | -------: | --------------------: | -------------------: |
| Linux x86-64 | mimalloc  |   +13.39% |         +0.30% | +101.17% |              +0.28 ms |               394608 |
| Linux x86-64 | TCMalloc  |   +26.69% |         +6.04% |  +48.39% |              +0.75 ms |               570832 |
| macOS arm64  | mimalloc  |    +1.64% |         +0.65% |  +12.24% |              +0.17 ms |               136096 |

These are single-host results from drogon and the M5 Pro. The initial run used separately
copied production builds from base `cc7e209aa8` with the allocator selection changes under
development. The macOS run included the Darwin zone patch. The collector checked allocator
identity, distinct SHA-256 values and unchanged executable bytes before and after the run.
The clean-checkout build and link-action capture were added afterward. This initial run lacks
that extra provenance and is labeled locally measured. The small large-tree differences
do not establish a reliable speedup. This run did not profile allocation counts, page faults,
cold caches, or sustained FUSE usage.
