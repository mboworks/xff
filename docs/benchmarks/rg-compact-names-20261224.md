# Compact directory names in `--rg` mode

On one Linux CPU, `xff --rg -l Needle .` took **2.6% less time** to search
100,000 small files in one directory. Peak resident memory fell from
**17.8 to 8.6 MiB**. With a glob selecting one file in ten, the search
took 7.3% less time. The ordinary `xff` listing showed no clear change.

## Why the extra work occurred

The CLI uses `RgInputFs` for every rg search, even when standard input is
unused. It forwarded `ReadDirNames` but inherited the default implementation
of `ReadCompactNames`. That adapter lets a filesystem which supplies only
a vector of entries serve a [segmented listing](segmented-listings-20261223.md).

The local filesystem already knows how to build the final segments directly.
Going through the adapter made it build segments of full entries, move those
entries into a vector, then move the names into compact segments. Short
strings move their inline bytes too. The wrapper now forwards compact reads
to the host and still rejects a directory read of `-` when it represents stdin.

On a two-directory tree, LLDB counted two calls to the adapter and zero to the
local compact reader. The counts reversed with forwarding in both `xff` and
`xff_full`. A separate nine-run Linux `perf stat` check on the flat full
search recorded 472.4 million versus 465.3 million user instructions and
4,162 versus 1,016 page faults. The native listing stayed at 63.36 million
user instructions.

## Linux results

Each tree held 100,000 files. The nested layout had 100 files per leaf
directory. The long-name layout added a common prefix to exceed inline
string storage. The native control ran `-type f -print0` in directory
encounter order. The filtered searches used `--no-ignore --hidden` and
`-g '*.cc'` (10%) or `-g '*000.cc'` (0.1%). All searches found the same
100 matching files.

| Layout and query      | CPUs | Before (ms) | After (ms) | Time saved (95% interval) | Peak RSS (MiB) |
| :-------------------- | ---: | ----------: | ---------: | ------------------------: | -------------: |
| Flat, native control  |    1 |       29.46 |      29.40 |       0.16% [-0.43, 0.82] |   8.41 to 8.43 |
| Flat, all files       |    1 |      173.24 |     168.71 |        2.64% [2.10, 2.77] |  17.83 to 8.60 |
| Flat, 10%             |    1 |       54.71 |      50.94 |        7.29% [6.75, 8.02] |  17.79 to 8.61 |
| Flat, 0.1%            |    1 |       37.78 |      34.52 |        9.04% [8.36, 9.32] |  17.79 to 8.60 |
| Long names, all files |    1 |      193.89 |     189.86 |        2.53% [1.86, 2.96] | 23.87 to 14.70 |
| Nested, all files     |    1 |      171.89 |     169.80 |        1.50% [1.26, 2.05] |   5.71 to 5.75 |
| Nested, 10%           |    1 |       53.32 |      52.38 |        1.76% [1.43, 1.99] |   5.64 to 5.55 |
| Flat, all files       |    3 |      109.21 |     104.72 |        4.46% [2.80, 6.02] |  17.79 to 8.89 |
| Flat, 10%             |    3 |       48.16 |      44.36 |        7.44% [5.70, 9.35] |  17.78 to 8.86 |
| Nested, all files     |    3 |      102.69 |     102.57 |       0.08% [-3.36, 1.29] |   6.40 to 6.31 |

The largest savings came from wide directories. Three CPUs gave no clear
time change on the nested tree. On Apple M5 Pro with one worker and 20,000
files on warm APFS, the flat scan with ignore rules disabled used 13.66
versus 11.03 MiB. Its time saving was inconclusive at 0.21% [-2.75, 4.88].
Cold storage and large content reads could outweigh these traversal costs.

## Measurement and reproduction

The comparison used lean `xff` builds at `266365148e` and with the forwarding
change. Linux ran on warm tmpfs on an AMD Ryzen 9 9950X under KVM. The
output reader, native launcher and child shared CPU 4 or CPUs 4 through 6,
with a matching `--jobs` count. macOS used worker counts only. Each batch
ran the two builds in both orders. Times and peak child RSS are medians
of the within-batch means. Savings use paired time ratios with 10,001
whole-batch bootstrap resamples. The main one-CPU Linux run used 19 batches,
the others 15. Every timed run matched the verified output, exit status
and empty stderr for its case.

[Download the 1,720 timings, counters, binary hashes and scripts](rg-compact-names-20261224.json.gz).
Extract the `scripts` entries as files and save each entry in `samples`
as `NAME.json`, preserving case order. Run
`python3 stats.py linux1.json linux3.json linuxlong.json mac1.json` for all results.

To repeat the experiment, place a disposable checkout of the parent under
`src`. Build `//xff/cli:xff` and `//tools:process_resources_native` with
`--config=linux_optimized` on Linux or `--config=xff_docs --config=clang_opt`
on macOS. Copy the outputs alongside `src` as `base` and `launcher`.
Apply `forward.diff` in `src` and rebuild `xff` as `forward`. From the
directory containing those binaries, run the applicable commands.

```sh
# Linux
python3 pairs.py linux1 100000 1 19 native,one,glob,scan,normal flat,nested ""
python3 pairs.py linux3 100000 3 15 native,glob,normal flat,nested ""
python3 pairs.py linuxlong 100000 1 15 glob,normal long ""
bash counts.sh

# macOS
python3 pairs.py mac1 20000 1 15 native,one,glob,scan flat,nested ""
```

`python3 verify.py` checks output bytes, diagnostics and exit codes in
26 cases, including mixed stdin and directory roots, pattern input, a
literal dash, filters, errors and unusual filenames. These checks passed
on both platforms. On macOS they also included `base-full` and
`forward-full` copies of `xff_full`.
