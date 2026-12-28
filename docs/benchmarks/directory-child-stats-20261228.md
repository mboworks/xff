<!-- SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# On-demand metadata for files in the same directory

Keep the result of a successful metadata lookup on the current visit
and reuse the directory handle for eligible reads. On the two test machines
this reduced elapsed time by 9.22% on Linux and 7.85% on macOS. The change
won 25 additional comparisons against GNU find and kept every previous win.
At 10,000 files and above, xff won all 48 comparisons. At smaller sizes,
GNU find still won 83 of 108.

This result applies to selective metadata reads. A plain file listing can
usually use the type returned by the directory itself.

The test is the viewer's [`metadata-time` workload](../../tools/benchmark_extended.py).
Both `xff_full` and GNU find select regular `.txt` files larger than 128 bytes
and print path, size and modification date. Traversal needs the size only
after the type and name match. A win means less elapsed time than GNU find
for the same tree, file count and worker setting.

| System and files | Cells | Elapsed |       95% interval | CPU time | Peak RSS | Main wins | Proposed wins |
| :--------------- | ----: | ------: | -----------------: | -------: | -------: | --------: | ------------: |
| Linux            |    78 |  -9.22% |  -12.49% to -6.05% |  -10.45% |  -11.87% |     18/78 |         38/78 |
| Linux (10k+)     |    24 | -19.16% | -19.97% to -18.33% |  -19.97% |  -31.06% |     14/24 |         24/24 |
| macOS            |    78 |  -7.85% |  -11.26% to -4.68% |  -10.02% |  -16.17% |     30/78 |         35/78 |
| macOS (10k+)     |    24 | -18.83% | -20.87% to -16.59% |  -20.99% |  -38.27% |     24/24 |         24/24 |

These are local results against [merged main at #1228](https://github.com/mboworks/xff/commit/825cf23c9b852e1df393fee03d0fcc9ea2201d86).
Negative percentages mean less time or memory. Each row gives equal weight to
every cell, including short commands. The intervals describe variation across
the tested tree sizes on these two machines.

## Where the time and memory went

1. **Visit only** keeps the successful metadata in the visit that already owns
   the type hint. Repeated consumers see the same observation. The listing
   keeps errors and type changes so that a file discovered to be a directory
   can still be traversed after later siblings have been processed.
2. **Both** also keeps the enumerating directory open for eligible synchronous
   visits. The lookup passes the direct child name to `fstatat` and requests
   `AT_SYMLINK_NOFOLLOW`. The full traversal path still supplies diagnostics
   and the ordinary length limit. The handle closes before descent.

| System and files | Visit only | Visit RSS | Handle vs visit |    Both | Both RSS |
| :--------------- | ---------: | --------: | --------------: | ------: | -------: |
| Linux All        |     -1.94% |   -12.21% |          -7.43% |  -9.22% |  -11.87% |
| Linux 10k+       |     -4.47% |   -31.17% |         -15.38% | -19.16% |  -31.06% |
| macOS All        |     -0.44% |   -15.25% |          -7.45% |  -7.85% |  -16.17% |
| macOS 10k+       |     -0.90% |   -37.75% |         -18.09% | -18.83% |  -38.27% |

All changes above are relative to main except **Handle vs visit**, which
isolates the extra time saved by retaining the open directory. At 100,000
files the geometric means across the three worker settings were as follows.

| System and tree | Main ms | Visit only ms | Both ms | Find ms | Main MiB | Both MiB |
| :-------------- | ------: | ------------: | ------: | ------: | -------: | -------: |
| Linux deep      |  119.86 |        114.60 |   88.69 |  112.68 |    11.11 |     4.90 |
| Linux broad     |   99.35 |         94.55 |   84.99 |  112.32 |    13.98 |     7.84 |
| macOS deep      |  209.78 |        208.13 |  151.98 |  246.18 |    13.26 |     4.76 |
| macOS broad     |  206.90 |        205.40 |  174.96 |  284.37 |    16.47 |     8.21 |

On Linux, tracing the 1,000-file fixtures showed exactly 500 file lookups
for each program on each tree. Main passed 77-byte paths on the broad
tree and 82 to 310 bytes on the deep tree. The proposed build and GNU find
passed 15-byte names in both cases. The proposal added no `O_PATH` opens.
The deep traversal also passed with a limit of ten open descriptors at all
three CPU settings.

## Sensitivity to size and job count

| System and tree | 10 to 500 | 1k to 5k | 10k to 100k |
| :-------------- | --------: | -------: | ----------: |
| Linux deep      |    -2.21% |  -14.69% |     -24.98% |
| Linux broad     |    -0.30% |   -6.00% |     -12.90% |
| macOS deep      |    -0.97% |   -8.00% |     -22.98% |
| macOS broad     |    -0.12% |   -4.62% |     -14.45% |

| System and jobs | Elapsed |  Run 1 |  Run 2 | All nine | Median | First output | Main wins | Proposed wins |
| :-------------- | ------: | -----: | -----: | -------: | -----: | -----------: | --------: | ------------: |
| Linux 1         |  -9.17% | -9.12% | -9.22% |   -9.20% | -9.17% |       +0.10% |      6/26 |         12/26 |
| Linux 3         |  -9.27% | -9.29% | -9.24% |   -9.02% | -9.06% |       +0.07% |      4/26 |         12/26 |
| Linux 10        |  -9.24% | -9.27% | -9.21% |   -9.04% | -9.18% |       -0.20% |      8/26 |         14/26 |
| macOS 1         |  -7.97% | -7.91% | -8.02% |   -7.53% | -8.55% |       -2.43% |     10/26 |         11/26 |
| macOS 3         |  -8.16% | -8.19% | -8.12% |   -7.56% | -7.92% |       -1.08% |     10/26 |         12/26 |
| macOS 10        |  -7.43% | -7.54% | -7.32% |   -7.14% | -7.46% |       -1.80% |     10/26 |         12/26 |

Run 2 reverses the order within each round. **All nine** and **Median**
replace the viewer's fastest-seven mean with the ordinary mean and median
of all timed samples. First output measures time to the first bytes from the
child. Linux capped both tools at the indicated number of logical CPUs.
On macOS the number controls xff workers, with no hard CPU binding for either
tool. GNU find receives the same command in each Mac group.

## Sparse matches

Directories with few hits are a useful check on the cost of retaining a
handle. The serial walk improved in all 14 cases on each host in both runs.
With three or ten workers, the walker usually receives a prefetched listing
whose handle is already closed. The small differences then go both ways.

| System and parent | Cells | Elapsed |   1 job | 3 jobs | 10 jobs | Faster cells |
| :---------------- | ----: | ------: | ------: | -----: | ------: | -----------: |
| Linux short       |    21 |  -2.37% |  -6.98% | -0.13% |  +0.17% |           12 |
| Linux long        |    21 |  -6.11% | -19.05% | +2.48% |  -0.25% |           12 |
| Linux all         |    42 |  -4.26% | -13.22% | +1.16% |  -0.04% |           24 |
| macOS short       |    21 |  -0.30% |  -1.73% | +1.00% |  -0.14% |           12 |
| macOS long        |    21 |  -2.27% |  -7.58% | +0.88% |  +0.11% |           12 |
| macOS all         |    42 |  -1.29% |  -4.70% | +0.94% |  -0.02% |           24 |

Each of 384 Linux or 256 Mac directories contains 64 empty files. Patterns
select 1, 2, 4, 8, 16, 32 or 64 names per directory before `-size 0c -print0`.
The long parent adds 14 components. Each round shuffles all build and job
combinations, then runs the reverse order. Reported changes use geometric
means of median ratios after ten paired rounds and a warmup pair.
This separate check compares the proposed and main builds of `xff_full`.

A second run changed the random seed, added the visit-only control and
used 14 paired rounds after warmup. The three-worker Mac result was slightly
slower in both runs (+0.94% and +0.55%). On Linux the corresponding change
went from +1.16% to -0.34%. The data support a serial gain on this tree
shape. They give little reason to expect a parallel gain.

| System and parent | Cells | Visit only |   Both | Both, 1 job | 3 jobs | 10 jobs | Faster with both |
| :---------------- | ----: | ---------: | -----: | ----------: | -----: | ------: | ---------------: |
| Linux short       |    21 |     -1.32% | -2.91% |      -7.97% | +0.19% |  -0.74% |               15 |
| Linux long        |    21 |     -1.37% | -6.73% |     -17.86% | -0.86% |  -0.36% |               18 |
| Linux all         |    42 |     -1.34% | -4.84% |     -13.06% | -0.34% |  -0.55% |               33 |
| macOS short       |    21 |     -0.38% | -0.30% |      -2.18% | +0.97% |  +0.35% |               11 |
| macOS long        |    21 |     -0.05% | -2.25% |      -6.88% | +0.14% |  +0.17% |               12 |
| macOS all         |    42 |     -0.22% | -1.28% |      -4.56% | +0.55% |  +0.26% |               23 |

## Scope and correctness

- The optimization applies to coordinator-owned compact listings in
  pre-order with `--sort=none`, `roots` or `dir`. Sibling read-ahead closes
  each handle as usual. No queue of open directories grows with fanout.
- Following child symlinks, asking for birth time or including an action
  that executes a command or mutates files keeps the existing path-based
  lookup. The same fallback supports backends providing only names.
- On each platform 88 cross-checks compared exit status, standard output,
  diagnostics and any output file byte for byte with main. They cover
  sorting, links, traversal limits, early exit, failures and time formats.
- Replacing a symlink to the parent after the first output distinguished
  the two lookup methods. The new build and GNU find saw all 6,000 original
  sizes. Main also saw sizes from the replacement. This test concerns the
  lazy child metadata only. Content reads and descent can still race with
  concurrent changes.

## Reproduction

Build the parent and proposal separately from the same pinned source and
toolchain. Use `bash tools/build_release.sh optimized 0.0.0 OUT` on Linux
and `bash tools/build_release.sh macos 0.0.0 OUT` on the Mac. The Linux
build runs the release PGO training for each revision. Both use ThinLTO.
For the visit-only control, apply the same caching policy to
`VisitMetadata::Load` in `xff/engine/walk.cc` with the original path lookup
and pool. That build checks for complete metadata before the visit cache. The
staged, stripped executable sizes in bytes are below.

| System |  Main xff |   New xff | Main full |  New full |
| :----- | --------: | --------: | --------: | --------: |
| Linux  | 3,886,768 | 3,891,696 | 7,491,680 | 7,496,704 |
| macOS  | 3,441,024 | 3,441,456 | 7,207,072 | 7,223,936 |

- Linux used Clang 23.1.8 on a Ryzen 9 9950X VM with ten logical CPUs,
  tmpfs and the optimized x86-64-v3 glibc release. The measuring worker,
  launcher and children shared the first 1, 3 or 10 CPUs by affinity.
- The Apple M5 Pro used Clang 23.1.5 and the native arm64 release.
  The standard viewer uses BSD find on this host. This extended workload
  uses GNU findutils 4.10.0 on Linux and 4.11.0 on macOS.
- Use both extended shapes and all 13 viewer sizes from 10 through 100,000.
  In each block rotate the three builds, GNU find and all worker settings
  together. Use `LC_ALL=C`, `TZ=UTC`, a temporary `HOME` and empty stdin.
  Run one warmup and nine timed rounds, then rebuild the fixture for
  the reversed pass. Each observation uses a fresh
  [benchmark worker](../../tools/benchmark_compare.py). The timer includes
  launch, traversal and output collection. Validate every complete output
  against the fixture after timing.
- Average the seven fastest observations per participant and run. Use
  those same observations for CPU and peak resident memory. Take geometric
  means across the two runs and then across cells. The 95% intervals use
  10,000 bootstrap draws of file counts within each tree shape, retaining
  all worker settings and both passes together. They do not measure
  variation across machines.

| System | Timed | Warmups | Retries | Swap-ins | Other CPUs, peak |
| :----- | ----: | ------: | ------: | -------: | ---------------: |
| Linux  |  5616 |     624 |       0 |        0 |             0.02 |
| macOS  |  5616 |     624 |       2 |      187 |             2.92 |

The last column estimates other active logical CPUs averaged over the
busiest accepted block. Linux accepted zero swap activity. macOS rejected
swap-outs and allowed up to the larger of 16 or the rounded block duration
in seconds in swapped-in pages. Retries repeated entire blocks.
As a sensitivity check, the 24 Mac cells with zero swap activity in both
passes were 6.48% faster. That subset has a different mix of tree sizes.

### Recorded samples

The compressed JSON Lines files contain a header and one record per
block. The header records tool and binary hashes, sample fields and CPU
settings. Each block records command lines, the actual run order and
output fingerprints. The sparse runs have separate headers with
their own time units. `initial` (Linux) and `base` (Mac) are main, `solo` is
the visit-only change and `held` includes both changes. In each block the
sequence of samples gives the execution order. The `order` array maps each
sample's participant index to the program and worker count.

[linux](directory-child-stats-20261228-linux.jsonl.gz), [macos](directory-child-stats-20261228-macos.jsonl.gz), [sparse](directory-child-stats-20261228-sparse.jsonl.gz), [replay](directory-child-stats-20261228-replay.jsonl.gz)

This example reproduces the overall elapsed change and win counts from
either platform file using only Python's standard library.

```python
import gzip
import json
import sys
from collections import defaultdict
from statistics import geometric_mean, mean

cells = defaultdict(lambda: defaultdict(list))
with gzip.open(sys.argv[1], "rt") as records:
    before, _, after = json.loads(next(records))["labels"]
    for block in map(json.loads, records):
        for i, (label, jobs) in enumerate(block["order"]):
            times = [s[2] for s in block["samples"] if s[0] == i and s[1]]
            assert len(times) == 9
            cells[(*block["key"], jobs)][label].append(mean(sorted(times)[:7]))

results = [{k: geometric_mean(v) for k, v in cell.items()} for cell in cells.values()]
assert len(results) == 78
print(100 * (geometric_mean(r[after] / r[before] for r in results) - 1))
for label in before, after:
    print(label, sum(r[label] < r["find"] for r in results))
```
