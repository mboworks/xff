# Should the traversal coordinator read directories?

Keep the existing background readers. On Linux the prototype reduced four-job time
by 4.87% across ordinary cases, yet increased two-job time by 11.42%. The two-job
broad listing took 74% to 87% longer across three batches. With simulated 2 ms reads
the same worker count took almost twice as long. The occasional win does not justify
reserving a reader for the coordinator.

The December 22 trial compared each variant with the same baseline (`78cf3c3b27`).
Linux allowed four CPUs for every job count. The two-job result therefore describes
two requested workers on a four-CPU allocation. It cannot predict performance under
a two-CPU cap. The [later Linux measurements](speculative-directory-reads-20261222.md#linux-recheck-with-one-cpu-per-job)
matched CPU limits to job counts for queued read cancellation, a separate change.

## What changed from #998

The [previous experiments](executor-copy-audit-20261101.md) combined caller participation
with changes to scheduling and matching. This trial applies only caller participation
to the reusable directory request slots in that baseline. It keeps the per-level read-ahead window,
the specialized pools, visit order and existing one-job path.

The caller handles the first uncached eligible directory after the visit allows descent.
Later it can claim the exact required request if that request is still in the queue.
The caller removes the index while holding the dispatch mutex. If a worker has already
dequeued it, the caller waits for that worker. A cold pool starts one fewer background
reader. A previous eager metadata batch that already started the full allowance
disables caller reads.

The focused test blocks a worker on one sibling, prunes it and verifies that the caller
reads the next queued sibling exactly once. Both walker test suites passed on Linux
and macOS. Correctness alone cannot recover the lost overlap. While the caller visits
entries or renders output, its reserved capacity is unavailable for sibling reads.
A future design would need to preserve background capacity during those intervals and
bound simultaneous backend operations. Simply reviving the shared executor would
reintroduce the costs in [the stage worker study](shared-stage-workers-20261107.md).

macOS shows the opposite crossover on the broad listing. Two jobs are 11.03%
faster but four jobs are 9.52% slower. Even a policy keyed to worker count would
give inconsistent results across these hosts. The slow backend makes the lost
concurrency easier to see than short cached commands do.

## Native CLI results

The following percentages are changes relative to `78cf3c3b27`. Negative time means faster.
Repeat runs the same executable again. Copy runs a byte-identical file at a separate path.
RSS is the change in peak child resident memory. Each row gives equal weight to the twelve
ordinary tree and command combinations for that host and worker count.

| Variant | Host  | Jobs |    Time | Repeat |   Copy |    RSS |
| ------- | ----- | ---: | ------: | -----: | -----: | -----: |
| Caller  | Linux |    1 |  +1.30% | -0.20% | +0.69% | -0.76% |
| Caller  | Linux |    2 | +11.42% | -0.10% | +0.66% | -4.83% |
| Caller  | Linux |    4 |  -4.87% | +0.16% | -0.28% | -7.33% |
| Caller  | macOS |    1 |  -0.08% | +0.59% | +0.20% | -0.39% |
| Caller  | macOS |    2 |  -4.44% | -0.68% | -0.68% | -7.19% |
| Caller  | macOS |    4 |  +0.69% | -1.41% | -0.26% | -7.00% |

### Deep tree

The larger stress case uses 48 levels and 491,520 files. Each level continues down `a`
before processing ten sibling directories with 1,024 empty files each. This keeps
speculative siblings alive across recursion levels. Absolute medians and median ratios
are computed separately.

| Variant | Host  | Task | Jobs | Base ms |   Time | Repeat |   Copy | Base MiB | Trial MiB |     RSS |
| ------- | ----- | ---- | ---: | ------: | -----: | -----: | -----: | -------: | --------: | ------: |
| Caller  | Linux | list |    2 |  105.25 | -0.49% | +0.72% | -4.39% |    29.59 |     21.24 | -27.88% |
| Caller  | Linux | stat |    4 |  672.44 | -4.85% | +0.29% | -0.02% |    40.69 |     38.83 |  -4.67% |
| Caller  | macOS | list |    2 |  250.87 | -5.05% | -0.21% | -0.17% |    31.40 |     22.55 | -28.16% |
| Caller  | macOS | stat |    4 | 4471.64 | -1.23% | +0.25% | +0.04% |    44.36 |     42.55 |  -4.07% |

### Selected ordinary cases

The three rightmost columns show the change in elapsed time in each batch. Very short
commands include startup and pipeline costs. See the data below for every case,
including serial controls and adverse observations.

| Variant | Host  | Tree   | Task | Jobs | Base ms |    Time |  Repeat |    Copy |     RSS | Batch 1 | Batch 2 | Batch 3 |
| ------- | ----- | ------ | ---- | ---: | ------: | ------: | ------: | ------: | ------: | ------: | ------: | ------: |
| Caller  | Linux | broad  | list |    2 |   11.23 | +77.70% |  -1.74% |  -0.53% |  +1.93% | +73.71% | +87.10% | +77.70% |
| Caller  | Linux | broad  | list |    4 |    9.58 | -16.25% |  -1.84% |  -5.73% | -12.60% |  -5.81% | -16.96% | -16.25% |
| Caller  | Linux | comb   | stat |    4 |   47.93 |  -4.25% |  +0.05% |  +2.51% |  -2.22% |  +1.17% |  -5.72% |  -4.25% |
| Caller  | Linux | nested | list |    2 |    2.23 | -10.31% |  +0.67% |  -1.50% |  +2.25% | -14.23% |  -3.23% | -10.31% |
| Caller  | Linux | wide   | stop |    2 |    8.66 | +49.35% |  -0.23% |  +3.63% |  -6.58% | +66.54% | +49.35% | +45.78% |
| Caller  | Linux | wide   | stop |    4 |    6.80 |  +2.05% |  -1.55% |  -3.23% |  -5.21% | +13.13% |  -1.73% |  +2.05% |
| Caller  | macOS | broad  | list |    2 |   42.98 | -11.03% |  +1.39% |  +0.60% |  -2.95% |  -1.52% | -11.24% | -11.03% |
| Caller  | macOS | broad  | list |    4 |   44.05 |  +9.52% |  +3.32% |  +2.72% |  -6.35% |  +9.52% | +20.22% |  +1.41% |
| Caller  | macOS | comb   | stat |    4 |  277.62 |  -4.24% | -20.76% | -11.06% |  -2.11% | -16.06% |  -4.24% |  -4.17% |
| Caller  | macOS | nested | list |    2 |   12.79 |  +0.19% |  +1.68% |  +0.22% |  -1.45% |  +0.19% |  -1.74% |  +0.68% |
| Caller  | macOS | wide   | stop |    2 |   35.03 | -11.68% |  -0.44% |  -0.19% | -15.54% | -14.03% | -10.49% | -11.68% |
| Caller  | macOS | wide   | stop |    4 |   31.03 |  -0.13% |  +0.60% |  -0.12% |  -1.07% |  -0.13% |  -1.13% |  +0.02% |

## Delayed filesystem

An in-memory filesystem has 65 child directories with four files each. It sleeps inside
each child read. Uniform uses 2 ms throughout. Skewed uses 40 ms for `d1` and 1 ms
elsewhere. Stop uses 1 ms for `d0` and 12 ms elsewhere, ending at the first file.
The test compares the complete visit and error records with serial traversal and checks
that every observed path is read once. Read counts exclude the root.

Each test executable runs once for warmup and eight times in rotating order. The table
shows medians of the timed traversal including worker shutdown. It excludes process
startup and the serial reference. These delays model blocked readers. They do not measure
a particular physical disk, network protocol or server cache.

| Variant | Host  | Delay   | Jobs | Base ms | Trial ms |    Time | Base reads | Trial reads |
| ------- | ----- | ------- | ---: | ------: | -------: | ------: | ---------: | ----------: |
| Caller  | Linux | Uniform |    2 |   68.55 |   132.76 | +93.67% |         65 |          65 |
| Caller  | Linux | Uniform |    4 |   35.42 |    45.78 | +29.25% |         65 |          65 |
| Caller  | Linux | Skewed  |    2 |   70.20 |   107.52 | +53.16% |         65 |          65 |
| Caller  | Linux | Skewed  |    4 |   53.25 |    57.46 |  +7.89% |         65 |          65 |
| Caller  | Linux | Stop    |    2 |   48.40 |    84.69 | +74.96% |          8 |           8 |
| Caller  | Linux | Stop    |    4 |   48.50 |    60.58 | +24.91% |         16 |          16 |
| Caller  | macOS | Uniform |    2 |   82.12 |   157.61 | +91.92% |         65 |          65 |
| Caller  | macOS | Uniform |    4 |   42.64 |    54.78 | +28.48% |         65 |          65 |
| Caller  | macOS | Skewed  |    2 |   80.09 |   123.58 | +54.31% |         65 |          65 |
| Caller  | macOS | Skewed  |    4 |   60.16 |    64.86 |  +7.82% |         65 |          65 |
| Caller  | macOS | Stop    |    2 |   57.96 |   104.99 | +81.14% |          8 |           8 |
| Caller  | macOS | Stop    |    4 |   58.96 |    74.55 | +26.44% |         16 |          16 |

## Method and reproduction

All three experiments start independently at `78cf3c3b2733cb76537980c39ff9336409c8876d`.
Linux x86-64 used `--config=linux_optimized` on a Ryzen 9 9950X VM with affinity limited
to four available CPUs and fixtures in shared memory. macOS arm64 used
`--config=clang_release` on an M5 Pro with local APFS and normal scheduling.
The tests cover warm trees and the lean `//xff/cli:xff`. They do not qualify cold storage,
archive backends or `xff_full`.

- Broad has 128 directories of 512 files. Nested has eight groups of eight directories
  of 64 files. Comb uses the deep layout with 16 levels and 256 files per sibling.
  Wide has six directories of 8,192 files.
- Each command starts with `xff --sort=tree --jobs=N TREE -type f`. List appends
  `-print`, stat appends `-size 0c -print` and stop appends `-print -quit`.
  Ordinary cases use one, two and four jobs. The deep tree adds two targeted cases.
- Each batch shuffles the 38 cases. For each case all six participants run once for
  warmup and six more times in rotated order so each occupies every position. They
  all run under the basename `xff`. All 4,788 invocations per host had to exit
  successfully with empty stderr and stdout matching a digest derived from the fixture.
- The native resource launcher records child RSS and CPU time. Elapsed time includes
  launching and collecting stdout. Divide each participant's median of six measurements
  by the baseline median in that batch. Take the median ratio across three batches, then
  the geometric mean across cases for the overview. Same-image variation helps
  interpret small differences. The batches share one host per platform.

The [shared evidence archive](directory-reads-20261222.json.gz) contains exact patches,
binary identities, drivers, expected digests, sample order and raw measurements.
`native` and `delayed` supply the tables. Earlier separate trials with different
executable names remain in a [diagnostic archive](directory-diagnostics-20261222.json.gz). Their data stay separate, including an
initial run whose memory accounting could include the Python parent.

To inspect every case, extract `scripts/analyze.py` from the decompressed JSON and
run `python3 analyze.py directory-reads-20261222.json.gz claim`. For a new run,
apply each patch separately to the base, build the CLI in the host configuration
and save the executables. The Linux CLI images were stripped. Place
`//tools:process_resources_native` in the working directory as `launcher` and put
the repository's `tools` directory on `PYTHONPATH`. Run
`python3 stress.py BASE CLAIM CANCEL BOUNDS FIXTURE_PARENT output.json`.

For the delay test, add `scripts/slow.txt` before the first `EagerStats` test in the
base `walk_parallel_test.cc`. Build `//xff/engine:walk_parallel_test` with
`--dynamic_mode=off` for the original walker and each patched `walk.cc`. Save them
as `test-original`, `test-claim`, `test-cancel` and `test-bounds` beside `delayed.py`.
Run `python3 delayed.py` to collect timings and backend counts.
