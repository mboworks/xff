# Benchmark history

The [published benchmark history](https://mboworks.github.io/xff/benchmarks/) retains paired
measurements for main merges, attributed to their PRs. This is performance evidence, not a merge gate.
A failed measurement fails its own workflow and publishes no successful result; it does not change
xff's required test checks. The separate cross-tool comparison job in normal PR CI checks correctness
and produces an informational comparison against retained main measurements; see
[comparison fixtures and sampling](benchmark-comparisons.md). No performance threshold is enabled by default.

## What is compared

The informational `Benchmarks` workflow runs automatically only on pushes to main after merge.
It compares the merged commit with its first parent on the same measurement runner.
Manual dispatch can run this comparison on a branch. Those results stay in Actions.
Release tags link to the measured commit. The tag job builds the version-stamped
distributions separately using the same staging script.

Each merged revision stages and smoke-tests four release pairs with
`tools/build_release.sh`. The 3D viewer uses the stripped `xff` for core workloads and
the matching `xff_full` for extended workloads.

- **Linux** continues the existing x86-64 history with the optimized glibc build
  (v3, Ubuntu 24.04, `-O3`). The optimized release script applies
  [profile-guided optimization](benchmarks/linux-release-pgo-20261227.md)
  to both executables, including function ordering based on first calls.
- **Linux portable** has its own `linux_portable` history for static musl
  (v2, mimalloc, `-O3`).
- **Linux ARM64** records `linux-arm64-portable` on native `ubuntu-24.04-arm`
  runners in a separate `linux_arm64` series for both core and extended workloads
  (Armv8-A, mimalloc, `-O2`).
- **macOS** continues the native ARM64 history (libSystem, `-O2`).

Linux uses full LTO with LLD. macOS uses ThinLTO with Apple's linker.
The reports identify the release target and executable SHA-256.
PR benchmark jobs build the optimized Linux and native macOS pairs
alongside the test matrix. They copy the benchmark helpers before switching
Bazel configurations and use the smoke-tested CLI from each pair for previews.
Measurements wait for both the builds and the test matrix to pass.
The separate PR comparison runs both x86-64 Linux full builds together with optimized
as the reference, and measures the macOS full build on Apple Silicon.

The build job retains the pair, its manifest and link evidence for 30 days.
A subsequent run looks up the exact first parent's main-push artifact for that
profile. It verifies the archive digest, source tree, executable hashes and
LTO link record before reuse, including earlier ThinLTO builds. Trained pairs
also record the instrumented binary digests, workload counts, training script and profile digests, the
LLVM tool version and the profile-use compile action. Verification checks the
requested link options against the actual link action, including the profile
filename and startup ordering when requested. A missing or expired
optimized Linux pair is rebuilt with the parent checkout's own release
script. This preserves the untrained baseline across the transition. Other
profiles use the shared script against the parent checkout. A failed integrity
check stops the job. For the first Linux comparison across the earlier
introduction of the release profiles, the parent uses the old generic glibc
configuration. It is labelled `linux-x86_64` and contributes no portable history
point. Older results keep their original build identities.

Five repetitions alternate base/head and head/base. Each repetition uses deterministic broad and
deep fixtures: 2,000 files per root, 1,024 bytes per file, and 40 directory levels in the deep case.
The six workloads are listing, extension summary, hashing, repeated hashing, hashing with line
counts, and directory comparison. One worker is requested from xff to reduce scheduler variability.
Build time is excluded. Full runs restore the existing default build cache without creating an
additional Actions cache generation.

Fixtures are freshly written for each driver invocation. No OS cache flush is performed, and
kernel cache reuse is uncontrolled: these are neither cold-disk measurements nor guaranteed
steady-state measurements. Alternating revision order reduces order bias but cannot remove noisy
neighbors or thermal effects on a hosted runner. Raw reports include commands and output byte
counts; the optional observer runs separately to report logical VFS reads, not storage-device I/O.

## Reading a result

Each workload shows base and head medians, minimum, maximum, sample standard deviation, sample
count, and head/base ratio for elapsed time, first stdout latency, user/system CPU time, peak child
RSS, and stdout bytes. No stdout means latency is unavailable, not zero. A zero baseline has no
ratio. Peak RSS comes from a fresh measurement process for each invocation, so repetitions do not
inherit an earlier maximum. Reported variability is descriptive, not statistical significance.

The versioned contract records fixture/scenario versions, fixture identity, build arguments,
build-setting/toolchain identities, Python/Bazel information, runner class, platform, CPU count,
worker count, repetition policy, and cache treatment. Different build identities omit ratios and
retain the two measured distributions. The identity hashes `.bazelrc`, the LLVM
module configuration and the release target. Trained optimized Linux builds also
include the release script, the CLI build file with its link options, the
trainer and the three modules that generate training commands and fixtures. This excludes paired ratios across the transition and
allows comparisons between revisions using the same recipe even when profile
counts differ. Any edit to those modules changes this identity, including edits
that only affect reporting. Each paired ratio uses a single workflow
run. Cross-tool matrices separately compare compatible cells with retained main
results and label their baseline and sampling policies. Raw observations remain
downloadable as JSON so summaries can be reproduced.

## Publication and retention

The publisher executes trusted main-branch code and treats measurement artifacts as JSON data.
It checks the measured head against the source workflow SHA and derives run identity from GitHub.
It shares the `coverage-pages` writer queue and retained branch with coverage and release
publication, preserving their pages and every incoming measurement. After retention succeeds,
`Deploy retained site` reads and deploys the latest immutable branch snapshot. Only deployment
notifications coalesce; source-artifact ingestion remains serialized without cancellation. A Pages
timeout no longer holds the writer lock. Rendering remains inside the writer queue.

Repeated compaction reuses a retained non-interned JSON archive only when its decompressed bytes
exactly match the expanded input. Changed or damaged archives are rebuilt; packed charts keep
their existing path. This preserves original observation bytes and avoids recompressing unchanged
data. See the [cross-platform qualification](benchmarks/unchanged-site-payloads-20261107.md),
including changed-input costs and the rejected broader chart-reuse experiment.

Local uploads can advance the retained branch while a publisher is rendering it. A rejected push
fetches and rebases onto that update, then performs a full benchmark refresh before retrying, with
at most three push attempts. Newly uploaded measurements remain in the branch and enter the rebuilt
indexes. History rewrites and merge conflicts stop publication; pushes are never forced.

A full publication refresh reconstructs missing comparison baselines for retained main runs from
compatible earlier commits on main's first-parent history. Commit order determines the nearest
eligible baseline; measurement dates only select attempts of that commit. The current commit,
future commits, PR results, incompatible contracts and unrelated history cannot become baselines.
Rendered pages label reconstructed comparisons. Original JSON observations and existing recorded
baselines remain unchanged. Completed Actions job summaries are historical output and are not
rewritten; refreshed comparisons are available on the corresponding published run pages.

The index groups the newest retained result for each PR phase and release. PRs use actual merge
time, newest first, with post-merge before pre-merge within a group. Release rows use the tagged
commit time. Open PRs use measurement creation time. Unassociated main runs are collapsed into
one row. Closed, unmerged PRs are omitted. Each result names its exact baseline; an aggregation
PR's post-merge measurements are not silently attributed to its constituent PRs.

Actions artifacts are kept for 30 days. Ordinary publication retains the latest 100 successful run
records, plus originals referenced by a published CI backfill. Backfill campaigns and their preserved
originals are exempt from ordinary run eviction. Old attempts remain distinguishable by run/attempt
identity but do not become extra index rows. Cleanup removes the oldest records and detail pages;
therefore an old PR or release eventually leaves this bounded history. Replaying the same attempt
is idempotent; changing its measurements is rejected. No generated measurements are committed to
the source branch. Missing, cancelled, or failed runs do not create fabricated measurements.

The workflow can be dispatched manually from its Actions page. Automatic collection and
publication occur after merge only. The separate [CI backfill workflow](benchmark-backfill.md)
rebuilds selected historical commits and measures them with the frozen current comparison driver.
It replaces selected cross-tool comparisons only after whole-campaign validation, preserving
original observations and their paired base/head results. A replay is a new measurement, not a
reconstruction of the machine or elapsed times from the original merge.

## Local measurement and tests

Completed measurement artifacts can be checked without repeating their workloads. Download one
platform's `benchmark-shard-*` artifacts into a directory, then run
`python3 tools/benchmark_shards.py --merge-directory=PATH --output=merged.json`. Discovery accepts
both a single artifact extracted directly into that directory and multiple artifact subdirectories.
Aggregation validates the complete planned shard/task set before writing output; missing or duplicate
shards remain errors. Each release profile selects its own agreeing shards.

Run `tools/build_release.sh PROFILE 0.0.0` in each development checkout and select
the stripped `dist/xff-...` executables. Build `//xff/engine:read_benchmark` and
`//tools:benchmark_resources` with `--config=clang_opt`. Run `//tools:benchmark_history` with the
`measure` arguments shown in `.github/workflows/benchmarks.yml`, using both executables and exact
commit IDs. A development-build smoke check verifies the harness only; do not publish it as an
optimized comparison. Small correctness tests are Bazel-owned and do not run performance workloads
in pre-commit:

```sh
bazel test //tools:benchmark_history_test //tools:measure_resources_test
```

Task-specific comparisons against `find`, `rg`, and `fzf` are collected in the same post-merge job
and retained in the same report. See [comparison contracts and interpretation](benchmark-comparisons.md).

## Initial hosted observations

The [first post-merge run](https://github.com/mboworks/xff/actions/runs/35470455554)
compared `0bcb461dbb08a1d3b14d1d73938a8b905aed81ea` with its first parent
`2bd76d6e682f7ca9c987f364fda485a2eb906d62` on September 19, 2026. The complete
job took 6 minutes 19 seconds: paired builds took 4 minutes 43 seconds and measurement took
68 seconds. All twelve workloads completed five repetitions for each revision. The
[raw report](https://mboworks.github.io/xff/benchmarks/runs/35470455554/1/report.json)
and [rendered comparison](https://mboworks.github.io/xff/benchmarks/runs/35470455554/1/)
were verified after publication. These links are subject to the bounded retention above.

Elapsed-time head/base medians ranged from 0.9941 to 1.0092. Across the twelve workloads,
the median sample-standard-deviation/median ratio was 0.52% for the base and 0.67% for the
head; maxima were 1.21% and 1.08%. This descriptive ratio uses the median denominator and
is not the conventional coefficient of variation. The earlier PR run had a 7.34% maximum
on the base side, demonstrating why one quiet run cannot establish a regression threshold.
No C++ behavior changed in this benchmark-infrastructure PR. These initial observations
validate the collection/publication path and support leaving performance checks advisory;
they are not evidence of a performance improvement.

## Required checks versus informational experiments

Harness correctness tests already run in the normal PR workflow through `bazel test //...`.
Any future required performance check must be integrated into that same PR test workflow,
reusing its build and test execution. It must not introduce a separate required benchmark run.
The post-merge workflow remains informational. Tagging a measured commit does not repeat it.
Historical pre-merge and tag records remain readable, but the current automatic schedule does
not generate new ones.

## Stable release and PR links

Release navigation links to `benchmarks/tag/VERSION/`, matching coverage's numeric version
convention (for example `benchmarks/tag/0.7.0/`). PR links use `benchmarks/pr/NUMBER/`. These
landing pages redirect to retained run/attempt details; they do not copy measurements or start
benchmark jobs. Annotated and lightweight tags resolve to their exact tagged commit. A PR prefers
its exact post-merge measurement and can fall back to its own retained pre-merge result.

A release with no retained measurement for its exact commit gets an explanatory page, not a
redirect to a different commit or a dangling run URL. Retention refreshes these pages when results
expire. The publisher refreshes references after measurements and completed release workflows;
manual `Publish benchmarks` dispatch refreshes existing data without downloading an artifact.
It remains serialized with all other site publishers.
