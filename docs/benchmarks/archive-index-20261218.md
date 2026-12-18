# Compact archive member index, 2026-12-18

At 100,000 members, XFF took 15-18% less time on macOS and 22-23% less time on Linux
to list matching TAR entries. Peak child RSS fell by 30-32%. The comparison measures
the whole command against the previous XFF implementation. It says nothing about
native filesystem traversal, ripgrep, decompression speed or the cost of extracting
member contents.

## Ownership and layout

The archive filesystem owns an MBO arena for paths and link targets. A new member
copies its normalized key once. Synthesized directories borrow prefixes from that
copy, even when a later header supplies explicit metadata for a parent. Neither
the temporary reader records nor movable B-tree nodes own the referenced bytes.
The arena allocates on demand, starting at 4 KiB and doubling up to 256 KiB for
ordinary blocks. The B-tree keeps the same lexicographic order and subtree bounds.
The next key after a directory often starts with its prefix and slash. In that
case it is already the lower bound. Otherwise the original search handles
intervening names such as `dir-other` before `dir/`. Both paths retain the
exclusive upper bound.

A node keeps the member-specific scalar fields, child count and a link target view.
The device is common to the whole archive. Stat and metadata listings reconstruct
the public metadata value, including the archive source and link count. Public
paths, names and symlink results still own their text. The first stored header
wins, including when it replaces an implicit directory. Inode assignment still
consumes duplicate headers in input order.

This layout avoids reserving extra inline string space in every node. The comparison
measures the combined change. It cannot assign a fraction of the improvement to the
arena, compact fields, prefix reuse or B-tree individually.

## Production CLI comparison

| Run     | Elapsed, all 78 | Elapsed, 10k+ | RSS, 10k+ | Elapsed, 100k | RSS, 100k |
| ------- | --------------: | ------------: | --------: | ------------: | --------: |
| Linux A |          -8.50% |       -16.98% |   -20.24% |       -22.79% |   -31.24% |
| Linux B |          -8.19% |       -16.74% |   -20.25% |       -22.51% |   -31.29% |
| Linux C |          -6.76% |       -16.24% |   -23.16% |       -22.23% |   -32.22% |
| macOS A |          -4.04% |       -12.84% |   -23.47% |       -18.39% |   -29.63% |
| macOS B |          -4.04% |       -11.74% |   -23.20% |       -15.47% |   -29.70% |

Each column reports the geometric mean of candidate-to-baseline median ratios
minus one, expressed as a percentage. Negative values mean lower cost. Both tree
shapes and all three worker counts have equal weight at each size. The six 100k
cases are included in the 24 cases at 10k and above.

Every Linux run improved all 24 large cases. The 95% paired bootstrap intervals
from `tools/benchmark_extended_report.py` were entirely below one in all 72
comparisons. These intervals describe within-case variation in geometric ratios.
They do not establish reproducibility across machines.

At three workers and 100,000 members, deep-tree times fell from 90.44 to 68.51 ms
on Linux A, from 90.41 to 67.96 ms on Linux B and from 89.14 to 67.68 ms on Linux C.

macOS A improved 48 of 78 cases by median elapsed time, including 20 of the 24
large cases and all six at 100k. At 100k the paired intervals excluded parity in
five cases. These measurements include substantial concurrent build activity.
The one-minute load average rose from 53 to 68 on an 18-logical-CPU machine.
The 1,000-member broad case with ten workers took 67.82 ms versus 29.95 ms
while median child CPU time rose from 9.12 to 9.71 ms. Treat individual wall
time estimates under this load with caution.

At 10k and above, median child CPU time decreased in every macOS A case. The
geometric mean reduction was 15.18%, reaching 19.37% at 100k. CPU time sums
user and system time for each timed child before taking the median. It omits
time waiting to run and is reported separately from elapsed time.

macOS B repeated the grid with the same binaries as load dropped from 16.5
to 13.3. All 24 large cases had lower median elapsed and CPU times. The
paired elapsed intervals excluded parity in 21 of those cases, including all
six at 100k. At 100k, median child CPU time fell by 16.21% across the six cases.
Below 1,000 members, elapsed time increased 0.10% across 36 cases. The slowest
relative result in that group cost 16.27% more.

### Small archives and resident memory

Below 1,000 members, Linux A and B took 2.88% and 3.10% less time but used 9.64%
and 9.57% more peak RSS. Even `--version`, which never constructs an archive
index, used 904 KiB more RSS at the median. A native listing used 770 KiB more.
Repeating those controls on byte-identical executable copies reduced the differences
to +114 KiB and -68 KiB. Each control used 24 timed pairs after warmup.

Linux C therefore repeats the full command grid with fresh copies, verified with
`cmp` and SHA-256. Below 1,000 members, its wall time changed by -0.34% and RSS by
+0.31%. The cause of the small-run variation is unresolved. No RSS correction has
been applied. The large-archive gains held across all three runs.

### How to reproduce the comparison

- Start from `cc7e209aa8fe58c71b26907d15c766b0a308d833` (#1180). Build
  `//xff/cli:xff_full` with `--config=clang_release --config=xff_full` and the
  system allocator. Save each executable immediately. Change only the archive
  module between builds. The Linux workspace also had the opt-in allocator build
  rules from #1181 with `--config=malloc_system` on both sides. The macOS build
  selected the archive source with `--override_module=xff_archive=...`.
- Run the `archive-tar` task in `tools/benchmark_extended.py` for both broad and
  deep trees, all 13 production counts from 10 to 100,000 and 1, 3 and 10 workers.
  Use the two XFF commands with the same arguments. Compare output with the
  suite's expected records on every invocation, including warmup.
- Use Linux tmpfs with CPU affinity limited to the requested worker count or a
  temporary 4 GiB case-sensitive HFS+ RAM disk on the M5 Pro without pinning.
  Seeds 20261218, 20261219 and 20261220 select Linux A, B and C respectively.
  The Mac uses 20261219 and 20261221. Use Python's `random.Random` to shuffle cases in
  shape, size and worker order, then use the same generator for the schedules.
  Host activity was uncontrolled. Timing includes launcher startup and draining
  output. Peak child RSS includes the pre-exec footprint.
- Use one warmup per executable, then 12 paired rounds per case, shuffling the
  two possible orders in every two-round block. Check executable SHA-256 before
  and after the run. Exclude round zero from all estimates. For each run, group
  each cell's samples by label, take the median of `elapsed_seconds` and
  `peak_child_rss_bytes` separately and divide `index-arena` by `index-base`.

The [raw CLI records](archive-index-20261218.json.gz) include 9,360 timed invocations
and 780 warmups, in execution order within each run, with command arguments,
expected record counts and digests, fixture identities, executable hashes and
launcher details. The comparison uses XFF as both participants and stays separate
from published XFF versus traditional tool history.

## Directory queries and construction

The [earlier map-only trial](archive-btree-historical-decision-20261107.md)
identified slower wide and deep directory queries. The first compact version still
needed three searches per non-root directory. Linux median changes were +0.74%
for wide trees and +1.21% for deep trees. One deep query cost 12.14% more.
Reusing the successor where possible reduced the wide and deep median changes to
-1.69% and -2.80%. Of 88 Linux cases, 66 improved. Some short queries still
cost more, with a worst case of +11.5% across all shapes. The median change
across 28 Linux construction cases was -11.98%.

On macOS 70 of 88 directory cases had lower median elapsed time and 84 had
lower median CPU time. Median changes across cases were -22.64% and -9.31%
respectively. The worst elapsed outlier rose from 7.97 to 17.97 microseconds
for ten deep queries at 10k members. No directory case increased CPU time by
more than 1.4%.

The original macOS construction runs showed +85.46% elapsed and +31.25% CPU
time. The baseline flat 100k run used 43.92 ms of CPU time over 43.95 ms elapsed,
while the candidate used 54.38 ms over 112.58 ms elapsed. To reduce the effect
of changing host load, repeat all 28 cases in randomized case order, placing
the two builds next to each other for each case and alternating which runs first.
In the repeat, 23 of 28 cases finished faster, including all five at 100k.
The median change was -10.00% elapsed and -12.20% CPU time. Flat 10k was
the largest remaining elapsed regression at +22.05%. Keep both observations
because neither run controlled the other processes on the machine.

Run `//tools:archive_directory_benchmark` and `//tools:archive_index_benchmark`
with release settings and `--benchmark_repetitions=5`. Each benchmark validates
the fixture before measurement. Compare median wall times per case, then take
the median percentage change across cases. Linux used CPU 4. The runs measure
each binary separately and are more sensitive to background load than the
interleaved CLI comparison.

The [API measurements and controls](archive-index-queries-20261218.json.gz)
retain wall and CPU samples in microseconds and executable hashes. For the
directory tests, `index-base` is the baseline, `index-arena` is the initial
compact version and `next` includes successor reuse. The construction test
measured the initial compact implementation. Its timed section does not call
the directory listing code changed in the last step. The macOS repeat appears
under `construction-repeat` with the same construction binaries. Linux control
records use `index-next` for the final compact build and report KiB.
