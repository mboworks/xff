# Borrowed evaluator callbacks, December 20, 2026

A three-worker listing of 100,000 files took about 1% less time on Linux and 0.7% less
on macOS in the repeat with swapped executable paths. Linux also retired about 53 fewer
userspace instructions per file. The improvement is small and varies by tree shape.
The first Linux run showed a slowdown at 100 files that two repeats did not reproduce.

## What changed

Every serial visit and deferred replay constructs an `EvalContext`. Even a plain
`-type f -print0` listing prepared three owning function wrappers for file output,
aligned listing rows and interactive confirmation. The run driver already owns all
three callables. It now passes optional `absl::FunctionRef` values, as it does for
native case resolution. An absent sink retains its previous behavior. In particular,
a missing confirmation callback declines execution.

The targets must outlive the context. Run-scoped closures cover both the initial walk
and deferred replay. The evaluator test now names its prompt callback so that it also
lives through the call. This change removes wrapper construction and destruction work.
The old wrappers could hold these targets inline and the experiment does not establish a
heap allocation saving.

## Production measurements

Both hosts built baseline `bca15554d53404fa6a0322cb115df4f8b2896cdf` and candidate
`b981b02e34ea4e438204050a9d81368ba94c75bb` from clean checkouts. The release scripts
staged and smoke-tested lean and full executables. The timed executable was `xff_full`
on both hosts, using the optimized Linux x86-64-v3 profile and native macOS arm64.
The [sample archive](evaluator-callbacks-20261220.json.gz) retains source trees,
binary and link-action hashes, commands, host observations, fixture and cleanup receipts,
driver scripts and individual samples. Local checkout prefixes are replaced by `$WORK`.
The original SQLite files stay separate from published CI history.

The workload is the extended suite's `files-exact` on broad and deep in-memory trees.
Linux used verified tmpfs and pinned each command to the requested number of physical
cores. macOS used a 4 GiB case-sensitive HFS+ RAM disk and worker requests without
affinity. Each command sent NUL-delimited paths through a drained pipe. After timing,
the harness checked status, stderr, byte accounting and the full multiset of records
against the fixture oracle. All 7,656 invocations including warmups and instruction
diagnostics passed, covering 225,560,400 output records.

### Three-worker elapsed time

Negative changes mean less elapsed time than the baseline. Each number is a geometric
mean of within-round ratios with equal weight for broad and deep trees. Intervals are
95% percentile bootstraps over rounds within each shape and path assignment. They
describe repeatability within these sessions and exclude uncertainty between hosts.

| Platform |   Files | First run | Swapped paths |  Repeat interval |
| -------- | ------: | --------: | ------------: | ---------------: |
| Linux    |     100 |    +3.42% |        -0.48% | -1.77% to +0.62% |
| Linux    |  10,000 |    +0.76% |        -1.15% | -2.15% to -0.09% |
| Linux    | 100,000 |    -1.43% |        -0.98% | -1.82% to -0.02% |
| macOS    |     100 |    +0.19% |        -0.34% | -0.85% to +0.16% |
| macOS    |  10,000 |    -0.19% |        -0.54% | -1.20% to +0.07% |
| macOS    | 100,000 |    -0.80% |        -0.74% | -1.03% to -0.48% |

The initial screen included 1, 3 and 10 workers. Each cell had one warmup round
followed by all 24 orders of four participants, using the baseline twice, the candidate
and GNU find. Candidate time was divided by the geometric mean of the two baseline
observations in the same round. At 100,000 files with three workers the candidate took
7.50% longer than GNU find on Linux and 4.29% less time on macOS across shapes.
The macOS aggregate hides a loss on deep trees, where XFF took 13.91% longer.
These comparisons use GNU find on both hosts. The macOS core CI suite uses the system
find and a different fixture setup.

The repeat used two verified copies of each executable under four equal-length paths.
After 24 rounds per cell, the binaries exchanged paths and ran another 24 rounds
with one fresh warmup per cell. Within each round the geometric means of the two
copies per build form the ratio. For Linux at 100,000 files the broad estimate was
-1.48% and the deep estimate was -0.48%. The second deep assignment alone was
+1.47% with an interval crossing zero. The Linux pooled interval barely excludes
zero. A separate Linux 100-file check with 96 rounds per assignment measured -0.34%
(-0.77% to +0.09%). The cause of the first small-case slowdown remains unknown.

### Instruction check and limits

A separate Linux run used `perf stat -e instructions:u` with the same three-core
allocation, one warmup and 12 measured rounds per cell. At 100,000 files, the
ratio of median retired instruction counts fell by 2.87% on broad trees and 2.82%
on deep trees. At 100 files the reductions were 0.35% and 0.41%. The instruction
counts support a reduction in userspace work. They cannot predict kernel cost,
process startup time or wall-clock changes on other machines.

Only the full CLI listing was timed. No speedup is claimed for other actions,
the lean executable, ARM64 Linux or the portable Linux build. The original four
engine suites for evaluation, expression programs, running commands and walking
passed in release and AddressSanitizer builds on both hosts.
