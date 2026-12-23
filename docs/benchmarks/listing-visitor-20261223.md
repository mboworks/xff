# Choosing the listing visitor once per walk

On one Linux CPU the optimized releases listed 100,000 files in
**1.1% less time for `xff` and 0.9% less for `xff_full`** across six
workloads. The portable releases saved 0.6% and 0.7% respectively.
All four 95% intervals excluded zero. With active filters,
portable `xff_full` took 0.4% longer.

The coordinator recognizes simple path listings. It tests
type, name and path predicates and writes each match with `-print` or
`-print0`. It used to check every entry for hidden-name, VCS, ignore
and file type rules even when none were active. Now it selects the
listing callback once when the listing cannot prune and has no
discovery filters. Otherwise the general visitor applies the filters
first. Both use the same matcher and output code.

The distinction matters for `--file-type=cpp`. It can reject a file
without pruning its directory. Removing the discovery guard in a
temporary build made both new type-filter tests fail against the tree
evaluator, including the case where no name should match.

## Isolating the visitor

The parent is the [per-directory sorting change](sorted-names-20261223.md)
at `8bee36d88b`. The table compares the final implementation with that
parent in staged releases. Each row uses one CPU on Linux or one worker
on macOS. Negative percentages mean a saving. CPU time includes user and
system time. RSS is peak child resident memory. Both resource columns
describe the unfiltered cases.

| Profile   | Binary     |         Unfiltered | CPU time | Peak RSS |     Active filters |
| :-------- | :--------- | -----------------: | -------: | -------: | -----------------: |
| optimized | `xff`      | -1.1% [-1.5, -0.8] |    -1.2% |    +0.1% | +0.1% [-0.1, +0.4] |
| optimized | `xff_full` | -0.9% [-1.2, -0.8] |    -1.0% |    +0.2% | -0.1% [-0.4, +0.0] |
| portable  | `xff`      | -0.6% [-0.9, -0.3] |    -0.6% |    -1.4% | +0.1% [-0.3, +0.3] |
| portable  | `xff_full` | -0.7% [-1.0, -0.6] |    -0.8% |    +0.0% | +0.4% [+0.2, +0.5] |
| macOS     | `xff`      | -0.7% [-0.9, -0.4] |    -0.6% |    -0.1% | +0.1% [-0.1, +0.4] |
| macOS     | `xff_full` | -0.7% [-1.5, -0.4] |    -0.6% |    +0.4% | +0.1% [-0.1, +0.5] |

Each of 19 batches rotated three binaries through all positions, using
the same settings for the parent, the initial visitor and the inlined
visitor. The six unfiltered cases use native order with hidden files
included and ignore processing disabled. `files` uses `-type f -print0`
and `name-txt` adds `-name '*.txt'`. Both run on a flat directory,
a tree 40 levels deep and 1,563 sibling directories with up to 64 files
each. The six filtered cases use the flat and deep trees with
`--no-hidden`, `--exclude=*.txt` or a file type selecting `*.txt`.

All 24 Linux medians improved without filters. Eighteen individual
intervals excluded zero. On macOS 11 of 12 improved and six intervals
excluded zero. The exception was `xff_full` in the flat `name-txt`
query (+0.3%).

With filters active, four of the 24 Linux intervals favored the parent,
all on portable builds. On `xff_full`, hiding dotfiles on the deep tree
cost 0.5% and file type selection cost 0.5% on the deep tree and 0.8% on
the flat directory. The flat selection on `xff` cost 1.2%. On macOS one
interval favored the parent, by 0.7% for the full binary on that same
flat selection.

In a separate 53-batch repeat, flat file type selection cost 0.3%
[+0.1, +0.8] on portable `xff` and 0.7% [+0.5, +0.8] on portable
`xff_full`. Excluding `*.txt` saved 0.5% on portable `xff` and cost
0.6% on portable `xff_full`. For the optimized pair all four intervals
included zero.

Cases shuffle within a batch. We drop one warmup rotation and take
each binary's median for the remaining rotations. For grouped results
we take the geometric mean of the paired ratios across the cases in
each batch. Each case has equal weight. Changes report the median
across batches. The pointwise 95% intervals use 10,000 whole-batch
bootstrap samples without adjustment for multiple comparisons.

## Why inline a shared callback

An initial 11-batch comparison screened six ideas. Precomputing a type
mask and borrowing individual names from the directory segments each
saved 0.1%. Indexing the glob tests saved 0.4%. Adding that index to
a dedicated visitor saved 1.0%, while just the visitor saved 1.3%.
A 29-batch check including sibling directories measured a 0.5% saving
for an early test per entry and 0.9% for selecting the visitor once.

The first implementation left inlining of the shared lambda to Clang.
On Linux the two staged optimized releases saved 1.1% each over the
[output batching change](serial-listing-output-20261223.md) and 1.0%
each over the sorting change. All 48 unfiltered medians across both
parents and both profiles improved in 17 batches. Active filters exposed
a cost in that version. In a 53-batch repeat, optimized `xff` took 0.3%
longer to hide dotfiles and 0.3% longer to exclude `*.txt` on the deep
tree. Selecting the file type took 0.8% longer with optimized `xff_full`.

Clang kept a function call from both visitors to the shared lambda.
The following separate `perf stat` measurements show millions of
user instructions per command on the deep tree. `Shared` uses normal
inlining. `Inline` places `[[gnu::always_inline]]` on the lambda.
Each optimized Linux build ran 21 times before packaging, with `cat`
reading its output on the same CPU.

| Query                   | Parent | Shared | Inline | Inline vs parent |
| :---------------------- | -----: | -----: | -----: | ---------------: |
| `files`                 |  71.60 |  64.30 |  63.80 |          -10.90% |
| `name-txt`              |  92.28 |  85.03 |  84.53 |           -8.40% |
| `--no-hidden`           |  70.51 |  72.78 |  70.69 |           +0.26% |
| `--exclude=*.txt`       | 196.83 | 198.08 | 196.93 |           +0.05% |
| `--file-type=sampletxt` | 296.59 | 297.84 | 296.70 |           +0.04% |

The separate function added about 25 instructions per entry that reached
it after filtering. Inlining reduced that cost to about two. It also
removed another five instructions per entry with no filters active.
The optimized executable's text grew by 584 bytes over the parent and
296 bytes over the first implementation. Elapsed time also includes
system calls and output draining, so the change in user instructions
alone cannot predict the difference in elapsed time.

## Deep trees and GNU find

Each of 23 batches used one CPU for four programs. `Output` is the
output batching change at `2b76d4c3ba`. `Sort` is the direct parent.
`New` includes this change. All three use the optimized `xff` release
profile and native directory order. The reference is GNU find 4.10.0.
Elapsed times are medians of batch medians, so ratios of displayed
times can differ from paired changes.

|   Files | Query      | Output ms | Sort ms | New ms | Find ms |   vs sort (95% CI) |      vs find (95% CI) |
| ------: | :--------- | --------: | ------: | -----: | ------: | -----------------: | --------------------: |
|   2,000 | `files`    |      1.31 |    1.34 |   1.31 |    1.21 | -1.8% [-2.5, -0.7] |    +7.1% [+6.2, +8.3] |
|   2,000 | `name-txt` |      1.32 |    1.31 |   1.30 |    1.27 | -0.4% [-2.6, +0.7] |    +2.1% [+0.9, +3.7] |
|   5,000 | `files`    |      1.57 |    1.57 |   1.57 |    1.62 | -1.0% [-2.4, -0.4] |    -3.6% [-5.0, -2.8] |
|   5,000 | `name-txt` |      1.58 |    1.60 |   1.59 |    1.73 | -2.1% [-3.1, -0.9] |   -9.0% [-10.2, -8.5] |
|  10,000 | `files`    |      2.03 |    2.02 |   1.98 |    2.25 | -2.2% [-2.7, -1.1] | -11.4% [-12.2, -11.0] |
|  10,000 | `name-txt` |      2.04 |    2.03 |   1.98 |    2.44 | -1.3% [-2.4, -0.7] | -18.6% [-19.1, -18.3] |
|  32,000 | `files`    |      6.40 |    6.67 |   6.55 |    7.67 | +3.6% [-4.2, +7.8] | -14.0% [-18.4, -12.1] |
|  32,000 | `name-txt` |      5.82 |    5.98 |   5.80 |    7.78 | -0.5% [-4.8, +4.2] | -25.0% [-27.6, -22.2] |
| 100,000 | `files`    |     34.37 |   34.44 |  34.10 |   38.46 | -0.9% [-1.3, -0.7] | -11.3% [-11.5, -11.2] |
| 100,000 | `name-txt` |     33.62 |   33.53 |  33.29 |   38.98 | -1.0% [-1.2, -0.8] | -14.6% [-15.1, -14.5] |

At 2,000 files the first bytes from `xff` arrived 0.15 ms later than
find for `files` and 0.13 ms later for `name-txt`. The differences at
completion were 0.085 ms and 0.026 ms. At 5,000 files `xff` still
started writing later but finished both queries first. This crossover
depends on startup time, filesystem and hardware.

At 100,000 files the changes since `Output` saved 0.8% on `files`
and 1.2% on `name-txt`. Against find, `xff` saved 4.34 ms and 5.73 ms
respectively and used 5.56 MiB of peak RSS for both queries. Find
used 3.46 MiB and 3.48 MiB. The time differences use the median
within-batch difference.

At 32,000 files the `files` comparison with `Sort` varied widely. In
73 new batches with just those two builds, the change was -1.4%
[-3.1, +0.6] on `files` and -1.8% [-2.9, -0.7] on `name-txt`.
The equivalent portable repeat gave -0.2% [-2.7, +1.8] and -0.8%
[-1.7, +0.1]. Neither series establishes a slowdown at that size.

A separate series used the portable `xff` profile with the same
three source revisions and GNU find. At 2,000 files the first bytes
arrived 0.06 ms and 0.09 ms earlier than find and the two queries
finished 2.4% and 5.6% sooner. At 100,000 files they took 37.12 ms
and 36.05 ms, saving 0.9% each over `Sort` and 2.7% and 6.5% over
find. Both portable queries used 7.00 MiB of peak RSS. The portable
`files` interval against find at 32,000 files included zero.

## Parallel and sorted listings

The following checks compare each final Linux binary with its direct
parent in 15 batches. Each uses the same six unfiltered cases as the
one-CPU comparison, in native order or with `--sort=dir`. Native order
also includes the two queries on 4,000 directories with eight files each.

| Linux     | Binary     | Order   |                 1 CPU |                3 CPUs |               10 CPUs |
| :-------- | :--------- | :------ | --------------------: | --------------------: | --------------------: |
| optimized | `xff`      | native  | -1.22% [-1.44, -0.98] | -0.44% [-1.58, +0.33] | -1.63% [-2.67, +1.23] |
| optimized | `xff`      | by name | -0.94% [-1.11, -0.75] | -0.27% [-0.72, +0.32] | -1.32% [-4.27, -0.29] |
| optimized | `xff_full` | native  | -0.90% [-1.76, -0.13] | -1.02% [-1.64, +0.25] | -2.03% [-2.73, -0.84] |
| optimized | `xff_full` | by name | -0.90% [-1.13, -0.79] | -0.33% [-1.28, -0.09] | -2.19% [-3.00, -0.01] |
| portable  | `xff`      | native  | -0.43% [-1.09, -0.29] | -0.98% [-2.98, +0.10] | -1.27% [-2.39, -0.14] |
| portable  | `xff`      | by name | -0.79% [-1.05, -0.64] | -1.15% [-1.68, +0.04] | -1.60% [-2.56, +0.10] |
| portable  | `xff_full` | native  | -0.55% [-0.90, -0.02] | -0.70% [-1.30, -0.33] | -0.01% [-1.56, +0.92] |
| portable  | `xff_full` | by name | -0.61% [-0.65, -0.31] | -0.30% [-0.56, +0.06] | -1.94% [-4.58, -0.95] |

In native order, 80 of 96 medians improved and 29 intervals favored
the change. With sorted output, 65 of 72 medians improved and 31
intervals favored the change. One interval favored the parent.
Portable `xff_full` with three CPUs took 0.7% longer for `files`
in the 1,563-directory tree with sorted output.

In a 53-batch repeat, that sorted case took 0.6% longer [-0.2, +1.1].
Grouped with `name-txt`, the two queries cost 0.44% [+0.01, +0.89].
The largest native-order differences favoring the parent were on
portable builds with ten CPUs. In the tree with eight files per
directory, `files` on `xff` went from +4.3% to -0.5% and `name-txt` on
`xff_full` from +3.0% to -0.2%. Both repeat intervals included zero.
On the 1,563-directory tree, native `files` on `xff_full` went from
+1.7% to -5.0% [-7.4, -0.3].

With the default sort, case, hidden-file and ignore settings, all
16 one-CPU medians improved. Twelve intervals excluded zero. The two
optimized builds saved 0.9% and 0.5% across the flat and deep trees.
The portable builds saved 0.7% and 0.4%, with the last interval
including zero. Explicit `-print` improved seven of eight medians.
Implicit printing still uses the general evaluator and improved four
of eight. No newline interval favored the parent.

On Apple Silicon, 27 of 36 native and 26 of 36 sorted medians improved
in 13 batches at one, three and ten workers. Only 11 intervals favored
the change. One favored the parent. The sorted deep `files` case with
three workers cost 1.1% on `xff`. In a 53-batch repeat it saved 0.2%.
Two other deep results with ten workers also moved closer to zero.
Native `files` went from +4.9% to +0.2% and the sorted listing from
+1.8% to less than 0.1% difference. The same repeat for file type
selection in the flat directory with `xff_full` gave +0.02% [-0.79, +0.29].

## Validation and reproduction

Linux used a Ryzen 9 9950X host, warm tmpfs, LLVM 23.1.8 and glibc 2.43.
Both Linux profiles use `-O3` and ThinLTO. The optimized profile uses
x86-64-v3, glibc and system allocation. The portable profile uses
x86-64-v2, static musl and mimalloc. The harness sets and verifies
affinity on CPU 4, CPUs 4-6 or CPUs 0-9. The reader, launcher, program
and workers share the limit, including when measuring find. Timings
include startup and draining the pipe. Apple Silicon used warm APFS
and matched worker counts only. Cold or remote storage may behave
differently.

Each timed run checks the exit code, empty stderr, all expected paths
including their multiplicity, and byte-for-byte order across xff versions.
Another 156 queries cover active and inactive filters, case, path
predicates and record boundaries, with independent expected lists for
78 NUL-delimited cases. A further 198 Linux and 126 macOS commands
cover ordering, errors, pruning and early termination. Outputs and
status matched within each profile.

- [Prototypes, source patches and diagnostic counts](listing-visitor-20261223.json.gz)
- [First implementation on both parents](listing-visitor-releases-20261223.json.gz)
- [First implementation with parallel and sorted listings](listing-visitor-controls-20261223.json.gz)
- [First implementation with filters, newline output and short directories](listing-visitor-filters-20261223.json.gz)
- [All three releases per profile with active and inactive filters](listing-visitor-inlining-20261223.json.gz)
- [Final parallel and sorted Linux checks](listing-visitor-final-linux-20261223.json.gz)
- [Final deep, default, newline and macOS checks](listing-visitor-final-checks-20261223.json.gz)

The downloads contain 95,646 timed runs, 38,688 warmup runs,
seeds, binary hashes, masks and scripts. The first four include
experiments that preceded the final inlining change. The last three
measure the final release builds.
Extract the `scripts` objects alongside the downloads. Use
`summary.py` to reproduce the grouped results and `stats.py` for
absolute times and RSS. In the three-version comparison, the second
pair compares the final version to the sorting parent.

```sh
python3 summary.py listing-visitor-inlining-20261223.json.gz optimizedinlinepairxff
python3 summary.py listing-visitor-final-checks-20261223.json.gz optimizedideepxff
python3 stats.py listing-visitor-final-checks-20261223.json.gz optimizedideepxff
python3 visitperf.py listing-visitor-20261223.json.gz
```

To repeat the measurements, put a disposable checkout under `src`.
Build `//tools:process_resources_native` and copy it alongside `src` as
`launcher`. Build `//xff/cli:xff` and `//xff/cli:xff_full` with
`--config=xff_full` plus `--config=linux_optimized`, `--config=linux_portable`
or `--config=clang_release` for macOS. Use `tools/stage_release_artifacts.sh`
and `tools/release_smoke.py`. Copy each binary alongside `src` with the
name recorded in `samples`. The harness runs each under the name `xff`
so the executable name cannot change its behavior.

`sync11` and `sortready` are the output and sorting parents respectively.
Apply `visitor.diff` to each clean parent for `visitquick` and `sortvisit`.
Apply `inline.diff` to a clean sorting parent for `inline`. From this
staging directory with GNU find at `/usr/bin/find`, use the following
commands for the final Linux comparisons.

```sh
bash inlinepair.sh optimized portable
bash inlinecontrols.sh optimizedxff portablexff_full optimizedxff_full portablexff
bash inlinerepeat.sh
bash inlineextras.sh
```

On macOS run `bash inlinepair.sh mac`,
`bash inlinecontrols.sh macxff macxff_full` and
`bash inlinemacextras.sh`.

For the unstaged trials, build `//xff/cli:xff` with
`--config=linux_optimized` at the output parent `2b76d4c3ba`.
Save it as `outbudget`. Run `python3 engineplans.py init`
alongside `src`. Use `engineplans.py` with `type`, `plan`, `early`,
`visitor` and `planvisitor` in turn, building each binary with the
`engine` prefix. Restore with `plain` before `python3 borrow.py borrow`
for `engineborrow`. Copy the corresponding Bazel outputs for `visitquick`,
`sortready`, `sortvisit` and `visitinline` (the `inline.diff` variant) into
the same directory. Run `bash visittrials.sh`, `bash inlinecompare.sh`
and `bash inlinecounts.sh`.
