# Intro

All contributions are generally welcome as long as they fit in with the concepts and goals of this repository and as long as the [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) is being respected.

# Code Rules

All code must adhere to the [RULES.md](RULES.md) and mostly follows the [Google style](https://google.github.io/styleguide/). Where it diverges, clang-tidy rules are in effect as much as possible.

## Coverage

The production coverage job derives its ratings, HTML colours, and CI gates from
[`coverage_policy.json`](coverage_policy.json). See [`docs/coverage.md`](docs/coverage.md) before
changing thresholds or adding a category override; weakened overrides require a documented reason.

# Run pre-commit

All changes will be verified by the pre-commit rules. In order to check these before committing changes install the tool:

```sh
pre-commit install --hook-type pre-commit --hook-type pre-push
```

Once installed the verification can be triggered for all files as follows:

```sh
pre-commit run -a
```

Without the `-a` only the modified and staged files will be checked.

## Python tooling and test ownership

Use Aspect `py_library`, `py_binary`, and `py_test` from
`@aspect_rules_py//py:defs.bzl`. `MODULE.bazel` pins the rules and selects the standalone
Python 3.13 toolchain supplied by `rules_python`; Bazel execution does not use ambient `python3`.
Declare imported modules as dependencies and non-Python inputs as runfiles, with narrow visibility.
A filegroup describes data, not an executable Python program.

Run all tooling suites with `bazel test //tools:python_tests`; they also run under `bazel test //...`.
The benchmark integration is `//xff/engine:read_benchmark_test`. Run the measurement commands with
`bazel run //tools:measure_resources -- -- COMMAND...` or
`bazel run //tools:benchmark_resources -- XFF --output=REPORT.json`.
The benchmark driver declares its measurement executable and a small native pipeline launcher.
Each measurement uses a fresh process, and the native launcher accounts for individual commands
after leaving Python's address space. RSS remains a kernel high-water mark with the native
pre-exec footprint included; pipeline peak sums are not simultaneous peaks. Accounting methods
are recorded separately so they cannot share incompatible timing baselines. Direct script
invocation remains available with a prebuilt `--resource-launcher`; see
[native process accounting](docs/benchmark-comparisons.md#native-process-accounting).

Pre-commit owns changed-file formatting and policy checks, plus fast, narrowly triggered checker
self-tests. Its Python hooks use the managed Python 3.13 environment. Process-measurement and fuzz
scheduler suites belong to Bazel, so commits do not run those suites or start recursive Bazel builds.
The release-prep check takes the first `setup-bazel` release version in `.github/workflows/main.yml`
as the intended pin and requires every workflow occurrence to match it exactly. Update the workflow
references together when upgrading the action; the check has no separate version literal to update.
Main and release coverage CI run these suites through their existing Bazel test/coverage commands,
without additional direct unit-test invocations. The Pages workflow is a compatibility exception:
it checks out historical release tags and tests that tag's site builder directly, since older tags
need not provide Bazel Python targets.

`bazel run //tools:repository_tooling_test` is the repository-wide integration check. It uses
`BUILD_WORKSPACE_DIRECTORY` to inspect every BUILD file, the extra-module registry, and test ownership
in the live checkout. Main and release CI run it explicitly. It is a `py_binary` using the same
hermetic interpreter, not a sandboxed or cached `py_test`; its assertions execute on every run.
No list of exported BUILD files or source snapshots needs maintenance. For direct script execution,
supply `--workspace=PATH` explicitly. Fixture-based unit suites remain under `bazel test`.
The coverage-index suite also executes the trusted eligibility shell with local API fixtures and
requires host jq.
The coverage-index and release-site suites require host Git; release-note tests require Bash and sed.
Their Bazel targets carry `requires-host-tools`, and the supported Linux/macOS CI images provide them.
No tests contact GitHub or recursively invoke Bazel; the separate site integration step does use GitHub.

## Compiler and sanitizer versions

`toolchains_llvm` supplies its own pinned Darwin configuration for macOS and uses
the current `rules_cc` Unix configuration on Linux. The root module no longer needs
to patch `rules_cc` to restore Darwin support.

`--config=clang` selects the newest stable LLVM 23 release available for the host from the pinned
`toolchains_llvm` catalogue (`latest:major==23`). Updating that module can adopt LLVM 23 fixes
without a separate compiler-version edit; LLVM 24 requires an explicit selector change. The
`msan` feature selects LLVM 22.1.8 and its matching
instrumented libc++ on Linux x86-64, independently of config flag order. ASan, TSan, coverage,
fuzzing, releases, build tools, and clang-tidy use LLVM 23. The existing `--config=lto` selection
continues to use native Apple ld on macOS and bundled LLD on Linux.

The official LLVM 22.1.8 LLD executable requires `libxml2.so.2`. The MSan CI job uses
Ubuntu 24.04 and explicitly installs `libxml2`; Ubuntu 26.04 only packages `libxml2.so.16`,
which cannot satisfy that dependency. Ordinary LLVM 23 builds and the other sanitizer jobs
continue on `ubuntu-latest`. Moving MSan to that host requires a compatible compiler/runtime
distribution; keep its compiler and instrumented libc++ versions matched.

The hosted MSan job overrides full `-g` with `-gline-tables-only`: a cold build can otherwise
fill the runner disk with executable and disk-cache copies of debug information. Sanitizer
instrumentation and function/file/line reports remain enabled; inspecting local variables in a
debugger requires the full debug information retained by the ordinary local `--config=msan`.
See [Clang debug information](https://clang.llvm.org/docs/UsersManual.html#controlling-debug-information).

Sanitizer instrumentation can slow down exhaustive tests. With `--config=asan`,
`--config=tsan`, or `--config=msan`, `bazel test` triples the default timeout for each
category to 180 seconds for `short`, 900 for `moderate`, 2,700 for `long`, and 10,800 for
`eternal`. Ordinary runs keep Bazel's defaults. To override the timeout for a single
run, put `--test_timeout` after the sanitizer flag, as in
`bazel test //xff/fuzzy:fuzzy_test --config=clang --config=asan --test_timeout=60`.

Pre-commit and `tools/clang_format.sh` run clang-format from the same selected LLVM 23 distribution.
The first run fetches that distribution if needed; it does not compile XFF. CI runs clang-tidy
across the complete indexed source set when the compiler or lint policy changes; ordinary source
changes keep the affected-file scope.

## Linux FUSE runtimes

The FUSE extra loads either `libfuse3.so.4` (Ubuntu 26.04) or `libfuse3.so.3` (Ubuntu 24.04)
at runtime. Install `fuse3`; its package dependency selects the matching runtime library without
pinning a distribution-specific library package name. Both SONAMEs expose the FUSE3 API subset
used by xff, including the four-argument `fuse_session_new` compatibility entry point. No libfuse
headers or libraries are included in the build.

Linux CI runs the real mount tests on Ubuntu 24.04 and `ubuntu-latest`, with
`--config=xff_fuse_tests_required` so missing libraries or failed mounts fail the job. Hosts without
a usable FUSE runtime retain the existing extraction fallback.

## Local clang-tidy scope

The normal commit and push hooks run clang-tidy on their changed C++ files. Changed headers
select the affected translation units. A single coordinator defaults to the detected CPU count minus one
(minimum one), capped by the number of selected files. This leaves one CPU available for other work. Set `CLANG_TIDY_JOBS` to a positive integer to override
that count, or leave it unset (`auto`) to use CPU detection. GitHub CI explicitly supplies its
runner CPU count; there is no fixed two-worker local limit.

Header selection resolves Bazel `include_prefix` spellings through the generated
`_virtual_includes` directories in the compile database. It follows those aliases back to owned
source headers before computing transitive consumers; third-party targets remain excluded.
Refresh the database after changing include mappings so local selection uses the current build.

Diagnostics include XFF core, extras API, extension-module and generated owned headers, including
first-party headers Bazel exposes through `-isystem`: the temporary lint compile database treats
only owned include directories as normal includes, leaving production commands and foreign
system-header/macro suppression unchanged. The runner derives anchored repository and
Bazel alias paths so a checkout named `xff` does not accidentally include unrelated dependency
headers. An external module alias must end at its direct canonical root (`xff_NAME+/`);
nested dependency repositories such as `xff_squashfs++http_archive+libsqsh` remain foreign. Before an enforcing run, a tiny real clang-tidy probe checks relative/absolute include
paths and normal/system-header handling; suppressed owned findings or reported dependency findings
fail before the expensive translation-unit pass. This diagnostic filter does not broaden the
selected translation units. Changes to these lint-policy scripts request the full indexed
translation-unit scope in CI, as toolchain and `.clang-tidy` changes already do.

When Trunk manages Git hooks, its commit and push actions invoke the entire configured pre-commit
suite, including formatting, repository policy and clang-tidy. Invoking only the clang-tidy hook
would omit clang-format and the policy checks because Trunk does not own those checks.
Both Trunk actions explicitly forward `CLANG_TIDY_JOBS`, so a per-command worker override reaches
the coordinator (for example `CLANG_TIDY_JOBS=8 git push`).
The push action combines changed paths from the pushed refs into one invocation. Existing Trunk
formatting and checks remain enabled; do not replace `core.hooksPath` to install competing hooks.

Generate or refresh the compile database with `./compile_commands-update.sh`, including after
adding sources or changing build configuration. Without the database or clang-tidy 22 or newer,
the local hook reports a skip; the dedicated CI job supplies both and enforces the check. A requested
source missing from an existing database fails with a refresh instruction instead of silently
omitting that file.

Expected-source queries fail closed: a Bazel query error is reported with its
package pattern and stops indexing before the database can claim completeness.
A successful headers-only query may be empty. The source collector publishes no
partial expected-source list when any query fails; `//tools:collect_compile_sources_test`
checks both cases without invoking a real build.

Check selected files, including previously committed files that failed CI:

```sh
pre-commit run clang-tidy --files xff_extras_api/mutations_test.cc xff_extras_api/fuse_backend_test.cc
```

A full scan is a separate, explicit invocation (not part of a normal commit or push):

```sh
pre-commit run clang-tidy --all-files --hook-stage manual
```

As with other hooks, `pre-commit run -a` explicitly selects all files. Use `--files` for a focused
verification; omit it to check staged changes.

Generated dependency sources needed during compile-command extraction must be materialized even
when their compiled objects or libraries come from cache. The preparation build requests the
`compile_sources` aspect's output group, which follows configured dependencies and explicitly
requests generated C-family sources and headers, including exec and Starlark-transition copies.
Generators must expose these artifacts through `DefaultInfo` or a source-provider target.
The PCRE2 extra exposes `chartables_source` for materialization and its drift test;
`@xff_pcre2//:chartables_test` compares it byte-for-byte with PCRE2's versioned
`pcre2_chartables.c.dist`. The compile-database preparation builds core, manual lint targets, the
shared extras API, and every extra's wildcard targets in one Bazel invocation, so the generated
source is requested even when the compiled library is cached. Its source-coverage query follows
C++ source providers rather than library dependencies, avoiding downloads from inactive dependency
branches while preserving failures for incomplete queries.

The extractor's internal action query disables `compiler_param_file`, `layering_check`, and
`parse_headers` in target and exec configurations. Bazel's warning that `--features` and
`--host_features` changed reports the resulting analysis-cache reset; it does not by itself mean
compilation was repeated. Normal preparation builds retain both repository header checks.

## CI build caches

Measured cache reuse, scheduling, fuzz throughput, and preparation profiling are documented in
[`docs/ci-performance.md`](docs/ci-performance.md).

Coverage and fuzz jobs start alongside pre-commit and Trunk to reduce total CI wall time.
The final `done` gate still requires every job to pass. This intentionally spends runner time
on those jobs even when an early lint check fails.

Bazel's compiled-output disk cache is separate from its repository download cache.
CI restores the latest main cache for each runner OS, architecture, and build configuration.
Only main writes refreshed generations; PRs and release tags restore without saving. GCC also
uses a compiled-output cache. Release builds share the production configuration's main cache.

GitHub cache entries are immutable. Every main run therefore saves under a new run/attempt key,
with prefix restoration to reuse the previous generation. During migration, existing legacy
compiled-output caches remain a fallback until the first new generation is saved. A GitHub "cache hit" only means the
archive was restored; Bazel's final process statistics show whether build actions actually hit
that cache. Dependency and compiler-option changes can still require rebuilding.

Before upload, CI stops Bazel and evicts the largest disk-cache files until the action-cache and
content-store payload is at most 1,000,000,000 bytes by default. ASan uses 3,000,000,000 bytes and TSan uses
2,600,000,000 bytes; MSan uses 4,000,000,000 bytes and coverage uses 1,500,000,000 bytes
to retain more instrumented outputs. These are uncompressed limits; GitHub
storage usage reflects compressed uploads. Measure those uploads and total repository usage
after main refreshes the caches before increasing other configurations. This is a synchronous upload bound, not an
idle-time garbage-collection setting. Evicted outputs become normal cache misses; this bounded
cache does not promise to retain every object or executable. Size-first eviction favors retaining
many smaller compilation outputs over large linked executables; ties evict older files first.
This is a size heuristic, not action-type classification: large object files can also be evicted.
The weekly deep-fuzz workflow shares the ordinary fuzz cache and main-only refresh policy.
LLVM downloads remain uncached.
Before restoring compiled outputs on GitHub-hosted Linux, CI removes the unused Android,
.NET, and GHC SDK installations at four fixed paths. This leaves extraction space for
both MSan's LLVM 22 and LLVM 23 execution tools, including the compressed downloads.
The cleanup preserves Bazel caches, the workspace, Java/Python/Node tools, macOS, and
self-hosted runners; it does not increase any cache-storage budget.

Cleanup retains ASan/TSan/coverage uploads up to 1,000,000,000 compressed bytes and MSan uploads up to
1,200,000,000 bytes; other entries keep
the existing 700,000,000-byte ceiling. The repository storage limit remains 10 GB.

After each successful main upload, the save action checks the GitHub inventory for that exact
replacement key and its compressed size. Only then does it delete strictly older main generations
for the same OS, architecture, and configuration. Missing, empty, or oversized replacements leave
the previous generations intact; concurrent newer uploads are also preserved. Inventory and
deletion failures leave cleanup to the fallback workflow. Compiler jobs need Actions write
permission for deletion; PRs and tags never invoke the save/retirement action.

The trusted cache-maintenance workflow removes closed-PR and tag-scoped caches first, then
superseded generations per configuration and ref, and oversized entries. It retains the newest
usable generation if a newer upload exceeds the ceiling. Open-PR caches from older workflows are
not removed merely because they belong to a PR; new PR runs do not write such caches.

Main's `done` job reports each measured cache's pre-trim and retained uncompressed sizes,
compressed upload size, and eviction count. It also totals all repository cache entries against
the 10 GB budget, including any overlapping generations still present. Missing uploads or job
measurements are identified rather than reported as zero. Small measurement artifacts expire
after one day and are not part of the cache-storage total.

Locally, use consistent compiler, extras, and linker options when comparing incremental builds.
An analysis-cache reset alone does not mean compilation was repeated. A personal `--disk_cache`
setting can preserve action outputs across configuration switches and checkouts; the CI cache
change does not alter local Bazel settings.

## Parallel fuzz campaigns

`tools/fuzz_targets.py --campaign-seconds=60` discovers every first-party campaign, builds all
launchers together, and prepares Bazel run scripts sequentially. It then executes those scripts
concurrently, avoiding competing Bazel invocations. CI retains 60 seconds per target; weekly/manual
Deep fuzz uses 600 seconds per target with a 7,200-second aggregate budget.
`--max-total-seconds` still limits the sum of all target budgets,
not parallel wall time.

Local concurrency defaults to CPU count minus one. `--jobs=N` selects a maximum; both CPU capacity
and physical RAM further bound it. The driver reserves 2 GiB for the host and 512 MiB of overhead
per worker beyond `--rss-limit-mb` (default 2048 MiB). CI requests the runner CPU count through the
same bounded scheduler. Unknown physical RAM falls back to one worker. The estimate does not
measure other processes' live memory use; lower `--jobs` on a busy machine.

Each campaign has its own output directory, log, corpus, crash artifacts, and result JSON.
`--output-dir=PATH` chooses the parent; otherwise the driver creates and retains a temporary
directory and prints its path. Generated launch scripts establish the runfiles context. On failure,
the scheduler stops queued campaigns and terminates active campaign process groups. A campaign
that exceeds its budget by 60 seconds is terminated as a failure, covering hung launchers or inputs.

The `fuzz-campaigns` CI artifact retains logs and findings for seven days, even after failure.
`summary.json` records workers, campaign wall time, and per-target execution counts and average
executions per second when libFuzzer supplies them. Compare those statistics alongside elapsed time:
CPU or memory contention can reduce mutation throughput even when parallel wall time improves.

## Release-artifact smoke checks

Run `tools/build_release.sh PROFILE 0.0.0` from the repository root to build the lean and
full executables together, stage both distributions under `dist/`, and check each one.
Use `portable` or `optimized` on Linux x86-64, `arm64` on Linux ARM64 and `macos` on Apple Silicon.

- `--config=linux_portable` selects x86-64-v2, static musl, mimalloc and an 8 MiB
  thread stack request. The LLVM feature override pins the
  [musl SDK](https://github.com/holepunchto/musl-sysroot/tree/v0.1.2) by digest.
  Clang compiles against its Linux headers and libc++ and links its static runtime
  libraries with compiler-rt. The static binary cannot load libfuse3. Archive access
  and extraction remain available with `xff_full`.
- `--config=linux_optimized` targets x86-64-v3 with the system allocator. Release and PR
  builds use Ubuntu 24.04. The smoke check rejects glibc requirements above 2.39
  and unexpected dynamic dependencies.
- Both x86-64 profiles use `-O3` and ThinLTO. Clang compiles a separate AVX-512
  loop for counting newlines, a literal search filter and, on static musl, a streamed
  line splitter. Baseline code checks CPU support at runtime, including on static musl
  where ELF indirect functions are unavailable. See the
  [dispatch measurements](docs/benchmarks/avx512-dispatch-20261219.md).
- `--config=linux_arm64_portable` uses the pinned AArch64 musl SDK, an Armv8-A baseline,
  `-O2`, mimalloc, ThinLTO and the same 8 MiB stack and static linking constraints as
  portable x86-64. The [ARM64 measurements](docs/benchmarks/linux-arm64-20261219.md)
  cover both CLI flavors and the allocator's memory cost.
- macOS uses native arm64 `--config=clang_release` with libSystem, `-O2` and ThinLTO.
  In the [Apple Silicon comparison](docs/benchmarks/macos-optimization-20261219.md),
  `-O3` increased both binary sizes without a repeatable 1% speed gain.

Linux CLI links use LLD `-O2` and `--icf=safe` for string-tail merging and safe
identical code folding. The glibc build also packs relative relocations for
the dynamic loader. See the [musl link measurements](docs/benchmarks/musl-link-20261219.md)
for binary size, runtime and peak memory on both architectures.

See the [profile measurements](docs/benchmark-allocators.md#linux-release-profiles)
for the CPU and allocator decisions. The [Linux C++ library and LTO comparison](docs/benchmarks/linux-stdlib-lto-20261226.md)
covers the choice of libc++ and verifies which objects LLD optimizes.

Only the optimized Linux x86-64 release script adds
[profile-guided optimization](docs/benchmarks/linux-release-pgo-20261227.md).
Run it on a native v3-capable machine with Python 3, a writable temporary directory
and permission to set CPU affinity within the current CPU set. Both passes use
ThinLTO. The first builds instrumented versions of both tools. The training driver
creates disposable inputs, checks every command's output and combines execution
counts and first-call order with the pinned LLVM toolchain's `llvm-profdata`.
The second pass builds both release executables with that profile. A temporary
Bazel repository exposes the same file to both CLI links through the
`//xff/cli:startup_profile` label. LLD uses `--bp-startup-sort=function` to
group functions used together during startup. The link sets `--lto-O3` for the
ThinLTO backend and uses `-fsplit-machine-functions` with LLD's
`-z keep-text-section-prefix`.
The smoke check requires the hot, unlikely and split code sections and rejects
leftover profiling counters. LLD's own `-O2` setting stays unchanged.

Each invocation trains from scratch and deletes temporary profiles on exit.
The ordinary `--config=linux_optimized` build remains available as an untrained
baseline. Tests need no training. For the exact staged files and build evidence,
pass a new output directory as the third argument. Its `training.json` lists
the workload counts, compiler tool version and hashes of the trainer, profile
and two instrumented programs.

PR builds, post-merge benchmark builds and tag builds run `tools/release_smoke.py`
against both stripped executables after staging. The [benchmark viewer](docs/benchmark-history.md#what-is-compared)
uses these staged development binaries. Tags use the release version. The disposable corpus checks the exact stamped version,
help, JSONL/CSV/NUL filename round trips, escaped plain/TSV record boundaries, named INI
selection, repeated summary identity,
a literal `total` extension, and all four comparison outcomes. Git checks and applies comparison
patches containing empty-file creation/deletion, binary additions/deletions/updates, and transitions
between empty and binary content. The resulting tree must match the right tree byte for byte;
reverse application must restore the left tree. Git must be available on `PATH`.
No installed executable or
user data is modified. Existing required system/user configuration still applies; run this
release check in a clean CI environment. It complements the full tests rather than replacing them.

To check an already built development binary:

```sh
python3 tools/release_smoke.py PATH_TO_XFF --expected-version=0.0.0
```

Use the tag's numeric version for release binaries. Each invocation has a 30-second timeout,
and a failure prevents artifact publication.
