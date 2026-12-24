# TODO

## Comparison and diff audit follow-ups

- [x] Produce Git-applicable comparison patches for empty files, binary updates, symlinks, executable
      capability changes, and file/directory/type replacements; verify forward/reverse Git application.
- [x] Make `--no-ignore` disable ordinary explicit `--ignore-file` sources consistently with help;
      verify both aliases, both argument orders, CLI pattern independence, and comparison patches.
- [ ] Decide hard errors versus intentional absence for missing/unreadable explicit `-diff` / `-rdiff`
      TARGETs; keep `/dev/null` as the explicit absence sentinel.
- [x] Reject nonempty explicit CLI normalization without a file-diff consumer before actions;
      retain exact comparison, dormant config defaults, empty resets, and advisory explain output.
- [ ] Replace full-tree comparison inventories with bounded directory-by-directory comparison;
      preserve deterministic ordering, summaries, ignore scopes, and parallel comparison semantics.

## Diff direction and output path transformations

Design: [`docs/design-diff-paths.md`](docs/design-diff-paths.md).

- [x] Specify old/new direction, `-rdiff`, root-relative labels, and the eight global options.
- [x] Implement shared compiled rewrite programs and strip/root/rewrite/prefix mapping.
- [x] Render reverse Git creation/deletion patches and map action/comparison labels.
- [x] Complete collision, integration, help, formatting, and full-suite verification.

## Comparison ignore policy

- [x] Add repeatable `--compare-ignore-file=PATH` and left/right specializations: explicit files, including absolute paths outside
      the compared trees, apply in order relative to both roots or their selected side. CLI include/exclude rules take
      precedence; explicit comparison rules outrank ordinary ignore files and auto-discovery.
      Reject empty paths, missing/unreadable files, and use outside comparison mode.

- [x] Add `--compare-ignore=none|left|right|respective|union` for auto-discovered ignore stacks.
      `respective` preserves independent per-tree rules; `left` / `right` use one side's stack on both;
      `union` excludes a relative path from both when either stack excludes it; `none` disables the
      auto-discovered stack. Explicit `--ignore-file`, `--include`, and `--exclude` remain unchanged.
      Full-stack root-relative matching, including nested files, is covered by comparison tests.

## Prepared expression execution and optimizer

Detailed scope, data-structure audit, benchmark matrix and decision gates:
[`docs/design-expression-program.md`](docs/design-expression-program.md).

- [ ] EP01: Inventory evaluator operands/effects; add source-node identities, conservative
      optimization properties, an isolated equivalence oracle and preparation/execution baselines.
      Initial contract/oracle and 72-case in-memory baseline are implemented; CI evidence and
      expanded selectivity/error/state coverage remain before the stage is complete.
- [ ] EP02: Bind predicate handlers once through registry-derived semantic IDs; measure a bound-tree
      executor against current name-dispatched evaluation before changing control flow.
      Experimental BoundExpression resolves registered handlers once, caches fuzzy-only subtree
      properties and shares control semantics with the reference tree. Both run the trace oracle;
      two native CI sessions show consistent kernel gains. Whole-engine qualification and
      the production adoption decision remain pending.
- [ ] EP03: Prepare invariant operands and indexed worker matcher state; preserve validation timing,
      conditional metadata, dynamic values and errors; report remaining per-entry parsing.
      The typed scalar candidate and three-way oracle/270-case benchmark are implemented;
      The follow-up adds indexed worker matchers and a 333-case matrix. CI qualification,
      production-driver integration and the remaining audited families stay open.
      On-demand worker slots now address the measured eager regex-fork startup cost; the eager
      comparison remains in both kernel and whole-engine benchmarks. Adoption awaits native
      setup/hot-loop/storage measurements. Prepared recursion is now selected for production CI
      qualification, with coordinator matcher reuse and private lazy concurrent-worker state.
      Remaining audit candidates include first-limit decoding, MIME case normalization,
      peer-path/expected-hash template compilation, hash spec resolution and diff option/regex
      preparation. Keep entry-dependent rendering and conditional observations dynamic; measure
      these families separately before deciding on additional run-owned records.
      The [immutable predicate-guard follow-up](docs/benchmarks/prepared-predicate-guards-20261109.md)
      has native full/minimal qualification on both hosts, including retained slower controls.
      It preserves conditional metadata/effect handling and does not complete the remaining
      operand families or the broader EP03/O15 requirements.
- [ ] EP04: Compare contiguous opcode and bound-function programs; lower audited boolean control flow,
      reuse scratch and preserve source mapping, with explicit whole-expression fallback coverage.
      The switch/function pilot, branch-selectivity cases and storage-reuse tests are implemented;
      CI measurements and layout selection remain open.
- [ ] EP05: Complete fuzzy/unknown/error/action/deferred semantics; preserve exactly-once effects,
      VFS safety, coordinator ownership and bounded suspended-entry memory.
      Iterative scored/deferred candidate uses reusable worker frames and sparse source-keyed
      replay memoization; complete oracle and evaluator variants plus scored kernels await CI.
      Internal whole-engine selection now routes serial, pooled and deferred evaluation through
      the candidates, with isolated output/read/effect comparisons and a 250-case native matrix.
      CI qualification, production selection and complete integration coverage remain pending.
      The engine oracle now includes layered system/user/explicit INI composition, final CLI
      case/grammar/block-size overrides, rg transitions, mandatory deletion blocks, and mounted
      archive-member output, prune/quit and scored replay. These cases passed #971's native CI;
      this does not prove every combination listed in the full plan.
- [ ] EP06: Measure deterministic constant folding, jump simplification, selected fusion and proven
      value reuse independently; keep reordering behind a stronger equivalence proof.
- [ ] EP07: Qualify the winning executor on native macOS ARM64 and Linux x86-64; update --explain,
      self-documentation and performance evidence; enable only measured, semantically complete paths.
      Phase allocation diagnostics now cover parsing through teardown using isolated ASan hooks;
      all 162 phase cases and calibration passed the ASan job in run 37240327400; XML/JSON artifacts
      preserve the tested revision and explicitly identify their diagnostic-only scope.
      ASan counts qualify only the instrumented regression test; native allocation profiling remains
      open. Requested bytes are separate from retained storage, peak RSS and release timing.
- [ ] Close the evidence gaps in [the expression qualification audit](docs/expression-qualification-audit.md):
      native allocation/suspended-memory accounting, extended cheap-expression/selectivity cases,
      durable raw-data/decision publication, and the remaining invariant operand audit. Do not count
      ASan diagnostics as production measurements or artifact upload as permanent publication.
- [ ] Evaluate adaptive worker activation using pending work and occasional batch-level costs;
      distinguish cold startup from waking an existing pool. Record actual created threads and test
      early termination, small tails, empty siblings and heterogeneous content. See the adaptive-worker
      section in `docs/performance-analysis.md`; keep current thresholds until native measurements
      justify a change. This follow-up does not delay the verified expression stack.
- [ ] EP-S01: Evaluate experimental constexpr FrozenMap/Set using MBO PR #553 at
      `9d11197da77646e4fa98aa69f5340a636cde2e6f`, outside XFF's current pin. Fambo replaces the
      former FNV string hash and brings the measured 64-key sparse mixed lookup to about 6 ns;
      the earlier blanket negative assessment no longer applies. Compare default fambo and simple
      registry-specific hash candidates against the sorted/probing/unordered baselines. Prove
      collision-free placement for each mode's known keys; retain exact equality for unknown input.
      Measure actual aliases/misses, sparse/minimal placement, compile-time/storage cost and whole
      parser commands on both platforms. This does not block EP01-EP07; the prepared per-entry
      executor must avoid name lookup altogether. Adopt only after an XFF workload win.
- [ ] EP-S02: Revisit experimental MBO interning for dynamic names only when a concrete consumer and
      measurements justify a dependency update; prefer existing strong IDs and indexed execution slots.

## Stage-specific concurrency and execution scheduling

New insight from the PR #997 review, recorded without changing that PR's bounded-frontier
scope or declaring new flags implemented. See
[the parallel design follow-up](docs/design-parallel.md#follow-up-insight-stage-specific-concurrency-controls).

- [ ] JC01: Design a `--jobs-*` family separating directory I/O, matching/comparison and external
      execution. Decide eager-metadata ownership, caller-inclusive counts, role versus aggregate
      ceilings, `--jobs` fallback/override precedence, `all`, defaults and INI/repeated-option behavior.
      Preserve existing commands without new controls; illustrative spellings are not stable APIs.
      Use an `--unstable=NAME` gate if implementation begins before spelling is settled, and add
      registry/help/man/reference documentation and parsing/configuration tests in the same change.
- [ ] JC02: Separate one-at-a-time queued command execution from strict synchronous expression
      evaluation. Permit independent directory discovery alongside a single persistent execution
      runner; retain child-exit-status gating, short-circuiting, chained actions and conditional
      output when synchronous semantics are requested. Define explicitly parallel execution without
      silently adopting success-on-launch semantics or changing `-exec ... +` batching.
- [ ] JC03: Audit traversal/effect dependencies before enabling a fully concurrent pipeline.
      Preserve prune/quit/depth, captures, reductions, mutations and ordered output; distinguish
      speculative reads from visits/actions and never assume arbitrary external commands are pure.
      Define cancellation/draining and failure propagation with exactly-once effect controls.
- [ ] JC04: Compare role-aware shared execution with coordinated persistent stage pools. Reuse threads,
      reserve useful CPU/execution capacity despite blocked directory I/O, forbid nested pool waits,
      and bound queued work, retained results and execution arguments with backpressure. Track threads,
      participants and outstanding children separately; concurrent runners/captures must reap only
      their own child identities. Verify ownership and concurrency limits with sanitizer controls.
- [ ] JC05: Qualify filesystem/hardware-dependent directory concurrency rather than use CPU count
      or a universal small-reader cap as a proxy. Test few-reader local laptop/PC cases and tens-of-reader
      network cases, including the user's roughly three-versus-50 concurrency examples as hypotheses,
      not measured XFF defaults. Allow explicit I/O limits beyond detected cores; evaluate adaptive
      admission from remaining work, observed latency and queue pressure with bounded probing.
- [ ] JC06: Measure the mixed-stage configurations on native Linux and macOS with local, slow and
      network storage. Preserve raw output/provenance and compare startup, reused-worker scheduling,
      useful task size, throughput, first output, memory and actual thread/child counts. Include serial
      command/concurrent-discovery, strict dependent expressions and parallel command controls.
      Do not accept a default or performance claim from hosted correctness checks alone.
- [ ] JC07: Separate directory-admission tuning from worker-budget tuning. Closed PR #991's rejected timed/serial-probe policy and earlier
      64-sibling gate are not optima across storage types. Design explicit serial operation and
      minimum independent-work/cost controls in the jobs family, preserving semantic/safety barriers
      and command resource bounds. Distinguish cold start from warm dispatch, and qualify settings
      on small slow frontiers as well as broad memory-backed workloads before choosing defaults.
      Keep spellings unsettled until designed; follow JC01's unstable gate and self-documentation.
- [ ] JC08: Add opt-in, super-low-overhead scheduling analysis for admission tuning. Select diagnostics
      once at command setup; keep disabled inner loops free of diagnostic checks, timers, counters,
      atomics and allocations. Use bounded per-role/worker aggregates from existing observations:
      fan-out, useful work, admission/refusal reasons, cold/warm worker use, queue pressure and caller
      participation. Add only coarse or sampled timing where needed; never add filesystem probes,
      force worker creation, reorder work or retain unbounded per-path traces for analysis.
      Report actual versus estimated quantities separately, preserve normal output, and prefer an
      existing explain/summary interface where it fits. Prove correctness and inspect disabled code
      paths; measure both disabled/off-baseline cost and enabled/off overhead on native Linux/macOS
      and representative storage. Super-low overhead is an acceptance target, not a zero-effect claim.

## Pages deployment size

- [x] Recheck queued PR preview freshness after acquiring the writer lock; skip site loading for
      obsolete heads/attempts and skip rendering if collection discovers a later race. Preserve
      normal main/release/backfill/manual reconciliation and all retained measurements.
- [x] Separate retained-site writers from latest-snapshot deployment; coalesce deployment
      notifications only, preserve every source ingestion, and update current PR comments only
      after verifying the deployed snapshot.
- [ ] Verify the first separate Pages deployment and current-head PR comments on main. Recover
      source events rejected by the full legacy publisher queue without canceling healthy ingestion
      or dropping release/main observations. Old queued definitions retain their deployment steps.
- [ ] Reduce full historical rendering inside the writer lock; preserve all raw measurements and
      coverage aggregate history when designing coalesced rendering or ingestion replay.
- [x] Reuse unchanged raw JSON archives during repeated publication after byte-exact comparison;
      qualify complete expand/compact cycles on Mac/Linux and retain changed/new-input controls
      and the rejected broader chart-reuse trial in
      [the storage qualification](docs/benchmarks/unchanged-site-payloads-20261107.md).
- [ ] Review the now-observed 728 MB staged site (about 499 MB benchmarks and 202 MB coverage),
      above the 200 MB review threshold. Profile historical rendering/compaction and preserve all
      release/main performance observations and coverage aggregate history when reducing storage.
- [x] Redirect byte-identical stable coverage HTML to preserved run archives in all publishers;
      check the complete staged payload before upload and verify the served benchmark index.
- [ ] Decide long-term coverage history hosting or retention before immutable reports alone
      approach the deployment ceiling. Keep raw measurements and report provenance.

## Benchmark runner capacity

- [x] Publish a versioned measurement-dataset catalog and human-readable methods overview; let local
      backfill discover compatible recipes, select among them, and inherit their settings while keeping
      machine identities and exact observation provenance separate.
- [x] Add automatic local machine-series detection and `help` / `list` / `backfill` commands;
      validate saved and published observations across batches, fill historical gaps and new merges,
      and require execution confirmation unless `-Y` / `--yes` is supplied.
- [x] Publish PR benchmark artifacts as soon as both platform comparisons finish, using a trusted
      publisher and explicit branch-head/tested-merge provenance. Offer PR previews alongside
      merged history in the chart without adding previews to merged normalization windows.
- [x] Add a compact reference-adjusted overview with compatible-case counts and largest regressions;
      update one PR comment with the current preview and 15% advisory warnings. Keep gating deferred.
- [ ] Verify the first trusted PR-preview deployment and bot comment after the publisher lands on main.
- [x] Accept flat single-artifact and nested multi-artifact shard downloads; validate the
      complete shard set before deriving report filenames, and keep platform aggregation independent.
- [x] Reject undersized runners before measurement; use the same 1/3 grid on both hosted
      platforms, pinned on Linux and requested workers on macOS. Leave one Linux vCPU
      outside the benchmark mask for background work. Preserve strict shard identity checks.
- [x] Use three complete-matrix sample shards on both hosted platforms: three measured rounds
      per shard for PR and main; pool raw samples before selecting the fastest seven of nine.
      Share compiled binaries, rotate participant order, and preserve per-sample shard provenance.
- [x] Apply the after-fourth agreement decision to main benchmarks as well as PR benchmarks.
      Main run 42330247443 selected compatible macOS candidates 0/2/3 but still ran candidate 4;
      gate the fifth measurement on the platform decision and preserve cancellation handling,
      strict compatibility, all raw samples and the fastest-seven-of-nine estimator.
- [x] Verify nine-round PR artifacts retain every raw observation and the fastest-seven estimate:
      PR #952 has 440 tasks / 800 tool-case entries per platform, each with 9 raw / 7 selected samples.
      Linux jobs took 4m31s-5m17s, macOS 4m33s-7m00s, versus #951's 2m19s-3m32s one-round jobs.
      Strict host-CPU validation rejected one five-CPU macOS runner; a retry supplied three CPUs.
- [ ] Verify the first sharded PR/main runs and published results; compare measurement and
      end-to-end wall times, including the extra warm-up and fixture setup costs.
- [x] Add a CI-only historical backfill workflow for macOS and Linux replacement campaigns,
      plus a standalone tool for additional local Mac/Zen 5 series. Freeze revisions, driver,
      tools and allocations; build before measuring, resume verified records, report incomplete
      revisions, and enforce one hardware thread per physical core for local Linux pinning.
      See `docs/benchmark-backfill.md`.
- [x] Run both full CI replacement backfills on the 1/3 grid and implement publication import
      and promotion by platform/commit, retaining superseded raw observations. An incomplete
      campaign must not silently replace an entire history.
      Published campaign `36952332747/2` (19 revisions per platform) and the 17-revision local
      M5 Pro series; verified live after recovery deployment `37028502778`.
- [x] Prepare one complete-revision job per platform/commit, freeze the whole campaign, and
      validate/import it atomically. Prefer replacements in history, charts and exact PR/tag
      links while retaining original paired results and actual collection-attempt provenance.
- [x] Collect the local M5 Pro 1/3/10 batch (17 revisions) and implement publication as an additional
      machine series with selectable landscape allocation pairs and preserved raw observations.
- [ ] Run and publish the separate local Zen 5 1/3/10 series with physical-core affinity. Keep
      M5 Pro, M2 Ultra and Zen 5 distinct; macOS requests workers without claiming CPU affinity.
- [ ] Establish a stable semantic native-launcher identity for reference windows while retaining
      exact binary fingerprints as provenance. Prove equivalence before combining differing
      identities; the history-order presentation key does not relax timing compatibility.
- [x] Implement presentation-only reference normalization using exactly five compatible reference times:
      the initial measurements share the first five; from measurement five use current plus four prior.
      Scale each individual XFF result by the reference mean divided by its own reference time.
      Preserve raw timings and ratios, expose the window and factor, and isolate worker counts,
      reference binaries, fixtures and machine series.
      See `docs/performance-analysis.md` and `docs/benchmark-comparisons.md`.

## macOS startup follow-up

Demand-driven timezone/CoreFoundation implementation and local measurements are recorded in
`docs/performance-analysis.md`: ordinary startup cases improve 25-33%; local-time formatting
regresses 3-11% across the two sessions. Keep this tradeoff visible when comparing startup paths.

- [x] Make civil-timezone resolution demand-driven using descriptor and compiled-output requirements;
      preserve explicit-zone validation, date/printf/summary behavior and config safety. The local
      investigation measured about 0.59 ms for the unnecessary default-zone query on an empty search.
- [x] Implement lazy CoreFoundation loading through Abseil/CCTZ's platform adapter; preserve macOS
      default-zone and DST semantics. The control program adds about 1.27 ms when linked to that framework.
- [ ] Measure precomputed immutable language/MIME catalogs and mode-aware flag indexes derived from
      their existing registries; keep user overlays and multi-match semantics. Do not rebuild catalogs
      for feature paths that never use them.
- [ ] Measure generated notice/extension tables and loader-friendly data layouts before adopting them.
      Linker-only chained-fixup/export experiments have no consistent startup win so far.
      See `docs/performance-analysis.md` and raw `docs/performance-startup.json`.

## Toolchain follow-up

- [ ] Fix explicit Linux `--config=clang_opt --config=lto`: the configured action
      combines Bazel split ThinLTO indexing with `-ffat-lto-objects`, and the compiler
      does not emit `word.indexing.o`. The scanner qualification retains the failed
      action and succeeds with shipping `xff_production_lto`. Keep shipping object
      sharing intact and verify feature/configuration order before a separate fix.

- [ ] Complete the Clang/LLVM 23.1.2 upgrade: validate native macOS linking, Linux LTO, the
      LLVM 22 MSan compiler/runtime override, matching formatting, full CI, benchmark results,
      and stripped binary sizes before merging the separate follow-up to #936.
- [x] Correct clang-tidy's inherited `mbo/` header filter to cover XFF-owned headers,
      including physical/generated extension aliases. Reclassify only owned Bazel system includes
      in the temporary lint database; preserve foreign macro suppression and production commands.
      Verify relative/absolute ordinary/system paths and foreign negative controls with a real
      clang-tidy preflight and regression tests. Translation-unit scope remains unchanged.
- [ ] Profile the static-analyzer cost of `xff/engine/run_test.cc` and evaluate splitting
      it into focused test targets. LLVM 23 spent 1,626 seconds on this translation unit in
      CI run 36786917255; a local run took 712 seconds, and process sampling found the
      static analyzer active. Preserve useful checks while reducing this serial bottleneck.

## Content-search output controls

- [x] Replace speculative mode scanning with one registry-driven global pass and one expression
      pass; retain resolved primary descriptors, borrow token text, and dispatch operators and
      context controls through typed effects. Generate separate constexpr indexes per mode.
- [ ] Compare MBO's experimental FrozenMap from PR #550 with compact trie/automaton lookup for
      registered flag spellings. Preserve exact unknown-input rejection, explicit aliases and
      per-mode tables; benchmark whole-command parsing as well as lookup and table size.

- [x] Accept native flags, roots and matchers before the first `--rg`; preserve file filters,
      literal operands, configuration order and repeated mode transitions, with execution tests
      and prominent documentation of combined file selection and matching-line output.

- [x] Verify conflict-free rg-only `-A` / `-B` / `-C` context aliases, separate/attached
      counts and mode boundaries; use canonical `--context-after` / `--context-before` names and
      accept both long spelling families in all modes and INI files through the same registry entries.

- [x] Return a style enum for invocation dispatch; keep custom config selectors separate.
- [x] Limit full-binary preset mapping to `xff_full`; preserve all other invocation names.

- [x] Implement and validate the missing grep-style long output options with explicit `-grep`.
- [x] Add `-M` / `--match-output` for default content-line output, reuse long modifiers, and validate INI selection.
- [x] Add CLI-only `--rg` parsing and the `--xff` native-filter transition, with separate search patterns.
- [x] Accept `+` as XFF-mode expression OR while preserving literal arguments and exec termination; keep it out of find mode.
- [x] Select rg grammar and match output automatically for the `rg` invocation name.
- [x] Give rg short options their rg meanings before `--xff`; retain native `-o` OR afterward.
- [x] R01: Implement rg type filters using the shared XFF language catalog, including glob precedence
      and native-filter composition. Preserve overlapping filename/extension candidates (for example,
      `.h` for C and C++) separately from the preferred language used for display and summaries.
      Keep rg type and native `-lang` membership consistent; specify overlay/conflict handling and
      test overlap, ordered inclusion/exclusion, aliases, and lean/full catalog behavior.
- [x] R02: Add multiline matching and dotall controls with counts, context, and regex-backend coverage.
- [x] R03: Add explicit UTF-8/byte search modes and concept-checked typed word classifiers; isolate Unicode fixtures.
- [x] R04: Add heading/terminal layout with explicit overrides and deterministic piped/JSON output.
- [x] R05: Stream full line/context output with bounded context retention and preserved binary/error handling.
      Implementation, compatibility boundaries, and validation: `docs/design-rg.md`.
- [ ] R06: Design explicit file decoding/transcoding (including UTF-16/32 byte order and source-offset mapping);
      the typed word classifiers are not a file decoder. Keep rg byte/UTF-8 mode explicit in the meantime.
- [ ] R07: Consider newline-capability metadata for regex backends so `-U` can retain streaming and
      ripgrep's line-count optimization for patterns that cannot match newlines; current multiline counts
      consistently count occurrences. See `docs/design-rg.md` before changing the documented count rule.

## Combined rg stack audit

- [x] Move filename-type definitions and ordered edits into a shared catalog with native/INI controls.
- [x] Preserve explicit regular-file roots through discovery filters without bypassing native predicates.
- [x] Replace origin-only flag markers with compatibility mode sets shared by lookup and help.
- [x] Support repeated rg/native transitions and preserve literal operand/command boundaries.
- [ ] Decide rg zero-length EOF/multiline occurrence rendering after the differential audit;
      preserve the documented multiline count rule until newline-capability metadata exists.

- [ ] After the R01-R05 delivery, audit the complete stacked change for configuration precedence,
      terminal/pipe defaults, encoding modes, multiline output, and native-filter interactions.
      Put any new fixes in a follow-up PR with regression tests; merge in dependency order once
      the combined work and required checks are green.

## Rg performance candidates

These are separate from R01-R05. Evidence and implementation order are in
`docs/performance-analysis.md`, "Applying the worker model elsewhere".

- [x] P01: Give native content predicates worker-private RE2 state; measurements in `docs/performance-analysis.md`.
- [x] P02: Reuse PCRE2 match scratch per worker while sharing compiled code; lifetime, reentrancy and limit tests included.
- [x] P03: Decouple metadata demand from parallel-filter eligibility for summaries and presentation.
- [x] P04: Reuse or stream per-entry hashes, line counts, and text checks; prebind field rewrite programs.
- [x] P05: Parallelize independent comparison pairs; retain measured cursor and bounded patch-input reuse.
- [x] P06: Measure and retain bounded eager-stat chunks for broad directories; preserve lazy/owned-source paths.
- [x] P07: Measure archive-member matching; retain serial admission after format and shared-budget experiments.
- [x] P08: Measure heterogeneous batches, startup, buffering and overlap; retain smaller chunks and pool growth.

Measured follow-ups (see the P07/P08 sections of `docs/performance-analysis.md`):

- [ ] Add archive read admission or serial extraction into byte-bounded matcher queues before enabling member workers.
- [ ] Investigate ZIP member restart/indexing cost separately from compressed TAR decoding.
- [ ] Qualify the byte-bounded ordered output queue and shared coordinator/matcher CPU allowance
      before enabling overlap. Preserve the existing independent directory-I/O limit and JC scope.

## Rg integration review (PRs 916-919)

- [x] D01: Preserve VFS sources when probing stdin and other virtual roots for archives.
- [x] D02: Preserve rg pattern ownership in native subcommand diagnostics.
- [x] D03: Compose only-matching output with maximum columns.
- [x] D04: Enforce rg native-filter action eligibility independently of implicit output.
- [x] D05: Preserve regex grammar semantics for whole-line rg matching.
- [x] D06: Include archive-member identity in automatic filename prefixes.
- [x] D07: Apply positive rg globs before hidden-entry pruning.
- [x] D08: Preserve named roots in rg commands.
- [x] D09: Reject simultaneous stdin pattern and content consumption.
- [x] D10: Translate rg automatic worker selection.
- [x] D11: Explain active rg selection independently of line rendering.
- [x] D12: Remove the unrelated rg example from comparison help.
- [x] D13: Preserve field-aware metadata and bounded reads through the rg input adapter.
- [x] Benchmark and parallelize rg content selection, independently of traversal workers.
- [x] Reuse per-entry content for native `-M` and rg native filters, including native matcher batches.
- [x] Stream filename/count/quiet selection without collecting whole contents or selected lines.
- [x] Generate rg option help from the parser metadata, with completeness, arity, and uniqueness checks.
      See the Rg integration review in `docs/performance-analysis.md`.

## Release publication repair

- [x] Publish stable benchmark references (PR #890); both repair workflows completed successfully.
- [x] Verified v0.7.0 navigation links to its versioned benchmark page and retained run
      35471800839/1 matches tagged commit `0bcb461dbb08a1d3b14d1d73938a8b905aed81ea`.

## Original audit and review completion

- Original audit implementation and review fixups are merged, including F09 in #887.
- v0.7.0 is released. F10 competitor comparisons resumed; see `docs/benchmark-comparisons.md`.

## Performance optimization follow-up

Current prioritized inventory and implementation/measurement boundaries:
[the reconciled cross-platform audit](docs/performance-analysis.md#reconciled-cross-platform-optimization-audit-after-1040). O01-O22 map to the existing
EP/JC/P work; candidates are not speedup claims until measured on both platforms.

- [x] O01: Adopt measured path-owned basename/root views with fallback copies, unchanged logical
      budgets and ownership/growth/move coverage. Retain small regressions and Linux/macOS evidence
      in [the collection-sharing report](docs/benchmarks/collection-text-sharing-20261101.md).
- [x] O02: Qualify owned-pattern references and prepared simple ASCII glob operands (#1042).
- [x] O02b: Qualify prepared folded ASCII globs on both hosts, preserving active thread locale,
      embedded NULs, non-ASCII/complex fallback and legacy/prepared equivalence. Retain native
      Linux folded contains after measured regressions. [Selected policies, full observations and
      qualification](docs/benchmarks/folded-ascii-globs-20261105.md); general terminated-input
      reuse remains separate work.
- [x] O03: Qualify cached fuzzy self-score ceilings and bounded per-worker score rows on macOS
      and Linux. Preserve ranking/negation/case semantics and measure allocation counts separately.
      [Selected policy and full evidence](docs/benchmarks/fuzzy-score-workspace-20261102.md): exact
      initial allocation beats the rejected 64-character minimum; full release suites and scoped lint
      are recorded before PR publication.
- [x] Reproduce O03's long-gap sentinel defect with an explicit regression: a valid fuzzy match
      after 1,500 bytes was incorrectly absent. Keep the fix in O03 qualification; the existing
      general fuzz input cap is too small for this case.
- [x] O04: Adopt qualified lexical field views in #1044. Retain native dirname spelling,
      [exact output and slower controls](docs/benchmarks/lexical-field-views-20261102.md).
- [x] O05: Implement and qualify owned-key callback references and transparent map lookup.
      [Both are rejected](docs/benchmarks/field-lookup-controls-20261102.md): allocation/kernel
      improvements do not pass ordinary Linux command controls. Preserve source and all samples;
      future prepared bindings require new O13/O15 evidence before any runtime adoption.
- [x] O06: Qualify range-buffer overwrite with short-read/EOF/error/offset/lifetime tests.
      [Select native range reads only](docs/benchmarks/host-range-overwrite-20261102.md); preserve
      VFS and memory-budget boundaries. Cursor zeroing stays unchanged after a repeated Linux
      ten-worker early-difference regression; revisit it under O07 buffer ownership/reuse.
- [x] O07: Qualify cursor-owned native buffers, preserving budget lifetimes and legacy streams.
      [Native/fallback evidence](docs/benchmarks/cursor-owned-read-buffers-20261102.md) selects one
      initial clear plus reuse; reject uninitialized Linux regressions and the first shared fallback loop.
- [x] O08: Qualify typed reusable directory-task slots without changing worker/admission policy.
      [Initial and refined evidence](docs/benchmarks/directory-task-slots-20261102.md) selects
      atomic ownership handoff, rejecting global completion locking and retaining small regressions.
- [x] O08b: Measure consumed task-path cleanup outside the queue mutex. Retain the current runtime:
      [both-host in-memory trials](docs/benchmarks/native-metadata-followups-20261105.md) establish
      no convincing gain and preserve the Mac counterexample. Keep prompt ownership release; no
      capacity-retention, borrowing, wrapper or worker-policy change is adopted.
- [x] O09: Qualify packed independent matcher/deferred snapshots, including short-string moves,
      vector relocation, opaque bytes, and archive ownership. Preserve allocation counts, modest
      gains and slower controls in [the two-host report](docs/benchmarks/packed-visit-snapshots-20261102.md).
      Keep the forced out-of-line constructor experimental; no batch-recycling API or worker change.
- [x] O10: Qualify bounded matcher result-text reuse on macOS and Linux, including old matched
      slots becoming unmatched, status/text reset, total/per-record reuse limits and giant tails.
      [Full evidence and rejected controls](docs/benchmarks/bounded-match-results-20261102.md)
      separate allocation savings from unrelated timing changes. Comparison payload reuse remains
      a source-API question; retaining its result vector alone is rejected.
- [x] O11: Qualify warmed matcher participation on macOS and Linux without changing worker creation
      or chunk size. [Full evidence](docs/benchmarks/useful-match-workers-20261102.md) retains
      native negative controls and rejects growth-quota throttling after delayed-read regressions.
- [x] O12: Inspect shipping ThinLTO evaluator dispatch and qualify direct worker storage on both
      platforms. [Evidence and rejected implementation](docs/benchmarks/direct-evaluator-workers-20261102.md)
      retain real allocation savings alongside unacceptable Linux comparison regressions.
      A deeper typed-plan representation remains unqualified; EP07 boundaries still apply.
      Preserve existing stage policy while isolating task storage and lifecycle costs.
- [x] O13: Qualify requested derived-value handoff from matching workers to ordered consumers.
      [Cross-platform evidence](docs/benchmarks/derived-content-handoff-20261102.md) retains
      read-count, lifetime/error/limit tests, large field-workload gains and slower controls.
      Transfer requested hashes/line values only; keep raw bytes confined to each evaluator.
- [x] O14: Reuse immutable generated defaults across repeated language/MIME configurations,
      refreshing after append-only registration and preserving custom overlays and old views.
      [Warm construction, RSS and native controls](docs/benchmarks/immutable-default-catalogs-20261102.md)
      qualify reuse only; first-parse generated tables and per-run MIME binding remain unqualified.
- [x] O15a: Qualify invariant file-diff configuration without moving conditional peer/content
      observations. [Native, in-memory and slower controls](docs/benchmarks/prepared-diff-configuration-20261102.md)
      retain once-per-style options/regex records, direct-context fallback and cross-platform costs.
- [x] O15b: Qualify compact hash-primary syntax/default binding against actual production execution.
      [Paired native/kernel/preparation evidence](docs/benchmarks/prepared-hash-operands-20261102.md)
      retains hot explicit-spec gains, native controls and additional cold preparation costs.
      Keep live direct-context defaults, expected-field observations and verification bookkeeping.
      Field-hash qualifier binding and broader template-family qualification remain under EP03/EP07
      and O22; this does not mark those wider plans complete.
- [x] O16a: Qualify direct aggregation of ordinary comparison side totals against native/in-memory
      output, memory and unchanged category/action controls on Linux and macOS.
      Keep [the narrower retention change](docs/benchmarks/aggregate-comparison-totals-20261102.md)
      separate from actual completed-frontier streaming; both complete trees remain retained.
- [x] O16a2: Qualify compact complete-tree comparison entries, arena-owned paths and stable sorted
      key/index records on both hosts. Preserve first-wins duplicates, backend ownership, ordering,
      errors and full metadata during matching; retain small-case costs and the metadata-only control
      in [the qualification report](docs/benchmarks/compact-comparison-entries-20261104.md).
- [x] O16a3: Qualify appended borrowed comparison categories and transparent contribution lookup
      on both hosts, preserving exact accumulation order and ownership. Retain slower controls and
      memory/footprint in [the qualification report](docs/benchmarks/comparison-category-sequence-20261104.md).
- [x] O16a4a: Evaluate retained comparison-owner transfer by value and reference overloads on both
      hosts. Reject both mixed-result implementations; retain source, tests, raw results and controls
      in [the decision report](docs/benchmarks/comparison-retention-followups-20261105.md).
- [x] O16a4b: Evaluate comparison arena initial-block policy on both hosts; retain fixed 1 MiB
      blocks after stable Mac costs from the 64 KiB growth prototype. Preserve sources and all
      observations in [the storage decision report](docs/benchmarks/comparison-storage-followups-20261105.md).
- [x] O16a5: Avoid constructing ordinary scope columns after comparison-summary emission when no
      ordinary summaries remain. Preserve headers, status/patch/counts-only output and ordinary controls;
      retain modest gains, slower cells and both-host qualification in
      [the decision report](docs/benchmarks/comparison-retention-followups-20261105.md).
- [x] O16a6: Evaluate one-probe insertion and a key-only duplicate index on both hosts. Keep both
      private: mixed small-case costs and unresolved summary regressions outweigh mechanism/storage
      gains. Preserve full key-set correctness qualification and all original/confirmation results
      in [the storage decision report](docs/benchmarks/comparison-storage-followups-20261105.md).
- [x] O16b: Prototype bounded paired comparison using completed-directory frontiers. Reject the
      per-entry shared directory-map design: it reduced macOS peak RSS on one 10k deep case but was
      14-200% slower across the 10k cases; Linux was 19-445% slower and used more peak RSS. Keep the
      generic nested-tree benchmark fixture and [the cross-platform rejection report](docs/benchmarks/comparison-frontier-rejection-20261106.md).
      Any retry needs a different ownership/coordination design and must preserve ordered output,
      error/effect semantics, archives and deferred selections.
- [x] Benchmark history: precompute a shared task order from compatible merged revisions for the
      whole series. Current per-revision/per-CPU similarity ordering can visually exaggerate or
      hide changes. Compare robust median adjacency distances across revisions, orient once from
      series-wide performance, retain missing-task gaps, and reuse positions across the version,
      CPU-pair and scale selectors. Recompute on publication; keep Alphabetical available and
      verify hover/tick mapping. Judge performance from matched cells, not surface geometry.
      [40-report validation and recipe](docs/benchmarks/shared-benchmark-order-20261104.md).
- [x] O17: Qualify coordinated persistent stage workers against existing pools and prior rejected
      caller-inclusive/admission policies. Six implementations fail cross-platform qualification;
      keep the specialized pools and retain [all variants and counterexamples](docs/benchmarks/shared-stage-workers-20261107.md).
      Future reuse designs must preserve independent root/mount allowances, leaf jobs, owner
      draining and JC gates, and remove the repeatable Linux comparison regression before adoption.
- [x] Qualify direct span reads in `content::ScanLines` separately from O18. Retain
      the distinct 43.94% and current 40.81% sampled CPU zeroing profiles; neither
      predicts elapsed gains. Compare stack and lazy overwrite heap storage with
      native/memory/archive and incapable-stream controls, preserving initialized
      prefixes, changing capabilities, EOF, binary detection and late errors.
      Both-host complete native/engine/kernel/image-control qualification selects stack
      storage, with measured legacy and high-worker costs retained. Keep O07's
      rejected variants and every adverse result in
      [the scanner report](docs/benchmarks/direct-line-scan-spans-20261109.md).
- [ ] O18: Qualify byte-bounded overlap with backpressure, ordered publication and cancellation;
      avoid per-batch throwaway threads and nested waits on the same saturated pool.
      Retain the [ordered-output credit experiment](docs/benchmarks/ordered-output-credit-20261107.md).
      Adaptive native/rg output, owned-text admission, byte backpressure and a shared matcher/
      coordinator CPU allowance pass cross-platform qualification in
      [the adaptive-output report](docs/benchmarks/adaptive-ordered-output-20261109.md).
      Retain ordinary-path costs and anomalous Linux populations alongside large-output gains.
      Keep full source/decoder/derived-cache/renderer-temporary admission and broader JC gates
      open; output credit is not a whole-process cap. No public crossover setting is exposed.
- [ ] Benchmark qualification: independent CLI copies must preserve `xff`/`xff_full`
      basenames, because invocation names select configuration. Retain earlier controls
      with different names, disclose that limitation and revisit conclusions depending
      only on those controls. The scanner qualification adds a matching-basename cohort.
- [ ] Benchmark qualification: distinguish repeated execution of one image from independent
      file-backed baseline copies. Retain both controls when investigating unexplained native
      costs, and compare loaded code/data identities before repeating full populations for a
      build-ID-only change. Preserve all observations rather than choosing a favorable cohort.
- [x] Qualify delayed, bounded stdout buffering independently of broader O18 admission.
      Merged PR #1156 retains full/minimal native production measurements on both hosts
      and adverse controls in [the report](docs/benchmarks/bounded-stdout-buffer-20261109.md).
      The 16-case stream-contract test, current-head checks and post-merge Test/Benchmarks
      pass; a 4 KiB stdout buffer does not complete source/decoder/derived-cache budgets.
- [ ] Keep the performance-analysis index below the Markdown service request limit before
      appending further findings. Retain full results and sources in linked qualification
      reports; consider local rendering or independently renderable sections for further growth.
- [x] O18a: Cancel queued directory reads when their consumer drops the request.
      The [earlier dispatch and stop policies](docs/benchmarks/queued-read-cancellation-20261107.md)
      remain rejected. The [abandonment and retention trials](docs/benchmarks/speculative-directory-reads-20261222.md)
      cover pruning, early stop, delayed storage, slot reuse and deep trees.
- [ ] O18: Bound speculative listing bytes before issuing reads. Discarding completed
      listings forces rereads. Active I/O and fairness across stages remain separate.
- [x] O19a: Qualify reusable session-owned archive input buffers on Linux/macOS, retaining short
      reads, errors, decoder fallbacks and shared reservations. Preserve all representation trials
      and controls in [the qualification report](docs/benchmarks/archive-input-buffers-20261102.md).
- [x] O19b1: Qualify bounded forward cursor skipping on native/memory sources with sequential
      fallbacks, latched errors, unchanged buffer lifetimes, shared budgets and physical bounds.
      Keep [all source/cursor trials and slower controls](docs/benchmarks/forward-cursor-skipping-20261103.md).
- [ ] Streamed ZIP sizes: fix member metadata for ZIP inputs whose local headers defer sizes to
      data descriptors. A nonseekable libarchive memory-writer fixture reproduces zero size for
      a 1 MiB member on the unchanged parent. Preserve the exact size oracle and parent proof in
      the O19b1 artifact; do not silently admit an unbudgeted seekable central-directory index.
      The [current-main compatibility investigation](docs/benchmarks/deferred-zip-size-investigation-20261107.md)
      rejects unconditional payload decoding: supported/unsupported decoder and CRC controls expose
      new failures in successful listings. Keep unknown versus empty sizes distinct.
- [ ] Fix deferred bzip2 ZIP content reads through streaming sources. Exact valid fixtures decode
      through the complete-memory API and Python zipfile but report truncation through MemberReadSource.
      Preserve the six-case both-host diagnostic and separate this from metadata-only listing.
- [x] O19b2: Implement and qualify native ZIP seeking with conservative index admission, bounded
      source extents and sequential fallbacks. Reject the uncached policy after repeatable first-read
      regressions; retain all variants and the manual ZIP benchmark in
      `docs/benchmarks/native-zip-seek-evaluation-20261103.md`.
- [ ] O19b3: Investigate immutable ZIP index/locator reuse and metadata-demand-aware reading before
      another general native-index policy. Avoid rebuilding the complete index for a first-member
      read; preserve format coverage, source identity, all visible members, exact sizes and budgets.
      Retain the fully implemented immutable-memory locator prototype and both-host qualification in
      [the locator evaluation](docs/benchmarks/immutable-zip-locator-evaluation-20261107.md).
      Defer runtime adoption despite 47% later-read lifecycle gains: repeatable first-read costs are
      +27% on Mac and +11% on Linux. Eliminate those costs without arbitrary count/size thresholds,
      preserving identity, budgets, duplicate semantics, exact-content oracles and the rejected
      root-offset variant. Native source identity and streamed-ZIP sizes remain separate open work.
- [x] O19b4a: Make archive index metadata follow the first normalized stored header, matching
      content selection before retaining payload locators. Preserve synthesized-parent replacement,
      first symlink targets, file/directory types, unique listings and direct-child counts with
      dedicated regression tests.
- [ ] O19b4: Qualify reuse of validated plain-TAR payload locators independently of name
      preparation. The 10,000-member native search still spends roughly 8-13 seconds replaying
      headers. Preserve format validation, exact source identity, duplicate selection, nested and
      sequential-source fallbacks, and shared read budgets; do not bypass decoder checks.
- [ ] O19b: Qualify archive seeking/index/replay and decoder admission independently. Investigate
      native/memory ZIP seeking before concurrency; preserve sequential-source and shared-budget fallbacks.
- [x] O19c: Qualify caller-owned reads for immutable memory and archive-member cursors, including
      nested containers, short reads, errors, cursor interleaving and budget/owner lifetimes. Keep an
      explicitly incapable legacy benchmark control and separately exercise actual memory/member sources.
      [Qualification, costs and rejected rewrite](docs/benchmarks/caller-owned-streams-20261103.md) retain all four variants and duplicate-baseline controls.
- [x] O19d: Qualify direct filling of materialized ranges/results through caller-owned reads, with
      exact overflow/limit probes, EOF, changing capabilities and owned fallback. Keep range memory
      reservations and replay accounting; do not silently treat a zero-length read as proof of EOF.
      Keep [qualification, rejected fallback and slower controls](docs/benchmarks/direct-source-materialization-20261103.md).
- [x] O19e: Reuse the archive session cursor for format detection, retaining full first-block replay,
      complete short-read fallback, owned/caller-owned bounds and shared reservations. Preserve
      separate prototype matrices, costs, errors and both-host qualification in
      [the prefix reuse report](docs/benchmarks/archive-prefix-reuse-20261105.md).
- [x] O19f: Bound archive directory listing to its existing ordered subtree, retaining direct-child
      order, metadata/errors, absolute/synthesized entries and root/chain controls. Preserve both-host
      complete 100k-member traversals, small-case costs and full qualification in
      [the directory range report](docs/benchmarks/archive-directory-range-20261105.md).
- [ ] O19g: Independently qualify borrowed normalized archive lookup keys with transparent map/cache
      lookup. Copy only at retained member-source ownership boundaries; test temporary caller paths,
      long non-SSO keys, custom separators, absolute/nested paths and all existing normalization.
- [ ] O19g2: Revisit the held borrowed-key implementations only after identifying the repeatable
      Linux flat-TAR-10k cost. Both 28-case memory and 66-case native matrices, lifetime tests and
      separate hardware diagnostics are retained in
      [the allocation decisions](docs/benchmarks/archive-directory-allocation-20261105.md);
      microbenchmark gains alone do not qualify either runtime implementation.
- [x] O19g3: Qualify once-per-open requested member-name normalization, preserving nullable
      C pathnames, normalization, duplicate/nonregular selection, source ownership and errors.
      [Both-host measurements and complete data](docs/benchmarks/prepared-member-name-20261109.md)
      retain first/missing/reopened/fresh-wrapper controls, slower results, and the Linux
      missing-member microbenchmark tradeoff; no universal speedup is claimed.
- [x] O19i: Bound initial archive-directory result storage to reduce small-listing vector
      reallocations, retaining tiny/root/chain costs and complete native controls. Full both-host
      qualification and the held O19g variants are in
      [the allocation decisions](docs/benchmarks/archive-directory-allocation-20261105.md).
- [x] O19j: Qualify complete archive directory observations from immutable indexed metadata.
      Preserve full paths, native archive-all conventions, eager-only demand, followed-link fallback,
      mounted lifetimes and leaf-worker isolation. Both-host full qualification and measured summary
      gains/parallel CSV costs: [indexed observations](docs/benchmarks/archive-directory-observations-20261105.md).
- [x] O19j2: Reject the compile-time observation-mode specialization after bounded both-host
      measurements: no general gain, repeat Mac flat-10k metadata cost and larger Linux code.
      Preserve every diagnostic session, copy control, source and exact restoration proof in
      [the same report](docs/benchmarks/archive-directory-observations-20261105.md).
- [ ] O19h: Investigate the repeatable 1k-member/three-worker Linux metadata-output cost exposed by
      faster archive directory admission. Preserve the original and independent confirmation
      (roughly 6-14%, 0.24-0.35 ms), serial and 10k controls. Identify stage/scheduling/allocation
      causes before introducing any worker threshold; do not hide the cost in cohort medians.
      Retain O19j's additional three-worker CSV costs (up to about 3% Mac and 5% Linux), including
      100k-member controls; summary gains do not erase those cells.
- [x] O20a: Qualify native names-only directory listings and callback-scoped reusable leaf paths on
      both hosts, including controlled/rg VFS delegation, lazy metadata and exact owned fallbacks.
      Retain native and in-memory broad/deep 10-100k-file, 1/3-worker evidence in
      `docs/benchmarks/native-name-paths-20261104.md`.
- [x] O20b: Qualify compact hint/full traversal records without per-file heap/shared owners, preserving
      stable eager/lazy observations, cached failures, type changes and stat-chunk ownership. Retain
      [both-host evidence, binary proofs and eager-path costs](docs/benchmarks/compact-traversal-metadata-20261104.md).
- [x] O20c: Qualify the explicit uniform native-case capability on both hosts, preserving unknown
      backends, macOS volume behavior, required metadata and stdin mixing. Retain all variants,
      slower controls and syscall evidence in `docs/benchmarks/uniform-native-case-20261104.md`.
- [ ] O20d: Separately evaluate native-case matcher workers once a backend guarantees a uniform
      policy. Admission still rejects every filesystem-native name expression; pass the immutable
      fold decision into worker evaluation, retain unknown-backend serialization and all existing
      safety/metadata gates, and measure one/three workers on both hosts before enabling it.
      Direct and coordinator-prefix trials are unselected: selective 1k cases cost roughly 17%/12%.
      Retain [both-host evidence](docs/benchmarks/native-case-experiments-20261104.md) and redesign
      useful-work/snapshot-only eligibility before retrying; do not add arbitrary count/time gates.
- [x] O20e: Qualify segmented native directory accumulation on both hosts, including wide short/long
      names, exact output, memory and slower small-tree controls. Reject the 256-entry long-name
      regression; retain [selected 4,096-entry policy and all evidence](docs/benchmarks/segmented-native-listings-20261104.md).
- [x] O20f: Qualify eager names-only leaf paths with complete observations, directory ownership,
      unchanged stat parallelism and callback/error spelling. Retain [both-host gains, costs and
      identity proofs](docs/benchmarks/eager-native-paths-20261104.md).
- [x] O20g: Qualify scoped terminated native stat paths with uninitialized short storage, exact-view
      boundaries and a long fallback. Retain [all three policies, two-host gains/costs and binary
      proofs](docs/benchmarks/scoped-native-stat-paths-20261104.md); select 512 bytes without a new flag.
- [x] O20h: Evaluate a first-device case record with hashed overflow on both hosts; retain the
      existing runtime after inconclusive practical gains. Publish [raw controls, rejected policies
      and mixed-device/deferred regression coverage](docs/benchmarks/native-case-experiments-20261104.md).
- [x] O20i: Qualify optional bulk metadata by backend stat-worker preference and
      owning observations. Retain [all four policies, both-host matrices and explicit costs](docs/benchmarks/bulk-directory-metadata-20261105.md),
      including symlink-only overhead, virtual controls, serial RSS and the clean Linux protocol repeat.
- [ ] O20j: Further public observation-storage changes remain unqualified. The first direct-vector
      implementation is [measured and rejected](docs/benchmarks/native-metadata-followups-20261105.md):
      its small RSS changes and mixed elapsed results do not justify adoption. Revisit larger owner/
      representation changes only with measured pressure and exact contiguous-slice/lifetime contracts.
      Separately assess skipping bulk reads when prepared expression metadata proves no eligible
      regular files or non-followed symlinks can contribute; preserve directory/link/mount stat
      semantics and avoid ad hoc flag-name, count or timer gates. Publish only measured improvements.
- [x] O31: Qualify compiled stat demand for implicit output and select template-only admission.
      [Both-host raw evidence, all-cell results and explicit costs](docs/benchmarks/compiled-field-stat-demand-20261107.md)
      reject the combined columns policy; preserve column eager behavior, fuzzy scores, mixed/
      unknown/denied metadata semantics and all independent traversal/safety requirements.
- [ ] O31 follow-ups: Identify the Linux many-directory TSV pipeline cost before admitting lexical
      columns without metadata. Separately qualify score-consumer-specific demand and conditional
      stat-bearing field admission; preserve error ordering and existing traversal requirements.
      No ad hoc file-count, worker, timer or operating-system gate; retain current control costs.
- [x] O20k: Qualify complete native non-followed symlink observations against every ordinary stat
      field, including dangling, long and hardlinked links. Preserve returned-attribute requirements,
      other special-type fallback, followed-target behavior and unchanged backend worker preference.
      [Both-host qualification, default/follow controls, RSS and all costs](docs/benchmarks/native-symlink-observations-20261105.md)
      retain the Mac gains and byte-identical Linux runtime.
- [x] O20l: Measure observed-listing early exits before the full missing-observation count.
      [Two independent both-host native/archive trials](docs/benchmarks/native-metadata-followups-20261105.md)
      reject duplicated finalization and the compact single-condition form. Full correctness and
      improved generated code do not establish sufficient practical gain; preserve every counterexample.
- [x] O20m: [Publish the retained short-target-buffer trial](docs/benchmarks/readlink-short-target-20261105.md).
      Linux required-target gains are small; the Mac screen does not establish a gain beyond
      the copied-parent control. No runtime change is selected; both screens and Linux full
      results, slower controls, exact source and focused gates remain available losslessly.
- [x] O20n: Compile symlink target demand from field bindings once before traversal, avoiding
      unnecessary target reads in implicit listings. [Both-host qualification](docs/benchmarks/symlink-target-demand-20261105.md)
      retains all outputs and slower controls; full native metadata medians improve on both hosts.
      Target fields, transforms, repeated references, errors and comparison equality remain covered.
- [x] O20o: [Retain the terminated input-path trial](docs/benchmarks/readlink-input-path-20261105.md).
      Both 244-case screens and focused qualification pass, but Linux's small gains and
      flat/slower Mac targets do not justify a runtime change. Preserve original failures.
- [x] O20p: [Retain the owned-target transfer decision](docs/benchmarks/readlink-owned-transfer-20261105.md).
      Both full 264-case populations, independent eight-case confirmations and complete
      331-target qualification pass; weak/mixed Mac gains do not justify adoption.
- [x] O23: [Publish the completed native PGO evaluation and evidence](docs/benchmarks/native-pgo-20261105.md).
      Both 179-case held-out populations pass three nine-repeat sessions retaining seven;
      both complete 331-target release runs pass in the explicit supported experiment scope.
      Linux gains remain an opportunity; small generic Mac gains and a 14.33% larger Mac
      image do not justify a portable default. No build flags or runtime policy change.
- [ ] O23a: Before adopting PGO, design a portable training producer, exact source/compiler/
      architecture provenance, artifact trust/retention, regeneration and source-only fallback.
      Resolve the documented static/test-only profile scope and remeasure integration with
      subsequent runtime changes. Do not reuse retained diagnostic profiles as release inputs.
- [x] O21a: Qualify staged one-word keys, borrowed normalized shingle windows and an isolated byte
      equality shortcut on Linux/macOS. Preserve [rejected width-one paths and all controls](docs/benchmarks/byte-shingle-representations-20261102.md).
- [x] O21b0: Remove the owning similarity binary-sniff prefix while preserving the exact window,
      conditional fresh reads and rejection/error semantics. Keep
      [paired cross-platform results, allocations and controls](docs/benchmarks/similarity-prefix-view-20261103.md)
      separate from reference representation reuse.
- [x] O21b1: Reuse literal-reference byte-word representations only after validating every fresh
      read; keep dynamic targets unchanged and bound retained per-slot storage. Qualification and
      rejected admission policies: `docs/benchmarks/similarity-reference-reuse-20261103.md`.
- [x] O21b2: Move already-owned width-one keys after cross-platform qualification, preserving
      vector-first tokenization. Record retained-capacity growth and short-word controls in
      `docs/benchmarks/owned-word-moves-20261103.md`.
- [x] O21b3: Qualify probing the smaller shingle set in both asymmetric directions, preserving the
      representation and exact scores. Retain dynamic targets, tiny/balanced controls, slower cells
      and rejected loop forms in `docs/benchmarks/smaller-shingle-probes-20261103.md`.
- [x] O21b4: Qualify exact threshold-aware boolean similarity with cardinality rejection and
      batched intersection bounds on both hosts. Preserve the exact-score API, fresh I/O, reference
      admission and integer rounding; retain rejected strategies and slower full-match controls in
      `docs/benchmarks/threshold-aware-similarity-20261103.md`.
- [x] O21b5: Qualify width-one word construction across short/long and duplicate/unique inputs.
      Retain short-word batches and reuse scratch for long-key insertion; reject unconditional
      direct policies with short-word regressions. Preserve exact byte scores and ownership in
      [the paired word-set report](docs/benchmarks/word-set-insertion-20261104.md).
- [ ] O21b: Reuse immutable-source/reference representations and exact candidate indexes only after
      resolving dynamic target/invalidation and retained-byte contracts; keep run-wide grouping semantics explicit.
- [x] O22a: Qualify snapshot-owned digest observers against owning consumption, preserving cache
      insertion stability, invalidation, local-snapshot fallback, read errors and derived handoff.
      Keep [the separate mechanisms and controls](docs/benchmarks/digest-and-record-storage-20261103.md).
- [x] O22b: Qualify invariant field-hash binding without enlarging every unrelated template segment
      or hiding typed state in strings. Preserve dynamic defaults and cold/non-hash controls in
      [the binding report](docs/benchmarks/hash-field-binding-20261103.md), including rejected setup work.
- [x] O22c1: Qualify direct plain-record construction and bulk C-escaping on both hosts, retaining
      tiny colored controls and shared display/tree consumers in the O22a report.
- [x] O22c2a: Qualify coordinator-owned raw plain/NUL record reuse on both hosts, including
      short-string costs, queued ownership and bounded retention.
      [Paired experiments and unchanged-format controls](docs/benchmarks/raw-record-reuse-20261103.md)
      retain the first prototype and independent identical-baseline confirmation.
- [x] O22c2b: Qualify bounded coordinator-owned encoded-record reuse for escaped/colored plain,
      CSV, TSV and JSON-lines listings; retain raw/NUL/stateless and queued-ownership controls in
      [the encoded-record report](docs/benchmarks/encoded-record-reuse-20261103.md).
- [x] O22c2c: Qualify coordinator-owned cell-vector and bounded CSV/TSV row-buffer reuse,
      separating both mechanisms and preserving short/empty, buffered and queued ownership controls.
      See [the paired row report](docs/benchmarks/column-row-reuse-20261104.md).
- [x] O22c2d1: Qualify supplied field-context reuse and owned scalar-result transfer on both hosts;
      retain owning results, local snapshot lifetimes, transformed-field behavior and slower fallback
      kernels in [the paired field report](docs/benchmarks/field-context-owned-results-20261104.md).
- [x] O22c2d2: Construct only the selected comparison-summary representation; preserve sparse/zero
      metrics, owning rows, all output formats and top/request identities. Retain both hosts'
      [full matrix, ordinary-width supplement and controls](docs/benchmarks/selected-summary-output-20261104.md).
- [x] O22c2e: Qualify fixed-size display/export metric arrays and moved row assembly on both hosts;
      retain the partial policy, baseline-copy controls and small Linux startup costs in
      [the paired numeric report](docs/benchmarks/fixed-summary-metrics-20261104.md).
- [x] O22c2d: Independently qualify borrowed structured field values; append them synchronously
      while snapshot and transform owners remain alive. The 20-case long-path subset improves in
      19 cases per host; full 60-case populations improve in 53 macOS and 54 Linux cases. Retain all
      slower controls in
      [the paired append report](docs/benchmarks/borrowed-field-appends-20261106.md).
- [x] O22c2f: Evaluate percentage conversion and cached parsed formats independently. Retain exact
      rounding, deployment, binary-size and native controls; neither trial warrants production
      adoption. See [the retained alternatives](docs/benchmarks/direct-summary-cells-20261104.md).
- [x] O22c2g: Qualify direct CSV/TSV summary-cell encoding without intermediate cell vectors;
      preserve bounded view lifetimes, sparse/zero metrics, full outputs and unchanged-codec
      controls on both hosts. Retain slower cases and confirmation in
      [the direct-cell report](docs/benchmarks/direct-summary-cells-20261104.md).
- [x] O22c2h: Integrate qualified owned transactional rg records directly into matcher results.
      Native-in-place passes both-host 323-target release and focused ASan validation;
      memory large-output cohorts improve 12.36% Mac/4.32% Linux while slower controls
      remain documented. Preserve read/binary validation, callback boundaries and reused
      capacity. Require current-head PR CI; O18 byte-bounded overlap remains separate. See
      [the complete experiment](docs/benchmarks/transactional-rg-records-20261107.md).
- [ ] O22c2: Qualify remaining reusable structured cell/row storage and streaming machine formats.
      Preserve synchronous view lifetimes, reentrant callbacks, coordinator ownership and ordered
      publication. Do not add a buffer/destructor to every existing stateless renderer by default.
      O22a/c1 do not complete this work or revive O05's rejected generic lookup change.

- [ ] Qualify executor admission after the clock correction with separate cold/warm controls and
      16/32/63/64-entry matching boundaries; check Linux and macOS workload regressions before
      promoting shared executors, caller-inclusive budgets or bounded directory frontiers.
- [ ] Revisit recycling matcher batch buffers only when repeatable gains justify the additional API;
      retain ownership and thread-safety tests plus benchmarks with identical bytes as negative controls.

- [x] Benchmark collection arena block policies: 4 KiB -> 64 KiB (previous), 64 KiB -> 1 MiB,
      4 KiB -> 1 MiB and fixed 1 MiB. Compare small/large native and in-memory collections on
      Linux and macOS, with separate actual block accounting and RSS. Prefer fixed 1 MiB;
      retain small timing tradeoffs and raw evidence in
      [the decision report](docs/benchmarks/collection-arena-20261101.md).
- [x] Adopt the measured lazy fixed 1 MiB collection text policy with its allocation/time/memory
      tradeoffs; keep allocator accounting outside release timing binaries.

- [x] Evaluate MBO SegmentedVector and Arena at pinned Git head; adopt measured collection storage
      improvements with lifetime tests and allocation/memory tradeoffs in `docs/performance-analysis.md`.
- [ ] Confirm collection storage gains on native Linux and in traversal-inclusive workloads; measure
      deferred result candidates, listing API changes and matcher-buffer reuse before extending adoption.

- [ ] Profile optimized production binaries across 10/100/1,000/10,000-file broad and deep trees;
      separate startup/configuration, traversal/metadata, matching, and output costs. Run both one- and
      four-CPU allocations on verified tmpfs storage.
- [ ] Measure default and representative configured safety policies without bypassing the VFS or
      weakening protections. Read-only `--safe` enumeration is included in competitor benchmarks.
- [x] Derive metadata demand (NEVER / ONDEMAND / ALWAYS) from descriptor requirements and expression
      control flow; cache on-demand values/errors and retain eager prefetch where metadata is always needed.
      Investigate eager metadata collection for name/type-only queries; preserve symlink, error,
      safety, archive, and ordering semantics in any metadata-laziness optimization.
- [ ] Record before/after timing, throughput, memory, and correctness for each optimization; add
      representative larger-content and realistic directory-fanout workloads before broad claims.

## Regex engine performance investigation

- [x] Verify the pinned PCRE2 build and production dispatch: JIT is disabled at both layers;
      JIT SIMD scanning is unavailable. Document match-time anchoring and resource-limit constraints.
- [x] Add correctness-checked RE2/PCRE2/rg-PCRE2 end-to-end workloads and a separate in-memory
      production-backend benchmark; retain compile and matching measurements separately.
- [ ] Repeat on native Linux/x86 with verified tmpfs storage and CPU affinity.
- [x] Enable PCRE2 JIT with explicit dispatch verification, fallback and resource-limit tests;
      retain measured gains, startup cost, and binary size in `docs/performance-analysis.md`.

## Benchmark visualization follow-up

- [x] Keep the hover card in a stable panel below the Help card on the right,
      instead of following the pointer.
- [x] Replace benchmark versions in place while preserving chart space and camera state during loading.
- [x] Add percentage/logarithmic range presets and bright capped outliers or cut-off gaps.
- [x] Expose every measured CPU pair and link selected versions to their PR/releases where available.
- [x] Place the version slider and compact provenance table above the performance scale inside
      the chart, with separate outlined panels and usable controls after loading errors.
- [x] Track hovered points on the legend and preview a minimum-performance threshold while hovering the scale,
      with selectable 50%/75% transparency or hiding below it and an optional threshold plane.

- [x] Add a benchmark overview landscape with platform selection and a slider over retained measured commits.

- [x] Compare Three.js with Plotly using the same benchmark JSON; record startup/update and bundle
      size measurements in `docs/benchmark-renderer-evaluation.md`. Integrate the approved renderer,
      plane-mounted titles, unrestricted orbit, outward ticks, hover guides and offline publishing.
- [ ] Measure production rotation/hover frame times and test Firefox/Safari on native hosts;
      Chromium browser tests cover rendering and interaction in the normal CI workflow.

## Benchmark publication follow-up

- [x] Preserve up to 100 pending main benchmark runs instead of replacing the previous pending
      merge's measurement; keep active runs and exact revision identities.
- [ ] Reconcile missing main measurements after queue cancellation or overflow against retained
      reports and source artifacts; backfill only missing revisions, without replacing existing data.
- [ ] Retain separate macOS and Linux HTML reports plus raw JSON, with commit, build,
      hardware/runner and measurement-contract identities. Local temporary previews are not release assets.
- [ ] Publish post-merge reports as official results and pre-merge reports as labeled PR previews.
      Release pages should link results for the exact tagged commit per platform; reuse compatible
      post-merge results, otherwise measure the tag and show pending until publication completes.

## Completed: F09 benchmark history

- [x] Paired immediate-base/head measurement with raw observations and a versioned contract.
- [x] Publish bounded PR/release history through the shared site queue; test ordering and retention.
- [x] Validate the first hosted optimized run and record observed runner noise and workflow cost.
      PR #887 post-merge results are live; see `docs/benchmark-history.md` for the initial observations.
- [x] Add correctness-checked competitor tasks, pipeline accounting, and retained reports (F10).

## Completed: F08/F11 Python tooling ownership

- Use Aspect Python rules and a pinned Python 3.13 toolchain for tooling tests and benchmarks.
- Declare Python libraries, executables, tests, and fixture inputs; retain direct script usage.
- Keep fast checker tests in pre-commit and run repository-wide ownership/discovery checks through `bazel run`.

## Completed: Fuzzy help-selector diagnostics

- Share ranked fuzzy matching across unknown CLI flags and unknown help selectors.
- Include registered flags, primaries, topics, and aliases; retain advisory-only behavior.
- Test dashless and dashed selectors, config-only help, case folding, bounded input, and action isolation.

## Range-list style review

- [x] Permit short inline literal ranges when the complete formatted loop header fits one line.
- [x] Separate naming/readability from explicit element typing; check typed wrappers as well.
- [x] Review all C++ sources and headers, name long/reused/unclear collections,
      remove the temporary baseline, and verify the whole codebase against the clarified rule.

## Completed: MSAN help-rendering timeout

- Give `//xff/cli:help_render_test` a target-specific 300-second timeout in PR #878 after
  MSAN exceeded its 60-second budget while progressing through the suite.
- Keep other test budgets unchanged; review the new MSAN runtime before deciding on profiling
  or splitting the broad help tests.

## Help follow-up: suggestions, width, and spacing

- [x] Rank fuzzy flag suggestions and retain up to three candidates (F02).
- [x] Add automatic width caps, defaulting to `auto:110`, with a 40-column minimum (F04).
- [x] Normalize help block spacing while preserving verbatim examples.
- [x] Support persistent user-INI width preferences, including help and CLI precedence (F03).

## Completed: Structured-output composition (audit S01)

- Emit typed comparison-status and built-in grep JSONL records.
- Reject unsupported comparison formats before either side can execute actions.
- Preserve authored templates and child stdout; document their output contract.
- Test complete mixed producer streams and publish the producer/format matrix.
- Preserve B05/B06 summary identities and the documented histogram schema.
- Preserve non-UTF-8 values losslessly with tagged base64 objects; verify portable virtual-path fixtures.

## Completed: Archive destination collisions (audit S02, PR #865)

- [x] Share a pure destination planner between the public API and direct writer.
- [x] Reject normalized duplicates before output creation; retain input order for first-wins.
- [x] Test existing-output preservation and first-wins payloads in tar and zip.
- [x] Connect duplicate policy to CLI, full config files, and dry-run validation.
- [x] Carry named root identity through parsing/traversal and enforce distinct root names.
- [x] Keep named roots command-line-only like positional operands; reject them in every INI source.
- [x] Validate file/directory prefix conflicts and deterministic root/traversal ordering.
- [x] Complete registry help, generated reference, integration tests, and affected-file lint.

## Completed: Compact help overview (audit S06)

- Replace the exhaustive default catalogue with command structure and task-oriented help routes.
- Preserve complete inventory and detailed reference under `--help=all` and `--help=long`.
- Validate terminal widths and executable examples; structure comparison help and stack narrow policy tables.

## Completed: Comparison exit status (audit S11)

- Explain search-style comparison exit codes in focused help and exit flags.
- Test output selection, summaries, filtered populations, and operational errors.
- Regenerate the reference and validate focused help, registry documentation, and changed-file checks.

## Completed: Order and limits guide (audit S15)

- Compare expression, listing, reduction, traversal, and sorting controls in one table.
- Verify collection placement, explicit actions, full denominators, fuzzy selection, and archive populations.
- Explain parallel ordering, retained state, and partial comparison populations.

Actionable roadmap and deliberately deferred ideas. Completed implementation records live in
[`docs/history-roadmap.md`](docs/history-roadmap.md); other resolved design records and investigations
live in [`docs/history.md`](docs/history.md).

## Completed: Unambiguous summary totals (audit B06)

- Add `is_total` to ordinary, scoped, and comparison-result JSONL rows.
- Preserve literal group keys, including total, empty strings, and (none).
- Quote ambiguous data labels in human-readable tables without adding a column.
- Validate multiple requests and comparison scopes before publication.

## Completed: JSONL summary identity (audit B05)

- Identify all ordinary, scoped, and comparison summary rows by request, grouping, and scope.
- Preserve exact template strings and request indices across filtering and output reordering.
- Include root identity and verify demultiplexing with a JSON parser.
- Update output expectations, generated help, and schema documentation; verify against merged main.

## Completed: Histogram output formats (audit B04)

- Render Markdown histograms as named bucket/value tables, with numeric alignment and shared escaping.
- Reject unsupported histogram formats before traversal or actions, including comparison mode.
- Cover repeated histograms, empty results, header suppression, and composition with summaries.

## Completed: Comparison summary request deduplication (audit S03)

- Preserve scoped totals while coalescing the comparison table requested by the shorthand and bare summary.
- Test both argument orders and retain the extension-summary composition regression.

## Completed: Install-first README (audit S07)

- Put published binaries and a four-command task guide before feature matrices.
- Keep Bazel instructions under building from source.
- Describe summary bytes as apparent sizes, not allocated disk usage.

## Completed: Release archive documentation (audit B08)

- Describe the separate lean/full archives and their matching debug symbols.
- Link release installation instructions and clarify size optimization plus ThinLTO.

## Planned: Revisit duplicate destination detection with MBO's string interner

- Once MBO's string interner is available, evaluate sharing normalized pack/output destination
  paths between planned entries and the collision index instead of storing separate string copies.
- Preserve exact-duplicate and file/directory ancestor/descendant conflict detection, normalization,
  first-wins ordering, source-path diagnostics, and validation before opening output. Interned IDs
  alone do not replace the ordered or prefix-aware index needed for hierarchical conflicts.
- Verify string-view lifetime guarantees and benchmark memory and runtime on large, mostly unique
  path sets, deeply nested paths, and duplicate-heavy inputs before choosing an implementation.
- Reuse the archive collision regression tests from PR #865 to verify unchanged behavior.

## Utility and usability audit

Work through the claims in [the 0.6.0 review](docs/review-0.6.0.md), one claim per PR.
The review separates reproduced defects from design proposals and records their acceptance criteria.

## Completed: Markdown cell normalization verification (audit B07)

- Disprove the reported newline-padding defect by measuring rendered pipe positions.
- Guard normalization-before-measurement with LF, CRLF, and escaped-pipe regression cases.

## Completed: Histogram width (audit B03)

- Require positive integer widths consistently on the CLI and in complete INI files.
- Reject invalid widths before expression actions, including comparison walks.

## Completed: Buffer limits (audit B02)

- Validate row windows and byte budgets on the CLI and in complete INI files.
- Reject scaled-count overflow and invalid limits before actions execute.

## Completed: Capture consumers (audit B01)

- Declare capture binding, argument field expansion, and implicit-output behavior in registry metadata.
- Discover capture references through parsed templates in the actual consuming fields and actions.
- Apply duplicate/unused binding checks and implicit-output behavior consistently to directory captures.
- Cover printf/file-printf, grep templates, execution, chaining, comparison targets, and columns.

## Completed: Binary sniff documentation (audit B09)

- Document the binary sniff window as exactly 8,000 bytes in content and type help.
- Test NUL bytes immediately before and at the boundary, and beyond it up to 8 KiB.

## Completed: CI cache capacity after INI changes

- Raise the shared uncompressed cache limit to 1 GB and ASan to 3 GB using main-run measurements.
- Retain the compressed cleanup ceilings and test the independent budget settings.

## Completed: Comparison summary scope columns

- Make scopes collect ordered column groups; add side totals with `left`/`right` aliases and canonical output labels.
- Count category pairs once with combined sizes; preserve side totals, ordering, overlap, and percentages.
- Update plain/Markdown/JSONL output, help, design examples, and regression coverage.

## Completed: INI environment substitutions

- Add braced environment values, literal defaults, and required-value diagnostics to the shared INI lexer.
- Preserve quoting, argument boundaries, section names, and field-renderer `%{...}` syntax.
- Test complete configuration files, invalid values, and scoped mutation enforcement after root expansion.
- Document caller-controlled environment trust and literal roots for fixed administrator boundaries.

## Completed: summary and comparison audit

- Reject invalid reduction controls before traversal/actions; make top-limit reset deterministic.
- Refuse silently ignored summary formats and support aligned comparison summaries consistently.
- Document default scopes, category aliases, independent output selection, ordering, formats, and
  count/byte reconciliation; add the summary design guide to the published documentation.
- Add end-to-end reconciliation and invalid-control coverage alongside focused engine regressions.
- Measure the follow-up PR's action-cache reuse against the main caches seeded after #840.

## CI preparation profiling

- Verified #847 main: zero cache evictions, 184.7-second fuzz campaign phase, 2.69 GB cache inventory.
- Capture coverage and initial fuzz build traces to attribute the remaining four-minute preparation
  delay before changing toolchain fetching or packaging. See `docs/ci-performance.md`.

## Completed: Start long CI jobs immediately

- Remove pre-commit/Trunk scheduling dependencies from coverage and fuzz; keep every check in `done`.

## Completed: Parallel fuzz campaigns

- Build all campaigns together, prepare launch scripts sequentially, and run with CPU/RAM bounds.
- Preserve time per target, isolated corpora/crashes/logs, throughput statistics, and failure cleanup.
- Compare CI wall time and mutation throughput after main runs the parallel scheduler.

## Completed: Coverage cache capacity

- Raise coverage's cache allowance to 1.5 GB uncompressed and 1 GB compressed.
- Check the next main report for retained outputs and upload size.

## Completed: Cache storage reporting and MSan allowance

- Retain up to 4 GB uncompressed / 1.2 GB compressed for MSan.
- Record per-upload measurements and report compressed/uncompressed sizes, eviction counts,
  and repository-wide usage against 10 GB in main's final job.

## Completed: Immediate main cache retirement

- After upload, verify the exact replacement and compressed size before deleting older main
  generations in the same OS/architecture/configuration. Keep concurrent newer generations.
- Retain workflow-completion and scheduled cleanup as fallbacks; monitor #842 main uploads for
  actual compressed sanitizer sizes and total repository storage.

## Completed: CI compiled-output cache lifecycle

- Replace frozen cache keys with fresh main-run generations and configuration-specific restoration.
- Preserve the cache budget: bound uploads, retain the newest usable generation, and remove
  closed-PR and tag-scoped entries. PR and tag runs are restore-only.
- Add GCC output caching, share release/main build caches, and test retention and upload behavior.
- Measured PR #841: normal Linux Clang had 3,768 disk hits, GCC 2,724, and documentation 718.
  Sanitizers restored the correct namespaces but age-based eviction discarded most early outputs.
- Follow-up: evict largest blobs first, allow 2.6 GB uncompressed for sanitizer jobs, and cover deep-fuzz and release
  reference-generation cache routing. Verify sanitizer reuse after main seeds the revised caches;
  consider per-configuration budgets using compressed upload sizes if retention remains inadequate.

## Project constraints

### Minimum Bazel version

The supported minimum is **Bazel 9.1.1**. Development and CI use the newer release pinned in
`.bazelversion`; the minimum is a support floor, not a second CI configuration. Bazel 7 is no longer
supported, and no Bazel 8 patch release is part of the support contract. Lowering the minimum requires
an explicit decision.

### Coverage policy

Every current coverage group meets the shared high boundaries. Category overrides may make enforcement
stricter; there are no lowered onboarding overrides. The JSON policy remains the single source of truth
for enforcement and presentation.

## Safety follow-up sequence

1. Discuss whether pager-command allowlisting is useful and define its trust and configuration
   model before implementing it. Pager commands remain separate from execution blocks and dry-run.

The configuration audit findings and verification map are recorded in
[the audit implementation record](docs/history.md#configuration-validation-and-documentation-audit).
PR #821 carries the fixes; final CI and release-artifact verification gate release readiness.

The safety model and directory-scoped permissions are tracked in
[the implementation record](docs/history.md#directory-scoped-safety-controls).

## Active engineering priorities

- [ ] Audit older two-variant qualification-only native drivers for participant-order bias. Rotating
      then reversing odd rounds cancels rotation for two participants. Keep historical samples and
      source identities; reconfirm small attributed gains with rotation alone before relying on them
      for another policy decision. The published benchmark runner already rotates without reversal.
      O09 records both the original populations and corrected 32-case confirmation on both hosts.

- [ ] Make local clang-tidy header scope resolve Bazel `include_prefix` aliases. The physical
      `xff_extras_api/read_source.h` is included as `xff/vfs/read_source.h`, which the current
      workspace-only include graph silently misses. Add build-metadata-derived mappings and
      regression tests, without a second hand-maintained alias catalog. O07 verification explicitly
      resolves those BUILD declarations and lints the affected translation units; keep that evidence
      with its report.

1. **Fuzzing.** The parser-through-evaluator, matcher, template, PHAR, and ASAR targets now have
   committed seed corpora, semantic invariants, ordinary-CI replay, and automatically discovered
   bounded CI campaigns. Continue with shard, stronger matcher/template, and regex targets; every
   new target is picked up by the campaign driver. Configuration coverage
   includes the shared INI/xffrc argument grammar, quoting and comments, policy gating, precedence
   resolution, and arming invariants.
   Expression-evaluation harnesses must exclude safety-classified descriptors and use a mutation-
   refusing in-memory filesystem; `--safe` text alone is not an isolation boundary.
2. **Performance evidence.** The parser now has a reproducible manual benchmark alongside the existing
   similarity and near-duplicate measurements. Extend the evidence with traversal and memory
   measurements before optimizing. Keep fuzz time/resource guards separate from stable performance
   measurements.
3. **Near-duplicate grouping design.** The benchmark/design spike now measures exact Jaccard
   verification behind scalable candidate generation; settle the grouping architecture, configuration,
   and core-versus-extra boundary before shipping a user-facing operation. False positives may reach
   exact verification but must never reach emitted clusters.
4. **Coverage overview ordering.** Keep `overall` first, then render the program categories
   alphabetically, followed by the extension categories alphabetically. Preserve this ordering in
   generated and published reports.
5. **Detailed coverage gaps.** Raise line and function coverage for
   `program-command-grammar/xff/registry/` and branch coverage for `program-execution/xff/exec/`
   until every range is green in the detailed LCOV report.
6. **Libarchive malformed-input boundary.** The archive fuzz campaign must keep malformed records
   from reaching known unsafe third-party parser paths. Revisit the pinned libarchive version and
   format-specific validation before broadening beyond structurally valid tar inputs; report any
   confirmed dependency defect through its private security channel when appropriate.
7. **VFS host-adapter split.** Extend the capability-oriented `vfs::FileSystem` seam for every file
   operation xff needs, then move POSIX and standard-library file primitives behind a minimal local
   host adapter. Consumers must not open or mutate host paths directly; retain annotations only at
   the immediate adapter boundary.

## Coverage report ordering

- [x] Pin `main`, then interleave PRs and releases newest-first by merge/tag position on main.
- [x] Refresh retained PR metadata after merges, preserve report replacement identity, and test
      non-numeric ordering, annotated/lightweight tags, unmerged reports, and delayed CI runs.

## Summary accounting follow-up

- [x] Add count and byte percentages to summary tables, using full pre-`--top` totals.
- [x] Include directories, symlinks, special files, and type changes in comparison accounting;
      distinguish entry equality from subtree equality and test empty-directory differences.
- [x] Add comparison combined sizes and size percentages: each result counts once, while bytes
      include both sides. Use entry metadata sizes, never recursive directory sizes.
- [x] Combine selected categories into one table with left/right column groups, including missing sides
      and zero sizes;
      use each side's selected population as the denominator and preserve JSONL attribution.
- [x] Default ordinary summaries to paired comparison scope under `--compare`; retain `all` otherwise
      and document explicit overrides, option-order independence, and summary-driver requirements.
- [x] Render ordinary and comparison summaries as Markdown for `--format=md|markdown`, reusing
      listing cell escaping and testing validation, fixed schemas, and table boundaries.
- [x] Add count/size reconciliation tests, update registry/topic/generated help, and prepare a PR.

## Summary presentation follow-up

- [x] Separate each summary note from the following scope in console and Markdown output.
- [x] Add grouping-specific Markdown headings and bullet lists for scope/root labels and notes;
      preserve headerless fragments.
- [x] Align exact byte values with scaled integer digits using fixed SI/IEC unit widths.
- [x] Test mixed/repeated/scoped summaries and size alignment at zero and nonzero precision;
      update help, generated reference, and changelog, then prepare a PR.

## Design required before implementation

1. **Reassembled shard contents (shards v2).** Decide whether the logical whole replaces or accompanies
   physical shards for matching and actions, how incomplete and duplicate sets read, and which path and
   metadata the synthetic entry owns. The shipped v1 already covers display, statistics, completeness,
   duplicates, and `-shard-status` matching; do not infer v2 semantics from it.
2. **Near-duplicate grouping.** The candidate-generation spike in
   [`docs/design-near-duplicates.md`](docs/design-near-duplicates.md) selects hashed-shingle postings
   followed by exact Jaccard verification as the first implementation. Decide the user-visible
   clustering rule for non-transitive matches and measure a memory-bounded production representation.
3. **PHAR structural exposure.** A format-defined file such as `.phar/stub.php` remains file-like, with a
   stored member winning name conflicts. Decide whether a presentation option may hide such parts.
   Aliases, serialized metadata, and signatures are not files and remain unexported unless a coherent
   separate metadata model is designed.

## Deferred refinements

- Filesystem-name behavior: Unicode normalization and Linux per-directory case-fold detection.
- Per-summary-sink modifiers.
- Histogram time buckets, explicit bucket edges/counts, and per-line template measures.
- Text-flavor mixed-line-ending policies.
- Post-1.0 behavior migration through `--unstable=NAME` if a concrete unstable spelling needs it;
  do not build the rejected general `--feature` registry speculatively.
- C++ header modules after the hermetic toolchain supplies real compile/use actions.

### Audit B12: effective explain flavor values

- [x] Reproduce config flags absent from the current flavor table.
- [x] Share the fully composed command between explain and execution; verify defaults, selectors,
      explicit files, skip policy, literal operands, and no action execution.

### Audit S04: static template validation

- [x] Reject overflowing numeric capture indices without signed arithmetic overflow.
- [x] Preserve parsed syntax/name diagnostics on compiled templates, distinguishing absent values.
- [x] Validate native qualifiers through field renderers and the shared hash vocabulary.
- [x] Validate rewrite/extraction patterns, replacements, flags, and reducer syntax.
- [x] Share placeholder parsing with printf consumers, including quoted closing braces.
- [x] Check active template consumers before traversal or actions, including comparison mode and explain.
- [x] Update help and pass full-config, before-mutation, summary, and engine regression checks.
- [x] Verify generated reference and all 24 affected-header consumers; complete local commit hooks.

### Audit S19: fuzz filesystem isolation

- [x] Supply an in-memory VFS for every fuzz-generated path and abort on attempted mutation.
- [x] Assert that content fields read synthetic bytes, with absolute and traversal-path corpus cases.
- [x] Verify corpus replay and local lint; audit every mutation entrypoint for fail-fast rejection.
- [x] Make expression-evaluation fuzzing abort on all write and controlled-mutation entrypoints.
- [x] Exercise both staged release executables with a cross-feature smoke corpus before upload.
- [x] Cover NUL, escaped plain, and TSV record boundaries in the release smoke corpus.
- [x] Verify staged-executable comparison patches with Git application and reversal, including
      empty-file creation/deletion, binary changes, and empty/binary transitions.

### Audit S05: effective safety explanation

- [x] Share safety resolution between execution and inspection; retain file/line/section origins.
- [x] Show final capabilities, mandatory and profile causes, modes, categories, and directory roots.
- [x] Exercise system blocks, user overrides, skipped sections, expansions, and nested roots with full INI fixtures.
- [x] Complete changed-file lint, affected-header-consumer checks, and generated-reference verification.

### Audit S17: configuration inspection

- [x] Preserve named declarations and structured validation reasons for explain output.
- [x] Show skip/selection state, declared behavior, and physical application origins.
- [x] Add personal, project, mandatory-policy, and environment-root recipes.
- [x] Verify complete CLI configurations, generated reference, and changed-header consumers.

### Audit S18: spelling and placement diagnostics

- [x] Derive conservative spelling hints and short-global placement hints from registries.
- [x] Verify parser boundaries, CLI errors before actions, normal hooks, and changed-file clang-tidy.

### Audit S08: compact comparison summaries

- [x] Group console scope headings and retain one table at narrow widths.
- [x] Inject width from parsed CLI globals and preserve JSON accounting.
- [x] Test exact 80/120/160-column layouts, Unicode wrapping, controls, missing values, and headers.
- [x] Complete generated reference/notices and Linux Unicode-width portability checks.
- [x] Complete normal commit hooks and affected-source lint.

### Audit S09: summary grouping and population labels

- [x] Label console summary groupings and explain full-population denominators when top-limited.
- [x] Add truncated JSONL group counts and count comparison union keys once.
- [x] Verify empty, zero-size, repeated, scoped, and top-limited summaries; complete docs and lint.

### Audit S10: delimited summary exports

- [x] Define a wide schema with request, scope, root, and total identity; reuse listing encoders.
- [x] Parse CSV/TSV exports and compare metrics with JSONL across repeated requests and scopes.
- [x] Verify output-producer metadata, full-config composition, generated help, and changed-header consumers.
- [x] Reconcile B06 total-row identity and S09 truncation metadata before publication.

### Audit B10: physical comparison populations with shard flags

- [x] Reproduce a mixed identical/different set being assigned wholly to its representative's category.
- [x] Keep comparison results and reductions physical; preserve scheme selection for `-shard-status`.
- [x] Add regressions for category accounting, side/combined totals, extra listings, and ordinary logical summaries.
- [x] Complete generated documentation, targeted tests, and changed-file checks before publication.

A two-shard set with one identical pair and one different pair produced two physical comparison
results, but `--shards --summary=ext --summary-scope=identical,different` placed all eight bytes under
`identical` and none under `different`. Comparison without ordinary summaries could also emit extra
collapsed paths. Whole-set comparison semantics remain a separate design question; this fix keeps
all comparison accounting at the existing physical-entry level.

### Audit B11: collect and shard reductions must use one population

- [x] Reproduce double counting when `-collect` and `--shards` feed a summary together.
- [x] Feed reductions from the collected population once, with logical shard grouping applied consistently.
- [x] Test collection placement before/after truncation, named collections, duplicate/incomplete/custom sets,
      histograms, summaries, root/category scopes, zero-byte files, and ordinary behavior without collections.

Two 2-byte files `data-00000-of-00002` and `data-00001-of-00002` produce count 1 / bytes 4 with
`xff ROOT -type f --shards --summary --format=jsonl`. Adding `-collect` before `--shards` produces
count 3 / bytes 8. The post-walk shard pass feeds one logical set, then `FinishCollections` feeds
the two physical members again. Merely suppressing one feed is insufficient unless the selected
collection population and logical grouping semantics remain correct. S14's guide must not present
this as intentional accounting.

### Audit S14: shard population guide

- [x] Explain physical predicates/actions, logical reductions, status-cohort order, collections,
      missing members, duplicate selection, custom schemes, and physical comparison with executable examples.
- [x] Publish with the B10 comparison and B11 collection-accounting corrections in PR #871.

### Audit B13: archive mode ordering

- [x] Reproduce stale filename sniffing after a later all-mode selection.
- [x] Resolve traversal and sniffing together; test CLI aliases and full INI selection order.
- [x] Verify generated help, archive regression tests, and changed-source lint.

### Audit S16: task-based archive safety recipes

- [x] Document minimal capability profiles and format/destination limitations.
- [x] Execute permitted and blocked recipe variants against isolated fixtures.

- [x] **B14: Preserve hash-summary context.** Fix archive member grouping in `--summary=hash`
      and honor configured digest/encoding like `{hash}`; verify real archive and ordinary-file
      regressions. See `docs/review-0.6.0.md`.

### Audit S12: inactive modifier inspection

- [x] Add typed consumer metadata and reuse runtime resolvers for effective output state.
- [x] Diagnose effective CLI requests while preserving dormant config defaults and operand literals.
- [x] Verify full configs, cleared consumers, generated help, and every changed-header consumer.
- [x] Add archive depth, member-path, and aggregate dependencies using resolved flavor and backend availability.
- [x] Verify archive diagnostics and all affected header consumers.
- [x] Track algorithm/encoding defaults through parsed hash actions and field templates, including
      printf/exec syntax, suppressed listings, grep counts, summaries, and configured consumers.
- [x] Verify hash diagnostics, integrated prerequisites, generated reference, and every affected header consumer.

### Audit S13: execution resource inspection

- [x] Document retained state, content reads, concurrency, and measurement definitions separately.
- [x] Add an effective-command resource view without presenting static estimates as measured usage.
- [ ] Measure first output, elapsed time, peak memory, and logical/backend bytes across broad and deep
      trees, network storage, and repeated content consumers.
- [x] Investigate directory-at-a-time comparison barriers, ordering, errors, actions, and VFS lifetimes; record the prototype and acceptance criteria in `docs/execution-resources.md`.
- [ ] Prototype and measure paired-directory comparison after settling its output-order and partial-error contracts.

### Audit S13: resource measurement harness

- [x] Measure first stdout, elapsed/CPU time, byte counts, and normalized peak child RSS.
- [x] Preserve failure status and bounded stderr diagnostics without pipe deadlocks.
- [x] Exercise eight real xff workloads on generated broad/deep trees.
- [x] Measure logical whole-file reads for broad/deep synthetic trees, including repeated content consumers and paired comparison.
- [x] Inspect effective worker limits, active content fields, and retained-state consumers without traversal.
- [ ] Integrate general runtime read accounting.
- [x] Add a read-only benchmark observer for whole-file/range calls on real broad/deep fixtures,
      with failed/empty/concurrent-read tests and separate invocation provenance.
- [ ] Extend measurement coverage to archive/member backends and supplied network fixtures.

- [x] Record S13 one/eight-worker observations on broad/deep fixtures, with raw runs and timing
      ranges; keep optimized branching/network scaling and storage-traffic claims unproven.

### Registry capability audit

- [x] Derive primary operand grammar, smart case, traversal effects, deferred controls,
      execution behavior, and help relationships from descriptor metadata.
- [x] Preserve literal token lookup, evaluator dispatch, and config-layer directive parsing.
- [x] Add renamed-descriptor regressions so shared behavior follows capabilities rather than spelling.
- [x] Resolve explicit archive mode and presence together instead of maintaining a second alias list.
- [x] Complete integrated tests and changed-header lint before publication with audit group six.

### Audit B15: filename controls in display output

- [x] Escape controls and backslashes before table width calculation and tree rendering.
- [x] Preserve raw and machine-output encoding; document the display distinction.
- [x] Verify buffered/streaming tables, tree labels, and actual filenames.
- [x] Regenerate and verify the flag reference.

## Apple application distribution readers

- [x] Delivery 1 (PR #896): XAR/PKG/XIP, owned streaming sources, contextual payload discovery,
      and the removable PBZX extension in the existing full binary on Linux and macOS.
- [x] Verify #896 post-merge main CI and coverage publication (run 35529346705, published
      as the PR 896 post-merge row for `ced00ac`; benchmark publication also succeeded).
- [x] Add native `pkgbuild`/`productbuild` fixtures from original payload text, including XAR seeks.
- [x] Keep isolated PBZX fuzzing enabled; add XZ and decoder-limit corpus seeds.
- [x] Add reproducible 16/64/256 MiB package resource measurements.
- [x] Add shared buffer/decoder reservations and bounded range reads; native sources seek directly,
      while sequential source replay is bounded across related cursors.
- [ ] Verify production package variants with redistributable provenance; extend PBZX framing only
      with explicit fixtures. Third-party application data and signature validation are not covered.
- [ ] Before disk-reader integration, add format-aware block indexes and cache eviction; source ranges
      are bounded, but reopening sequential archive members can still rescan parent streams.
- [ ] Delivery 2: evaluate a separate permissively licensed UDIF/HFS+/APFS extension. No GPL/LGPL,
      installer execution, implicit host mounts, or new Apple-specific binary.

### Traversal and matcher performance follow-up to PR 900

- [x] Derive never/on-demand/always metadata demand from descriptors and consumers.
- [x] Preserve metadata required for traversal, unknown entry types, symlinks and safety.
- [x] Remove deferred-expression memoization when no deferred consumer exists.
- [x] Avoid fuzzy score computation when no output or ranking consumer requires it.
- [x] Add bounded parallel matching for audited independent content predicates with ordered output.
- [x] Compare release optimization levels and system/TCMalloc/mimalloc allocators on available hosts;
      select measured winners and document size/startup tradeoffs in `docs/performance-analysis.md`.
- [x] Audit traversal, content reads, metadata demand, output and safety costs; retain unproven
      directory scheduling changes locally and document bulk-metadata/ISA follow-ups.
- [x] Remove unnecessary content read-buffer initialization with empty/full/partial chunk tests.
- [x] Complete sanitizer, coverage and changed-file lint validation and compare the standard scaling matrix.
- [x] Land performance changes in PR #902 and rebase measurement PR #900 onto main.

## Git creation patches and directory deletion

- [x] Verify empty/nonempty directory deletion and child-before-parent order against find semantics.
- [x] Document why `-prune` cannot prevent descent with `-delete`.
- [x] Default `-diff [TARGET]` to `/dev/null` using registry-driven optional argument parsing in CLI and INI.
- [x] Emit Git creation patches for text, binary, empty, executable and symlink entries through VFS reads.
- [x] Validate generated patches with Git (text, empty files, modes, symlinks, quoted names and multi-block binary literals).

## Published site storage review

- [x] Review total Pages size at the 200 MB warning: the 2026-11-05 publication reports 669,113,099
      bytes. [The immutable snapshot and breakdown](docs/site-storage.md#2026-11-05-review) show
      479 MB of benchmarks and 162 MB of coverage; exact benchmark duplicates save only 2.25 MB.
      No historical observations or coverage aggregates were deleted.
- [x] Replace generated benchmark report pages with a shared table/chart renderer and per-series
      SQLite/zstd aggregates; preserve exact JSON, provenance, historical navigation and backfill
      checkpoints. [Qualification and rollout](docs/benchmark-series-databases.md) cover 620
      selectable reports, five databases and verified byte-exact restoration of the real history.
- [x] Separate the [typed SQLite viewer](docs/benchmark-series-databases.md#public-viewer) from
      the retained archive. The December replay kept 1,215 reports in 23.2 MB across seven series.
- [x] [Measure typed benchmark observations and shared invocations](docs/benchmark-series-databases.md#typed-archive-qualification)
      across seven series. Preserve every sample, original provenance, local/backfill contracts
      and exact recoverability; do not round data or evict release/merged-PR observations.
- [x] [Group active coverage by source file](docs/site-storage.md#2026-12-24-coverage-replay).
      The zstd deployment keeps aggregate history and the original seven-day detail clock.

## Benchmark baseline and progress repairs

- [x] Put worker and file counts first in measurement/backfill progress, preserving throttling.
- [x] Load compatible earlier main measurements in both aggregate workflows; select by main
      ancestry before run time so reruns cannot compare with themselves or future merges.
- [x] Reproduce the missing-baseline report using run 37196735470 artifacts without new measurements:
      the repaired selection finds all 468 reference comparisons on each platform against #957.
- [ ] Revisit adaptive benchmark shard agreement after several CI runs. Track how often fourth and
      fifth candidates are scheduled and whether candidate CPU-count majorities improve stability.

### Expression-program optimizer qualification (EP06/EP07)

- [x] Add exhaustive small boolean-tree and seeded larger-tree differential tests, including
      scored/unscored execution, output order and reuse across changing entry sizes. CI qualifies
      each optimizer pass and dispatch form; full-run configuration/archive coverage remains open.
- [ ] Qualify the constant-folding, forward-jump-threading and predicate/branch-fusion candidates
      independently on native Linux and macOS; retain measured winners only. The implementation uses
      registry constant metadata and preserves original validation/safety/traversal decisions.
- [ ] Finish native qualification of the selected prepared-recursive production path and its
      actual `--explain` preparation records; keep the slower scored/replay program out of the default
      path unless improved. Coordinator matcher reuse, pool transitions and capture isolation have
      dedicated tests; binary size, startup and the full configuration/archive matrix remain open.
- [ ] Recheck tiny-search preparation, eager regex-worker fork cost, retained capacities and full
      CLI binary size after selecting the winning implementation. The first whole-engine macOS session
      is noisy; a single session is insufficient to resolve small differences.

### Remaining operand qualification (EP03/EP07)

- [ ] Qualify compiled peer and expected-hash templates for `-cmp`, `-similar`, `-diff` and `-hasheq`.
      The candidate registers preparation in the existing dispatch table and retains dynamic field
      rendering/conditional observations. New direct/full-run differential cases and native
      preparation/kernel/whole-engine measurements must establish retention. Hash spec and diff
      options/ignore-regex preparation remain separate work.

- [ ] Qualify prepared `-first` limits and `-mime` patterns independently. Preserve per-node
      counters, integer validation, MIME case/glob behavior and missing-operand semantics. Compare
      preparation, kernel and whole-run results against the reference and the preceding session;
      retain only measured improvements without growing unrelated operand records.
- [ ] Qualify prepared signed counts and numeric age units against both the same-session reference
      and preceding reference sessions; retain the checked overflow behavior independently of speed.
- [x] Isolate qualification factories and iterative programs behind Bazel `testonly` dependencies;
      retain the direct tree oracle and all candidate whole-engine tests/measurements.
- [ ] Verify the isolated CLI link size and choose the production executor from native whole-engine
      evidence; keep rejected benchmark alternatives out of shipping dependencies.
- [ ] Qualify the implemented serial reuse of original validated regex state against the
      on-demand-slot measurements; separate mutable backend state remains private to concurrent workers.

## Directory read-ahead qualification

- [x] Isolate a bounded sibling-read window on the existing pool and measure native/in-memory
      macOS and Linux controls; retain the four-listing-per-worker deque and reject the two-listing
      and custom-ring tradeoffs. See [the measured analysis](docs/benchmarks/bounded-read-ahead-20261101.md).
- [ ] Qualify the retained window on physical slow/network storage and heterogeneous directory
      sizes. A per-level request limit does not establish a command-wide byte budget or optimal
      I/O concurrency. Keep JC05/JC06/JC07 open and evaluate cancellation separately.

### Further bounded performance candidates

- [x] O26: [Avoid empty libc time-format flushes](docs/benchmarks/cctz-empty-format-20261105.md).
      Pinned CCTZ returns before calling strftime for an empty deferred fragment. Both hosts'
      51-case native and eight-format three-session trials retain all complete output checks,
      slower controls, actual release flags, 332 release targets, affected sanitizers and lint.
      Preserve nonempty locale fallback and timezone behavior without environment mutation.
- [x] O19f2: [Evaluate indexed archive descendant skipping](docs/benchmarks/archive-descendant-skipping-20261105.md).
      Retain the old Linux full trial and deliberately partial Mac screen separately from both
      new formatter-parent screens. Do not adopt the current loop: isolated wide/root listings
      repeatedly regress around 30-44%, despite major deep-root gains. Any future combined
      layout/loop revision needs a new hypothesis and independent qualification.
- [x] O19k: Evaluate the private archive B-tree substitution without adoption. Reconcile the
      earlier completed trial and tracking gap in [the historical decision](docs/benchmarks/archive-btree-historical-decision-20261107.md).
      Construction gains do not erase wide/deep query costs; old source/settings and incomplete
      contemporaneous image receipts are explicit. No new runtime or current-head claim. A future
      directory-specific index is a distinct design, not an unchanged retry of this policy.
- [x] O19i2: [Qualify a bounded archive direct-child capacity hint](docs/benchmarks/archive-directory-child-capacity-20261106.md).
      The count fits existing `Node` padding; the one root count adds 8 bytes per archive FS.
      Three balanced sessions on Mac and Linux show large flat/wide-root listing wins, neutral
      construction, and near-neutral overall listing medians. Preserve the slower deep/chain cases
      and all raw measurements. Regression coverage pins exact root/nested reservations across
      synthesized-parent replacement, first-wins duplicates, and metadata observations. The change
      is implemented in #1120; retain its separate current-head CI and main-health qualification.
- [x] O19f3: [Measure forward archive child-separator detection](docs/benchmarks/archive-directory-child-separator-20261106.md).
      The selected forward scan plus flat-root count shortcut improves the median of 24 cases by
      1.80% on Mac and 3.36% on Linux. It retains explicit Mac deep-root slow cases; the
      forward-only and hybrid variants are archived but rejected. Existing absolute-member tests
      and a new flat-root test cover the root separator paths. The locally verified candidate is
      ready to enter the PR sequence after its O19i2 base is stable.
- [x] O24: [Audit the actual CLI stream synchronization implementation](docs/benchmarks/cli-stream-sync-audit-20261105.md).
      Both hermetic Clang 23.1.4 libc++ implementations only read/write the prior-state byte.
      Keep the current runtime; no buffering change or measured gain follows from adding the
      call. Revisit for a different standard-library implementation or output architecture.
- [x] O25: Integrate qualified direct final-string decoding and owned-result transfer for
      the lazy 109,261-byte language JSON. Current actual-function kernels improve the combined
      decode/retention path 9.87% Mac/3.90% Linux; fresh whole-command controls remain inconclusive.
      Both 323-target release suites, both focused ASan suites and Linux MSan pass. Preserve
      corruption/length errors and narrow ABI adapters; current-main PR CI remains required.
      Retain [all variants, source identities and raw data](docs/benchmarks/language-json-storage-20261107.md).
- [x] O28: [Evaluate compile-time archive observation mode](docs/benchmarks/archive-observation-mode-20261105.md).
      Actual release assembly retains the dynamic mode branch, but its removal fails to
      establish a consistent cross-platform standalone benefit. Preserve both complete screens,
      copied-parent drift and exact source/image identities; do not adopt the private template.
- [x] O27a: Evaluate deferred archive ancestor-key ownership. Complete 28-construction,
      82-command and 88-listing trials on both hosts did not establish an attributable
      cross-platform whole-command benefit. Retain the baseline and the original raw evidence.
- [x] O27b: Screen direct mapped-node construction on current main. All 28 fixture oracles and
      focused tests pass on both hosts, but the screen does not justify adoption or full timing.
      Both decisions and the lossless evidence are in the [O27 report](docs/benchmarks/archive-index-insertion-20261107.md).
- [x] O27c: Screen transparent lower_bound plus hinted archive ancestor insertion on both hosts.
      All 28 construction oracles and focused tests pass. Linux shape medians improve 2.89-4.35%,
      but Mac flat/100,000 costs 13.97% with same-image repeat -0.79%; do not adopt the runtime.
      Retain the isolated prototype and every raw case in the [hinted-insertion report](docs/benchmarks/archive-ancestor-hint-20261107.md).
      All three requested O27 mechanisms are now evaluated; further index work needs a new hypothesis.
- [x] O29: [Qualify borrowed archive member keys and bounded parent-length checks](docs/benchmarks/archive-member-keys-20261105.md).
      Both full 333-target release suites, relevant sanitizers, actual changed-TU lint, exact
      ordinary release images and 15/15 lines plus 2/2 branches pass. All 14 targeted operations
      improve in each of three sessions on both hosts; whole commands remain mostly modest.
      Retain the Linux large-deep-root listing cost around 5%, the conflicting Mac full/subset
      populations, and every earlier rejected variant. PR/current-base CI remains separate.
- [x] O30: Move the owned OpenBytes input into its memory source instead of copying the complete
      buffer before streaming. TAR/PHAR correctness and full focused suites pass on macOS/Linux;
      six complete macOS pairs and three Linux pairs show large-input wins, with about 64 MiB lower
      peak RSS at 64 MiB member payload. Full protocol and raw evidence: [O30 report](docs/benchmarks/openbytes-owned-input-20261106.md).
      Implemented in PR #1122; exact post-merge main Test run 42276661524 passed both operating
      systems, sanitizers, coverage and changed-file lint. The initial noisy macOS screen remains
      in the artifact.

- [ ] O32: Integrate the qualified one-line legacy archive read-buffer initialization change.
      Both-host TAR API gains and the repeatable Mac near-64-KiB gzip costs are explicit in
      [the complete qualification](docs/benchmarks/archive-read-buffer-clear-20261107.md).
      Focused release/ASan tests pass both hosts and Linux MSan passes; current-base PR checks
      and main verification remain required. Do not generalize to O07 buffers or ordinary CLI speed.
- [ ] Fix the legacy ReadCompressedSingleFile API's rejection of a valid empty gzip. Retain the
      unchanged-parent availability control in O32; do not turn its missing content result into
      a zero-time speed ratio or silently remove it from the measured matrix.

- [x] Evaluate exact reservation for known-length language JSON lists on both hosts.
      Retain the current runtime: small linked cold-load gains do not establish a useful
      practical command-level improvement alongside the complete controls. Preserve both
      harness versions, slower cases and all raw observations in
      [the decision report](docs/benchmarks/language-list-reserve-20261107.md).
      Generated immutable catalog representation remains a separate O14 candidate.

### Shared local measurement ownership

- [ ] Coordinate performance measurements and compiler work across simultaneous worktrees/tasks
      with an explicit host-level lease. Per-campaign locks alone do not prevent contamination;
      retain contention records, wait for foreign work rather than terminating it, and qualify
      each affected cohort only after an uncontended rerun. The member-name report records a
      concrete benchmark overlap and an independently started MSan compiler.

### Fuzzy matching

- [x] Make all fuzzy models compare UTF-8 characters with canonical normalization and full Unicode
      case folding, retaining opaque invalid filename bytes and existing ASCII scores. Add weighted
      `auto:1` through `auto:3` typo presets and `--fuzzy` defaults, with attached predicate overrides.
      See [fuzzy matching](docs/design-fuzzy.md) for costs, normalization, compatibility, and limits.
