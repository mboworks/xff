# xff - Parallel Traversal Design

> Detailed spec for parallel directory traversal and `--sort` (issue #43).
> **Refines** `design.md` section"Cross-cutting concerns" (Determinism). Where the two
> differ, this document is authoritative for traversal/ordering specifically.
> Status: **Implemented** / 2026-06-27 / Org: MBO Works

## Purpose

The directory walk is the hot path and it is IO-bound: most time is spent
blocked in `readdir`/`lstat`, not in CPU. Running it across several workers
hides that latency and is the single biggest performance lever for xff,
especially on deep trees and high-latency (network) filesystems.

Parallelism must not cost correctness. Three things are trivially correct in the
current sequential walk and must stay correct under concurrency: deterministic
output (when asked for), the `-prune`/`-quit`/`-depth` control semantics, and the
exit-code model. The VFS layer is already contractually safe to call from many
threads (`vfs::FileSystem`), so the foundation is ready.

## v1 scope (what shipped first)

The first implementation (engine PR for #43) takes three deliberate simplifications
of the design below; each has a noted follow-up:

- **The worker pool parallelizes `readdir`+`lstat` only.** The visitor (evaluate +
  emit + exec + capture + summary) runs on the single coordinator thread in `--sort`
  order, so that whole pipeline stays single-threaded and unchanged (`run.cc`
  untouched) - the only new concurrent code is the pool, whose jobs are pure
  (path -> stat'd listing) and touch just the thread-safe VFS and a mutex-guarded
  queue. Per-worker parallel evaluation is a later option if profiling wants it.
- **The ordered modes are deterministic.** Siblings are consumed in sorted order
  (reads still overlap via prefetch), so `dir`/`subtree`/`tree` are reproducible
  across runs and machines. Streaming subtrees strictly by completion order (lower
  latency, nondeterministic) is a later refinement.
- **Parallelism and sort were opt-in in the first implementation.** The shipped
  style-scoped defaults now give `xff` bounded parallelism plus `dir` ordering;
  `find` and `rg` use every detected core plus `none`. Explicit `-j` / `--jobs`
  and `--sort` values override those defaults.

## Architecture

A bounded directory-read worker pool with a single coordinator:

- Workers read directories and fetch metadata. The coordinator keeps up to four sibling
  requests per requested worker at each recursion level and consumes them in traversal order.
  Nested levels and the size of each listing still affect total memory. A sufficiently wide
  read-only listing can overlap its remaining visits with a single child's directory read.
  On Linux, a wide set of siblings can [leave a CPU for the coordinator](benchmarks/directory-fanout-20261223.md)
  until reads start blocking.
- In pre-order walks with lazy or no file metadata, a names-only backend can return
  [owned name segments](benchmarks/segmented-listings-20261223.md) directly for `none`,
  `roots` and `dir`. The `--rg` standard input wrapper
  [forwards compact directory reads](benchmarks/rg-compact-names-20261224.md) to the host.
  The walker gathers required metadata in encounter order. For `dir`
  the coordinator [sorts references to those names](benchmarks/sorted-names-20261223.md)
  together with the indices of their metadata, so failed lookups surface in visit order.
  Native child order needs no index. For a serial read, the first 128 mandatory lookups
  need no counting pass. If more are needed, the reader counts all the required lookups
  from the type hints once and reserves the remaining storage. The walker releases the
  index and segments before descending into the retained subdirectories. The glibc reader
  retains one 32 KiB scratch buffer per reading thread until thread exit. Both listing
  formats copy the component bytes before the next block read.
- A coordinator listing with at least 512 missing eager observations can use 128-entry stat
  chunks in the same pool. The Linux read-only path can also use these chunks for at least
  512 directory hints with no other entry types. Each job fills a distinct range of metadata
  in the original order. At most one chunk per worker is pending. The coordinator joins them
  before their borrowed storage goes out of scope. Workers never wait for nested jobs.
  Owned mounts and archive members stay out of this path.
- The coordinator alone recycles consumed request slots. Abandoned directory requests can
  finish on a worker, so their slots return through a separate list under the queue lock.
- The coordinator applies traversal controls and writes the output sink in traversal order.
  For a prepared path listing with no pruning or discovery filters, it
  [selects the listing visitor once](benchmarks/listing-visitor-20261223.md) before the walk.
  File type rules such as `--file-type=cpp` can still reject individual files even when the walk
  cannot prune a directory. Filtered walks apply those rules before calling the same listing code.
  Independent content predicates and rg content searches can evaluate in a separate bounded worker
  pool; all stateful expressions, mutations and execution actions retain the coordinator evaluator.
- Content matching schedules chunks of four owned entries, so clustered expensive files can use
  several workers. Decision-only batches hold at most 1,024 entries; matching-line output retains
  the smaller 256-entry bound. Fewer than 64 entries avoid initial thread startup, and tails below
  16 run inline even after a pool exists. Later larger batches can grow the pool up to the worker
  allowance. Completed results return in input order, including a trailing path-only print action.
  Cheap name/type matching stays inline to avoid scheduling overhead.
- Eligibility comes from audited descriptor capabilities, not names: only independent tests
  without metadata predicates, mutable run state or safety effects qualify. Reductions, templates
  and colored output can consume metadata on the coordinator after eligible filters run in workers;
  their eager metadata demand does not itself disable workers. Filesystem-native case probing and
  result-set controls still use the general evaluator. Archive-root probing
  does not disable host-file parallelism: mounted/archive-member entries flush pending host results
  and use the serial evaluator. Both paths keep the same VFS and safety preflight.
- Workers own each entry's content snapshot and rendered output. Predicates and match output reuse
  that snapshot; source bytes are released when evaluation finishes. A snapshot reserves inline
  cache storage but constructs its cache state only when a content consumer uses it. The
  [lazy-state measurements](benchmarks/lazy-content-state-20261107.md) record the size/performance
  tradeoff. When templates or histograms request hashes or line counts, selected workers derive
  those values from bytes already loaded and
  move only requested caches to the ordered coordinator. A separate result-indexed vector exists
  only when values are requested; raw content never crosses this boundary. Streaming sources without
  loaded snapshots and result-limited listings keep lazy coordinator reads. The batch retains rendered
  records for ordered emission. Full line/context output buffers each input; filename/count/quiet
  selection streams where the VFS supports it, retaining the longest line and draining the source
  for binary/error checks. Neither the entry-count batch bound nor streaming limits record size.
- Eligible host content output shares one `N`-participant CPU allowance between matcher workers
  and the coordinator. Each producer borrows once per generation. It returns its unit while
  blocked on output credit and reacquires after dropping the credit mutex, including cancellation
  drains. The coordinator returns its unit while awaiting results and borrows for collection or
  ordered publication. Directory-read I/O retains its independent existing limit; this is not one
  global `N`-operation budget. No per-file timer or CPU-admission lock is added.
- Output volume already produced selects batch publication or overlap with one collecting input
  batch. Unknown or small output starts batched. Input text admission uses actual owned capacity,
  with one oversized record alone. Output slots have 4 KiB grants plus an 8 MiB shared excess
  allowance, charged for old and new allocations during growth. The ordered head may exceed that
  allowance so whole-file validation can finish. Fixed slot storage, source/decoder buffers,
  derived caches and renderer temporaries remain separate; this is not a process-memory cap.
  Full-file binary/late-error validation precedes publication. Serial archive and traversal-error
  boundaries drain prior host output. Cancellation wakes credit waiters and drains producers
  before input or filesystem ownership can be recycled.
- Each worker binds native and output RE2 state once to avoid shared DFA-cache contention. PCRE2
  workers share compiled patterns and reuse private match scratch, with bounded retained interpreter
  heap frames and independent reentrant leases. Entry content and lazy metadata have one owner and
  need no additional locks.
- A listing future may retain a completed directory read until the coordinator
  reaches it. No worker emits a match and no traversal sort collects all matches.

Comparison collects both trees before comparing pairs. Strictly increasing relative paths need
neither a duplicate index nor a final sort. On the first repeated or out-of-order key, the walk
indexes its existing entries and keeps the first occurrence of each path. Directory order alone
cannot guarantee global path order.

Comparison evaluates eligible large regular-file pairs in batches of at most 64. With one job the
caller evaluates each pair directly in input order. Larger worker counts also use this loop for
small batches and archive or owned sources. Only parallel batches claim work through an atomic
index. Each pair owns persistent read cursors and can retain small patch inputs up to 64 KiB per
side. The coordinator publishes sorted results, summaries and patches.

## `--sort` modes

Six modes, separating root order from order below each root. `name` stays an alias for `dir`
(back-compat with the current `SortOrder::kName`).

| `--sort`  | Root order   | Order below each root                         | Result buffer |
| --------- | ------------ | --------------------------------------------- | ------------- |
| `none`    | command line | filesystem order                              | none          |
| `dir`     | command line | sorted child blocks, then their descendants   | none          |
| `subtree` | command line | sorted files, then contiguous sorted subtrees | none          |
| `tree`    | command line | sorted depth-first                            | none          |
| `roots`   | sorted       | filesystem order                              | none          |
| `global`  | sorted       | sorted depth-first                            | none          |

- **`none`** - retain command-line root order and each directory's `readdir`
  order. The coordinator, not a worker, visits entries, so workers do not race to
  emit; the filesystem order itself is simply unspecified.
- **`dir`** - each directory emits its complete direct listing (files **and**
  subdirectory entries) sorted as one block; the listing-blocks of different
  directories are then descended in that same order. A directory's direct children
  are ordered, but the result is not lexicographic depth-first.
- **`subtree`** - each directory emits its non-directory entries sorted, then
  inlines each descendable directory or container subtree contiguously in sorted
  child order. The coordinator emits each subtree directly; it does not retain a
  subtree's output in memory.
- **`tree`** - each root is path-ordered (subdirectories sorted into position
  too), fully reproducible across runs and machines. Root operands retain
  command-line order, so several roots do not form one global lexical order.
  This mode sorts directory listings; it does not collect all matching results.

- **`roots`** - stable-sort root operand spellings, then walk below each root
  exactly as `none` does. This makes root processing predictable without paying
  for sorted directory listings; roots are not canonicalized before sorting.

- **`global`** - stable-sort root operand spellings, then walk each root as
  `tree` does. The ordering key is hierarchical: operand spelling first, path
  within that root second. Duplicate and overlapping roots remain separate walks
  and may repeat paths.

All modes materialize the current directory's listing with the metadata its consumers need. With `-j > 1`, the
walker may additionally hold listings read ahead for its child directories. That
is traversal read-ahead, not matched-result buffering, and it does not change the
coordinator's visit order. Result formats have a separate buffering policy:
plain/nul/jsonl/csv/tsv stream, aligned/Markdown use `--buffer`, and tree-format
output builds its complete display tree. `--sort=score` is also separate: it
buffers and ranks the implicit listing after evaluation, while side-effecting
actions still occur in traversal order.

## Parallelism control

A single knob, `-j N` (long form `--jobs`), configures independent limits: up to
`N` directory-read workers, up to `N` eligible content-matcher participants (including
coordinator collection/publication when the content-output pipeline is active), and at most
`N` outstanding semicolon-form `-exec`/`-execdir` children. These are separate
limits, not one shared `N`-operation budget. Content matching does not run alongside
execution actions in the same expression. `-j 1` makes each part synchronous.
For `--compare` this includes collecting both inventories on the caller, left
then right, even when the first walk reports errors. With more than one job
the two walks may overlap. The [comparison measurements](benchmarks/serial-comparison-20261222.md)
use matched one-CPU and four-CPU limits and explain the cost of enforcing one job.
`-j all` (`--jobs=all`) uses every detected core (`hardware_concurrency()`) for
each limit, regardless of the active mode's default.

Under `-j > 1` the serial `-exec ... ;` / `-execdir ... ;` form launches its child
on a bounded runner (at most `N` outstanding) instead of running it synchronously.
Because the child's exit status is not yet known when the action returns, the action
reports success on launch, so its truth value cannot gate a predicate to its right
(e.g. `-exec a \; -exec b \;` or `-exec test \; -print`). This matches find's exit
model: find's `;` form is a predicate whose nonzero exit makes only the action false
and never raises find's own exit status (verified against BSD and GNU find), so
nothing observable is lost at the exit-code level - the children are still reaped at
the end-of-walk drain. Use `-j 1` for find's strict synchronous, status-gating
semantics. The `+` batch forms are unaffected: they always accumulate and flush once
at end-of-walk, and a nonzero exit there does raise the exit status, as in find.

When `-j` is omitted the default is **style-scoped**. Invocation name and the
last explicit `--config=find|xff|rg` selector choose the style (see
design-config.md):

| Style  | Workers (no `-j`)          | Default `--sort` |
| ------ | -------------------------- | ---------------- |
| `find` | all cores                  | `none`           |
| `xff`  | `max(1, min(cores-1, 15))` | `dir`            |
| `rg`   | all cores                  | `none`           |

- The `find` and `rg` styles saturate cores and leave traversal order unspecified.
  All cores = `hardware_concurrency()`.
- `xff` is the good-citizen style: leave a core for the pipe consumer, cap
  at 15 to avoid oversubscription on many-core hosts, floor at 1 for single-core,
  and default to `dir` so output is nicely sorted out of the box.
- `-j N` overrides the worker count in every style; `--sort=...` overrides the
  default ordering in every style.

## Batching non-interactive stdout

The CLI streams initial output through the existing stdout buffer. A record
that reaches the 16 KiB budget activates a separate heap buffer for eligible
non-interactive output. Use 64 KiB with a single worker or at least eight
workers to cut pipe handoffs. With two through seven workers, 4 KiB batches
let the coordinator resume feeding a smaller reader pool sooner. The choice
uses the resolved job count, including style defaults.

Records of 4 KiB or more flush pending bytes and bypass the extra buffer.
Explicit flushes and diagnostics tied to stdout also flush it. Later small
records can stay pending longer in the larger batches. Terminals, pagers,
interactive expressions and quiet runs keep their existing paths. See the
[serial listing measurements](benchmarks/serial-listing-output-20261223.md).

## Follow-up insight: stage-specific concurrency controls

Status: design insight and open work, not implemented flags or a change to the
bounded-frontier experiment in PR #997. Track the work under
[Stage-specific concurrency and execution scheduling](../TODO.md#stage-specific-concurrency-and-execution-scheduling).

One worker number cannot express all useful combinations. A user may want concurrent
directory discovery while running external commands one at a time, or many independent
commands while keeping directory I/O deliberately narrow. Directory reads, eager metadata,
content evaluation, file comparison and external processes have different costs and
dependencies; scheduling should distinguish these roles rather than conflate their limits.

Directory concurrency is also a filesystem/hardware policy, not simply the detected CPU
count. High-latency network storage can benefit from tens of concurrent directory operations;
the motivating user report described roughly 50 busy cores in a datacenter. A laptop or PC
may reach diminishing returns with only a few readers, with roughly three suggested as a
starting point for measurement, not a universal limit. Neither example supplies a default
or a measured XFF acceptance result. Explicit I/O concurrency must not be silently clamped
to the logical CPU count, and an automatic policy needs native evidence across storage types.

Explore a `--jobs-*` family for separate stage limits, retaining `--jobs` as the convenient
existing control. Illustrative spellings are `--jobs-walk`, `--jobs-match`, `--jobs-compare`
and `--jobs-exec`; these are not accepted CLI options. Decide where eager metadata belongs,
whether `--jobs` becomes a fallback or remains an aggregate ceiling when overrides are
present, what counts as a participant, and how `all`, defaults, repeated options and INI
configuration interact. Preserve existing behavior when no new control is requested.
Do not ship provisional spellings as stable flags: unsettled spellings require the
repository's `--unstable=NAME` gate and complete registry-driven documentation when implemented.

Worker limits and admission thresholds need separate tuning. PR #991's fixed 64-sibling
gate is an experimental policy, not a filesystem-independent optimum: a small slow frontier
may justify concurrency while a larger cached frontier does not. Explore jobs-family controls
for explicit serial directory operation and minimum independent work or estimated cost,
accounting separately for cold worker creation and warm dispatch. Overrides must preserve
effect dependencies, bounded queue/storage ownership and command-wide resource limits.
Do not settle a CLI spelling or a default from the current memory-backed Linux pilot alone.

Tuning needs scheduling evidence without becoming a separate intrusive workload. The target
is opt-in, super-low-overhead analysis, selected once during command setup so disabled runs
keep their normal inner loops: no diagnostic flag checks, timers, counters, extra atomics
or diagnostic allocations per entry. Prefer a separate instrumented execution path or another
design that demonstrably preserves that property; a disabled boolean tested on every entry
does not meet it. No zero-cost claim follows merely from making the option default-off.

When enabled, collect bounded worker-local or per-role aggregates from information already
available: directory fan-out, remaining useful work, admission/refusal reasons, cold versus
reused workers, queue depth/pressure and caller participation. Distinguish measured quantities
from cost-model predictions. Coarse phase boundaries or explicitly sampled timing can explain
waiting and utilization, but per-file timers and shared hot counters need measured justification.
Do not add filesystem reads/metadata probes, start workers solely for diagnostics, reorder
execution, or retain an unbounded list of paths or events. Preserve ordinary stdout and its
ordering; define a separate diagnostic destination and bounded output contract. Consider
extending an existing explain/summary interface rather than inventing a namespace of flags.

Qualify analysis as a feature in its own right: output identity, effects, concurrency and
cancellation must match with diagnostics off/on. Inspect disabled compiled hot paths and
compare disabled execution against an uninstrumented baseline; separately measure enabled/off
overhead with retained raw samples on native Linux and macOS and local, slow and network
storage. Declare the sampling and overhead budget before acceptance, and report any remaining
perturbation. Super-low overhead is sufficient for tuning; an unverified "non-intrusive" label
or instrumented timings pooled into clean acceptance measurements are not.

Serial external execution and synchronous expression evaluation are different contracts:

- A bounded ordered execution queue with one persistent runner can serialize external
  commands while independent directory discovery continues. More runners or outstanding
  children can serve explicitly parallel execution. Queue depth, retained bytes, running
  child processes and runner threads need distinct accounting and backpressure.
- Strict synchronous `-exec ... ;` evaluation must wait for the child's exit status before
  evaluating a dependent expression continuation. A serial queue alone does not restore
  that truth value. Preserve `-a`/`-o` short-circuiting, chained actions and conditional output;
  never silently substitute the existing parallel mode's success-on-launch semantics.
- Prune, quit, post-order, stateful reductions, captures and filesystem-changing actions
  introduce barriers. Apply each required decision before releasing dependent traversal or
  effects. Safe directory read-ahead need not disable all concurrency, but speculative
  reads must not become visits or actions in a pruned subtree. Arbitrary child commands
  cannot be assumed pure or independent of later filesystem observations.

Full multithreading should mean an explicitly bounded pipeline of independent work, not
unbounded recursive walks or a new thread for each entry. Evaluate one command-owned executor
with role-aware admission versus coordinated persistent stage pools. In either design, record
aggregate resource bounds, retain worker-private evaluation state, keep ordered publication and
borrowed-state lifetimes safe, and prevent blocked I/O from consuming every execution/CPU slot.
Workers must not submit work to their own bounded pool and then wait for it. Concurrent process
management must reap its own child identities rather than let a generic reaper consume children
owned by captures or another runner.

Qualification must cover the useful mixed cases: narrow local discovery with parallel CPU work,
high-concurrency network discovery, serial commands with concurrent discovery, strict
exit-status-dependent execution, and explicitly parallel commands. Verify actual thread/child
counts, ordering, exactly-once effects, cancellation, failure propagation and queue/storage
limits. Measure cold startup, steady-state reuse, task size, throughput, first output and peak
memory on native Linux and macOS, including slow/network storage. More threads or hosted CI
success alone cannot establish a performance improvement or a portable default.

## Concurrency correctness

- **`-prune`** - the coordinator evaluates the entry and suppresses descent when
  the visitor returns prune. When it drops a speculative request, the pool removes
  the queued index under the dispatch mutex before reusing the slot. A worker that
  has already claimed the read may finish it. No entry from the pruned subtree
  is visited or acted upon.
- **`-quit`** - the coordinator stops visiting entries immediately. As read-ahead
  requests unwind, the same cancellation rule applies to each queued sibling.
  Workers finish any claimed reads before the pool returns. Their results are
  ignored and no new expression actions run. Exit status follows the normal model.
- **`-depth` (post-order)** - children before parent. The ordering layer holds a
  directory's own visit until its subtree has been emitted; under `none` this
  still means a parent waits on its descendants' completion.
- **`-maxdepth`/`-mindepth`/`-xdev`** - per-entry decisions, unaffected by
  concurrency.
- **Exit-code model** - per-path errors are reported through a thread-safe error
  sink and folded into the final status (design.md "Exit-code model"); a partial
  failure still yields the right nonzero code.
- **Thread-safety** - `vfs::FileSystem` is already documented thread-safe. The
  coordinator evaluates stateful expressions and writes the emit sink, capture map,
  and `--summary` accumulators. Matcher workers evaluate audited independent expressions and buffer
  entry output privately; directory-read workers never touch those objects.

## ThreadSanitizer

As soon as the walk is multithreaded we add a TSan run. TSan is mutually
exclusive with ASan, so it is a **separate** `--config=tsan` in `.bazelrc`
(`-fsanitize=thread` copt/linkopt, `TSAN_OPTIONS=halt_on_error=1`, the symbolizer,
mirroring the `asan` block) **and** its own `tsan` CI job wired into
the `done` gate. It lands in the same PR that introduces threads (it is a no-op on
single-threaded code). The `asan` config also runs UBSan as of #138.

## Implementation history

The traversal was delivered incrementally:

1. **Worker pool + `--sort=none`** - parallel walk behind the existing sink, plus
   the `tsan` config and CI job (threads arrive here, so TSan does too).
   The sequential walk stays available via `-j 1`.
2. **Ordering layer + `--sort=dir`** - generalize `SortOrder::kName` to `kDir`
   over the parallel walk (per-directory sorted listing blocks).
3. **`--sort=subtree`** - files-first contiguous-subtree traversal (`kSubtree`).
4. **`--sort=tree`** - sorted depth-first traversal within each root (`kTree`).
5. **`-j` / `--jobs` + style-scoped defaults** - the flag and the per-style
   worker-count and default-`--sort` wiring.
6. **`--sort=roots|global`** - stable root ordering, either alone or combined
   with tree ordering below each root.

## Metadata demand

The engine derives metadata demand once from descriptor capabilities and active output consumers:

- **Never:** names, known entry types and content predicates do not fetch full per-file metadata.
- **On demand:** a cheap predicate before a metadata predicate (for example `-name '*.cc' -size +1k`)
  fetches metadata only if evaluation reaches that predicate. Success or failure is cached per entry.
- **Always:** unconditional metadata predicates or consumers such as summaries, metadata templates,
  comparison and colored listings retain eager metadata, including parallel directory prefetch.

Roots, directories, unknown directory-entry types and followed symlinks still fetch metadata for
correct traversal, mount boundaries and loop detection. Metadata failures stop evaluation of that
entry; an OR branch cannot turn the failure into a match or execute an action. Missing entries honor
`-ignore_readdir_race`. A metadata-free listing can report an entry observed by directory enumeration
without an additional existence check, just as a name-only directory listing can race with removal.
New descriptors conservatively require basic metadata until explicitly audited; birth-time consumers
also declare `needs_birth_time`.

Implicit `--template` output uses stat requirements from compiled field bindings. Literal text,
lexical path components and supplied context values do not force full metadata; mixed output
such as `{name}:{size}` still does. New or unclassified bindings, content, symlink-target and type
fields remain conservative. Expression, reduction, color and traversal requirements stay independent.
Lexical templates have the same directory-entry semantics as ordinary metadata-free listing.
Fuzzy-score collection is independent of stat demand, so `{fuzzy}` keeps its evaluated score.
Column output remains eager: [qualification found a Linux multi-directory cost](benchmarks/compiled-field-stat-demand-20261107.md)
when lexical columns used the same admission policy. The template-only policy avoids that change;
its measured gains and remaining costs are documented there too.

Field selection is independent of eager versus lazy demand. Ordinary traversal and size, owner,
mode and modification-time consumers request portable stat fields. Birth-time predicates and compiled
`{btime}` fields request creation time too; arbitrary entry callbacks retain complete metadata.
Linux basic requests use `stat` or `lstat`, with the directory-relative option below.
Creation-time requests use one `statx` lookup for basic fields
and birth time, with a portable fallback when unavailable or incomplete. macOS already supplies birth
time in ordinary stat results, so it needs no extra call. The request is resolved once per walk;
a walk containing a birth-time consumer requests that field whenever its metadata is loaded.

Fuzzy predicates compile the extended query once. A truth-only lookup skips ranking work;
quality thresholds, `{fuzzy}`, result-set selection and score ordering retain scored evaluation.
Deferred-expression memoization is allocated only when the expression contains a deferred consumer.

When the coordinator reads a compact listing synchronously, it can keep that directory open for
on-demand, non-following basic metadata. The local backend uses `fstatat` with
`AT_SYMLINK_NOFOLLOW` on the enumerated child name. This avoids resolving every ancestor for
every match. If another process replaces a parent, these lookups still see the original directory.
The full path remains available for diagnostics and for the usual path length checks. Content
reads and later descent still resolve paths independently. This does not provide a tree snapshot.

The handle closes before descent or on early exit. Queued sibling listings close their handles
during enumeration. Commands that can execute programs or mutate files, requests for birth time,
and backends that only supply names keep path-based lookups.

The coordinator owns lazy metadata after a directory-read future hands off its listing.
A successful lookup with an unchanged type stays in the visit. Errors and changed types stay
in the listing so a newly discovered directory can still be traversed. Matcher workers
receive owned entries without lazy loaders, and their eligibility excludes metadata predicates.
Presentation may consume the eager metadata carried by those entries after matching completes.
