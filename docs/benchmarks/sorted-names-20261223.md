# Sorting references to directory names

On one Linux CPU, sorting and listing 100,000 files in a single directory
took **34.20 ms** instead of 38.75 ms. Peak resident memory fell from
**18.14 MiB to 9.97 MiB**. On the deep tree with three CPUs, elapsed time
fell from 40.88 ms to 33.38 ms. The parent is the [sustained output
change](serial-listing-output-20261223.md). The measured parent
`516e7c1d76` and the merged commit `2b76d4c3ba` have identical trees.

The xff style sorts each directory by default. `--sort`, `--sort=name`
and `--sort=dir` select the same order. The find and rg styles start in
native order. This comparison uses the parent xff for both orders.
The [earlier comparison with GNU find](serial-listing-output-20261223.md#deep-listings)
uses native order throughout.

## Large listings on Linux

All 24 paired medians favored the change. The interval included zero
for `dir` with one CPU and eight files per directory. Each case used
21 batches with both execution orders. Times are medians of per-batch
medians. Changes are medians of the paired percentages in each batch,
so they can differ from the ratio of the displayed times. Negative
percentages mean less time. The pointwise 95% bootstrap intervals use
10,000 whole-batch resamples. CPU time includes child user and system
time. RSS is peak child resident memory.

`dir` lists files with `-type f -print0` and `dir-txt` selects `*.txt`
as in the `name-txt` benchmark. Both use `--sort=dir`, include hidden
files and disable ignore processing. `broad` is one directory. `deep`
distributes files across 41 nested directories. `fan` has 1,563 sibling
directories with up to 64 files each. `g8` has 4,000 with eight each.

| Tree  |   Files | CPUs | Query   | Parent ms | New ms |    vs parent (95% CI) | CPU time |        RSS MiB |
| :---- | ------: | ---: | :------ | --------: | -----: | --------------------: | -------: | -------------: |
| broad | 100,000 |    1 | dir     |     38.75 |  34.20 | -11.8% [-12.5, -11.7] |   -12.2% |  18.14 to 9.97 |
| broad | 100,000 |    1 | dir-txt |     39.15 |  34.76 | -11.4% [-11.6, -11.2] |   -11.7% |  18.12 to 9.99 |
| broad | 100,000 |    3 | dir     |     39.65 |  34.90 | -11.7% [-12.5, -11.0] |   -12.0% |  18.20 to 9.89 |
| broad | 100,000 |    3 | dir-txt |     40.11 |  35.68 | -10.7% [-11.1, -10.5] |   -10.9% |  18.16 to 9.85 |
| broad | 100,000 |   10 | dir     |     39.27 |  34.78 | -11.7% [-11.8, -11.3] |   -12.1% | 18.18 to 10.01 |
| broad | 100,000 |   10 | dir-txt |     39.69 |  35.25 | -11.0% [-11.3, -10.8] |   -11.4% |  18.16 to 9.97 |
| deep  | 100,000 |    1 | dir     |     40.64 |  37.37 |    -8.0% [-8.2, -7.6] |    -8.3% |  12.48 to 5.57 |
| deep  | 100,000 |    1 | dir-txt |     40.35 |  37.15 |    -7.9% [-8.3, -7.4] |    -8.1% |  12.54 to 5.56 |
| deep  | 100,000 |    3 | dir     |     40.88 |  33.38 | -18.7% [-18.9, -18.4] |    -4.1% |  12.39 to 5.70 |
| deep  | 100,000 |    3 | dir-txt |     40.92 |  33.00 | -19.2% [-20.1, -18.8] |    -3.7% |  12.34 to 5.66 |
| deep  | 100,000 |   10 | dir     |     40.96 |  33.90 | -16.9% [-17.4, -16.4] |    -3.5% |  12.49 to 5.70 |
| deep  | 100,000 |   10 | dir-txt |     40.54 |  33.36 | -18.0% [-18.4, -17.5] |    -4.0% |  12.50 to 5.68 |
| fan   | 100,000 |    1 | dir     |     33.90 |  32.97 |    -2.8% [-3.4, -2.6] |    -2.9% |   5.75 to 5.79 |
| fan   | 100,000 |    1 | dir-txt |     33.65 |  32.58 |    -3.0% [-3.4, -2.5] |    -3.2% |   5.76 to 5.78 |
| fan   | 100,000 |    3 | dir     |     21.15 |  17.24 | -18.8% [-19.7, -16.2] |    -6.2% |   5.90 to 5.69 |
| fan   | 100,000 |    3 | dir-txt |     17.71 |  16.69 |    -6.5% [-7.7, -5.9] |    +0.7% |   5.84 to 5.71 |
| fan   | 100,000 |   10 | dir     |     10.04 |   8.57 |  -16.8% [-23.1, -9.9] |    -4.7% |   6.51 to 5.88 |
| fan   | 100,000 |   10 | dir-txt |     10.71 |   9.05 | -16.5% [-22.3, -13.2] |    -3.3% |   6.61 to 6.02 |
| g8    |  32,000 |    1 | dir     |     14.08 |  13.98 |    -1.1% [-1.7, +0.3] |    -1.1% |   6.51 to 6.41 |
| g8    |  32,000 |    1 | dir-txt |     14.36 |  13.99 |    -3.4% [-5.0, -1.4] |    -3.6% |   6.50 to 6.40 |
| g8    |  32,000 |    3 | dir     |     10.71 |   8.38 | -20.4% [-26.5, -15.5] |   -10.2% |   6.49 to 6.25 |
| g8    |  32,000 |    3 | dir-txt |      9.70 |   7.87 | -17.1% [-20.6, -14.3] |    -7.1% |   6.49 to 6.22 |
| g8    |  32,000 |   10 | dir     |      9.10 |   7.29 | -14.8% [-17.5, -12.0] |    +0.5% |   6.53 to 6.34 |
| g8    |  32,000 |   10 | dir-txt |      9.08 |   7.12 | -14.9% [-17.6, -12.4] |    +2.7% |   6.54 to 6.40 |

## Default options and input order

All 16 default-order comparisons improved by 2.8% to 10.6% over
17 batches at one and three CPUs. These runs omit the explicit sort,
hidden-file, exact-match, case and ignore overrides. The fixtures have
no hidden files or ignore rules. `forward` reverses creation order for
the tmpfs directory scan. `shuffled` uses a fixed permutation. `long`
adds long repeated prefixes to the shuffled names. `mixed` distributes
the shuffled files among 128 directories. The table shows one CPU.

| Tree     |   Files | CPUs | Query       | Parent ms | New ms |    vs parent (95% CI) | CPU time |        RSS MiB |
| :------- | ------: | ---: | :---------- | --------: | -----: | --------------------: | -------: | -------------: |
| forward  | 100,000 |    1 | default     |     33.69 |  30.18 | -10.6% [-10.8, -10.1] |   -10.9% |  18.18 to 9.95 |
| forward  | 100,000 |    1 | default-txt |     34.09 |  30.55 | -10.3% [-10.6, -10.1] |   -10.6% |  18.14 to 9.98 |
| shuffled | 100,000 |    1 | default     |     44.28 |  40.45 |    -8.5% [-8.8, -8.2] |    -8.7% |  18.21 to 9.96 |
| shuffled | 100,000 |    1 | default-txt |     44.66 |  41.02 |    -8.4% [-8.7, -8.2] |    -8.6% |  18.15 to 9.97 |
| long     | 100,000 |    1 | default     |     72.36 |  68.87 |    -4.7% [-5.9, -4.2] |    -4.9% | 30.83 to 22.60 |
| long     | 100,000 |    1 | default-txt |     73.79 |  69.78 |    -6.3% [-6.3, -4.7] |    -6.6% | 30.88 to 22.61 |
| mixed    | 100,000 |    1 | default     |     38.86 |  37.86 |    -2.8% [-3.3, -2.7] |    -3.1% |   5.50 to 5.45 |
| mixed    | 100,000 |    1 | default-txt |     38.88 |  37.61 |    -3.3% [-3.6, -3.1] |    -3.4% |   5.54 to 5.45 |

## What the walker sorts

A names-only filesystem can return [owned segments](segmented-listings-20261223.md)
of names, type hints and sources. For pre-order walks with lazy or no
file metadata, the coordinator creates a temporary vector of references
for the per-directory sort. Each reference travels with its metadata
index, or the end index if no observation was needed. The pair occupies
16 bytes on the measured targets. The reader gathers mandatory observations
in encounter order. Sorting then puts both successful visits and errors
in name order. Only pending directories retain paths after visiting.
The vector and name segments expire before descent.

Native child order streams the segments directly. Tree, subtree, global,
post-order, always-eager metadata and full-path walks retain their
existing representations. Walks requiring recursive container mounting
also retain full paths. The single-child read can overlap sorting and
visiting the parent. On Linux eligible read-only listings also use the
[existing scheduling policy](directory-fanout-20261223.md) for wide sets
of siblings and for parallel metadata lookups on directory-only listings.

### Alternatives

- On the flat one-CPU listing, sorting full visit records after reading
  segments saved 4.3%, sorting segment positions saved 5.3% and sorting
  references saved 10.3% (`sortsweep`, 11 batches).
- On the deep tree with three CPUs, sorting on a reader saved 13.2%
  and sorting on the coordinator saved 19.2%. With 1,563 siblings the
  coordinator alone cost 0.5%. Sharing the CPU with the directory readers
  saved 21.2% (`ordersweep`, 10 batches).
- Caching the first 16 name bytes saved another 9.5% on shuffled input,
  but increased peak RSS by 15.2% there. It cost 2.4% on long names
  and 1.7% on ordered input. The change uses ordinary byte comparisons
  (`sortkeycheck`, 11 batches).
- Separate `perf stat` runs on the flat sorted listing recorded 198.16
  million user instructions on the parent and 165.62 million with this
  change. L1 data-cache load misses fell from 2.48 to 1.40 million and
  page faults from 5,142 to 1,412. An early version used a
  per-entry callback in native order, raising user instructions from
  70.55 to 74.35 million. Processing a range at a time brought the final
  count to 71.15 million. These counters use 23 repetitions outside
  the elapsed-time measurements. The optimized Linux executable gained
  10,352 bytes of text (0.29%).

### Directories and mandatory lookups

The first version increased peak RSS by 7.4% for 66,000 directories
on one CPU. A vector that grew geometrically held more metadata than
needed. Counting all required lookups up front also adds a pass over
regular files. Instead a serial reader waits until it needs a 129th
lookup, counts the required observations from type hints once and
reserves that many slots. The first 128 use the existing stat chunk
size as the threshold. Parallel directory-only stat chunks already
know their final size.

The final control uses `-mindepth 1 -maxdepth 1 -type f,d -print0` on
66,000 shuffled directory names (`dirs`) or an equal mix of directories
and files (`half`). It measures the cost of the listing without descent.
All 12 comparisons improved over 13 batches at one and three CPUs.
The table shows the explicit sort options on one CPU.

| Tree | Entries | CPUs | Query | Parent ms | New ms | vs parent (95% CI) | CPU time |        RSS MiB |
| :--- | ------: | ---: | :---- | --------: | -----: | -----------------: | -------: | -------------: |
| dirs |  66,000 |    1 | dir   |     86.24 |  81.75 | -4.9% [-5.9, -4.5] |    -5.0% | 21.83 to 16.47 |
| dirs |  66,000 |    1 | none  |     72.38 |  69.14 | -4.5% [-4.8, -4.1] |    -4.6% | 23.47 to 15.47 |
| half |  66,000 |    1 | dir   |     58.81 |  54.88 | -7.5% [-8.2, -7.1] |    -7.8% | 17.79 to 12.35 |
| half |  66,000 |    1 | none  |     46.03 |  44.74 | -3.0% [-4.1, -1.9] |    -3.0% | 15.53 to 11.41 |

## Native order and other controls

The single-CPU deep `files` and `name-txt` timings with `--sort=none`
were within 0.1% of the parent. Two of the 24 native-order intervals
favored the parent in the 21-batch comparison. With three CPUs,
`name-txt` cost 0.4% more on `fan`. With ten CPUs, `files` cost 2.5%
more on `g8`. A 67-batch repeat included a second copy of the parent.
The `fan` case was within 0.1% of both copies. The `g8` case took 1.2%
and 2.0% longer. A fresh 113-batch comparison put this difference at
+0.6% [-0.7, +1.2].

The small-directory measurements are sensitive to scheduling. On `g8`
the Linux user instruction count rose by about 0.2% at ten CPUs. On
one CPU, glibc's `libmemusage` recorded 12,594 calls to `malloc` in the
parent and 12,590 with this change. Reusing the coordinator path buffer
across listings reduced that count to 8,591. The timings gave no
consistent reason to retain the buffer. Skipping empty read frontiers
and computing the listing mode once per walk also gave mixed results.
Profiles and allocation counts came from separate diagnostic runs.

### Eight files per directory

In 53 batches with the staged Linux binaries on `g8`, 15 of 16
intervals included zero. The exception was native-order `name-txt` on
three CPUs with portable `xff_full`, at +2.6% [+0.8, +3.7]. A 113-batch
repeat measured +2.4% [+0.4, +3.3] at 32,000 files and +0.7% [+0.3,
+0.9] at 96,000 files. Both differences were around 0.2 ms. The same
command with portable `xff` had intervals spanning zero at both sizes.
The longer `files` test with portable `xff` cost 0.5% [+0.1, +0.9].

A separate 49-run diagnostic for portable `xff_full` at 32,000 files
recorded 0.3% more user instructions and 3.1% more user cycles for
`name-txt`. The cycle difference for `files` went the other way (-1.4%).
These profiles count only xff and use a separate pipe reader. They do
not establish a cause for the timing difference.

The last experiment compared five ways to associate observations with
names. They included skipping type checks for empty observation lists,
storing iterators and visiting native entries without a projection.
In 23 batches the iterator appeared to save 2.0% on portable `xff_full`
for `files` at 32,000 files. A fresh 53-batch check put it at -0.7%
[-2.9, +1.0] relative to the index. For `name-txt`, the same check
measured the index at +0.5% [-1.9, +2.6] against the parent and the
iterator at +0.2% [-1.9, +0.9] against the index. All eight intervals for
the direct comparison of iterators with indices included zero. The 96,000-file
medians for the index against the parent were 0.4% to 0.7% higher.
In 13 batches with per-directory sorting, one of the 16 intervals
favored the iterator. Two favored the index, including the three-CPU
`g8` case on portable `xff` where the iterator cost 3.3%. The change
keeps bounds-checked indices.

### Small listings and other sort orders

Flat and deep sorted listings with 100, 1,000 and 10,000 files took
less time in all 24 cases over 19 batches. At 100 files the savings
were under 0.02 ms. The 10,000-file cases saved 10.6% to 13.6%.
In 12 batches covering `tree`, `subtree`, `global` and `roots`, the
paired medians ranged from -0.5% to +1.1%. The intervals favored
the parent for one-CPU `tree` on deep input (+0.2%) and `subtree`
on flat input (+0.6%). The remaining intervals included zero.

### Release profiles against the parent

The table shows the paired change in sorted `files` time by worker count
and the one-worker peak RSS on 100,000 flat files. These separate runs
use the staged lean and full binaries from each release profile. Linux
uses hard limits. On Apple Silicon, APFS runs used matching worker counts
without CPU affinity. Each Linux case has 15 batches and each macOS case
has 13. The optimized Linux binaries use glibc and x86-64-v3. The portable
Linux binaries use static musl and x86-64-v2.

| Profile         | Binary     | Flat, 1 | Deep, 1 | Deep, 3 | Siblings, 3 | Siblings, 10 | Flat RSS MiB, 1 |
| :-------------- | :--------- | ------: | ------: | ------: | ----------: | -----------: | --------------: |
| Linux optimized | `xff`      |  -11.4% |   -8.0% |  -19.4% |      -18.8% |       -16.6% |   18.16 to 9.96 |
| Linux optimized | `xff_full` |  -11.3% |   -7.7% |  -18.7% |      -18.1% |       -16.7% |  19.54 to 11.14 |
| Linux portable  | `xff`      |   -3.2% |   -3.1% |  -20.2% |      -21.1% |        -9.8% |  21.12 to 13.14 |
| Linux portable  | `xff_full` |   -3.1% |   -3.6% |  -20.4% |      -20.4% |        -7.0% |  24.28 to 14.41 |
| macOS           | `xff`      |   -3.0% |   -4.0% |  -19.2% |       -1.1% |        -0.3% |   22.94 to 9.19 |
| macOS           | `xff_full` |   -2.9% |   -4.5% |  -19.1% |       -0.2% |        +0.2% |  24.27 to 10.39 |

All 72 Linux medians improved by 2.5% to 21.1% against the parent.
All 72 intervals excluded zero. On macOS, 35 of 36 medians favored the
change. Thirty intervals excluded zero. The ten-worker sibling case
for `xff_full` was inconclusive at +0.2% [-1.5, +0.6]. Across 18
native-order controls on macOS, all intervals included zero.

### Combined changes since directory fan-out

A separate comparison used `8c35f872b1`, the merged directory fan-out
change. This measures the combined effect of segmented storage, output
batching and the per-directory sort. The same release profiles, CPU masks
and worker counts were used on each side.

All 72 sorted Linux cases improved by 2.3% to 39.9%, and all intervals
excluded zero. On the deep one-CPU `files` listing, optimized `xff` went
from 43.43 to 37.39 ms and portable `xff` from 46.53 to 42.22 ms. The
largest saving was on the ten-CPU `fan` listing for optimized `xff`,
from 14.31 to 9.12 ms. On macOS, 34 of 36 medians improved. Thirty
intervals favored the change and none favored the earlier revision.

In native order the same combined builds improved 71 of 72 Linux
comparisons against the fan-out revision. The intervals favored the new
builds in 64. The remaining median was +0.2% [-1.8, +1.0] for deep
three-CPU `name-txt` with optimized `xff_full`. The comparison against
GNU find 4.10.0 in those same 15 batches favored xff in all 72 cases.
Portable `xff_full` on the deep one-CPU listing came closest to a tie.
The table shows native order at 100,000 deep files on one CPU.
These results include the earlier changes to storage and output.
Use the comparisons against the immediate parent to isolate the sort.

| Linux     | Binary     | Query      | Fan-out ms | Combined ms | Find ms |   vs fan-out (95% CI) |      vs find (95% CI) |
| :-------- | :--------- | :--------- | ---------: | ----------: | ------: | --------------------: | --------------------: |
| optimized | `xff`      | `files`    |      38.88 |       34.22 |   38.04 | -12.1% [-12.4, -11.9] | -10.2% [-10.6, -10.0] |
| optimized | `xff`      | `name-txt` |      36.50 |       32.74 |   38.48 |   -9.7% [-10.6, -8.8] | -14.5% [-15.3, -13.8] |
| optimized | `xff_full` | `files`    |      39.58 |       34.99 |   38.40 | -12.2% [-12.4, -11.8] |    -9.3% [-9.7, -9.0] |
| optimized | `xff_full` | `name-txt` |      36.93 |       33.59 |   38.84 |    -8.8% [-9.1, -8.6] | -13.0% [-13.8, -12.5] |
| portable  | `xff`      | `files`    |      40.87 |       37.68 |   38.47 |    -7.7% [-7.8, -7.4] |    -2.0% [-2.2, -1.8] |
| portable  | `xff`      | `name-txt` |      38.34 |       36.50 |   38.83 |    -5.1% [-5.5, -4.1] |    -6.3% [-6.6, -6.0] |
| portable  | `xff_full` | `files`    |      41.51 |       38.32 |   38.46 |    -7.4% [-7.8, -7.3] |    -0.5% [-0.7, -0.2] |
| portable  | `xff_full` | `name-txt` |      39.50 |       38.03 |   39.33 |    -4.1% [-4.4, -3.9] |    -3.5% [-3.9, -2.9] |

## Validation and reproduction

Linux ran on a Ryzen 9 9950X host with ten logical CPUs exposed, warm
tmpfs, glibc 2.43 and LLVM 23.1.8. The main comparison uses
`--config=linux_optimized` with `-O3` and ThinLTO. The harness sets and
verifies the CPU mask for each run. The pipe reader, launcher, child
and all workers share CPU 4, CPUs 4-6 or CPUs 0-9, with the corresponding
`--jobs` value. Cases shuffle within each batch. One warmup rotation
is excluded. Each binary then runs once in each position. Timings include
process startup and draining the pipe. These warm-cache numbers do not
predict performance on cold storage or a remote filesystem.

Every timed run checks exit status, empty diagnostics, the expected
multiset with duplicates and byte-for-byte xff order. A separate suite
compares stdout, stderr and exit status for 198 commands, including
symlinks, errors, multiple roots, unusual names, pruning, early exit
and other sort modes. It includes an independent byte-order check for
the default order with no sort flag and with its three explicit
spellings. The parent and candidate agreed on all 198 commands for each
release pair. The two unstaged Linux binaries also agreed in the
existing 126-command comparison.

The following downloads include scripts, seeds, binary hashes, CPU masks,
individual measurements and excluded warmups. They leave the historical
benchmark series unchanged.

- [Sorting and scheduling trials](sorted-name-trials-20261223.json.gz)
- [Native-order controls, comparison keys and counters](sorted-name-controls-20261223.json.gz)
- [Short directories and the longer native-order repeats](sorted-name-siblings-20261223.json.gz)
- [Metadata lookup alternatives on portable Linux](sorted-name-indices-20261223.json.gz)
- [Storage and reservation experiments](sorted-name-storage-20261223.json.gz)
- [Final Linux runs and source patch](sorted-names-20261223.json.gz)
- [Staged Linux and macOS release comparisons](sorted-name-packages-20261223.json.gz)

Extract the `scripts` object of the final Linux download next to a disposable
checkout named `src` at `2b76d4c3ba`. Build `//xff/cli:xff` and
`//tools:process_resources_native` with `--config=linux_optimized` and
copy them next to `src` as `outbudget` and `launcher`. Apply `sorted.diff`
in `src` and save the rebuilt CLI as `sortready`. Run from the parent
directory of `src` on a Linux host with the same CPU IDs available.

```sh
bash sortverify.sh sortready
bash density.sh sortreadydense 538133 13 outbudget sortready
python3 stats.py sorted-names-20261223.json.gz sortreadymain sortreadydefaults
```

For the initial trials, save the parent's `xff/engine/walk.cc` at the same
relative path under `plan-orig`. The trial scripts take a variant label.
Some controls read `sortpass.cc`, `sortloop.cc` or `sortready.cc`. For
each, apply the corresponding `.diff` from its download to a fresh parent
and save the patched `walk.cc` under the expected name. Build and name
each experimental image before running the comparison scripts.

For packaged runs, build both CLI targets with `--config=xff_full` and the
corresponding `linux_optimized`, `linux_portable` or `clang_release` configuration.
Stage with `tools/stage_release_artifacts.sh` and check the binaries with
`tools/release_smoke.py`. Use the image labels in `samples` as filenames.
The data use `main9` for the merged fan-out change, `sync11` for the parent
and `sortready` for the candidate. Extract the scripts from the
staged release download into the same directory. With the six Linux
binaries staged per profile, run the following commands in order.
The native comparison also needs GNU find 4.10.0 at `/usr/bin/find`.

```sh
bash sortpaircheck.sh sortready optimized portable
bash sorted-current.sh sorted optimized portable
bash sorted-current.sh native optimized portable
```
