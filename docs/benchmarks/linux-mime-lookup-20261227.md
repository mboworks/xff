<!-- SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Choosing a MIME suffix index on Linux

**Choose one shared reverse trie if changing the compiled MIME lookup.**
Match from the end of the name and find the extension boundary in the
same scan. Drop the separate four-byte path and the length-specific
indexes. The MIME query with `xff_full` took **2.05% less time**
on the checkout mix (95% interval 1.79% to 2.38% less) and **4.10% less**
on mixed suffixes (3.75% to 4.46% less). This report leaves the shipped
code unchanged.

The direct four-byte path changed search time relative to the shared
forward trie by -0.15% on the checkout mix and +0.83% on mixed suffixes.
Reverse changed it by -1.46% and -0.73% respectively. The lean build
does not use the generated vocabulary. Its mixed-suffix time changed
by +0.04% against the merge, with an interval of -0.48% to +0.30%.
The full build's peak RSS changed by +0.19% and -0.09% on the two mixes.
The reverse trie adds about 13 KiB to the stripped full executable.

These are results for the whole binaries. Inlining and unrelated code
placement can change when the generated table changes. The prepared
test below provides independent evidence about the lookup itself.
Repeat the end-to-end check against the release build in use before
shipping the index, particularly if profile training changes that build.

The reference is [#1225](https://github.com/mboworks/xff/commit/9bfea54f886073376d8bbca0aee1990ff296ba7c).
It compiles the built-in vocabulary into `xff_full`. For each lookup it finds the
extension, binary-searches the first four folded bytes and checks the remaining
candidates. The 1,239 suffixes have 1,202 distinct prefixes. Only 27 prefixes
have multiple candidates and the largest group has five. Almost all of the
selection work precedes the short final equality check.

## End-to-end results

Each case uses one million empty files in a single directory or in 1,000
directories of 1,000 files. Every search emits NUL-separated paths.
**Checkout** repeats the 1,552 tracked basenames in #1225 with unique
prefixes, preserving extensions and hidden names. Default sorting and
`-mime 'text/*'` return 504,508 records. **Mixed** uses all compiled suffixes,
common names, unknown extensions, uppercase variants and extensionless
names. With `--sort=none -mime 'IMAGE/*'`, `xff_full` returns 221,344 records
and the lean control returns 182,608.

Times are median milliseconds for a complete search with the full
binary. The 95% interval applies to Reverse compared with the merged
binary. The last two columns compare each change to Forward.

| Input    | Layout  | CPUs | Merged ms | Reverse ms | vs merged |     95% interval | Reverse vs forward | Direct vs forward |
| :------- | :------ | ---: | --------: | ---------: | --------: | ---------------: | -----------------: | ----------------: |
| Checkout | Flat    |    1 |   1,945.8 |    1,903.0 |    -1.10% | -1.95% to -0.50% |             -1.93% |            -0.39% |
| Checkout | Flat    |    3 |   1,948.8 |    1,904.0 |    -1.92% | -2.70% to -1.37% |             -1.38% |            -0.33% |
| Checkout | Flat    |   10 |   1,891.0 |    1,864.1 |    -1.44% | -2.08% to -1.08% |             -1.97% |            -0.08% |
| Checkout | Fan-out |    1 |   1,392.2 |    1,358.7 |    -2.17% | -2.88% to -1.56% |             -0.88% |            +0.20% |
| Checkout | Fan-out |    3 |   1,087.4 |    1,037.2 |    -4.42% | -5.58% to -3.44% |             -2.05% |            -0.51% |
| Checkout | Fan-out |   10 |   1,129.0 |    1,115.6 |    -1.23% | -1.73% to -0.70% |             -0.52% |            +0.22% |
| Mixed    | Flat    |    1 |   1,282.4 |    1,236.3 |    -3.39% | -3.71% to -3.17% |             -0.73% |            +0.11% |
| Mixed    | Flat    |    3 |   1,262.6 |    1,198.2 |    -4.55% | -6.34% to -3.61% |             -1.43% |            -0.03% |
| Mixed    | Flat    |   10 |   1,233.2 |    1,195.9 |    -3.14% | -3.42% to -2.05% |             -0.78% |            +0.17% |
| Mixed    | Fan-out |    1 |   1,275.1 |    1,231.0 |    -3.71% | -4.91% to -2.93% |             +0.27% |            +1.29% |
| Mixed    | Fan-out |    3 |     980.5 |      930.5 |    -6.56% | -6.91% to -4.55% |             -0.90% |            +3.18% |
| Mixed    | Fan-out |   10 |   1,054.8 |    1,020.1 |    -3.18% | -4.27% to -2.72% |             -0.80% |            +0.30% |

For an additional distribution check, each row below averages the same
six CPU and layout combinations. The four common keys are `json`, `html`,
`jpeg` and `webp`. The JSON-only query repeats lowercase `json`, searches for
`application/json` and prints every result. The other four searches
include 20% misses, ask for text files and use native order. Even
among four-byte extensions, Direct changes whole-search time by
-0.28% relative to Forward (95% interval -0.55% to +0.06%). With
only JSON it costs 0.48% (95% interval +0.22% to +0.92%).

| Suffixes         | Reverse vs merged | Reverse vs forward | Direct vs forward |
| :--------------- | ----------------: | -----------------: | ----------------: |
| Three bytes      |            -4.19% |             -0.15% |            +0.57% |
| Four bytes       |            -3.62% |             -0.68% |            -0.28% |
| Four common keys |            -2.70% |             -0.55% |            +0.33% |
| All lengths      |            -4.44% |             -0.46% |            +0.16% |
| JSON only        |            -2.06% |             -0.32% |            +0.48% |

The CPU count is a hard affinity limit. A separate check sampled every
visible thread of all four builds during 24 runs. The single directory
used one thread even when more CPUs were available. With 1,000 directories
the peak thread counts were 1, 4 and 11, all inside the respective 1-, 3-
and 10-CPU sets. A larger thread count does not imply more available CPUs.

The following speedups use Reverse at both ends. Each ratio
compares the one-CPU time with the higher limit in the same mirrored
pair, then takes the median. Ratios above one indicate faster searches.

| Input    | Layout  | 1 CPU ms | 3 CPUs ms | 10 CPUs ms | 1 to 3 | 1 to 10 |
| :------- | :------ | -------: | --------: | ---------: | -----: | ------: |
| Checkout | Flat    |  1,903.0 |   1,904.0 |    1,864.1 |  1.00x |   1.02x |
| Checkout | Fan-out |  1,358.7 |   1,037.2 |    1,115.6 |  1.31x |   1.22x |
| Mixed    | Flat    |  1,236.3 |   1,198.2 |    1,195.9 |  1.02x |   1.04x |
| Mixed    | Fan-out |  1,231.0 |     930.5 |    1,020.1 |  1.33x |   1.20x |

The single directory receives little benefit from additional CPUs.
With fan-out, both mixes finish sooner with three CPUs than with ten.
A useful separate experiment would measure time waiting for ordered
output and worker queues as the number of active directories rises.

## What the lookup does

- **Length** stores the byte count in eight bits of each generated
  four-byte string reference. The remaining 24 bits address the string pool.
  This removes a search for a terminator while preserving the original index.
- **Forward** shares a single double-array trie across lengths. Each edge
  indexes a packed array with the node base plus an ASCII-folded byte.
  Checking the parent rejects nonexistent edges. Terminal entries hold a
  string reference. The filename still needs a separate scan for its last dot.
- **Reverse** follows the same kind of trie from the end of the name. It
  finds the extension boundary while matching and can reject an absent edge
  immediately. A final dot, an initial dot in a basename and a match without
  a dot must all keep the fallback behavior.
- **Direct** tests for four bytes and uses a separate generated index for
  those keys. Other lengths use the forward trie. The comparison uses an
  explicitly inlined lookup because the extra branch changed Clang's
  inlining decision in an earlier version.

The generator checks its representation limits. Dynamic vocabulary layers
continue through the ordinary merged index. The lean control has no compiled
database. The stored length alone changed elapsed time by +0.63% on Mixed,
+1.02% on alternating TXT and PNG names and +0.06% on Checkout. In the same
initial runs, Forward changed them by -3.35%, -1.89% and -0.68%, respectively.
These three sets each contain a flat case on one CPU and a fan-out case at
each CPU budget.

## Does a four-byte fast path pay for itself?

A packed binary search holds 248 keys in 992 bytes and stores the results
in a parallel array of the same size. Clang emitted 32-bit comparisons.
It still needed a sequence of dependent probes. A prepared lookup over
four-byte hits took 11.53 ns with that array, 5.47 ns with a trie for
that length and short lists for sparse lengths, and 4.26 ns with one
shared trie. These are medians from a single CPU. A control kept every
allocated ELF section identical apart from the build ID and 300 bytes of
selectors. Switching from a shared trie to length groups on four-byte inputs
then changed whole-search time by -0.03% with a 95% interval of
[-0.23%, +0.35%].

Direct indexing removes the dependent binary probes but still charges
every other name for the decision. Of 1,552 tracked names, only 76 have
four-byte extensions. The following repeat calls the real prepared
`TypeSnapshot::TypeForName` and consumes every answer. All three variants
receive the same shuffled input. Negative changes mean less elapsed time
relative to Forward.

| Input                       | Forward ns | Direct ns | Reverse ns | Direct vs forward | Reverse vs forward |
| :-------------------------- | ---------: | --------: | ---------: | ----------------: | -----------------: |
| Checkout                    |       3.59 |      3.74 |       2.91 |            +4.79% |            -18.34% |
| Checkout without four bytes |       3.68 |      3.86 |       2.93 |            +4.95% |            -20.18% |
| Four bytes                  |       4.27 |      3.93 |       3.68 |            -7.81% |            -13.84% |
| Three bytes                 |       3.85 |      3.86 |       3.30 |            -0.27% |            -14.08% |
| JSON only                   |       4.13 |      3.90 |       3.62 |            -5.82% |            -12.47% |
| All keys                    |       4.95 |      5.04 |       3.73 |            +2.09% |            -24.20% |

The relative cost on the checkout also held when the measurements were
split by order. Reverse took 18.53% less time when it ran before Forward and
18.26% less when it ran after. Direct took 4.13% and 4.68% more time.
The isolated test does not include walking, sorting or output.

A separate threaded test shared one immutable snapshot. The same
491,520 passes were distributed equally among one, three or ten workers.
Individual CPU masks and every result digest were checked. Each of three
seeds supplied three pairs of reversed rounds, with all nine combinations
interleaved. Times below are seconds for the entire lookup workload.

| Input                       | CPUs | Forward s | Direct s | Reverse s | Direct vs forward | Reverse vs forward |
| :-------------------------- | ---: | --------: | -------: | --------: | ----------------: | -----------------: |
| Checkout                    |    1 |     7.637 |    8.165 |     6.299 |            +7.30% |            -17.03% |
| Checkout                    |    3 |     2.652 |    2.841 |     2.181 |            +7.51% |            -16.95% |
| Checkout                    |   10 |     1.098 |    1.182 |     0.916 |            +6.85% |            -16.64% |
| Checkout without four bytes |    1 |     7.402 |    8.067 |     6.010 |            +8.66% |            -18.36% |
| Checkout without four bytes |    3 |     2.563 |    2.791 |     2.071 |            +8.51% |            -18.79% |
| Checkout without four bytes |   10 |     1.064 |    1.155 |     0.877 |            +8.57% |            -16.75% |
| Four bytes                  |    1 |     8.534 |    7.883 |     7.137 |            -7.90% |            -16.42% |
| Four bytes                  |    3 |     2.954 |    2.704 |     2.465 |            -8.27% |            -16.43% |
| Four bytes                  |   10 |     1.225 |    1.106 |     1.023 |            -8.52% |            -16.26% |
| All keys                    |    1 |     9.362 |   10.044 |     7.283 |            +7.52% |            -22.25% |
| All keys                    |    3 |     3.238 |    3.490 |     2.511 |            +7.60% |            -22.23% |
| All keys                    |   10 |     1.317 |    1.425 |     1.037 |            +8.37% |            -21.69% |

Across the 21 threaded blocks there was no swapping and estimated
background activity stayed below 0.10 CPU. The advantage for Reverse
on the checkout mix stays between 16% and 18% at all three CPU limits.
That is the saving on repeated calls with prepared data. The complete
search also pays for traversal, expression evaluation and output.

## Scope and controls

The comparison used the [optimized release configuration](linux-stdlib-lto-20261226.md)
on a ten-core Ryzen 9 9950X Linux VM with glibc 2.43, Clang and LLD 23.1.8,
libc++, `-O3`, x86-64-v3 and ThinLTO. Fixture storage was warm tmpfs.
The builds used system allocation and no profile training. These results
cover one host and one source distribution. Archives, cold storage and
different hardware may put different weights on lookup time.

- The merged, forward, direct and reverse stripped full binaries were
  8,193,400, 8,205,512, 8,208,440 and 8,206,472 bytes respectively.
  Reverse added 13,072 bytes to the full executable and reduced `.text`
  by 640 bytes. Every staged `.text` matched its unstripped source.
- The candidate passed 18 focused Bazel targets and 14 clang-tidy checks.
  Validation included 14 CLI scenarios on 2,484 filenames and 738 cases
  each for MIME and language handling. The prepared harness verified byte
  substitutions, including slashes, dots and non-ASCII bytes.
- For each CLI workload, two creation orders and two batches per order
  give 24 timed invocations per build and CPU limit. Each round includes every
  build once per CPU limit. The first round is a warmup. The next three pairs each run
  an order and its exact reverse. Earlier comparisons shuffled the CPU
  blocks separately. The final comparisons interleave all 12 build and CPU
  combinations in each round. Each occupies each position twice across the
  24 measured rounds. The audit checks timestamps, exact reversals, command
  flags, CPU masks and independent record oracles. After the timer stops,
  the final runs compare ordered flat results byte for byte and other
  results as sorted lists. Warmups also pass the original multiset check.
- Average the two log time ratios within a pair, take the median across
  pairs for each case, then average cases equally on the log scale.
  CLI intervals resample pairs 10,000 times within seed and batch,
  preserving the shared order across CPU limits. The prepared repeat
  uses three mirrored pairs for each of two seeds. Its intervals
  enumerate within-seed resamples. Intervals describe timing variation
  on the tested inputs.

The final grid contains 4,608 timed processes, including lean controls.
Each block covers all CPU limits for one input, batch and binary flavor.
The quiet estimate excludes blocks with swaps or at least 0.10 CPU of
estimated background activity. The last column instead excludes pairs
where either compared build ran twice in succession at the reversal.
Both checks compare full Reverse to full Merged.

| Set        | Quiet | Blocks | Swap pages |    All | Quiet only | No turnaround |
| :--------- | ----: | -----: | ---------: | -----: | ---------: | ------------: |
| Checkout   |     8 |      8 |          0 | -2.05% |     -2.05% |        -2.13% |
| Controlled |    40 |     40 |          0 | -3.40% |     -3.40% |        -3.37% |
| Mixed      |    16 |     16 |          0 | -4.10% |     -4.10% |        -4.16% |

## Measurements

- [Prepared lookups](linux-mime-lookup-20261227/lookup.jsonl.gz)
- [Mixed](linux-mime-lookup-20261227/trievar.jsonl.gz)
- [TXT and PNG](linux-mime-lookup-20261227/trietxt.jsonl.gz)
- [Checkout](linux-mime-lookup-20261227/triecode.jsonl.gz)
- [Repeat and controls](linux-mime-lookup-20261227/trieorder.jsonl.gz)
- [Key lengths](linux-mime-lookup-20261227/suffix.jsonl.gz)
- [Fixed layout](linux-mime-lookup-20261227/matched.jsonl.gz)
- [Joint checkout](linux-mime-lookup-20261227/rvnames.jsonl.gz)
- [Joint controlled](linux-mime-lookup-20261227/rvshort.jsonl.gz)
- [Joint mixed](linux-mime-lookup-20261227/rvmixed.jsonl.gz)

The files contain 4,110 timed prepared measurements and 7,488 timed CLI
invocations across all studies. The first record in each gzip stream
lists the columns and implementation names. The sample label is a zero-based index. Rows group observations by
CPU budget. Within a workload, seed and batch, the ordinal gives the
execution order across CPU budgets in joint runs. Time is in nanoseconds.
The first round of each batch is excluded from the estimates. CLI records
include the arguments. `$FIXTURE` replaces the temporary input directory.

For example, recompute the first mixed comparison from the repository
root with Python 3. This averages the four case estimates for `xff_full`.

```python
from collections import defaultdict
import gzip
import json
import math
import statistics

path = "docs/benchmarks/linux-mime-lookup-20261227/trievar.jsonl.gz"
groups = defaultdict(list)
with gzip.open(path) as stream:
    labels = json.loads(next(stream))["labels"]
    n = len(labels)
    for line in stream:
        batch = json.loads(line)
        if batch["flavor"] != "full":
            continue
        runs = batch["samples"]
        for j in (1, 3, 5):
            pair = []
            for r in (j, j + 1):
                times = {labels[s[0]]: s[1] for s in runs[r * n:(r + 1) * n]}
                pair.append(math.log(times["forward"] / times["merged"]))
            groups[batch["phase"], batch["cpus"]].append(statistics.mean(pair))
assert len(groups) == 4 and all(len(x) == 12 for x in groups.values())
print(f"{100 * math.expm1(statistics.mean(map(statistics.median, groups.values()))):+.2f}%")
```
