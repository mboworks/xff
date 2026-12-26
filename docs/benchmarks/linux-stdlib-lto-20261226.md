# Linux x86-64 standard library and link-time optimization

**Keep libc++ and ThinLTO.** On the optimized x86-64 build, libstdc++ 15 and 16
took 10.9% and 11.5% longer across the million-file cases and used about 23%
more peak memory. Switching to full LTO added 7.7% to the time for hashing and
counting lines on 768 MiB of text. Raising just the ThinLTO backend to O3 saved
0.22% across 270 cases and increased both binary sizes.

We measured [xff at `a54421e060`](https://github.com/mboworks/xff/commit/a54421e060e2537081ee2f0b05b904cc8cba8b04).
Each row compares staged builds of the same xff sources. Percentages are
`100 * (candidate / reference - 1)`. Lower is better. Brackets give paired
95% bootstrap intervals in percent. Subsets overlap.

## libc++ versus libstdc++

The reference uses libc++ 23.1.8. The alternatives use Ubuntu's libstdc++ 15.2.0
and the 16 development snapshot dated 2026-03-22. All three use Clang and LLD
23.1.8, the system allocator, x86-64-v3, `-O3`, ThinLTO and a statically linked
C++ runtime. Only eight of the standard cases reached 0.5 seconds. All eight
process large file contents, so we measured directory enumeration separately.

| Workload                    | Cases |             Time, GNU 15 |             Time, GNU 16 | RSS, GNU 15 | RSS, GNU 16 |
| :-------------------------- | ----: | -----------------------: | -----------------------: | ----------: | ----------: |
| Standard suite              |   270 |    +1.81% [+1.71, +1.93] |    +1.59% [+1.48, +1.69] |     +13.80% |     +13.37% |
| At least 0.5 s              |     8 |    +0.25% [+0.17, +0.32] |    +0.21% [+0.11, +0.31] |      +3.71% |      +3.57% |
| `files`                     |    24 |    +2.92% [+2.54, +3.22] |    +2.56% [+2.21, +2.89] |     +15.28% |     +14.77% |
| `name-txt`                  |    24 |    +2.57% [+2.26, +2.89] |    +2.54% [+2.06, +2.89] |     +15.39% |     +14.92% |
| Million-file suite          |    48 | +10.91% [+10.65, +11.09] | +11.53% [+11.33, +11.74] |     +22.85% |     +22.53% |
| One directory, sorted       |    12 | +28.72% [+28.54, +28.88] | +30.13% [+29.95, +30.30] |     +25.98% |     +25.94% |
| One directory, unsorted     |    12 |    +3.44% [+3.33, +3.57] |    +3.56% [+3.47, +3.65] |     +32.41% |     +32.37% |
| 1,000 directories, sorted   |    12 |    +6.25% [+5.58, +6.71] |    +7.41% [+6.76, +7.74] |     +16.10% |     +15.51% |
| 1,000 directories, unsorted |    12 |    +6.96% [+6.30, +7.54] |    +6.88% [+6.49, +7.67] |     +17.60% |     +17.04% |

The million-file suite combines two binaries, three CPU limits, two layouts,
two sort modes and two queries. Each layout contains one million empty files,
half named `*.txt`. One directory holds all files, or 1,000 sibling directories
hold 1,000 files each. All twelve sorted single-directory cases reached 0.5 seconds. The two
passes measured +29.2% and +28.3% for GNU 15 and +30.6% and +29.4% for GNU 16
on those cases. The 100,000-entry `files` and `name-txt` comparisons use
`--sort=none` throughout.

### Where the time goes

These are medians in milliseconds for `xff_full` printing all one million paths.
The same CLI and CPU mask apply to both libraries. The only ordering change
is adding `--sort=none` to xff's default directory order.

| Directories | CPUs | libc++ sorted | libc++ unsorted | GNU 16 sorted | GNU 16 unsorted |
| :---------- | ---: | ------------: | --------------: | ------------: | --------------: |
| 1           |    1 |         667.0 |           311.0 |         866.9 |           324.0 |
| 1           |    3 |         673.1 |           313.5 |         877.1 |           326.2 |
| 1           |   10 |         648.4 |           309.8 |         851.6 |           323.7 |
| 1,000       |    1 |         456.7 |           406.1 |         469.3 |           410.0 |
| 1,000       |    3 |         182.9 |           141.7 |         195.9 |           163.3 |
| 1,000       |   10 |          95.2 |            59.1 |         108.3 |            64.0 |

On one CPU the default order added 356 ms with libc++ and 543 ms with GNU 16
in the single directory. That difference includes constructing the order,
comparing names and visiting entries in sorted order. It cannot isolate the
comparison algorithm. With libc++ the sorted run used 77.4 MiB versus 62.3 MiB
in native order. With GNU 16 those medians were 97.8 and 82.5 MiB.

The release headers give `sizeof(std::string)` of 24 bytes for libc++ and 32 for
both GNU libraries. A [directory name](../../xff_extras_api/filesystem.h) takes
32 versus 40 bytes. Empty strings have capacity for 22 versus 15 bytes. The
entry sizes alone differ by 7.63 MiB per million live names.

The [walker](../../xff/engine/walk.cc) already sorts an auxiliary array of
references and metadata positions. Its 16-byte records take 15.26 MiB per
million entries. [Earlier measurements](sorted-names-20261223.md#alternatives)
favored references over segment positions at 100,000 entries. To test a size
threshold, compare reference-only and compact-index arrays on listings without
eager metadata. One million references alone take 7.63 MiB. A million 32-bit
positions take 3.81 MiB but require looking up the segment during comparisons.

Any 32-bit path must check the count **before** narrowing. Limit it to
`count <= UINT32_MAX`, use wide loop counters and preserve the current sorted
path above that limit. This leaves the maximum index value free as a sentinel.
Exercise the decision at `UINT32_MAX - 1`, `UINT32_MAX` and `UINT32_MAX + 1` using synthetic
counts. The current observation index uses `std::size_t`. Peak memory remains
a separate constraint.

## Does the production link consume the IR?

Yes. On Linux, [the release features](../../bazelmod/BUILD.bazel) put native
code and ThinLTO bitcode in the same objects. `clang_opt` can link the native
half. `clang_release` also supplies `-flto=thin` and `-Wl,--fat-lto-objects`.
LLD executes the backends internally. [Bazel's separate `lto` configuration](../../.bazelrc)
is optional.

We inspected the bitcode header in each `.llvm.lto` section and replayed both
final Bazel links with LLD resolution records, a time trace and an empty private
ThinLTO cache. Each instrumented production link reproduced the corresponding
unstripped Bazel binary byte for byte. The table counts explicit object and
archive inputs in the action. Only selected archive members enter LTO.
The one native-only member of each full binary's input set was zstd assembly.

| Configuration  | Binary     | Fat inputs | Selected | Thin tasks | Full inputs | Cache files |
| :------------- | :--------- | ---------: | -------: | ---------: | ----------: | ----------: |
| glibc ThinLTO  | `xff`      |    279/279 |      216 |        216 |           0 |         216 |
| glibc ThinLTO  | `xff_full` |    845/846 |      583 |        583 |           0 |         583 |
| glibc full LTO | `xff`      |    279/279 |      216 |          0 |         216 |           0 |
| glibc full LTO | `xff_full` |    845/846 |      583 |          0 |         583 |           0 |
| musl ThinLTO   | `xff`      |    311/311 |      242 |        242 |           0 |         242 |
| musl ThinLTO   | `xff_full` |    877/878 |      609 |        609 |           0 |         609 |

The native controls had zero LTO resolutions. In the table, the static musl
build targets x86-64-v2 with mimalloc and the glibc build targets x86-64-v3
with system allocation. The optimized and portable
`xff_full` action keys and arguments matched [the main CI run](https://github.com/mboworks/xff/actions/runs/51817056736).
Both local portable executables also matched the staged CI hashes. The local
glibc hashes differed. CI uses Ubuntu 24.04 and the comparison host used
Ubuntu 26.04.1. Every timing comparison uses builds made on the same host.

[toolchains_llvm v1.15.0](https://github.com/bazel-contrib/toolchains_llvm/releases/tag/v1.15.0)
supports both standard libraries. Using [the #1009 merge](https://github.com/bazel-contrib/toolchains_llvm/commit/597ba191e89592d3c8c4188787137f4977010b8d)
with unchanged ThinLTO settings reproduced both optimized executables.
Its [selective FatLTO feature](https://github.com/bazel-contrib/toolchains_llvm/blob/597ba191e89592d3c8c4188787137f4977010b8d/README.md#selective-fatlto-linux)
uses **full LTO**. Adopting it would also require updating
[the benchmark provenance check](../../tools/benchmark_extended_history.py),
which explicitly requires `-flto=thin`.

### Optimized glibc link choices

All source compilation uses `-O3`. Here O2 and O3 refer to the LTO backend.
The reference uses ThinLTO with LLD's default backend level. Adding
`-Wl,--lto-O2` produced identical executables. The ELF option `-Wl,-O2` controls
separate linker optimizations. Repeating the CPU flags on the final link made
no difference at either backend level.

| Link        |               All 270 |        At least 0.5 s |     SHA-256 and lines | Peak RSS |
| :---------- | --------------------: | --------------------: | --------------------: | -------: |
| Native      | +0.90% [+0.78, +0.99] | +6.10% [+6.05, +6.20] | +8.20% [+8.13, +8.32] |   -0.34% |
| ThinLTO O3  | -0.22% [-0.32, -0.10] | +0.05% [-0.06, +0.09] | +0.06% [-0.07, +0.11] |   +1.12% |
| Full LTO O2 | +0.00% [-0.09, +0.13] | +5.72% [+5.61, +5.85] | +7.68% [+7.54, +7.85] |   -0.97% |
| Full LTO O3 | +0.05% [-0.07, +0.16] | +5.49% [+5.42, +5.58] | +7.39% [+7.30, +7.49] |   -0.15% |

The memory column covers all 270 cases. The long subset contains six
`-printf` cases computing both SHA-256 and line counts, plus two regex searches.
On the combined formatting task, full LTO cost 7.82% and 7.59% in separate
passes. Its modest size benefit came with a repeatable runtime penalty.
Code size below means ELF `.text`. All sizes are bytes after release staging.

| Optimized build   |  xff file |  xff code | xff_full file | xff_full code |
| :---------------- | --------: | --------: | ------------: | ------------: |
| libc++ ThinLTO O2 | 3,945,032 | 2,623,011 |     8,301,880 |     5,825,763 |
| libstdc++ 15      | 4,355,136 | 3,029,267 |     9,781,016 |     7,304,035 |
| libstdc++ 16      | 4,381,208 | 3,050,275 |     9,704,856 |     7,222,691 |
| Native            | 3,930,528 | 2,575,562 |     8,209,944 |     5,669,402 |
| ThinLTO O3        | 4,112,504 | 2,794,147 |     8,555,944 |     6,081,171 |
| Full LTO O2       | 3,881,424 | 2,578,592 |     8,203,800 |     5,759,072 |
| Full LTO O3       | 3,981,840 | 2,681,741 |     8,374,936 |     5,932,013 |

## Measurement and reproduction

The Linux runs used drogon, a Ryzen 9 9950X VM with ten single-thread cores,
glibc 2.43, kernel 7.0.0-43 and Bazel 9.3.2. The backfill had finished and the
Bazel server was shut down for timing. Warm tmpfs results do not predict
performance on cold disks or ARM. We discarded a pilot that ran out of fixture
space and used fresh fixtures for all reported runs.

- Build `//xff/cli:xff` and `//xff/cli:xff_full` together with
  `--config=linux_optimized --config=xff_full`. Use `linux_portable` for the
  static musl control. Stage with `tools/stage_release_artifacts.sh` and check
  each executable with `tools/release_smoke.py`.
- In [the Linux release override](../../bazelmod/llvm.MODULE.bazel), select
  `stdlib = {"linux-x86_64": "stdc++"}` and add `-static-libgcc` to the
  x86-64 link flags. Clang selected GCC 16 by default. For GCC 15 add
  `--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/15` to both C++ and link
  flags. libstdc++ 14.3 failed to compile the
  [C++23 range constructor](../../xff/vfs/darwin_bulk.cc). We excluded it.
- For native controls omit the two production LTO flags only at final link.
  For backend O3 append `-Wl,--lto-O3`. For the upstream configuration replace
  `xff_release_objects` with `fat_lto_objects`, drop `xff_production_lto`
  and mark both CLI targets with `features = ["fat_lto_link"]`. Check
  `--save-temps=resolution`, `--time-trace` and `--thinlto-cache-dir` on LLD.
- Use the [core scenarios](../../tools/benchmark_compare.py) at 100,000 entries
  on broad and deep inputs and repeat on the [v2 layouts](../../tools/benchmark_layouts.py).
  Each set has 96 cases. The [optimization suite](../../tools/benchmark_optimization.py)
  adds 66 tree cases with 120,000 native files or 300,000 TAR members, and
  12 content cases with 96 text files of 8 MiB each.
- For file number `i` from zero to 999,999 use `f`, six decimal digits, underscores
  and `.log` for even numbers or `.txt` for odd. Pad to the length indexed by
  `(i // 2) % 8` in `[12, 15, 16, 20, 22, 23, 32, 48]`. In the sibling case the
  parent is `d` plus `i // 1000` in four digits. Create file `i` at step `n` using
  `i = (seed + n * stride) % 1000000`. The two passes use seeds 20261226 and
  20261227 with strides 794051 and 205949 respectively.
- Set `--jobs` and verify Linux CPU affinity for the whole measurement including
  the reader at one, three or ten CPUs. Check exit status, diagnostics and the
  multiset of expected records on every invocation. Require byte-identical sorted
  output on the flat default runs. Wall time includes launching and draining
  output. RSS is the peak child resident memory.
- Each pass has two shuffled batches per case. Each batch has a warmup, then
  three random orders, each followed by its reverse. Average the two log ratios
  within a reversal pair. Take the median of twelve pairs per case and the
  unweighted mean across cases, then convert back to percentages. The intervals
  resample pairs within each pass and batch 10,000 times on this fixed case set.
  The long subset requires the slower median to reach 0.5 seconds.
- As a check, excluding batches with any host swap activity or at least 0.10
  extra busy CPU left +1.80% and +1.62% on the standard suite, +10.87% and
  +11.57% at one million files for GNU 15 and 16 respectively.

### Captures

The [build and link inventory](linux-stdlib-lto-20261226/links.json.gz)
records compiler hashes, runtime selection, 38 link replays, staged binary
identities and capture digests. The following files retain 55,296 timed
invocations plus warmups. Each gzip stream starts with a JSON header, followed
by one JSON record per batch. The header names the columns and the first label
is always the reference.

- Standard library [pass 1](linux-stdlib-lto-20261226/stdlib-1.jsonl.gz), [pass 2](linux-stdlib-lto-20261226/stdlib-2.jsonl.gz)
- Standard library at one million files [pass 1](linux-stdlib-lto-20261226/stdscale-1.jsonl.gz), [pass 2](linux-stdlib-lto-20261226/stdscale-2.jsonl.gz)
- Optimized LTO [pass 1](linux-stdlib-lto-20261226/lto-1.jsonl.gz), [pass 2](linux-stdlib-lto-20261226/lto-2.jsonl.gz)

Recompute the overall elapsed-time and RSS changes from the repository root
with Python 3. The first round of each batch is the warmup.

```sh
python3 - <<'PY'
import collections
import gzip
import json
import math
from pathlib import Path
from statistics import mean, median

root = Path("docs/benchmarks/linux-stdlib-lto-20261226")
for first in sorted(root.glob("*-1.jsonl.gz")):
    series = first.name.removesuffix("-1.jsonl.gz")
    groups = collections.defaultdict(lambda: collections.defaultdict(list))
    for path in sorted(root.glob(series + "-*.jsonl.gz")):
        with gzip.open(path, "rt") as f:
            labels = json.loads(next(f))["labels"]
            width = len(labels)
            for line in f:
                r = json.loads(line)
                case = tuple(r[k] for k in ("phase", "flavor", "shape", "task", "workers"))
                samples = r["samples"][width:]
                for i in range(0, len(samples), 2 * width):
                    pair = samples[i:i + 2 * width]
                    a, b = ({s[0]: s for s in half} for half in (pair[:width], pair[width:]))
                    assert list(a) == list(reversed(b))
                    for j, label in enumerate(labels[1:], 1):
                        for col in (1, 2):
                            logs = [math.log(p[j][col] / p[0][col]) for p in (a, b)]
                            groups[label, col][case].append(mean(logs))
    for (label, col), cases in groups.items():
        assert all(len(v) == 12 for v in cases.values())
        change = 100 * math.expm1(mean(map(median, cases.values())))
        print(series, label, "elapsed" if col == 1 else "RSS", f"{change:+.2f}%")
PY
```
