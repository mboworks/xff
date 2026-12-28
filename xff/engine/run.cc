// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//      http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

#include "xff/engine/run.h"

#include <unistd.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <functional>
#include <future>
#include <iostream>
#include <iterator>
#include <limits>
#include <map>
#include <mutex>
#include <optional>
#include <ranges>
#include <set>
#include <string>
#include <string_view>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

#include "absl/algorithm/container.h"
#include "absl/container/flat_hash_map.h"
#include "absl/container/flat_hash_set.h"
#include "absl/status/status.h"
#include "absl/strings/match.h"
#include "absl/strings/numbers.h"
#include "absl/strings/str_cat.h"
#include "absl/strings/str_format.h"
#include "absl/strings/str_join.h"
#include "absl/strings/str_split.h"
#include "absl/time/time.h"
#include "absl/types/span.h"
#include "mbo/container/limited_map.h"
#include "mbo/diff/diff.h"
#include "mbo/diff/diff_options.h"
#include "mbo/file/artefact.h"
#include "mbo/status/status_builder.h"
#include "mbo/status/status_macros.h"
#include "nlohmann/json.hpp"
#include "xff/archive/archive_backend.h"
#include "xff/archive/member_path.h"
#include "xff/cli/globals.h"
#include "xff/config/safety.h"
#include "xff/content/line_match.h"
#include "xff/content/snapshot.h"
#include "xff/datetime/datetime.h"
#include "xff/engine/collect.h"
#include "xff/engine/comparison_entries.h"
#include "xff/engine/consumers.h"
#include "xff/engine/evaluate.h"
#include "xff/engine/extract.h"
#include "xff/engine/mount.h"
#include "xff/engine/owned_visit.h"
#include "xff/engine/parallel_compare.h"
#include "xff/engine/parallel_match.h"
#include "xff/engine/walk.h"
#include "xff/env/env.h"
#include "xff/exec/exec.h"
#include "xff/filesystem/ignore/ignore.h"
#include "xff/filesystem/repo/repo.h"
#include "xff/fuzzy/fuzzy.h"
#include "xff/hash/hash.h"
#include "xff/matching/language/catalog.h"
#include "xff/matching/language/language.h"
#include "xff/matching/language/type_filter.h"
#include "xff/matching/mime/mime.h"
#include "xff/matching/regex/regex.h"
#include "xff/parser/ast.h"
#include "xff/parser/parser.h"
#include "xff/presentation/color/color.h"
#include "xff/presentation/fields/fields.h"
#include "xff/presentation/format/format.h"
#include "xff/presentation/patch/patch.h"
#include "xff/presentation/render/record_buffer.h"
#include "xff/presentation/render/render.h"
#include "xff/presentation/render/scoped_table.h"
#include "xff/presentation/render/summary_export.h"
#include "xff/registry/descriptor.h"
#include "xff/registry/registry.h"
#include "xff/shard/group.h"
#include "xff/shard/shard.h"
#include "xff/values/values.h"
#include "xff/vfs/filesystem.h"
#include "xff/vfs/local_fs.h"

namespace xff::engine {
namespace {

// Parses a non-negative decimal integer (find depth arguments).
std::optional<int> ParseNonNegInt(std::string_view text) {
  if (text.empty()) {
    return std::nullopt;
  }
  int value = 0;
  for (const char digit : text) {
    if (digit < '0' || digit > '9') {
      return std::nullopt;
    }
    value = (value * 10) + (digit - '0');
  }
  return value;
}

// find treats -maxdepth/-mindepth/-depth/-xdev as global positional options
// (they apply regardless of where they sit in the expression). The scan returns
// only the fields it sees; right-hand values override left-hand values, matching
// expression order and find's last-occurrence rule.
struct DepthOptions {
  std::optional<int> min_depth;
  std::optional<int> max_depth;
  bool post_order = false;
  bool single_filesystem = false;
  std::optional<bool> ignore_readdir_race;
};

DepthOptions ResolveDepthPredicate(const parser::Expr& expr) {
  using Effect = registry::TraversalEffect;
  switch (expr.descriptor->traversal_effect) {
    case Effect::kNone: return {};
    case Effect::kPostOrder: return {.post_order = true};
    case Effect::kSingleFilesystem: return {.single_filesystem = true};
    case Effect::kIgnoreRace: return {.ignore_readdir_race = true};
    case Effect::kReportRace: return {.ignore_readdir_race = false};
    case Effect::kMaxDepth: return {.max_depth = expr.args.empty() ? std::nullopt : ParseNonNegInt(expr.args.front())};
    case Effect::kMinDepth: return {.min_depth = expr.args.empty() ? std::nullopt : ParseNonNegInt(expr.args.front())};
  }
  return {};
}

DepthOptions CombineDepthOptions(DepthOptions lhs, const DepthOptions& rhs) {
  return {
      .min_depth = rhs.min_depth.has_value() ? rhs.min_depth : lhs.min_depth,
      .max_depth = rhs.max_depth.has_value() ? rhs.max_depth : lhs.max_depth,
      .post_order = lhs.post_order || rhs.post_order,
      .single_filesystem = lhs.single_filesystem || rhs.single_filesystem,
      .ignore_readdir_race = rhs.ignore_readdir_race.has_value() ? rhs.ignore_readdir_race : lhs.ignore_readdir_race,
  };
}

DepthOptions ResolveDepthOptions(const parser::Expr& expr) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate: return ResolveDepthPredicate(expr);
    case parser::Expr::Kind::kNot: return ResolveDepthOptions(*expr.lhs);
    case parser::Expr::Kind::kAnd:
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kXnor:
    case parser::Expr::Kind::kComma:
      return CombineDepthOptions(ResolveDepthOptions(*expr.lhs), ResolveDepthOptions(*expr.rhs));
  }
  return {};
}

// find's -H/-L/-P select symlink handling; they are leading global options and
// the last one wins (default -P). The parser collects them in command.globals.
SymlinkMode ResolveSymlinkMode(const std::vector<std::string>& globals) {
  SymlinkMode mode = SymlinkMode::kNever;
  for (const std::string& global : globals) {
    if (global == "-P") {
      mode = SymlinkMode::kNever;
    } else if (global == "-L") {
      mode = SymlinkMode::kAll;
    } else if (global == "-H") {
      mode = SymlinkMode::kRoots;
    }
  }
  return mode;
}

// The style-scoped default worker count when `-j` is absent (docs/design-parallel.md
// "Parallelism control"): xff leaves a core for the consumer and caps at 15 to
// avoid oversubscription; find/rg saturate cores; an unset style stays
// sequential (the conservative in-process / test default).
std::size_t DefaultWorkers(std::optional<registry::Style> style) {
  if (!style.has_value()) {
    return 1;
  }
  const unsigned detected = std::thread::hardware_concurrency();
  const std::size_t cores = detected == 0 ? 1 : detected;
  if (*style == registry::Style::kXff) {
    return std::max<std::size_t>(1, std::min<std::size_t>(cores - 1, 15));
  }
  return cores;
}

// xff --sort=none|dir|subtree|tree|roots|global: root and sibling ordering for the walk
// (see docs/design-parallel.md). `none` keeps readdir order (find's default);
// `dir` sorts each directory's listing; `subtree` adds contiguous subtrees;
// `tree` is depth-first path order within each root; `roots` sorts only roots;
// `global` combines sorted roots with tree order. Bare --sort and the legacy `name` mean `dir`. The
// default is style-scoped: xff (kXff) sorts each directory; find and rg stay
// unordered. Last occurrence wins.
SortOrder ResolveSort(const std::vector<std::string>& globals, std::optional<registry::Style> style) {
  SortOrder sort = style == registry::Style::kXff ? SortOrder::kDir : SortOrder::kNone;
  for (const std::string& global : globals) {
    if (global == "--sort" || global == "--sort=dir" || global == "--sort=name") {
      sort = SortOrder::kDir;
    } else if (global == "--sort=subtree") {
      sort = SortOrder::kSubtree;
    } else if (global == "--sort=tree") {
      sort = SortOrder::kTree;
    } else if (global == "--sort=roots") {
      sort = SortOrder::kRoots;
    } else if (global == "--sort=global") {
      sort = SortOrder::kGlobal;
    } else if (global == "--sort=none") {
      sort = SortOrder::kNone;
    }
  }
  return sort;
}

// Emits the buffered listing best-score-first. STABLE so equal scores keep the walk's order, which
// the style's --sort already made deterministic - a plain sort would make ties depend on the
// algorithm instead.
void EmitRanked(std::vector<std::pair<int, std::string>>& ranked, const EmitFn& emit) {
  std::stable_sort(
      ranked.begin(), ranked.end(), [](const auto& lhs, const auto& rhs) { return lhs.first > rhs.first; });
  for (const auto& [score, text] : ranked) {
    emit(text);
  }
}

// --sort=score: rank the printed listing by the -fuzzy score instead of a traversal order. It is
// deliberately NOT a SortOrder: every other mode orders the WALK, which streams, while a score only
// exists once an entry has been evaluated - so the walk keeps its style default (which decides ties)
// and the results are ranked afterwards. Last occurrence wins; a later --sort=MODE turns ranking
// back off, so the flag reads left to right like every other last-wins global.
bool ResolveRankByScore(const std::vector<std::string>& globals) {
  bool rank = false;
  for (const std::string& global : globals) {
    if (global == "--sort=score") {
      rank = true;
    } else if (absl::StartsWith(global, "--sort")) {
      rank = false;
    }
  }
  return rank;
}

}  // namespace

// xff -j N / -j=N / --jobs=N: worker threads for the parallel directory read-ahead (see
// docs/design-parallel.md). When absent, the count is style-scoped (DefaultWorkers).
// Last occurrence wins; a non-positive or unparseable value is a usage error.
absl::StatusOr<std::size_t> ResolveJobs(const std::vector<std::string>& globals, std::optional<registry::Style> style) {
  std::optional<std::size_t> jobs;
  for (const std::string& global : globals) {
    std::string_view value;
    if (global.starts_with("--jobs=")) {
      value = std::string_view(global).substr(7);
    } else {
      continue;
    }
    if (value == "all") {  // every detected core, regardless of mode
      const unsigned detected = std::thread::hardware_concurrency();
      jobs = detected == 0 ? 1 : detected;
      continue;
    }
    std::size_t parsed = 0;
    if (!absl::SimpleAtoi(value, &parsed) || parsed < 1) {
      return absl::InvalidArgumentError(absl::StrCat("'", value, "': expected a positive integer or 'all'"));
    }
    jobs = parsed;
  }
  return jobs.has_value() ? *jobs : DefaultWorkers(style);
}

namespace {

// xff --summary[=overall|type|ext|lang|mime|user|group]: reduce the matches to a count +
// total size table instead of printing each one. Bare --summary / =overall is one total row;
// =type groups by file type, =ext by filename extension, =lang by programming language, =mime by
// media type, =user (alias =owner) by owner name, =group by owning group (each a files-per-key
// histogram); =none / absent is off. The mime/user/group keys reuse the field vocabulary (the
// {mime}/{user}/{group} renderers), so they cannot drift from the field values.
enum class SummaryMode : std::uint8_t {
  kOff,
  kOverall,
  kCompare,
  kType,
  kExt,
  kLanguage,
  kMime,
  kUser,
  kGroup,
  kHash,
  kHashVerification,
  kTemplate,
};

// One --summary sink: a group-by mode plus the {template} string (mode == kTemplate only). --summary
// is repeatable, like --histogram, so a run can carry several independent summary tables.
struct SummarySpec {
  SummaryMode mode = SummaryMode::kOverall;
  std::string key_template;
  std::size_t request_index = 0;
};

// Parses --summary[=X] into ordered sinks. Explicit requests append; implicit comparison-summary
// requests reuse an existing comparison sink. The value selects the mode, and --summary=none clears
// all sinks. Repeated explicit requests retain their distinct request identities.
std::vector<SummarySpec> ResolveSummaries(const std::vector<std::string>& globals, bool compare = false) {
  using ModePair = std::pair<std::string_view, SummaryMode>;
  static constexpr auto kModes = mbo::container::MakeLimitedMap(
      ModePair{"--summary=compare", SummaryMode::kCompare}, ModePair{"--summary", SummaryMode::kOverall},
      ModePair{"--summary=ext", SummaryMode::kExt}, ModePair{"--summary=group", SummaryMode::kGroup},
      ModePair{"--summary=hash", SummaryMode::kHash}, ModePair{"--summary=lang", SummaryMode::kLanguage},
      ModePair{"--summary=mime", SummaryMode::kMime}, ModePair{"--summary=overall", SummaryMode::kOverall},
      ModePair{"--summary=owner", SummaryMode::kUser}, ModePair{"--summary=type", SummaryMode::kType},
      ModePair{"--summary=user", SummaryMode::kUser},
      ModePair{"--summary=hash-verification", SummaryMode::kHashVerification});
  constexpr std::string_view kPrefix = "--summary=";
  std::vector<SummarySpec> specs;
  for (const std::string& global : globals) {
    if (global == "--compare=summary" || (global == "--summary" && compare)) {
      if (absl::c_none_of(specs, [](const SummarySpec& spec) { return spec.mode == SummaryMode::kCompare; })) {
        specs.push_back({.mode = SummaryMode::kCompare});
      }
      if (global == "--summary"
          && absl::c_any_of(globals, [](std::string_view flag) { return flag.starts_with("--summary-scope="); })) {
        specs.push_back({.mode = SummaryMode::kOverall});
      }
    } else if (global == "--summary=none") {
      specs.clear();
    } else if (global.starts_with("--summary={")) {
      specs.push_back({.mode = SummaryMode::kTemplate, .key_template = global.substr(kPrefix.size())});
    } else if (const auto it = kModes.find(global); it != kModes.end()) {
      specs.push_back({.mode = it->second, .key_template = ""});
    }
  }
  for (std::size_t index = 0; index < specs.size(); ++index) {
    specs.at(index).request_index = index;
  }
  return specs;
}

absl::Status ValidateSummaryScopeDriver(const std::vector<std::string>& globals, bool compare) {
  const bool explicit_scope =
      absl::c_any_of(globals, [](std::string_view flag) { return flag.starts_with("--summary-scope="); });
  if (!explicit_scope) {
    return absl::OkStatus();
  }
  const auto summaries = ResolveSummaries(globals, compare);
  if (absl::c_any_of(summaries, [](const SummarySpec& summary) { return summary.mode != SummaryMode::kCompare; })) {
    return absl::OkStatus();
  }
  return absl::InvalidArgumentError(
      "requires an active file summary such as --summary or --summary=ext; "
      "--compare=summary expands to --summary=compare, which only summarizes comparison results");
}

// Scope selection is independent of per-path comparison output. Each occurrence replaces
// the preceding list; aliases expand in place and duplicate scopes keep their first position.
absl::StatusOr<std::vector<std::string>> ResolveSummaryScopes(const std::vector<std::string>& globals, bool compare) {
  std::vector<std::string> scopes =
      compare ? std::vector<std::string>{"left-total", "right-total"} : std::vector<std::string>{"all"};
  for (const std::string& global : globals) {
    constexpr std::string_view kPrefix = "--summary-scope=";
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    scopes.clear();
    const auto append = [&](std::string_view scope) {
      if (!absl::c_linear_search(scopes, scope)) {
        scopes.emplace_back(scope);
      }
    };
    for (const std::string_view scope : absl::StrSplit(std::string_view(global).substr(kPrefix.size()), ',')) {
      if (scope == "left" || scope == "right") {
        append(absl::StrCat(scope, "-total"));
      } else if (scope == "compare") {
        append("left-total");
        append("right-total");
      } else if (scope == "diff") {
        append("left-only");
        append("right-only");
        append("different");
      } else if (
          scope == "all" || scope == "root" || scope == "left-only" || scope == "right-only" || scope == "different"
          || scope == "identical" || scope == "left-total" || scope == "right-total") {
        append(scope);
      } else {
        return absl::InvalidArgumentError(absl::StrCat("unknown summary scope '", scope, "'"));
      }
    }
  }
  if (!compare && absl::c_any_of(scopes, [](std::string_view scope) { return scope != "all" && scope != "root"; })) {
    return absl::InvalidArgumentError("comparison summary scopes require --compare");
  }
  return scopes;
}

// The concatenation of every --summary={template} string, for the -capture reference check (a
// {capture.NAME} used in any summary key counts as referenced).
std::string AllSummaryTemplates(const std::vector<std::string>& globals) {
  std::string out;
  for (const std::string& global : globals) {
    if (global.starts_with("--summary={")) {
      absl::StrAppend(&out, global.substr(std::string_view("--summary=").size()));
    }
  }
  return out;
}

// The readable file-type word used as a --summary=type group key, keyed by file
// type (kUnknown and any unmapped value fall through to "unknown"). A constexpr map,
// per the style's preference for a uniform key -> value mapping over a switch.
using TypeNamePair = std::pair<vfs::FileType, std::string_view>;
constexpr auto kTypeNames = mbo::container::MakeLimitedMap(
    TypeNamePair{vfs::FileType::kBlockDevice, "block-device"},
    TypeNamePair{vfs::FileType::kCharDevice, "char-device"},
    TypeNamePair{vfs::FileType::kDirectory, "directory"},
    TypeNamePair{vfs::FileType::kFifo, "fifo"},
    TypeNamePair{vfs::FileType::kRegular, "file"},
    TypeNamePair{vfs::FileType::kSocket, "socket"},
    TypeNamePair{vfs::FileType::kSymlink, "symlink"});

std::string_view TypeName(vfs::FileType type) {
  const auto it = kTypeNames.find(type);
  return it == kTypeNames.end() ? "unknown" : it->second;  // kUnknown / unmapped -> "unknown"
}

// The filename extension used as a --summary=ext group key: the part after the
// last '.', or "(none)" when there is none (including a leading-dot dotfile).
std::string SummaryExtension(std::string_view name) {
  const std::string_view::size_type dot = name.rfind('.');
  if (dot == std::string_view::npos || dot == 0) {
    return "(none)";
  }
  return std::string(name.substr(dot + 1));
}

// Metadata-only group keys; hash and template keys use the full rendering context below.
// The mime/user/group keys render the matching field ({mime}/{user}/{group}) so the reduction
// reuses the field
// vocabulary rather than re-deriving the value; the field renderers never return empty (owner /
// group fall back to the numeric id, mime to application/octet-stream), so no "(none)" bucket.
std::string MetadataSummaryKey(SummaryMode mode, const Visit& visit) {
  switch (mode) {
    case SummaryMode::kExt: return SummaryExtension(visit.name);
    case SummaryMode::kType: return std::string(TypeName(visit.metadata.type));
    case SummaryMode::kLanguage: {
      const std::string_view lang = language::LanguageForName(visit.name);
      return lang.empty() ? "(none)" : std::string(lang);  // Unrecognized names share one bucket.
    }
    case SummaryMode::kMime: return fields::Render("{mime}", visit.path, visit.metadata, visit.depth);
    case SummaryMode::kUser: return fields::Render("{user}", visit.path, visit.metadata, visit.depth);
    case SummaryMode::kGroup: return fields::Render("{group}", visit.path, visit.metadata, visit.depth);
    default: return "total";  // kOverall: a single bucket
  }
}

// xff --histogram=BUCKET[:MEASURE] (repeatable): reduce matches to a bar chart instead of (or
// alongside) the --summary table. BUCKET groups the matches - categorical (overall / type / ext /
// lang / mime / user / group) or a numeric-range field (size / lines by order of magnitude, depth
// per level). The optional MEASURE is the bar's value (see HistAgg). Independent of and combinable
// with --summary; both are terminal reductions fed by one walk.
enum class HistBucket : std::uint8_t {
  kOverall,
  kType,
  kExt,
  kLang,
  kMime,
  kUser,
  kGroup,
  kSizeRange,
  kLinesRange,
  kDepthRange,
};

// A numeric-range bucket (size / lines / depth) draws its bars in ascending range order; a
// categorical bucket sorts by bar height and honors --top.
constexpr bool IsNumericBucket(HistBucket bucket) {
  return bucket == HistBucket::kSizeRange || bucket == HistBucket::kLinesRange || bucket == HistBucket::kDepthRange;
}

// A histogram's measure: the count of matched entries (the default), or an aggregate of a numeric
// field. kCount ignores `metric`; the aggregators reduce the metric field per bucket.
enum class HistAgg : std::uint8_t { kCount, kSum, kMean, kMin, kMax };
enum class HistMetric : std::uint8_t { kSize, kLines };  // the numeric field an aggregate reduces

struct HistogramSpec {
  HistBucket bucket = HistBucket::kOverall;
  HistAgg agg = HistAgg::kCount;
  HistMetric metric = HistMetric::kSize;  // only when agg != kCount
  std::string label;                      // the spec as written, for the jsonl tag + text heading
};

// The running per-bucket aggregate. `label` is the bucket's display text (the map key itself for a
// categorical bucket; a range like "10-99" for a numeric one). min/max are valid iff count>0.
struct HistCell {
  std::string label;
  std::uint64_t count = 0;
  std::uint64_t sum = 0;
  std::uint64_t min = 0;
  std::uint64_t max = 0;
};

// Parses a `--histogram` MEASURE (the part after `BUCKET:`) into (aggregator, metric). "count" is
// the aggregator-free measure; every other form must be AGG(FIELD) with AGG in sum/mean/min/max and
// FIELD in size/lines. A bare field with no aggregator (e.g. `lines`) is a usage error, per design.
absl::StatusOr<std::pair<HistAgg, HistMetric>> ParseHistMeasure(std::string_view measure) {
  const std::string_view::size_type open = measure.find('(');
  if (open == std::string_view::npos || measure.empty() || measure.back() != ')') {
    return absl::InvalidArgumentError(
        absl::StrCat(
            "histogram metric '", measure, "' needs an aggregator: sum(size), mean(lines), min(...), or max(...)"));
  }
  const std::string_view agg_name = measure.substr(0, open);
  const std::string_view field = measure.substr(open + 1, measure.size() - open - 2);
  HistAgg agg = HistAgg::kSum;
  if (agg_name == "sum") {
    agg = HistAgg::kSum;
  } else if (agg_name == "mean") {
    agg = HistAgg::kMean;
  } else if (agg_name == "min") {
    agg = HistAgg::kMin;
  } else if (agg_name == "max") {
    agg = HistAgg::kMax;
  } else {
    return absl::InvalidArgumentError(
        absl::StrCat("unknown histogram aggregator '", agg_name, "'; use sum, mean, min, or max"));
  }
  HistMetric metric = HistMetric::kSize;
  if (field == "size") {
    metric = HistMetric::kSize;
  } else if (field == "lines") {
    metric = HistMetric::kLines;
  } else {
    return absl::InvalidArgumentError(absl::StrCat("unknown histogram metric field '", field, "'; use size or lines"));
  }
  return std::make_pair(agg, metric);
}

// An order-of-magnitude range bucket for `value`: {order-preserving map key, human range label}.
// "0" for zero, then "1-9", "10-99", "100-999", ...; the map key is the zero-padded magnitude so
// buckets sort ascending. Exact integer math (no log/pow rounding).
std::pair<std::string, std::string> MagnitudeBucket(std::uint64_t value) {
  if (value == 0) {
    return {"00", "0"};
  }
  int magnitude = 0;
  std::uint64_t low = 1;
  for (std::uint64_t rest = value; rest >= 10; rest /= 10) {
    ++magnitude;
    low *= 10;
  }
  return {absl::StrFormat("%02d", magnitude + 1), absl::StrCat(low, "-", (low * 10) - 1)};
}

// A per-value depth bucket: one bucket per level. The map key is zero-padded so 2 sorts before 10.
std::pair<std::string, std::string> DepthBucket(int depth) {
  return {absl::StrFormat("%06d", depth), absl::StrCat(depth)};
}

// The {order-preserving map key, display label} for `visit` under `spec`, or nullopt when the bucket
// field is unavailable (a numeric lines bucket for a non-regular or binary file). Categorical
// buckets reuse SummaryKey; numeric buckets range-bucket a field.
std::optional<std::pair<std::string, std::string>> HistBucketKey(
    const HistogramSpec& spec,
    const Visit& visit,
    const vfs::FileSystem& fs,
    const ContentSnapshot& content) {
  switch (spec.bucket) {
    case HistBucket::kOverall:
    case HistBucket::kType:
    case HistBucket::kExt:
    case HistBucket::kLang:
    case HistBucket::kMime:
    case HistBucket::kUser:
    case HistBucket::kGroup: {
      // Categorical buckets reuse SummaryKey; the map converts the bucket to its summary mode
      // (kOverall - and any unmapped value - is the single "total" key).
      using BucketModePair = std::pair<HistBucket, SummaryMode>;
      constexpr auto kBucketModes = mbo::container::MakeLimitedMap(
          BucketModePair{HistBucket::kType, SummaryMode::kType}, BucketModePair{HistBucket::kExt, SummaryMode::kExt},
          BucketModePair{HistBucket::kLang, SummaryMode::kLanguage},
          BucketModePair{HistBucket::kMime, SummaryMode::kMime}, BucketModePair{HistBucket::kUser, SummaryMode::kUser},
          BucketModePair{HistBucket::kGroup, SummaryMode::kGroup});
      const auto it = kBucketModes.find(spec.bucket);
      const SummaryMode mode = it == kBucketModes.end() ? SummaryMode::kOverall : it->second;
      const std::string key = MetadataSummaryKey(mode, visit);
      return std::make_pair(key, key);
    }
    case HistBucket::kSizeRange: return MagnitudeBucket(visit.metadata.size);
    case HistBucket::kLinesRange: {
      if (visit.metadata.type != vfs::FileType::kRegular) {
        return std::nullopt;
      }
      const auto lines = content.Lines(fs, visit.path);
      return lines ? std::optional(MagnitudeBucket(*lines)) : std::nullopt;
    }
    case HistBucket::kDepthRange: return DepthBucket(visit.depth);
  }
  return std::nullopt;
}

absl::StatusOr<std::vector<HistogramSpec>> ResolveHistograms(const std::vector<std::string>& globals) {
  constexpr std::string_view kFlag = "--histogram";
  std::vector<HistogramSpec> specs;
  for (const std::string_view global : globals) {
    if (global != kFlag && !absl::StartsWith(global, absl::StrCat(kFlag, "="))) {
      continue;
    }
    const std::string_view value = global == kFlag ? "overall" : global.substr(kFlag.size() + 1);
    const std::string_view::size_type colon = value.find(':');
    const std::string_view bucket_name = value.substr(0, colon);
    HistogramSpec spec;
    spec.label = std::string(value);
    if (bucket_name == "overall") {
      spec.bucket = HistBucket::kOverall;
    } else if (bucket_name == "type") {
      spec.bucket = HistBucket::kType;
    } else if (bucket_name == "ext") {
      spec.bucket = HistBucket::kExt;
    } else if (bucket_name == "lang") {
      spec.bucket = HistBucket::kLang;
    } else if (bucket_name == "mime") {
      spec.bucket = HistBucket::kMime;
    } else if (bucket_name == "user" || bucket_name == "owner") {
      spec.bucket = HistBucket::kUser;
    } else if (bucket_name == "group") {
      spec.bucket = HistBucket::kGroup;
    } else if (bucket_name == "size") {
      spec.bucket = HistBucket::kSizeRange;
    } else if (bucket_name == "lines") {
      spec.bucket = HistBucket::kLinesRange;
    } else if (bucket_name == "depth") {
      spec.bucket = HistBucket::kDepthRange;
    } else {
      return absl::InvalidArgumentError(
          absl::StrCat(
              "unknown --histogram bucket '", bucket_name,
              "'; use overall, type, ext, lang, mime, user, group, size, lines, or depth"));
    }
    if (colon != std::string_view::npos && value.substr(colon + 1) != "count") {
      MBO_MOVE_TO_OR_RETURN(ParseHistMeasure(value.substr(colon + 1)), const auto [agg, metric]);
      spec.agg = agg;
      spec.metric = metric;
    }
    specs.push_back(std::move(spec));
  }
  return specs;
}

// A horizontal bar `fraction` (0..1) of `width` cells wide. With unicode, the Unicode block
// elements give eighth-of-a-cell precision (full block plus a partial); otherwise ASCII '#'
// rounded to whole cells. Empty for fraction 0.
std::string HistogramBar(double fraction, std::size_t width, bool unicode) {
  fraction = std::clamp(fraction, 0.0, 1.0);
  if (!unicode) {
    // NOLINTNEXTLINE(modernize-return-braced-init-list): braces would narrow
    return std::string(static_cast<std::size_t>(std::llround(fraction * static_cast<double>(width))), '#');
  }
  // Empty, then U+258F through U+2589: one through seven eighths of a cell.
  constexpr std::array<std::string_view, 8> kPartials = {"", "▏", "▎", "▍", "▌", "▋", "▊", "▉"};
  const auto eighths = static_cast<std::size_t>(std::llround(fraction * static_cast<double>(width) * 8.0));
  std::string bar;
  for (std::size_t full = eighths / 8; full > 0; --full) {
    bar += "█";  // U+2588 FULL BLOCK.
  }
  bar += kPartials.at(eighths % 8);
  return bar;
}

// The rendered aggregate for one bucket: a double for bar-scaling and sorting, an aligned text
// form, and the JSON number. mean is fixed to `precision` decimals; the integer aggregators
// (count / sum / min / max) group digits for the text form and emit a bare integer for JSON.
struct HistValue {
  double scale = 0;
  std::string text;
  std::string json;
};

HistValue HistMeasureValue(HistAgg agg, const HistCell& cell, unsigned precision) {
  const auto integer = [](std::uint64_t value) {
    return HistValue{.scale = static_cast<double>(value), .text = format::Int(value, ','), .json = absl::StrCat(value)};
  };
  switch (agg) {
    case HistAgg::kSum: return integer(cell.sum);
    case HistAgg::kMin: return integer(cell.min);
    case HistAgg::kMax: return integer(cell.max);
    case HistAgg::kMean: {
      const double mean = cell.count == 0 ? 0.0 : static_cast<double>(cell.sum) / static_cast<double>(cell.count);
      std::string formatted;
      if (!absl::FormatUntyped(
              &formatted, absl::UntypedFormatSpec(absl::StrCat("%.", precision, "f")), {absl::FormatArg(mean)})) {
        formatted = absl::StrCat(mean);  // defensive: the format is always valid
      }
      return HistValue{.scale = mean, .text = formatted, .json = formatted};
    }
    case HistAgg::kCount: break;
  }
  return integer(cell.count);
}

// Parses one --context SPEC: a bare non-negative integer sets both sides, else comma-separated
// A:N / B:N / C:N tokens set after / before / both (last value per side wins). A side absent from
// the result was not mentioned and therefore does not override an earlier global.
struct ContextSides {
  std::optional<std::size_t> before;
  std::optional<std::size_t> after;
};

absl::StatusOr<ContextSides> ParseContextSpec(std::string_view spec) {
  if (std::size_t both = 0; absl::SimpleAtoi(spec, &both)) {
    return ContextSides{.before = both, .after = both};
  }
  ContextSides result;
  for (const std::string_view token : absl::StrSplit(spec, ',', absl::SkipEmpty())) {
    const std::size_t colon = token.find(':');
    std::size_t value = 0;
    if (colon == std::string_view::npos || !absl::SimpleAtoi(token.substr(colon + 1), &value)) {
      return absl::InvalidArgumentError(absl::StrCat("bad --context token '", token, "' (use N, or A:N / B:N / C:N)"));
    }
    const std::string_view side = token.substr(0, colon);
    if (side == "A" || side == "a") {
      result.after = value;
    } else if (side == "B" || side == "b") {
      result.before = value;
    } else if (side == "C" || side == "c") {
      result.before = value;
      result.after = value;
    } else {
      return absl::InvalidArgumentError(absl::StrCat("bad --context side '", side, "' (use A, B, or C)"));
    }
  }
  return result;
}

GrepOptions ResolveGrepOptions(const std::vector<std::string>& globals, bool rg = false, bool terminal = false) {
  GrepOptions result;
  result.line_number = !rg || terminal;
  result.heading = rg && terminal;
  result.rg_mode = rg;
  for (const std::string_view argument : globals) {
    const auto flag = cli::LookupGlobalArgument(argument);
    if (!flag.has_value()) {
      continue;
    }
    using enum cli::GlobalFlag::GrepEffect;
    switch (flag->grep_effect) {
      case kNone: break;
      case kQuiet: result.quiet = true; break;
      case kMatchOutput: result.match_output = true; break;
      case kNoMatchOutput: result.match_output = false; break;
      case kCountLines: result.output = GrepOptions::Output::kCount; break;
      case kCountMatches: result.output = GrepOptions::Output::kCountMatches; break;
      case kFilesWithMatches: result.output = GrepOptions::Output::kFilesWithMatches; break;
      case kFilesWithoutMatch: result.output = GrepOptions::Output::kFilesWithoutMatch; break;
      case kOnlyMatching: result.only_matching = true; break;
      case kWholeLines: result.only_matching = false; break;
      case kInvertMatch: result.invert = true; break;
      case kPositiveMatch: result.invert = false; break;
      case kLineNumber: result.line_number = true; break;
      case kNoLineNumber: result.line_number = false; break;
      case kFilename: result.filename = true; break;
      case kNoFilename: result.filename = false; break;
    }
  }
  if (rg && result.invert) {
    result.only_matching = false;
  }
  return result;
}

bool GrepSuppressesTemplate(const std::vector<std::string>& globals) {
  return ResolveGrepOptions(globals).output != GrepOptions::Output::kLines;
}

// --context=SPEC / --context-before=N / --context-after=N (grep -C/-B/-A): the lines of context
// -grep prints before/after each match. Processed in order, last value per side wins; `specified`
// distinguishes a deliberate `--context=0` from no context flag. A malformed value is a usage error.
struct GrepContext {
  std::size_t before = 0;
  std::size_t after = 0;
  bool specified = false;
};

absl::StatusOr<GrepContext> ResolveGrepContext(const std::vector<std::string>& globals) {
  GrepContext result;
  for (const std::string_view global : globals) {
    const std::size_t equals = global.find('=');
    if (equals == std::string_view::npos) {
      continue;
    }
    const auto flag = cli::LookupGlobal(global.substr(0, equals));
    if (!flag.has_value()) {
      continue;
    }
    const std::string_view value = global.substr(equals + 1);
    if (flag->context_effect == cli::GlobalFlag::ContextEffect::kBoth) {
      result.specified = true;
      MBO_ASSIGN_OR_RETURN(const ContextSides sides, ParseContextSpec(value));
      result.before = sides.before.value_or(result.before);
      result.after = sides.after.value_or(result.after);
    } else if (flag->context_effect == cli::GlobalFlag::ContextEffect::kBefore) {
      result.specified = true;
      if (!absl::SimpleAtoi(value, &result.before)) {
        return absl::InvalidArgumentError(absl::StrCat("bad ", flag->name, " value '", value, "'"));
      }
    } else if (flag->context_effect == cli::GlobalFlag::ContextEffect::kAfter) {
      result.specified = true;
      if (!absl::SimpleAtoi(value, &result.after)) {
        return absl::InvalidArgumentError(absl::StrCat("bad ", flag->name, " value '", value, "'"));
      }
    }
  }
  return result;
}

absl::StatusOr<mbo::diff::DiffOptions::OutputFormat> ResolveDiffFormat(const std::vector<std::string>& globals) {
  std::string_view value;
  constexpr std::string_view kPrefix = "--diff-format=";
  for (const std::string& global : globals) {
    if (global.starts_with(kPrefix)) {
      value = std::string_view(global).substr(kPrefix.size());
    }
  }
  if (value.empty()) {
    return mbo::diff::DiffOptions::OutputFormat::kUnified;
  }
  const auto parsed = ParseDiffFormatFlag(value);
  if (!parsed.has_value()) {
    return absl::InvalidArgumentError(
        absl::StrCat("unknown diff format '", value, "' (use u/unified, c/context, n/normal, or y/side-by-side)"));
  }
  return *parsed;
}

// xff's output selector (position-independent globals, last wins, default plain):
// --format=plain|nul|jsonl|csv|tsv|aligned|markdown|md|tree, with -0 a shorthand
// for NUL. find's -print/-print0 keep their fixed formats; this drives only the
// implicit (default) print.
render::Format ResolveFormat(const std::vector<std::string>& globals) {
  render::Format format = render::Format::kPlain;
  for (const std::string& global : globals) {
    if (global == "-0" || global == "--format=nul") {
      format = render::Format::kNul;
    } else if (global == "--format=plain") {
      format = render::Format::kPlain;
    } else if (global == "--format=jsonl") {
      format = render::Format::kJsonl;
    } else if (global == "--format=csv") {
      format = render::Format::kCsv;
    } else if (global == "--format=tsv") {
      format = render::Format::kTsv;
    } else if (global == "--format=aligned") {
      format = render::Format::kAligned;
    } else if (global == "--format=markdown" || global == "--format=md") {
      format = render::Format::kMarkdown;  // `md` is the short alias of the canonical `markdown`
    } else if (global == "--format=tree") {
      format = render::Format::kTree;
    }
  }
  return format;
}

// --unicode=auto|always|never: whether --format=tree draws Unicode box-drawing connectors (else
// ASCII). auto (the default) uses Unicode when the locale is UTF-8 (LC_ALL / LC_CTYPE / LANG,
// first set wins), the way --color=auto probes the tty. Last occurrence wins; bare --unicode ==
// --unicode=always.
bool ResolveUnicode(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--unicode=";
  std::optional<bool> forced;  // an explicit non-auto --unicode value
  for (const std::string& global : globals) {
    if (global == "--unicode") {
      forced = true;  // a bare --unicode forces Unicode on
    } else if (global.starts_with(kPrefix)) {
      // The shared vocabulary (auto / always / never plus yes / no / 1 / true / 0 /
      // false); an unrecognized value is ignored, leaving the prior resolution.
      if (const std::optional<values::Tristate> tri =
              values::ParseTristate(std::string_view(global).substr(kPrefix.size()));
          tri.has_value()) {
        if (*tri == values::Tristate::kAuto) {
          forced.reset();
        } else {
          forced = *tri == values::Tristate::kOn;
        }
      }
    }
  }
  if (forced.has_value()) {
    return *forced;
  }
  // POSIX precedence: LC_ALL overrides LC_CTYPE, which overrides LANG.
  static constexpr std::array kLocaleVars = std::to_array<std::string_view>({
      "LC_ALL",
      "LC_CTYPE",
      "LANG",
  });
  for (const std::string_view var : kLocaleVars) {
    if (const std::optional<std::string> value = env::Get(var); value.has_value() && !value->empty()) {
      return absl::StrContains(absl::AsciiStrToUpper(*value), "UTF");  // en_US.UTF-8, C.UTF-8, ...
    }
  }
  return false;  // no locale set -> ASCII is the safe default
}

// --columns=FIELD,FIELD,... : the tabular column set for --format=csv / tsv, drawn from
// the {field} vocabulary (a column may carry a :qualifier, like {field}). Last occurrence
// wins; empty (absent) keeps the single default `path` column.
std::vector<std::string> ResolveColumns(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--columns=";
  std::vector<std::string> columns;
  for (const std::string& global : globals) {
    if (global.starts_with(kPrefix)) {
      columns = absl::StrSplit(std::string_view(global).substr(kPrefix.size()), ',');  // last --columns wins
    }
  }
  return columns;
}

// --path-encoding=raw|escape: how the plain renderer emits path bytes (see
// render::PathEncoding). Mirrors ResolveFormat -- last occurrence wins, the
// find-compatible kRaw default; applies only to the default/plain output.
render::PathEncoding ResolvePathEncoding(const std::vector<std::string>& globals) {
  render::PathEncoding encoding = render::PathEncoding::kRaw;
  for (const std::string& global : globals) {
    if (global == "--path-encoding=raw") {
      encoding = render::PathEncoding::kRaw;
    } else if (global == "--path-encoding=escape") {
      encoding = render::PathEncoding::kEscape;
    }
  }
  return encoding;
}

// --template=TMPL renders each match through the field vocabulary (xff-native),
// overriding --format for the implicit print. Last occurrence wins; nullopt when
// absent.
std::optional<std::string> ResolveTemplate(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--template=";
  std::optional<std::string> tmpl;
  for (const std::string& global : globals) {
    if (global.starts_with(kPrefix)) {
      tmpl = global.substr(kPrefix.size());
    }
  }
  return tmpl;
}

// --timezone=ZONE (short alias --tz=ZONE) overrides the detected local zone used to interpret
// time-string arguments (-newerXt). Last occurrence of either spelling wins. An unknown zone is a
// usage error; absent the flag resolves the local-zone default only when consumed.
absl::StatusOr<absl::TimeZone> ResolveTimeZone(const std::vector<std::string>& globals, bool needed) {
  std::optional<std::string> spec;
  for (const std::string& global : globals) {
    static constexpr std::array kTimezonePrefixes = std::to_array<std::string_view>({
        "--timezone=",
        "--tz=",
    });
    for (const std::string_view prefix : kTimezonePrefixes) {
      if (global.starts_with(prefix)) {
        spec = global.substr(prefix.size());  // last occurrence of either spelling wins
      }
    }
  }
  if (!spec.has_value()) {
    return needed ? absl::LocalTimeZone() : absl::UTCTimeZone();
  }
  if (const std::optional<absl::TimeZone> zone = datetime::ParseTimeZone(*spec); zone.has_value()) {
    return *zone;
  }
  return absl::InvalidArgumentError(absl::StrCat("unknown time zone: '", *spec, "'"));
}

// --block-size=SIZE sets the bytes-per-block for a bare `-size N` and `-size Nb`
// (find's historical default is 512). Last occurrence wins.
constexpr std::uint64_t kDefaultFindBlockSizeBytes = 512;

absl::StatusOr<std::uint64_t> ResolveBlockSize(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--block-size=";
  std::optional<std::string> spec;
  for (const std::string& global : globals) {
    if (global.starts_with(kPrefix)) {
      spec = global.substr(kPrefix.size());  // last occurrence wins
    }
  }
  if (!spec.has_value()) {
    return kDefaultFindBlockSizeBytes;
  }
  return ParseBlockSize(*spec);
}

// --regextype=RE2|EXACT|PCRE2: validates the grammar selector for the whole run. The grammar itself
// is resolved by the parser (parser::GrammarFromGlobals) and pre-compiled into each matcher; this is
// the single validating reader, called unconditionally so it guards every pattern predicate
// (-regex/-rxc/-grep). RE2 (default), ERE, and the non-regex grammars are core engines. PCRE2
// is a build-time extra: when its backend is not linked it is a usage error here, never a silent RE2
// fallback. MATCH is still reserved. An unknown value is a usage error. All are refused before the
// walk (exit 2). Last occurrence wins (the parser agrees).
absl::Status ValidateRegextype(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--regextype=";
  std::optional<std::string_view> selected;
  for (const std::string& global : globals) {
    if (global == "--re2") {
      selected = "RE2";
    } else if (global == "--pcre") {
      selected = "PCRE2";
    } else if (global.starts_with(kPrefix)) {
      selected = std::string_view(global).substr(kPrefix.size());
    }
  }
  if (selected.has_value()) {
    const std::string_view value = *selected;
    if (value == "RE2" || value == "ERE" || value == "EXACT" || value == "FNMATCH" || value == "GLOB"
        || value == "SHGLOB") {
      return absl::OkStatus();  // core engines, always linked
    }
    if (value == "PCRE2") {
      if (!regex::Pcre2Available()) {
        return absl::InvalidArgumentError(
            "--regextype=PCRE2 is not built into this binary (the PCRE2 backend is a build extra)");
      }
    } else if (value == "MATCH") {
      return absl::InvalidArgumentError(
          absl::StrCat(
              "--regextype=", value,
              " is reserved and not supported yet; use RE2, ERE, EXACT, FNMATCH, GLOB, SHGLOB or PCRE2"));
    } else {
      return absl::InvalidArgumentError(
          absl::StrCat("unknown --regextype '", value, "'; expected RE2, ERE, EXACT, FNMATCH, GLOB, SHGLOB or PCRE2"));
    }
  }
  return absl::OkStatus();
}

// --time-format=NAME sets the default format for a time field rendered without an
// explicit {:qualifier} (a datetime preset name or a custom absl::FormatTime
// pattern). Last occurrence wins; empty (absent) keeps the built-in "space"
// default. Any value is accepted verbatim (an unknown name renders literally,
// like printf), so there is nothing to reject.
std::string ResolveTimeFormat(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--time-format=";
  std::string format;
  for (const std::string& global : globals) {
    if (global.starts_with(kPrefix)) {
      format = global.substr(kPrefix.size());  // last occurrence wins
    }
  }
  return format;
}

// --time-zone-suffix=auto|always|never controls whether a time field's named preset
// renders its zone suffix. Uses the shared tri-state parser, so true/yes/on == always
// and false/no/off == never; last occurrence wins, and an absent or unrecognized value
// keeps kAuto (each preset's built-in default).
datetime::ZoneSuffix ResolveZoneSuffix(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--time-zone-suffix=";
  datetime::ZoneSuffix suffix = datetime::ZoneSuffix::kAuto;
  for (const std::string& global : globals) {
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    if (const std::optional<values::Tristate> tri = values::ParseTristate(global.substr(kPrefix.size()))) {
      suffix = *tri == values::Tristate::kOn    ? datetime::ZoneSuffix::kAlways
               : *tri == values::Tristate::kOff ? datetime::ZoneSuffix::kNever
                                                : datetime::ZoneSuffix::kAuto;
    }
  }
  return suffix;
}

// Wraps a FileSystem so Remove previews (emits the path) instead of deleting:
// backs --dry-run for -delete. ReadDir/Stat pass through unchanged.
class ControlledFileSystem : public vfs::FileSystem {
 public:
  ControlledFileSystem(const vfs::FileSystem& fs, const config::SafetyPolicy& policy, EmitFn preview)
      : fs_(fs), policy_(policy), preview_(preview) {}

  absl::StatusOr<std::vector<vfs::Entry>> ReadDir(std::string_view dir) const override { return fs_.ReadDir(dir); }

  bool SupportsNameOnlyListings() const override { return fs_.SupportsNameOnlyListings(); }

  bool SupportsDirectoryMetadata(std::size_t stat_workers) const override {
    return fs_.SupportsDirectoryMetadata(stat_workers);
  }

  absl::StatusOr<vfs::DirectoryMetadata> ReadDirMetadata(std::string_view dir, vfs::MetadataFields fields)
      const override {
    return fs_.ReadDirMetadata(dir, fields);
  }

  absl::StatusOr<std::vector<vfs::Entry>> ReadDirNames(std::string_view dir) const override {
    return fs_.ReadDirNames(dir);
  }

  absl::StatusOr<vfs::DirectoryNames> ReadCompactNames(std::string_view dir) const override {
    return fs_.ReadCompactNames(dir);
  }

  absl::StatusOr<vfs::LazyDirectory> ReadLazyDirectory(std::string_view dir) const override {
    return fs_.ReadLazyDirectory(dir);
  }

  absl::StatusOr<vfs::Metadata> Stat(std::string_view path, bool follow) const override {
    return fs_.Stat(path, follow);
  }

  absl::StatusOr<vfs::Metadata> StatFields(std::string_view path, bool follow, vfs::MetadataFields fields)
      const override {
    return fs_.StatFields(path, follow, fields);
  }

  bool Access(std::string_view path, vfs::AccessMode mode) const override { return fs_.Access(path, mode); }

  absl::StatusOr<std::string> ReadLink(std::string_view path) const override { return fs_.ReadLink(path); }

  absl::StatusOr<std::string> FsType(std::string_view path) const override { return fs_.FsType(path); }

  absl::StatusOr<bool> IsCaseSensitive(std::string_view path) const override { return fs_.IsCaseSensitive(path); }

  std::optional<bool> UniformCaseSensitivity() const override { return fs_.UniformCaseSensitivity(); }

  absl::StatusOr<std::string> ReadContent(std::string_view path) const override { return fs_.ReadContent(path); }

  absl::StatusOr<std::string> ReadContentRange(std::string_view path, std::uint64_t offset, std::size_t length)
      const override {
    return fs_.ReadContentRange(path, offset, length);
  }

  absl::StatusOr<vfs::SharedReadSource> ContentSource(std::string_view path) const override {
    return fs_.ContentSource(path);
  }

  absl::Status Remove(std::string_view path) const override {
    auto mutations = policy_.FileMutations();
    if (policy_.dry_run) {
      if (mutations.directories) {
        MBO_ASSIGN_OR_RETURN(const auto target, mutations.directories->Resolve(path, mutations));
        mutations = target.policy;
      }
      mutations.dry_run = false;
      MBO_ASSIGN_OR_RETURN(const auto metadata, fs_.Stat(path, false));
      MBO_RETURN_IF_ERROR(
          metadata.type == vfs::FileType::kDirectory ? mutations.DeleteDirectory() : mutations.Delete());
      preview_(absl::StrCat(path, "\n"));
      return absl::OkStatus();
    }
    // Actions run on the coordinator. Observe without following links: deleting a link
    // never removes its target's bytes. Metadata failure must not prevent removal.
    const auto metadata = fs_.StatFields(path, false, vfs::MetadataFields::kBasic);
    const absl::Status removed = fs_.RemoveControlled(path, mutations);
    if (!removed.ok()) {
      return mbo::status::StatusBuilder(removed) << absl::StrCat(
                 "; deleted earlier in this run: ", deleted_files_, " regular files, ", deleted_directories_,
                 " directories, ", deleted_other_, " other entries, ", deleted_unknown_, " entries of unknown type; ",
                 deleted_bytes_, " known file bytes removed (logical size, not disk space reclaimed)");
    }
    if (!metadata.ok()) {
      ++deleted_unknown_;
    } else if (metadata->type == vfs::FileType::kRegular) {
      ++deleted_files_;
      deleted_bytes_ += metadata->size;
    } else if (metadata->type == vfs::FileType::kDirectory) {
      ++deleted_directories_;
    } else {
      ++deleted_other_;
    }
    return absl::OkStatus();
  }

  absl::StatusOr<std::unique_ptr<vfs::OutputFile>> OpenOutput(std::string_view path, bool exclusive) const override {
    return fs_.OpenControlledOutput(path, exclusive, policy_.FileMutations());
  }

  absl::Status WriteContent(std::string_view path, std::string_view content) const override {
    MBO_ASSIGN_OR_RETURN(const auto output, OpenOutput(path, false));
    return output->Write(content);
  }

 private:
  const vfs::FileSystem& fs_;
  const config::SafetyPolicy& policy_;
  EmitFn preview_;
  // Only successful host removals count; previews and queued archive rewrites do not.
  mutable std::uint64_t deleted_files_ = 0;
  mutable std::uint64_t deleted_directories_ = 0;
  mutable std::uint64_t deleted_other_ = 0;
  mutable std::uint64_t deleted_unknown_ = 0;
  mutable std::uint64_t deleted_bytes_ = 0;
};

// Classify through registry metadata so aliases and every execution-family member agree.
std::optional<config::Capability> ActionCapability(const registry::Descriptor& descriptor) {
  if (descriptor.safety == registry::Safety::kSecurity) {
    return config::Capability::kExecution;
  }
  if (descriptor.safety == registry::Safety::kSafety) {
    return config::Capability::kFileDeletion;
  }
  if (descriptor.writes_file) {
    return config::Capability::kFileWriting;
  }
  return std::nullopt;
}

std::optional<std::string> BlockedAction(const parser::Expr& expr, const config::SafetyPolicy& policy) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    const auto capability = ActionCapability(*expr.descriptor);
    if (capability.has_value() && (!policy.directories || *capability == config::Capability::kExecution)
        && policy.Blocks(*capability)
        && (*capability != config::Capability::kFileDeletion
            || (policy.Blocks(config::Capability::kArchiveContentDeletion)
                && policy.Blocks(config::Capability::kDirectoryDeletion)))) {
      return absl::StrCat(expr.descriptor->name, ": blocked ", config::CapabilityName(*capability));
    }
    return std::nullopt;
  }
  if (const auto blocked = BlockedAction(*expr.lhs, policy); blocked.has_value()) {
    return blocked;
  }
  return expr.rhs ? BlockedAction(*expr.rhs, policy) : std::nullopt;
}

// A listing may retain a directory identity only when the command cannot
// replace it or delegate to a command that can change the host filesystem.
bool CanRetainDirectoryForStat(const parser::Expr& expr) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    return !ActionCapability(*expr.descriptor);
  }
  return CanRetainDirectoryForStat(*expr.lhs) && (!expr.rhs || CanRetainDirectoryForStat(*expr.rhs));
}

// Resolve once from capabilities. Only an unconditional metadata consumer allows eager
// prefetch: a name test to the left of a size test keeps that stat behind short-circuiting.
MetadataDemand ExpressionMetadata(const parser::Expr& expr) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    const bool needs_metadata =
        expr.descriptor->needs_metadata || (expr.grep_template != nullptr && expr.grep_template->NeedsBirthTime());
    return needs_metadata ? MetadataDemand::kAlways : MetadataDemand::kNever;
  }
  const MetadataDemand lhs = expr.lhs ? ExpressionMetadata(*expr.lhs) : MetadataDemand::kNever;
  const MetadataDemand rhs = expr.rhs ? ExpressionMetadata(*expr.rhs) : MetadataDemand::kNever;
  if (lhs == MetadataDemand::kAlways) {
    return lhs;
  }
  return lhs == MetadataDemand::kNever && rhs == MetadataDemand::kNever ? MetadataDemand::kNever
                                                                        : MetadataDemand::kOnDemand;
}

enum class TimeRequirement { kBirthTime, kCivilZone };

bool TemplateNeedsTime(const fields::Template& field, TimeRequirement requirement) {
  return requirement == TimeRequirement::kBirthTime ? field.NeedsBirthTime() : field.NeedsTimeZone();
}

bool PredicateNeedsTime(
    const parser::Expr& expr,
    bool exec_fields,
    bool grep_suppresses_template,
    TimeRequirement requirement) {
  const bool descriptor_needs_time =
      requirement == TimeRequirement::kBirthTime ? expr.descriptor->needs_birth_time : expr.descriptor->needs_time_zone;
  if (descriptor_needs_time
      || (!grep_suppresses_template && expr.grep_template != nullptr
          && TemplateNeedsTime(*expr.grep_template, requirement))) {
    return true;
  }
  const auto& expansion = expr.descriptor->argument_fields;
  if (expansion.syntax == registry::ArgumentFields::Syntax::kNone || (expansion.requires_exec_fields && !exec_fields)
      || expansion.first >= expr.args.size()) {
    return false;
  }
  const absl::Span<const std::string> args = expr.args;
  for (const std::string& arg :
       args.subspan(expansion.first, expansion.remaining ? args.size() - expansion.first : 1)) {
    if (expansion.syntax == registry::ArgumentFields::Syntax::kPrintf) {
      if (absl::c_any_of(fields::PrintfTemplates(arg), [requirement](const fields::Template& field) {
            return TemplateNeedsTime(field, requirement);
          })) {
        return true;
      }
    } else if (TemplateNeedsTime(fields::Template::Compile(arg), requirement)) {
      return true;
    }
  }
  return false;
}

bool ExpressionNeedsTime(
    const parser::Expr& expr,
    bool exec_fields,
    bool grep_suppresses_template,
    TimeRequirement requirement) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    return PredicateNeedsTime(expr, exec_fields, grep_suppresses_template, requirement);
  }
  return (expr.lhs && ExpressionNeedsTime(*expr.lhs, exec_fields, grep_suppresses_template, requirement))
         || (expr.rhs && ExpressionNeedsTime(*expr.rhs, exec_fields, grep_suppresses_template, requirement));
}

bool NeedsNativeCase(const parser::Expr& expr) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    return expr.descriptor->native_case;
  }
  return (expr.lhs && NeedsNativeCase(*expr.lhs)) || (expr.rhs && NeedsNativeCase(*expr.rhs));
}

// True if the expression requires the control anywhere. Used for the
// positional options that take effect run-wide regardless of position (-daystart).
bool ContainsControl(const parser::Expr& expr, registry::Control control) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate: return expr.descriptor->control == control;
    case parser::Expr::Kind::kNot: return ContainsControl(*expr.lhs, control);
    case parser::Expr::Kind::kAnd:
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kXnor:
    case parser::Expr::Kind::kComma: return ContainsControl(*expr.lhs, control) || ContainsControl(*expr.rhs, control);
  }
  return false;
}

// Number of occurrences of one control in the expression. Verification summaries require exactly
// one -hasheq because combining independent verdicts would otherwise hide which check failed.
std::size_t CountControl(const parser::Expr& expr, registry::Control control) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate: return expr.descriptor->control == control ? 1 : 0;
    case parser::Expr::Kind::kNot: return CountControl(*expr.lhs, control);
    case parser::Expr::Kind::kAnd:
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kXnor:
    case parser::Expr::Kind::kComma: return CountControl(*expr.lhs, control) + CountControl(*expr.rhs, control);
  }
  std::unreachable();
}

// Every `-first N` in the expression must carry a number. An unparseable or negative N is a usage
// error before the walk, NOT a filter that quietly admits nothing: `-first nope` is a typo, and a
// typo that silently returns an empty result set is indistinguishable from a tree with no matches.
// `-first 0` IS valid and means zero results - unambiguous, and the one case where "admit nothing"
// is what was asked for.
absl::Status ValidateFirstLimits(const parser::Expr& expr) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate: {
      if (!expr.descriptor.has_value() || expr.descriptor->control != registry::Control::kFirst) {
        return absl::OkStatus();
      }
      int limit = 0;
      if (expr.args.empty() || !absl::SimpleAtoi(expr.args.front(), &limit)) {
        return absl::InvalidArgumentError(
            absl::StrCat("expects a count, got '", expr.args.empty() ? "" : expr.args.front(), "'"));
      }
      if (limit < 0) {
        return absl::InvalidArgumentError(absl::StrCat("count cannot be negative, got '", expr.args.front(), "'"));
      }
      return absl::OkStatus();
    }
    case parser::Expr::Kind::kNot: return ValidateFirstLimits(*expr.lhs);
    case parser::Expr::Kind::kAnd:
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kXnor:
    case parser::Expr::Kind::kComma: {
      MBO_RETURN_IF_ERROR(ValidateFirstLimits(*expr.lhs));
      return ValidateFirstLimits(*expr.rhs);
    }
  }
  return absl::OkStatus();
}

absl::Status ValidateTopLimits(const parser::Expr& expr) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate: {
      if (!expr.descriptor.has_value() || expr.descriptor->control != registry::Control::kTop) {
        return absl::OkStatus();
      }
      int limit = 0;
      if (expr.args.empty() || !absl::SimpleAtoi(expr.args.front(), &limit)) {
        return absl::InvalidArgumentError(
            absl::StrCat("expects a count, got '", expr.args.empty() ? "" : expr.args.front(), "'"));
      }
      if (limit < 0) {
        return absl::InvalidArgumentError(absl::StrCat("count cannot be negative, got '", expr.args.front(), "'"));
      }
      return absl::OkStatus();
    }
    case parser::Expr::Kind::kNot: return ValidateTopLimits(*expr.lhs);
    case parser::Expr::Kind::kAnd:
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kXnor:
    case parser::Expr::Kind::kComma:
      MBO_RETURN_IF_ERROR(ValidateTopLimits(*expr.lhs));
      return ValidateTopLimits(*expr.rhs);
  }
  return absl::OkStatus();
}

struct ScoreDomain {
  std::optional<int> threshold;
  std::optional<parser::FuzzyModel> model;
  std::optional<int> auto_level;
  bool mixed_thresholds = false;
  bool mixed_models = false;
};

void InspectScoreDomain(const parser::Expr& expr, ScoreDomain& domain) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate:
      if (expr.descriptor->binding == registry::Binding::kFuzzy) {
        const int threshold = expr.fuzzy_threshold.value_or(0);
        domain.mixed_thresholds |= domain.threshold.value_or(threshold) != threshold;
        domain.threshold = threshold;
        domain.mixed_models |= domain.model.value_or(expr.fuzzy_model) != expr.fuzzy_model;
        domain.model = expr.fuzzy_model;
        if (expr.fuzzy_model == parser::FuzzyModel::kAuto) {
          domain.mixed_models |= domain.auto_level.value_or(expr.fuzzy_level) != expr.fuzzy_level;
          domain.auto_level = expr.fuzzy_level;
        }
      }
      return;
    case parser::Expr::Kind::kNot: InspectScoreDomain(*expr.lhs, domain); return;
    case parser::Expr::Kind::kAnd:
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kXnor:
    case parser::Expr::Kind::kComma:
      InspectScoreDomain(*expr.lhs, domain);
      InspectScoreDomain(*expr.rhs, domain);
      return;
  }
}

// Whether --sort=score can do what it says, checked before the walk. Both refusals are usage
// errors rather than a silent no-op: ordering by a value nothing produced is a mistake, and a
// format that cannot be reordered would drop the ranking without saying so.
absl::Status ValidateScoreRanking(
    bool rank_by_score,
    mbo::types::OptionalRef<const parser::Expr> expression,
    bool is_tree,
    bool buffered) {
  if (!rank_by_score) {
    return absl::OkStatus();
  }
  ScoreDomain domain;
  if (expression.has_value()) {
    InspectScoreDomain(*expression, domain);
  }
  if (!domain.model.has_value()) {
    std::vector<std::string_view> scoring_names;
    for (const auto& descriptor : registry::All()) {
      if (descriptor.binding == registry::Binding::kFuzzy) {
        scoring_names.push_back(descriptor.name);
      }
    }
    return absl::InvalidArgumentError(
        absl::StrCat("needs one of ", absl::StrJoin(scoring_names, ", "), " in the expression"));
  }
  if (domain.mixed_models) {
    return absl::InvalidArgumentError(
        "cannot compare fuzzy matches from different models; use the same auto level / fzf / sequence / levenshtein / "
        "shingles model on every -fuzzy/-fuzzypath test");
  }
  if (domain.mixed_thresholds) {
    return absl::InvalidArgumentError(
        "cannot compare fuzzy matches with different quality thresholds; use the same PCT% on every "
        "-fuzzy/-fuzzypath test (a bare fuzzy test has a 0% threshold)");
  }
  if (is_tree || buffered) {
    // --format=tree nests by path and the aligned/markdown writers stream rows through a width
    // buffer; either would silently ignore the ranking, which is worse than refusing it.
    return absl::InvalidArgumentError(
        absl::StrCat(
            "cannot rank a --format=", is_tree ? "tree" : "aligned/markdown",
            " listing; use a streaming format (the default, or --columns with csv/tsv)"));
  }
  return absl::OkStatus();
}

struct TopFlow {
  bool score_on_success = false;
  bool has_top = false;
  bool top_without_score = false;
};

TopFlow InspectTopFlow(const parser::Expr& expr, bool incoming_score) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate: {
      const bool scoring = expr.descriptor->binding == registry::Binding::kFuzzy;
      const bool top = expr.descriptor->control == registry::Control::kTop;
      return {
          .score_on_success = incoming_score || scoring,
          .has_top = top,
          .top_without_score = top && !incoming_score,
      };
    }
    case parser::Expr::Kind::kNot: {
      TopFlow value = InspectTopFlow(*expr.lhs, incoming_score);
      value.score_on_success = incoming_score;
      return value;
    }
    case parser::Expr::Kind::kAnd: {
      const TopFlow lhs = InspectTopFlow(*expr.lhs, incoming_score);
      const TopFlow rhs = InspectTopFlow(*expr.rhs, lhs.score_on_success);
      return {
          .score_on_success = rhs.score_on_success,
          .has_top = lhs.has_top || rhs.has_top,
          .top_without_score = lhs.top_without_score || rhs.top_without_score,
      };
    }
    case parser::Expr::Kind::kComma: {
      const TopFlow lhs = InspectTopFlow(*expr.lhs, incoming_score);
      const TopFlow rhs = InspectTopFlow(*expr.rhs, incoming_score);
      return {
          .score_on_success = rhs.score_on_success,
          .has_top = lhs.has_top || rhs.has_top,
          .top_without_score = lhs.top_without_score || rhs.top_without_score,
      };
    }
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXnor: {
      const TopFlow lhs = InspectTopFlow(*expr.lhs, incoming_score);
      const TopFlow rhs = InspectTopFlow(*expr.rhs, incoming_score);
      return {
          // A later -top may only rely on a score when every successful branch supplies one.
          .score_on_success = lhs.score_on_success && rhs.score_on_success,
          .has_top = lhs.has_top || rhs.has_top,
          .top_without_score = lhs.top_without_score || rhs.top_without_score,
      };
    }
  }
  return {};
}

absl::Status ValidateTopRanking(mbo::types::OptionalRef<const parser::Expr> expression) {
  if (!expression.has_value()) {
    return absl::OkStatus();
  }
  MBO_RETURN_IF_ERROR(ValidateTopLimits(*expression));
  const TopFlow flow = InspectTopFlow(*expression, false);
  if (!flow.has_top) {
    return absl::OkStatus();
  }
  if (flow.top_without_score) {
    return absl::InvalidArgumentError("must follow a successful -fuzzy/-fuzzypath matcher on every path");
  }
  ScoreDomain domain;
  InspectScoreDomain(*expression, domain);
  if (domain.mixed_models) {
    return absl::InvalidArgumentError(
        "cannot compare fuzzy matches from different models; use one model for every contributing matcher");
  }
  if (domain.mixed_thresholds) {
    return absl::InvalidArgumentError(
        "cannot compare fuzzy matches with different quality thresholds; use the same PCT% on every contributing "
        "matcher (a bare fuzzy test has a 0% threshold)");
  }
  return absl::OkStatus();
}

absl::Status ValidateShardStatuses(const parser::Expr& expr) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    if (expr.descriptor->control != registry::Control::kShardStatus) {
      return absl::OkStatus();
    }
    if (expr.args.size() != 1
        || (expr.args.front() != "complete" && expr.args.front() != "incomplete"
            && expr.args.front() != "superfluous")) {
      return absl::InvalidArgumentError("expects complete, incomplete, or superfluous");
    }
    return absl::OkStatus();
  }
  if (expr.lhs != nullptr) {
    MBO_RETURN_IF_ERROR(ValidateShardStatuses(*expr.lhs));
  }
  if (expr.rhs != nullptr) {
    MBO_RETURN_IF_ERROR(ValidateShardStatuses(*expr.rhs));
  }
  return absl::OkStatus();
}

absl::StatusOr<std::optional<std::size_t>> ResolveMaxResults(const std::vector<std::string>& globals) {
  std::optional<std::size_t> limit;
  for (const std::string& global : globals) {
    if (global == "--max-results") {
      return absl::InvalidArgumentError("expects '=N'");
    }
    constexpr std::string_view kPrefix = "--max-results=";
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    std::int64_t parsed = 0;
    const std::string_view value = std::string_view(global).substr(kPrefix.size());
    if (!absl::SimpleAtoi(value, &parsed)) {
      return absl::InvalidArgumentError(absl::StrCat("expects a count, got '", value, "'"));
    }
    if (parsed < 0) {
      return absl::InvalidArgumentError(absl::StrCat("count cannot be negative, got '", value, "'"));
    }
    limit = static_cast<std::size_t>(parsed);
  }
  return limit;
}

// The pre-walk gate for result-set shaping: every rule that must hold before a single entry is
// visited. Reports through `on_error` and answers whether to proceed, so RunFind carries ONE gate
// however many rules there are - a new rule is added here instead of by growing RunFind, which is
// already at the function-size limit.
bool ResultShapingIsValid(
    mbo::types::OptionalRef<const parser::Expr> expression,
    bool rank_by_score,
    bool is_tree,
    bool buffered,
    WalkErrorFn on_error) {
  if (expression.has_value()) {
    if (const absl::Status first = ValidateFirstLimits(*expression); !first.ok()) {
      on_error("-first", first);
      return false;
    }
    if (const absl::Status shard_status = ValidateShardStatuses(*expression); !shard_status.ok()) {
      on_error("-shard-status", shard_status);
      return false;
    }
  }
  if (const absl::Status top = ValidateTopRanking(expression); !top.ok()) {
    on_error("-top", top);
    return false;
  }
  if (const absl::Status ranking = ValidateScoreRanking(rank_by_score, expression, is_tree, buffered); !ranking.ok()) {
    on_error("--sort=score", ranking);
    return false;
  }
  return true;
}

struct DeferredCandidate {
  OwnedVisit entry;
  std::vector<std::string> captures;
  std::map<std::string, std::string> outputs;
  EvaluationMemo memo;
  DeferredDecisions decisions;
  std::optional<bool> hash_verification;
  ExprIdentity waiting_at;
  int score = 0;
  std::size_t order = 0;
};

void AppendDeferredNodes(const parser::Expr& expr, std::vector<ExprIdentity>& nodes) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    if (expr.descriptor->control == registry::Control::kTop
        || expr.descriptor->control == registry::Control::kShardStatus) {
      nodes.emplace_back(expr);
    }
    return;
  }
  if (expr.lhs != nullptr) {
    AppendDeferredNodes(*expr.lhs, nodes);
  }
  if (expr.rhs != nullptr) {
    AppendDeferredNodes(*expr.rhs, nodes);
  }
}

int ReportShardDuplicateErrors(const shard::ShardSet& set, std::string_view prefix) {
  int errors = 0;
  for (const shard::ShardMember& member : set.members) {
    if (member.duplicates.empty()) {
      continue;
    }
    std::cerr << absl::StreamFormat(
        "xff: --shards-dedup=error: shard set '%s%s' has duplicate copies of shard %d: %s, %s\n", prefix, set.wildcard,
        member.index, member.path, absl::StrJoin(member.duplicates, ", "));
    ++errors;
  }
  return errors;
}

using CandidateIndexes = std::vector<std::size_t>;
using CandidatesByName = std::map<std::string_view, CandidateIndexes>;

using DeferredCandidateRefs = std::vector<std::reference_wrapper<DeferredCandidate>>;

std::map<std::string, CandidateIndexes> IndexCandidatesByDirectory(const DeferredCandidateRefs& entries) {
  std::map<std::string, CandidateIndexes> result;
  for (std::size_t index = 0; index < entries.size(); ++index) {
    const std::string_view path = entries[index].get().entry.Path();
    const std::string_view::size_type slash = path.rfind('/');
    const std::string_view directory = slash == std::string_view::npos ? std::string_view() : path.substr(0, slash);
    result[std::string(directory)].push_back(index);
  }
  return result;
}

struct ShardStatusCohort {
  std::vector<shard::ShardFile> files;
  CandidatesByName by_name;
};

template<typename SchemeAllowed>
ShardStatusCohort MakeShardStatusCohort(
    const DeferredCandidateRefs& entries,
    absl::Span<const std::size_t> indexes,
    const shard::Matcher& shard_matcher,
    const SchemeAllowed& scheme_allowed) {
  ShardStatusCohort cohort;
  for (const std::size_t index : indexes) {
    const DeferredCandidate& candidate = entries[index];
    if (candidate.entry.Metadata().type != vfs::FileType::kRegular) {
      continue;
    }
    const std::optional<shard::Match> decoded = shard_matcher.Decode(candidate.entry.Name());
    if (!decoded.has_value() || !scheme_allowed(decoded->scheme)) {
      continue;
    }
    const std::string_view name = candidate.entry.Name();
    CandidateIndexes& visits = cohort.by_name[name];
    if (visits.empty()) {
      cohort.files.push_back({
          .name = name,
          .size = candidate.entry.Metadata().size,
          .mode = candidate.entry.Metadata().mode,
          .mtime = absl::ToUnixNanos(candidate.entry.Metadata().mtime),
      });
    }
    visits.push_back(index);
  }
  return cohort;
}

void SelectShardPath(
    std::string_view path,
    const parser::Expr& node,
    const DeferredCandidateRefs& entries,
    const CandidatesByName& by_name) {
  for (const std::size_t index : by_name.at(path)) {
    entries[index].get().decisions[ExprIdentity{node}] = true;
  }
}

void ApplyShardStatus(
    const shard::ShardSet& set,
    std::string_view wanted,
    const parser::Expr& node,
    const DeferredCandidateRefs& entries,
    const CandidatesByName& by_name) {
  if (wanted == "superfluous") {
    for (const shard::SuperfluousShard& extra : set.superfluous) {
      SelectShardPath(extra.path, node, entries, by_name);
    }
    return;
  }
  if (wanted != (set.complete ? "complete" : "incomplete")) {
    return;
  }
  for (const shard::ShardMember& member : set.members) {
    SelectShardPath(member.path, node, entries, by_name);
  }
}

template<typename SchemeAllowed>
int ResolveShardStatusRound(
    const parser::Expr& node,
    const DeferredCandidateRefs& entries,
    const shard::Matcher& shard_matcher,
    shard::Dedup shard_dedup,
    const SchemeAllowed& scheme_allowed,
    bool report_dedup_errors) {
  for (DeferredCandidate& candidate : entries) {
    candidate.decisions[ExprIdentity{node}] = false;
  }
  int errors = 0;
  for (const auto& [directory, indexes] : IndexCandidatesByDirectory(entries)) {
    const ShardStatusCohort cohort = MakeShardStatusCohort(entries, indexes, shard_matcher, scheme_allowed);
    const std::string prefix = directory.empty() ? std::string() : absl::StrCat(directory, "/");
    for (const shard::ShardSet& set : shard::GroupShards(cohort.files, shard_matcher, shard_dedup)) {
      if (report_dedup_errors && shard_dedup == shard::Dedup::kError) {
        errors += ReportShardDuplicateErrors(set, prefix);
      }
      ApplyShardStatus(set, node.args.front(), node, entries, cohort.by_name);
    }
  }
  return errors;
}

template<typename SchemeAllowed>
int ResolveDeferredRound(
    std::vector<DeferredCandidate>& candidates,
    const std::map<ExprIdentity, std::size_t>& node_order,
    mbo::types::OptionalRef<const shard::Matcher> shard_matcher,
    shard::Dedup shard_dedup,
    const SchemeAllowed& scheme_allowed,
    bool report_dedup_errors) {
  // The caller enters only with a non-empty deferred frontier, and every candidate carries the
  // required node at which evaluation stopped.
  ExprIdentity next_node = candidates.front().waiting_at;
  std::size_t next_order = node_order.at(next_node);
  for (const DeferredCandidate& candidate : candidates) {
    const std::size_t order = node_order.at(candidate.waiting_at);
    if (order < next_order) {
      next_order = order;
      next_node = candidate.waiting_at;
    }
  }
  DeferredCandidateRefs entries;
  for (DeferredCandidate& candidate : candidates) {
    if (next_node == candidate.waiting_at) {
      entries.emplace_back(candidate);
    }
  }
  if (next_node.Get().descriptor->control == registry::Control::kShardStatus) {
    return ResolveShardStatusRound(
        next_node.Get(), entries, *shard_matcher, shard_dedup, scheme_allowed, report_dedup_errors);
  }
  int limit = 0;
  // `-top` arity and its positive integer argument were validated before traversal.
  static_cast<void>(absl::SimpleAtoi(next_node.Get().args.front(), &limit));
  absl::c_stable_sort(
      entries, [](const DeferredCandidate& lhs, const DeferredCandidate& rhs) { return lhs.score > rhs.score; });
  for (std::size_t index = 0; index < entries.size(); ++index) {
    entries[index].get().decisions[next_node] = std::cmp_less(index, limit);
  }
  return 0;
}

// The path of `path` relative to the search `root` it was reached from, '/'-
// separated with no leading '/' -- what the ignore patterns match against. The
// walk only yields the root itself or paths beneath it, so stripping the root
// prefix (and any separator) is exact; the root entry maps to "" (never ignored).
std::string_view RelativeTo(std::string_view path, std::string_view root) {
  if (path == root || root.empty()) {
    return path == root ? std::string_view() : path;
  }
  if (path.size() > root.size() && path.starts_with(root)) {
    std::string_view rest = path.substr(root.size());
    while (!rest.empty() && rest.front() == '/') {
      rest.remove_prefix(1);
    }
    return rest;
  }
  return path;  // not root-prefixed (should not happen from the walk); match whole
}

// Builds the ignore/filter set from the run's `--exclude=GLOB` / `--include=GLOB`
// globals, in command-line order so the gitignore last-match-wins rule holds across
// them: `--exclude` adds a plain pattern, `--include` a negation (re-include).
ignore::PatternList BuildIgnorePatterns(const std::vector<std::string>& globals) {
  constexpr std::string_view kExclude = "--exclude=";
  constexpr std::string_view kInclude = "--include=";
  ignore::PatternList patterns;
  for (const std::string& global : globals) {
    if (global.starts_with(kExclude)) {
      patterns.Add(global.substr(kExclude.size()), /*negate=*/false);
    } else if (global.starts_with(kInclude)) {
      patterns.Add(global.substr(kInclude.size()), /*negate=*/true);
    }
  }
  return patterns;
}

// Resolves a search root to an absolute, normalized path for repo discovery (which
// walks the path string upward, so it needs an absolute path). Prepends the process
// cwd for a relative root; falls back to the raw path if that fails.
std::string AbsoluteDir(std::string_view root) {
  std::error_code ec;
  const std::filesystem::path abs = std::filesystem::absolute(std::filesystem::path(root), ec);
  return ec ? std::string(root) : abs.lexically_normal().string();
}

// Per-directory ignore-file lookup for --ignore-files / -g: reads and caches each
// directory's combined ignore PatternList (.gitignore < .ignore < .xffignore, so the
// later file wins) lazily, and answers the ignore Decision for a path from the ignore
// files in its ancestor directories -- deepest first, so a deeper file overrides a
// shallower one (gitignore precedence).
//
// When gitignore is on and a search root is inside a git repo, the ancestor walk is
// rebased on the REPO ROOT (git/rg/fd behavior): every directory from the entry up to
// the repo root is consulted -- including directories ABOVE the search root -- and the
// repo's `.git/info/exclude` is applied at the bottom (below every `.gitignore`). Off
// a repo (or gitignore off) the walk stops at the search root, unchanged.
//
// Single-threaded: the walk visitor runs on one coordinator thread, so the cache needs
// no lock. Inactive (no filenames) is a no-op.
class IgnoreFileCache {
 public:
  IgnoreFileCache(
      const vfs::FileSystem& fs,
      std::vector<std::string> filenames,
      bool gitignore_on,
      ignore::PatternList global_excludes)
      : fs_(fs),
        filenames_(std::move(filenames)),
        gitignore_on_(gitignore_on),
        global_excludes_(std::move(global_excludes)) {}

  bool Active() const { return !filenames_.empty(); }

  ignore::Decision Decide(std::string_view path, std::string_view root, bool is_dir) {
    return DecideUsingRoot(path, root, root, is_dir);
  }

  // Applies the ignore stack discovered below policy_root to the path at the same
  // root-relative location under root. Comparison uses this to select one tree's
  // policy for both sides without changing the path that is paired or emitted.
  ignore::Decision DecideUsingRoot(
      std::string_view path,
      std::string_view root,
      std::string_view policy_root,
      bool is_dir) {
    const Scope& scope = ScopeFor(policy_root);
    // In repo scope the walk is done in absolute paths anchored at the repo root, so a
    // relative entry (e.g. under root ".") is first rebased onto the search root's
    // absolute form. For comparison, the entry's relative path is projected beneath
    // policy_root before it is rebased. Off a repo, `base` is policy_root and no rebase
    // is needed. `owner` keeps the rebased string alive for the string_views below.
    std::string owner;
    std::string_view rel;
    const std::string_view rel_to_root = RelativeTo(path, root);
    if (scope.in_repo) {
      owner = rel_to_root.empty() ? scope.abs_root : absl::StrCat(scope.abs_root, "/", rel_to_root);
      rel = RelativeTo(owner, scope.base);
    } else {
      rel = rel_to_root;
    }
    // A `.gitkeep` intentionally keeps its (otherwise-empty) directory in the repo, so the gitignore
    // layers never ignore it - it is always kept, as if by a top-precedence `!.gitkeep`. Explicit
    // --exclude / --include (global_excludes_) still decide, so a user can still override it.
    if (Active() && rel.substr(rel.rfind('/') + 1) == ".gitkeep") {
      return global_excludes_.Match(rel, is_dir);
    }
    // Walk the ancestor directories of the entry, deepest first: for rel "a/b/c" that is
    // "a/b", then "a", then "" (the base). Each directory's ignore file matches the entry
    // relative to THAT directory.
    std::string_view ancestor = rel;
    for (;;) {
      const std::string_view::size_type slash = ancestor.rfind('/');
      ancestor = slash == std::string_view::npos ? std::string_view() : ancestor.substr(0, slash);
      const std::string dir = ancestor.empty() ? scope.base : absl::StrCat(scope.base, "/", ancestor);
      const std::string_view sub = ancestor.empty() ? rel : rel.substr(ancestor.size() + 1);
      const ignore::Decision decision = ListFor(dir).Match(sub, is_dir);
      if (decision != ignore::Decision::kDefault) {
        return decision;
      }
      if (ancestor.empty()) {
        // At the repo root, `.git/info/exclude` applies below every `.gitignore`, and
        // git's global excludes (`core.excludesFile`) below that -- both repo-root-
        // anchored, so they match the entry relative to the repo root: `rel`.
        if (scope.in_repo) {
          const ignore::Decision decision = RepoExcludeFor(scope.base).Match(rel, is_dir);
          if (decision != ignore::Decision::kDefault) {
            return decision;
          }
        }
        return global_excludes_.Match(rel, is_dir);  // lowest layer; empty (a no-op) when off / none
      }
    }
  }

 private:
  // Where a search root's ignore walk is anchored: `base` is the repo root (absolute)
  // when gitignore is on and the root is in a repo (`in_repo`), else the search root as
  // given. `abs_root` is the root's absolute form, used to rebase relative entries.
  struct Scope {
    std::string base;
    std::string abs_root;
    bool in_repo = false;
  };

  const Scope& ScopeFor(std::string_view root) {
    const auto it = scope_cache_.find(std::string(root));
    if (it != scope_cache_.end()) {
      return it->second;
    }
    Scope scope;
    if (gitignore_on_) {
      scope.abs_root = AbsoluteDir(root);
      if (const std::optional<std::string> repo_root = repo::FindRepoRoot(fs_, scope.abs_root)) {
        scope.base = *repo_root;
        scope.in_repo = true;
      }
    }
    if (!scope.in_repo) {
      scope.base = std::string(root);
    }
    return scope_cache_.emplace(std::string(root), std::move(scope)).first->second;
  }

  const ignore::PatternList& ListFor(const std::string& dir) {
    const auto it = cache_.find(dir);
    if (it != cache_.end()) {
      return it->second;
    }
    ignore::PatternList list;
    for (const std::string& name : filenames_) {
      if (const absl::StatusOr<std::string> content = fs_.ReadContent(absl::StrCat(dir, "/", name)); content.ok()) {
        list.AddPatterns(*content);
      }
    }
    return cache_.emplace(dir, std::move(list)).first->second;
  }

  // The repo's `.git/info/exclude` (gitignore-format), matched relative to the repo
  // root; cached per repo root, empty when the file is absent.
  const ignore::PatternList& RepoExcludeFor(const std::string& repo_root) {
    const auto it = repo_exclude_cache_.find(repo_root);
    if (it != repo_exclude_cache_.end()) {
      return it->second;
    }
    ignore::PatternList list;
    if (const absl::StatusOr<std::string> content = fs_.ReadContent(absl::StrCat(repo_root, "/.git/info/exclude"));
        content.ok()) {
      list.AddPatterns(*content);
    }
    return repo_exclude_cache_.emplace(repo_root, std::move(list)).first->second;
  }

  const vfs::FileSystem& fs_;
  std::vector<std::string> filenames_;
  bool gitignore_on_;
  ignore::PatternList global_excludes_;  // git core.excludesFile, applied below .git/info/exclude
  std::map<std::string, Scope> scope_cache_;
  std::map<std::string, ignore::PatternList> cache_;
  std::map<std::string, ignore::PatternList> repo_exclude_cache_;
};

// --ignore-file=PATH sources: each an explicitly named ignore file whose gitignore-format
// patterns are rooted at the file's OWN directory (its absolute, normalized parent), not the
// search root. An entry matches a source only when it lies within that root; its path relative
// to the root is tested. Pointing the flag at the file both selects the patterns and anchors
// them, so no separate --ignore-file-root flag is needed. Repeatable: sources are consulted in
// command-line order and the last non-silent one wins (later --ignore-file overrides earlier,
// like the gitignore last-match convention across files). Read best-effort -- an unreadable file
// contributes nothing, matching how a missing .gitignore is handled. Applied whole-run, so it is
// independent of -g / --gitignore (which drive the auto per-directory stack).
class RootedIgnoreFiles {
 public:
  RootedIgnoreFiles() = default;

  // Builds the sources from the --ignore-file=PATH globals (command-line order), reading each
  // through `fs`. A source's root is AbsoluteDir(dirname(PATH)); a bare filename roots at cwd.
  static RootedIgnoreFiles FromGlobals(const vfs::FileSystem& fs, const std::vector<std::string>& globals) {
    constexpr std::string_view kIgnoreFile = "--ignore-file=";
    RootedIgnoreFiles out;
    for (const std::string& global : globals) {
      if (!global.starts_with(kIgnoreFile)) {
        continue;
      }
      const std::string_view path = std::string_view(global).substr(kIgnoreFile.size());
      if (path.empty()) {
        continue;
      }
      const std::string_view::size_type slash = path.rfind('/');
      const std::string_view dir = slash == std::string_view::npos ? std::string_view(".") : path.substr(0, slash);
      Source source{.root = AbsoluteDir(dir), .patterns = {}};
      if (const absl::StatusOr<std::string> content = fs.ReadContent(path); content.ok()) {
        source.patterns = ignore::PatternList::Parse(*content);
      }
      out.sources_.push_back(std::move(source));
    }
    return out;
  }

  bool Active() const { return !sources_.empty(); }

  // The decision for an entry given its absolute, normalized path. Each source whose root
  // contains the entry contributes; the last non-default decision wins (later --ignore-file
  // overrides earlier). kDefault when no source's root contains the entry, or all are silent.
  ignore::Decision Decide(std::string_view abs_path, bool is_dir) const {
    ignore::Decision result = ignore::Decision::kDefault;
    for (const Source& source : sources_) {
      const std::optional<std::string_view> rel = Under(abs_path, source.root);
      if (!rel.has_value()) {
        continue;  // the entry is outside this source's root subtree
      }
      if (const ignore::Decision decision = source.patterns.Match(*rel, is_dir);
          decision != ignore::Decision::kDefault) {
        result = decision;
      }
    }
    return result;
  }

 private:
  struct Source {
    std::string root;  // absolute, normalized directory the patterns are relative to
    ignore::PatternList patterns;
  };

  // `abs_path` relative to `root` ('/'-separated, no leading '/'), or nullopt when `abs_path` is
  // neither `root` nor beneath it. The root directory itself maps to "" (matched against, but a
  // pattern rarely matches "", and the walk never filters the named search root anyway).
  static std::optional<std::string_view> Under(std::string_view abs_path, std::string_view root) {
    if (abs_path == root) {
      return std::string_view();
    }
    if (abs_path.size() > root.size() && abs_path.starts_with(root) && abs_path[root.size()] == '/') {
      return abs_path.substr(root.size() + 1);
    }
    return std::nullopt;
  }

  std::vector<Source> sources_;
};

// Explicit comparison rules share a logical base: each comparison root, not the file's parent.
absl::StatusOr<ignore::PatternList> ReadCompareIgnoreFiles(
    const vfs::FileSystem& fs,
    const std::vector<std::string>& globals,
    std::size_t side) {
  using Scope = cli::GlobalFlag::CompareIgnoreScope;
  ignore::PatternList patterns;
  for (const std::string& global : globals) {
    const auto flag = cli::LookupGlobalArgument(global);
    if (!flag || flag->compare_ignore_scope == Scope::kNone) {
      continue;
    }
    const std::string_view path = global.size() <= flag->name.size()
                                      ? std::string_view()
                                      : std::string_view(global).substr(flag->name.size() + 1);
    if (path.empty()) {
      return absl::InvalidArgumentError(absl::StrCat(flag->name, " requires a non-empty path"));
    }
    // Validate every explicit request, including files whose rules apply only to the other side.
    const auto content = fs.ReadContent(path);
    if (!content.ok()) {
      return absl::Status(
          content.status().code(), absl::StrCat(flag->name, ": ", path, ": ", content.status().message()));
    }
    if (flag->compare_ignore_scope == Scope::kBoth
        || flag->compare_ignore_scope == (side == 0 ? Scope::kLeft : Scope::kRight)) {
      patterns.AddPatterns(*content);
    }
  }
  return patterns;
}

bool HasGlobal(const std::vector<std::string>& globals, std::string_view flag) {
  return absl::c_any_of(globals, [flag](std::string_view global) { return global == flag; });
}

// --gitignore / -g ternary. Bare `-g` / `--gitignore` selects AUTO (respect .gitignore
// only when the traversal is inside a git repo, matching git's own behavior);
// `--gitignore=on` (or the short `-g+`) forces it on regardless, `--gitignore=off`
// (short `-g-`) forces it off. The rg-style `--ignore-vcs` / `--no-ignore-vcs` are synonyms
// for the VCS ignore-file layer: `--ignore-vcs` == AUTO (respect it, like bare -g) and
// `--no-ignore-vcs` == OFF (drop it) -- today git is xff's only VCS ignore file, so
// --no-ignore-vcs is nearly --gitignore=off. All of these are one last-occurrence-wins scan;
// `.ignore` / `.xffignore` are a separate axis (--ignore-files), untouched here. Off by
// default (find-compatible). -u / --no-ignore overrules them all: the master switch over every
// ignore source is position-independent, not a participant in the last-wins scan.
enum class GitignoreMode { kOff, kOn, kAuto };

GitignoreMode ResolveGitignoreMode(const std::vector<std::string>& globals, std::optional<registry::Style> style) {
  if (HasGlobal(globals, "--no-ignore") || HasGlobal(globals, "-u")) {
    return GitignoreMode::kOff;
  }
  // The opinionated style (rg) respect ignore files by default (their headline
  // behavior); find/xff start off (find-compatible). An explicit -g / --gitignore flag
  // still overrides.
  const bool opinionated = style == registry::Style::kRg;
  GitignoreMode mode = opinionated ? GitignoreMode::kOn : GitignoreMode::kOff;
  constexpr std::string_view kPrefix = "--gitignore=";
  for (const std::string& global : globals) {
    if (global == "-g" || global == "--gitignore" || global == "--ignore-vcs") {
      mode = GitignoreMode::kAuto;
    } else if (global == "-g+") {
      mode = GitignoreMode::kOn;
    } else if (global == "-g-" || global == "--no-ignore-vcs") {
      mode = GitignoreMode::kOff;
    } else if (global.starts_with(kPrefix)) {
      // The shared vocabulary (on / off / auto plus yes / no / true / false / 1 / 0), so this flag
      // spells its values the way every other tri-state does; an unrecognized value is ignored,
      // leaving the prior resolution.
      if (const std::optional<values::Tristate> tri = values::ParseTristate(global.substr(kPrefix.size()))) {
        mode = *tri == values::Tristate::kOn    ? GitignoreMode::kOn
               : *tri == values::Tristate::kOff ? GitignoreMode::kOff
                                                : GitignoreMode::kAuto;
      }
    }
  }
  return mode;
}

// --archive / -z: how far archive diving descends. The three modes are NESTED
// (none subset roots subset all), so one ordered enum expresses two separately-wanted
// behaviors: diving into an archive named AS A ROOT, and diving into archives met
// mid-walk. `none` keeps find's behavior (an archive is one plain file), `roots` dives
// only when a search root is itself an archive (pointing xff AT an archive implies
// looking inside), `all` also dives archives discovered during the walk. Bare --archive
// is `all`; the short form takes chmod-style suffix signs like the -g gitignore trio
// (-z- none, -z roots, -z+ all). Last occurrence wins. The default is style-scoped: the
// find style stays at `none` for drop-in fidelity, every xff-family style starts at
// `roots`.
enum class ArchiveMode : std::uint8_t { kNone, kRoots, kAll, kAny };

std::optional<ArchiveMode> ResolveArchiveMode(const std::vector<std::string>& globals) {
  std::optional<ArchiveMode> mode;
  for (const std::string& global : globals) {
    // The short forms come in a lower-case (read) and an upper-case (read + write) family whose
    // RUNGS are identical, so both spellings of a rung are read here and only ResolveArchiveWrite
    // cares about the case. `-Z-` is the none rung in both families, and additionally disarms
    // writing (see ResolveArchiveWrite).
    if (global == "--archive=any" || global == "--archive-any" || global == "-z++" || global == "-Z++") {
      mode = ArchiveMode::kAny;
    } else if (global == "--archive" || global == "--archive=all" || global == "-z+" || global == "-Z+") {
      mode = ArchiveMode::kAll;
    } else if (global == "--archive=roots" || global == "-z" || global == "-Z") {
      mode = ArchiveMode::kRoots;
    } else if (global == "--archive=none" || global == "-z-" || global == "-Z-") {
      mode = ArchiveMode::kNone;
    }
  }
  return mode;
}

// Whether the run armed the archive WRITE surface: the two flags that let an action touch a member
// (`--archive-extract`, `--archive-delete`), or the umbrella that arms both.
//
// The umbrella is a spelling of the two flags rather than a third mechanism, so `-Z++ file.tar` and
// `--archive=any --archive-extract --archive-delete` are the same run. It is a separate question from
// the dive MODE, which is why the check is its own function: `--archive-write` arms writing without
// touching how far the walk dives, lowercase `-z++` changes only the read rung, and uppercase `-Z++`
// does both.
struct ArchiveWrite {
  bool extract = false;
  bool remove = false;
};

ArchiveWrite ResolveArchiveWrite(const std::vector<std::string>& globals) {
  ArchiveWrite write;
  for (const std::string& global : globals) {
    // The UPPER-case short family is the write one, at every rung: `-Z` is `-z` plus the write
    // flags, `-Z+` is `-z+` plus them, and so on. Case carries the capability, the signs carry the
    // level, so neither axis can be reached by accident while aiming at the other.
    //
    // The axes stay INDEPENDENT even where one looks pointless: `-Z++ -z-` arms member-writing with
    // reading off, so it has no observable effect unless the run also names a write sink. `--pack`
    // is the create-without-harvesting shape, although creating a new ordinary file does not itself
    // REQUIRE member-write permission; with reading enabled, -delete / the exec family are the
    // operations that consume the permission. A lower-case form never disarms; only `-Z-` does.
    if (global == "-Z-") {
      // The reset: `-Z-` is `-z-` said out loud about writing, so it clears what any earlier
      // spelling armed (a config file's `-Z+`, or an earlier flag on the same line).
      write = ArchiveWrite{};
    } else if (global == "--archive-write" || global == "-Z" || global == "-Z+" || global == "-Z++") {
      write = ArchiveWrite{.extract = true, .remove = true};
    } else if (global == "--archive-extract") {
      write.extract = true;
    } else if (global == "--archive-delete") {
      write.remove = true;
    }
  }
  return write;
}

// The walk's spelling of the same three modes. Two enums exist because the walk knows nothing about
// flags and the CLI knows nothing about traversal; this is the one place they meet.
ArchiveDive ArchiveDiveOf(ArchiveMode mode) {
  switch (mode) {
    // `any` is `all` on the DIVE axis: the extra it adds is dropping the name gate on detection,
    // which the walk reads separately (see the sniff-everything option below).
    case ArchiveMode::kAll:
    case ArchiveMode::kAny: return ArchiveDive::kAll;
    case ArchiveMode::kNone: return ArchiveDive::kNone;
    case ArchiveMode::kRoots: return ArchiveDive::kRoots;
  }
  return ArchiveDive::kNone;
}

// --archive-separator=STRING / --archive-prefix=[URI|STRING]: how a mounted container spells its
// member paths. Any string is accepted for either (see globals.cc), so there is nothing to validate;
// last occurrence wins, and an absent flag keeps the library default. The returned views point into
// `globals`, which must outlive the result.
archive::MemberPathOptions ReadMemberPathOptions(const std::vector<std::string>& globals) {
  archive::MemberPathOptions options;
  constexpr std::string_view kSeparator = "--archive-separator=";
  constexpr std::string_view kPrefix = "--archive-prefix=";
  for (const std::string& global : globals) {
    if (global.starts_with(kSeparator)) {
      options.separator = std::string_view(global).substr(kSeparator.size());
    } else if (global.starts_with(kPrefix)) {
      options.prefix = std::string_view(global).substr(kPrefix.size());
    }
  }
  return options;
}

// --pack=FILE: where the walk's matches are written instead of listed. Last occurrence wins, like
// every other valued global; absent means no packing at all.
std::optional<std::string> ReadPackTarget(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--pack=";
  // Last occurrence wins, so scan from the back and stop at the first hit: a forward loop that
  // overwrites its way to the same answer says the rule backwards and keeps looking after it knows.
  for (const std::string& global : std::ranges::reverse_view(globals)) {
    if (global.starts_with(kPrefix)) {
      return global.substr(kPrefix.size());
    }
  }
  return std::nullopt;
}

using Json = ::nlohmann::ordered_json;

absl::StatusOr<std::vector<archive::PackOption>> ReadPackOptionFile(std::string_view path) {
  if (path.empty()) {
    return absl::InvalidArgumentError("expected a file after --pack-option=@");
  }
  const vfs::LocalFs fs;
  const absl::StatusOr<std::string> content = fs.ReadContent(path);
  if (!content.ok()) {
    return absl::NotFoundError(absl::StrCat("cannot read pack-option file '", path, "'"));
  }
  const Json root = Json::parse(*content, nullptr, /*allow_exceptions=*/false);
  if (root.is_discarded()) {
    return absl::InvalidArgumentError(absl::StrCat("pack-option file '", path, "' is not valid JSON"));
  }
  if (!root.is_object()) {
    return absl::InvalidArgumentError(absl::StrCat("pack-option file '", path, "' must contain one JSON object"));
  }
  std::vector<archive::PackOption> options;
  options.reserve(root.size());
  for (const auto& [name, value] : root.items()) {
    if (value.is_string()) {
      options.push_back({.name = name, .value = value.get<std::string>()});
    } else if (value.is_boolean()) {
      options.push_back({.name = name, .value = value.get<bool>() ? "yes" : "no"});
    } else if (value.is_number_integer() || value.is_number_unsigned()) {
      options.push_back({.name = name, .value = value.dump()});
    } else {
      return absl::InvalidArgumentError(
          absl::StrCat("pack-option file '", path, "' value for '", name, "' must be a string, integer, or boolean"));
    }
  }
  return options;
}

// --pack-option=NAME=VALUE or @FILE.json (repeatable) and its one-knob spelling --pack-level=N, collected in the
// order given so the writer's "last value for a NAME wins" rule falls out of the order alone. Only
// the SHAPE is checked here; what the names mean belongs to the backend, which owns the vocabulary.
absl::StatusOr<std::vector<archive::PackOption>> ReadPackOptions(const std::vector<std::string>& globals) {
  constexpr std::string_view kOption = "--pack-option=";
  constexpr std::string_view kLevel = "--pack-level=";
  std::vector<archive::PackOption> options;
  for (const std::string& global : globals) {
    if (global.starts_with(kLevel)) {
      options.push_back({.name = "level", .value = global.substr(kLevel.size())});
      continue;
    }
    if (!global.starts_with(kOption)) {
      continue;
    }
    const std::string_view spec = std::string_view(global).substr(kOption.size());
    if (spec.starts_with('@')) {
      MBO_ASSIGN_OR_RETURN(std::vector<archive::PackOption> file_options, ReadPackOptionFile(spec.substr(1)));
      for (archive::PackOption& option : file_options) {
        options.push_back(std::move(option));
      }
      continue;
    }
    const std::string_view::size_type equals = spec.find('=');
    if (equals == std::string_view::npos || equals == 0) {
      return absl::InvalidArgumentError(
          absl::StrCat("expected NAME=VALUE, got '", spec, "'; see --help=archive for the names"));
    }
    options.push_back({.name = std::string(spec.substr(0, equals)), .value = std::string(spec.substr(equals + 1))});
  }
  return options;
}

// Whether every option NAME is one the linked writer knows. Done before the walk because the writer
// only sees them once there is something to write, and a typo should not cost a traversal. What an
// option MEANS (which formats take it, what values are legal) stays the writer's call.
absl::Status CheckPackOptionNames(const std::vector<archive::PackOption>& options) {
  const std::vector<archive::PackOptionInfo> vocabulary = archive::ContainerPackVocabulary();
  for (const archive::PackOption& option : options) {
    const bool known = absl::c_any_of(vocabulary, [&option](const archive::PackOptionInfo& known_option) {
      return known_option.name == option.name;
    });
    if (known) {
      continue;
    }
    // Joined with a projection rather than copied into a vector first: the names are only needed to
    // build this one message.
    const std::string known_names = absl::StrJoin(
        vocabulary, ", ",
        [](std::string* out, const archive::PackOptionInfo& known_option) { absl::StrAppend(out, known_option.name); });
    return absl::InvalidArgumentError(
        absl::StrCat("unknown pack option '", option.name, "'; known options are ", known_names));
  }
  return absl::OkStatus();
}

// The name a packed entry gets INSIDE the archive: its path relative to the search root it was found
// under, so `xff src -name '*.cc' --pack=x.tar` stores `sub/a.cc` and not `src/sub/a.cc`. An entry
// that IS its root (a file named on the command line) keeps its basename, since a full path stored as
// a member name would unpack into an absolute or dot-prefixed place nobody asked for.
absl::StatusOr<archive::PackDuplicatePolicy> ResolvePackDuplicates(const std::vector<std::string>& globals) {
  auto policy = archive::PackDuplicatePolicy::kError;
  constexpr std::string_view kPrefix = "--pack-duplicates=";
  for (const auto& global : globals) {
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    const auto value = std::string_view(global).substr(kPrefix.size());
    if (value == "error") {
      policy = archive::PackDuplicatePolicy::kError;
    } else if (value == "first") {
      policy = archive::PackDuplicatePolicy::kFirst;
    } else {
      return absl::InvalidArgumentError("--pack-duplicates requires error or first");
    }
  }
  return policy;
}

absl::Status PackOrPreview(
    std::string_view target,
    const std::vector<archive::PackFile>& files,
    const archive::PackOptions& options,
    bool dry_run,
    EmitFn emit) {
  MBO_ASSIGN_OR_RETURN(const auto planned, archive::PlanPackFiles(files, options.duplicates));
  if (dry_run) {
    emit(absl::StrCat("would pack ", planned.size(), " entries into ", target, "\n"));
    return absl::OkStatus();
  }
  return archive::PackContainer(target, planned, options);
}

std::string PackMemberName(std::string_view path, std::string_view root) {
  while (!root.empty() && root.back() == '/') {
    root.remove_suffix(1);
  }
  if (path.size() > root.size() + 1 && path.starts_with(root) && path[root.size()] == '/') {
    return std::string(path.substr(root.size() + 1));
  }
  const std::string_view::size_type slash = path.rfind('/');
  return std::string(slash == std::string_view::npos ? path : path.substr(slash + 1));
}

// A path in a form two spellings of the same file compare equal in, used only to keep the archive
// being written out of itself. Weakly canonical because the output does not exist yet; on failure the
// path is returned unchanged, which still catches the ordinary `--pack=out.tar` case.
std::string PackIdentity(std::string_view path) {
  std::error_code error;
  const std::filesystem::path canonical = std::filesystem::weakly_canonical(std::filesystem::path(path), error);
  return error ? std::string(path) : canonical.string();
}

std::string_view ArchiveModeName(ArchiveMode mode) {
  switch (mode) {
    case ArchiveMode::kAll: return "all";
    case ArchiveMode::kAny: return "any";
    case ArchiveMode::kRoots: return "roots";
    case ArchiveMode::kNone: return "none";
  }
  return "none";
}

// What a reduction (--summary / --histogram) counts when the walk dives into containers. Diving makes
// one byte visible twice - once as the container's own size, once as its members' - so a total that
// adds both describes no filesystem that exists.
enum class ArchiveAggregate {
  kBoth,       // count the container AND its members: the archive plus what unpacking it would give
  kContainer,  // count containers, never their members: sizes as they sit on disk
  kMembers,    // the default: count the members of a dived container instead of the container
};

// --archive-aggregate=both|container|members (last occurrence wins), the reduction's view of a dived
// container. Only reductions are affected: what gets PRINTED is the walk's business, so a member is
// still listed under `container` and the container still listed under `members`.
absl::StatusOr<ArchiveAggregate> ResolveArchiveAggregate(const std::vector<std::string>& globals) {
  using ModePair = std::pair<std::string_view, ArchiveAggregate>;
  static constexpr auto kModes = mbo::container::MakeLimitedMap(
      ModePair{"both", ArchiveAggregate::kBoth}, ModePair{"container", ArchiveAggregate::kContainer},
      ModePair{"members", ArchiveAggregate::kMembers});
  ArchiveAggregate result = ArchiveAggregate::kMembers;
  constexpr std::string_view kFlag = "--archive-aggregate=";
  for (const std::string& global : globals) {
    if (!global.starts_with(kFlag)) {
      continue;
    }
    const std::string_view value = std::string_view(global).substr(kFlag.size());
    const auto it = kModes.find(value);
    if (it == kModes.end()) {
      return absl::InvalidArgumentError(
          absl::StrCat("bad --archive-aggregate value '", value, "': expected both, container, or members"));
    }
    result = it->second;
  }
  return result;
}

// The whole `--archive` family: how far/deep to dive and how a mounted container renders member paths.
//
// Diving needs the archive extra, which a lean build does not link, so an EXPLICIT request there is
// an error rather than a silent no-op - "xff cannot see into this archive" is exactly the wrong
// impression to leave. A STYLE default (`roots` for the xff family) must never break an ordinary
// run, so it degrades quietly to walking archives as the plain files they are.
//
// The returned member-path views point into `globals`, which outlives the walk.
struct ResolvedArchiveOptions {
  ArchiveDive archive_dive = ArchiveDive::kNone;
  bool sniff_any = false;
  int archive_depth = 1;
  archive::MemberPathOptions member_paths;
};

absl::StatusOr<ResolvedArchiveOptions> ResolveArchiveOptions(
    const std::vector<std::string>& globals,
    std::optional<registry::Style> style) {
  ResolvedArchiveOptions result;
  const auto requested_mode = ResolveArchiveMode(globals);
  const ArchiveMode archive_mode =
      requested_mode.value_or(style == registry::Style::kFind ? ArchiveMode::kNone : ArchiveMode::kRoots);
  if (archive_mode != ArchiveMode::kNone && !archive::ContainerSupportAvailable()) {
    if (requested_mode.has_value()) {
      return absl::UnimplementedError(
          absl::StrCat(
              "archive diving (requested mode '", ArchiveModeName(archive_mode),
              "') is not built into this binary; use --archive=none / -z- to walk archives as plain files"));
    }
  } else {
    result.archive_dive = ArchiveDiveOf(archive_mode);
    result.sniff_any = archive_mode == ArchiveMode::kAny;
  }
  // --archive-depth=N: how many containers deep diving goes (see WalkOptions::archive_depth). A bad
  // or zero value is a usage error rather than a silent clamp - "0" most likely means "off", which
  // --archive=none spells, and guessing which was meant would be worse than saying so.
  for (const std::string& global : globals) {
    constexpr std::string_view kArchiveDepth = "--archive-depth=";
    if (!global.starts_with(kArchiveDepth)) {
      continue;
    }
    const std::string_view value = std::string_view(global).substr(kArchiveDepth.size());
    int parsed = 0;
    if (!absl::SimpleAtoi(value, &parsed) || parsed < 1) {
      return absl::InvalidArgumentError(
          absl::StrCat("bad --archive-depth value '", value, "': expected a whole number of 1 or more"));
    }
    result.archive_depth = parsed;
  }
  result.member_paths = ReadMemberPathOptions(globals);
  return result;
}

// The walk's whole view of archives: hand it a container path and the filesystem that container was
// found on, and get back a filesystem over its members (or the InvalidArgument that means "an
// ordinary file after all"). Returned as a value the caller keeps alive across the walk; the walk
// only calls it when `options.archive` allows diving.
// The final path component, for the name gate. A member path's separator does not matter here: the
// gate only applies mid-walk on the real filesystem, where components are slash-separated.
std::string_view BasenameOf(std::string_view path) {
  const std::string_view::size_type slash = path.rfind('/');
  return slash == std::string_view::npos ? path : path.substr(slash + 1);
}

// Rg's native tail is a filter, regardless of whether an action would replace output.
// Use registry classification so captures and traversal actions cannot slip through.
bool IsRgFilterExpression(const parser::Expr& expr) {
  if (expr.descriptor.has_value() && expr.descriptor->kind == registry::Kind::kAction) {
    return false;
  }
  return (!expr.lhs || IsRgFilterExpression(*expr.lhs)) && (!expr.rhs || IsRgFilterExpression(*expr.rhs));
}

auto MakeContainerMounter(const archive::MemberPathOptions& member_path_options, bool sniff_any) {
  return [&member_path_options, sniff_any](
             std::string_view container, const vfs::FileSystem& source,
             int depth) -> absl::StatusOr<std::unique_ptr<const vfs::FileSystem>> {
    // `--archive=all` offers every regular file in the tree, and asking the reader means opening one
    // and letting libarchive bid every format on it. So a file the walk MET (depth > 0) has to look
    // like a container by NAME first; a file the user NAMED (depth 0) is always opened, because
    // pointing xff at it is the request. `--archive-any` drops the gate, which is how an archive whose
    // name says nothing is still found.
    const bool package_payload = source.ContainerCandidate(container) || archive::ContextualContainerName(container);
    if (depth > 0 && !sniff_any && !archive::LooksLikeContainerName(BasenameOf(container)) && !package_payload) {
      return absl::InvalidArgumentError(absl::StrCat("not a container by name: ", container));
    }
    const auto open = [&] -> absl::StatusOr<std::unique_ptr<vfs::FileSystem>> {
      // Outer roots may be virtual inputs too. Always ask their VFS for a restartable
      // source; host files keep lazy reads and nested containers retain parent ownership.
      MBO_ASSIGN_OR_RETURN(const vfs::SharedReadSource bytes, source.ContentSource(container));
      return archive::OpenContainerSource(container, bytes, member_path_options);
    };
    auto mounted = open();
    if (package_payload && absl::IsInvalidArgument(mounted.status())) {
      return absl::UnimplementedError(absl::StrCat("unsupported package payload: ", container));
    }
    MBO_RETURN_IF_ERROR(mounted.status());
    return std::move(*mounted);
  };
}

// --hash-algorithm=ALGO / --hash-encoding=hex|base64: the defaults a bare -hash action and a
// bare {hash} field use. Last occurrence wins; an empty value means "unset" and the reader
// downstream falls back to sha256 / hex. Only READS them - the caller validates, so each bad
// value can name its own flag in the usage error.
struct HashDefaults {
  std::string algorithm;
  std::string encoding;
};

HashDefaults ReadHashDefaults(const std::vector<std::string>& globals) {
  constexpr std::string_view kHashAlgo = "--hash-algorithm=";
  constexpr std::string_view kHashEncoding = "--hash-encoding=";
  HashDefaults defaults;
  for (const std::string& global : globals) {
    if (global.starts_with(kHashAlgo)) {
      defaults.algorithm = global.substr(kHashAlgo.size());
    } else if (global.starts_with(kHashEncoding)) {
      defaults.encoding = global.substr(kHashEncoding.size());
    }
  }
  return defaults;
}

// --hidden / --no-hidden: whether to skip hidden dotfiles (a path component starting with
// '.'). Default is style-scoped: find and the conservative xff style show them
// (find-compatible), the opinionated style (rg) skips them (fd-like, less dotclutter).
// --hidden forces show, --no-hidden forces skip; last occurrence wins. An explicitly named
// search root is always entered regardless (handled at the walk by depth).
bool ResolveSkipHidden(const std::vector<std::string>& globals, std::optional<registry::Style> style) {
  bool skip = style == registry::Style::kRg;
  for (const std::string& global : globals) {
    if (global == "--hidden") {
      skip = false;
    } else if (global == "--no-hidden") {
      skip = true;
    }
  }
  return skip;
}

// The version-control systems whose metadata --skip-vcs can prune: a token (the --skip-vcs= value)
// mapped to the directory / gitlink-file name to drop. Order matches the --help / display order.
constexpr std::array<std::pair<std::string_view, std::string_view>, 7> kVcsMetadata = {
    {
        {"git", ".git"},
        {"hg", ".hg"},
        {"svn", ".svn"},
        {"jj", ".jj"},
        {"bzr", ".bzr"},
        {"darcs", "_darcs"},
        {"cvs", "CVS"},
    },
};

// Resolves the VCS metadata NAMES (`.git`, `.hg`, ...) --skip-vcs should prune from the walk.
// Explicit --skip-vcs / --no-skip-vcs win, last occurrence: bare or `=all` selects every VCS, `=none`
// (or --no-skip-vcs) selects none, a comma list selects exactly those tokens (a frozen subset). With
// no such flag, gitignore mode (`-g`) implies just `.git` (the shipped default), else nothing. An
// unknown token is an InvalidArgument usage error, refused before the walk.
// NOLINTNEXTLINE(readability-function-cognitive-complexity): cohesive dispatch
absl::StatusOr<absl::flat_hash_set<std::string>> ResolveSkipVcs(
    const std::vector<std::string>& globals,
    bool gitignore_on) {
  constexpr std::string_view kPrefix = "--skip-vcs=";
  const auto dir_for = [](std::string_view token) -> std::optional<std::string_view> {
    for (const auto& [tok, dir] : kVcsMetadata) {
      if (tok == token) {
        return dir;
      }
    }
    return std::nullopt;
  };
  const auto add_all = [](absl::flat_hash_set<std::string>& names) {
    for (const auto& [tok, dir] : kVcsMetadata) {
      names.emplace(dir);
    }
  };
  bool saw_flag = false;
  absl::flat_hash_set<std::string> names;
  for (const std::string& global : globals) {
    if (global == "--no-skip-vcs") {
      saw_flag = true;
      names.clear();
    } else if (global == "--skip-vcs") {
      saw_flag = true;
      names.clear();
      add_all(names);
    } else if (global.starts_with(kPrefix)) {
      saw_flag = true;
      names.clear();
      const std::string_view value = std::string_view(global).substr(kPrefix.size());
      if (value == "all") {
        add_all(names);
      } else if (value != "none") {
        for (const std::string_view token : absl::StrSplit(value, ',', absl::SkipEmpty())) {
          const std::optional<std::string_view> dir = dir_for(token);
          if (!dir.has_value()) {
            return absl::InvalidArgumentError(
                absl::StrCat(
                    "unknown --skip-vcs value '", token,
                    "'; expected a comma list of git,hg,svn,jj,bzr,darcs,cvs (or all/none)"));
          }
          names.emplace(*dir);
        }
      }
    }
  }
  if (!saw_flag && gitignore_on) {
    names.emplace(".git");  // -g implies --skip-vcs=git (the shipped default)
  }
  return names;
}

// -g auto: whether any search root is inside a git working tree, so .gitignore applies.
bool AnyRootInRepo(const vfs::FileSystem& fs, absl::Span<const std::string> roots) {
  return absl::c_any_of(
      roots, [&fs](std::string_view root) { return repo::FindRepoRoot(fs, AbsoluteDir(root)).has_value(); });
}

// The per-directory ignore filenames in effect, lowest precedence first (a directory's
// files accumulate into one list, so a later name wins): .gitignore (-g) < .ignore <
// .xffignore (--ignore-files). Empty when ignore-file processing is off -- it is
// find-compatibly off by default, and --no-ignore / -u is the master switch that
// force-disables every source.
std::vector<std::string> ResolveIgnoreFileNames(
    const std::vector<std::string>& globals,
    bool gitignore_on,
    std::optional<registry::Style> style) {
  if (HasGlobal(globals, "--no-ignore") || HasGlobal(globals, "-u")) {
    return {};
  }
  std::vector<std::string> names;
  if (gitignore_on) {
    names.emplace_back(".gitignore");
  }
  // The opinionated style (rg) also honor .ignore / .xffignore by default (like
  // ripgrep / fd); other styles need --ignore-files. -u / --no-ignore above still
  // force-disables all.
  const bool opinionated = style == registry::Style::kRg;
  if (HasGlobal(globals, "--ignore-files") || opinionated) {
    names.emplace_back(".ignore");
    names.emplace_back(".xffignore");
  }
  return names;
}

// --implicit-print=yes|no forces the default (implicit) print on or off,
// overriding find's "an action suppresses it" rule. Last occurrence wins;
// nullopt means no override (use the find default). Bare --implicit-print == =yes.
std::optional<bool> ResolveImplicitPrint(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--implicit-print=";
  std::optional<bool> result;
  for (const std::string& global : globals) {
    if (global == "--implicit-print") {
      result = true;  // a bare --implicit-print forces the default print on
    } else if (global.starts_with(kPrefix)) {
      // The shared bool vocabulary (yes / no / 1 / true / 0 / false); an
      // unrecognized value is ignored, leaving the prior resolution.
      if (const std::optional<bool> parsed = values::ParseBool(std::string_view(global).substr(kPrefix.size()));
          parsed.has_value()) {
        result = parsed;
      }
    }
  }
  return result;
}

// Collects --define=NAME=VALUE globals into a name->value map (last wins). The
// text after the prefix is NAME=VALUE; NAME runs to the first '=', VALUE (which
// may itself contain '=') is the rest. --define=NAME with no '=' binds empty.
std::map<std::string, std::string> ResolveDefines(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--define=";
  std::map<std::string, std::string> defines;
  for (const std::string& global : globals) {
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    const std::string spec = global.substr(kPrefix.size());
    const std::string::size_type eq = spec.find('=');
    if (eq == std::string::npos) {
      defines[spec] = "";
    } else {
      defines[spec.substr(0, eq)] = spec.substr(eq + 1);
    }
  }
  return defines;
}

// Appends the NAME of every -capture action in the expression (its args[0]).
void AppendCaptureNames(const parser::Expr& expr, std::vector<std::string>& names) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate:
      // A node with `!` (label_override) is ALLOWED to re-bind, so it is not reported as a duplicate.
      if (expr.descriptor->binds_capture && !expr.args.empty() && !expr.label_override) {
        names.push_back(expr.args.front());
      }
      break;
    case parser::Expr::Kind::kNot: AppendCaptureNames(*expr.lhs, names); break;
    case parser::Expr::Kind::kAnd:
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kXnor:
    case parser::Expr::Kind::kComma:
      AppendCaptureNames(*expr.lhs, names);
      AppendCaptureNames(*expr.rhs, names);
      break;
  }
}

std::vector<std::string> CollectCaptureNames(const parser::Expr& expr) {
  std::vector<std::string> names;
  AppendCaptureNames(expr, names);
  return names;
}

// Returns a -capture NAME bound more than once, or nullopt when all are unique.
std::optional<std::string> DuplicateCaptureName(const parser::Expr& expr) {
  std::vector<std::string> names = CollectCaptureNames(expr);
  absl::c_sort(names);
  const auto dup = absl::c_adjacent_find(names);
  return dup == names.end() ? std::nullopt : std::optional<std::string>(*dup);
}

// Returns the -collect NAME a node REUSES without saying so, or nullopt when every reuse is marked.
// A site carrying `!` (label_override) has declared the reuse deliberate, so it never reports; an
// unmarked site whose name an earlier site already used does.
std::optional<std::string_view> DuplicateCollectionName(const parser::Expr& expr) {
  absl::flat_hash_set<std::string_view> seen;
  for (const CollectSite& site : CollectSites(expr)) {
    if (site.override_name) {
      continue;  // `!` says the reuse is deliberate, so it neither reports nor blocks a later one
    }
    if (!seen.insert(site.name).second) {
      return site.name;
    }
  }
  return std::nullopt;
}

// Reports a -capture NAME bound twice, returning true when it did (so the caller stops before
// traversing). -capture BINDS a name to a value, so a second binding silently clobbers the first and
// every later {capture.NAME} renders wrong data; -collect APPENDS, so a shared name silently doubles
// what the summary reduces. One mechanism for both: the `!` modifier on the node that reuses the name
// (`-capture:!NAME`, `-collect:!NAME`). It is per INSTANCE, which the whole-run --capture-override it
// replaced could not be - that flag loosened every -capture in the command, including the ones the
// author never thought about.
bool ReportDuplicateBindingName(const parser::Expr& expr, WalkErrorFn on_error) {
  if (const std::optional<std::string> dup = DuplicateCaptureName(expr); dup.has_value()) {
    on_error(
        "-capture",
        absl::FailedPreconditionError(
            absl::StrCat(
                "duplicate -capture name '", *dup, "'; write '-capture:!", *dup, "' if the re-bind is meant")));
    return true;
  }
  if (const std::optional<std::string_view> dup = DuplicateCollectionName(expr); dup.has_value()) {
    on_error(
        "-collect", absl::FailedPreconditionError(
                        absl::StrCat(
                            "duplicate -collect name '", *dup, "'; write '-collect:!", *dup,
                            "' on the later one if sharing the collection is meant")));
    return true;
  }
  return false;
}

// Match the printf scanner's escapes and percent directives: bare braces and %% are literal.
bool PrintfReferencesCapture(std::string_view format, std::string_view name) {
  return absl::c_any_of(
      fields::PrintfTemplates(format), [&](const fields::Template& field) { return field.ReferencesCapture(name); });
}

bool PredicateReferencesCapture(const parser::Expr& expr, std::string_view name, bool exec_fields) {
  if (expr.grep_template != nullptr && expr.grep_template->ReferencesCapture(name)) {
    return true;
  }
  const registry::ArgumentFields& expansion = expr.descriptor->argument_fields;
  if (expansion.syntax == registry::ArgumentFields::Syntax::kNone || (expansion.requires_exec_fields && !exec_fields)
      || expansion.first >= expr.args.size()) {
    return false;
  }
  const absl::Span<const std::string> args = expr.args;
  const auto selected = args.subspan(expansion.first, expansion.remaining ? args.size() - expansion.first : 1);
  return absl::c_any_of(selected, [&](const std::string& text) {
    return expansion.syntax == registry::ArgumentFields::Syntax::kPrintf
               ? PrintfReferencesCapture(text, name)
               : fields::Template::Compile(text).ReferencesCapture(name);
  });
}

bool ExpressionReferencesCapture(const parser::Expr& expr, std::string_view name, bool exec_fields) {
  switch (expr.kind) {
    case parser::Expr::Kind::kPredicate: return PredicateReferencesCapture(expr, name, exec_fields);
    case parser::Expr::Kind::kNot: return ExpressionReferencesCapture(*expr.lhs, name, exec_fields);
    case parser::Expr::Kind::kAnd:
    case parser::Expr::Kind::kOr:
    case parser::Expr::Kind::kNand:
    case parser::Expr::Kind::kNor:
    case parser::Expr::Kind::kXor:
    case parser::Expr::Kind::kXnor:
    case parser::Expr::Kind::kComma:
      return ExpressionReferencesCapture(*expr.lhs, name, exec_fields)
             || ExpressionReferencesCapture(*expr.rhs, name, exec_fields);
  }
  return false;
}

// Inspect only declared field consumers; regexes, globs, and ordinary exec arguments are literal.
std::optional<std::string> FindScalarExtraction(const parser::Expr& expr, bool exec_fields) {
  if (expr.kind != parser::Expr::Kind::kPredicate) {
    if (expr.lhs != nullptr) {
      if (const auto found = FindScalarExtraction(*expr.lhs, exec_fields); found.has_value()) {
        return found;
      }
    }
    return expr.rhs != nullptr ? FindScalarExtraction(*expr.rhs, exec_fields) : std::nullopt;
  }
  if (expr.grep_template != nullptr && expr.grep_template->HasUnreducedExtraction()) {
    return "grep template";
  }
  const registry::ArgumentFields& expansion = expr.descriptor->argument_fields;
  if (expansion.syntax == registry::ArgumentFields::Syntax::kNone || (expansion.requires_exec_fields && !exec_fields)
      || expansion.first >= expr.args.size()) {
    return std::nullopt;
  }
  const absl::Span<const std::string> args = expr.args;
  for (const std::string& arg :
       args.subspan(expansion.first, expansion.remaining ? args.size() - expansion.first : 1)) {
    if (expansion.syntax == registry::ArgumentFields::Syntax::kPrintf) {
      if (std::ranges::any_of(fields::PrintfTemplates(arg), &fields::Template::HasUnreducedExtraction)) {
        return arg;
      }
    } else if (fields::Template::Compile(arg).HasUnreducedExtraction()) {
      return arg;
    }
  }
  return std::nullopt;
}

absl::Status ValidateFieldArgument(std::string_view text, registry::ArgumentFields::Syntax syntax) {
  if (syntax != registry::ArgumentFields::Syntax::kPrintf) {
    return fields::Template::Compile(text).Validate();
  }
  for (const fields::Template& field : fields::PrintfTemplates(text)) {
    MBO_RETURN_IF_ERROR(field.Validate());
  }
  return absl::OkStatus();
}

absl::Status ValidatePredicateFields(const parser::Expr& expr, bool exec_fields) {
  if (expr.grep_template != nullptr) {
    MBO_RETURN_IF_ERROR(expr.grep_template->Validate());
  }
  const registry::ArgumentFields& expansion = expr.descriptor->argument_fields;
  if (expansion.syntax == registry::ArgumentFields::Syntax::kNone || (expansion.requires_exec_fields && !exec_fields)
      || expansion.first >= expr.args.size()) {
    return absl::OkStatus();
  }
  const absl::Span<const std::string> args = expr.args;
  for (const std::string& arg :
       args.subspan(expansion.first, expansion.remaining ? args.size() - expansion.first : 1)) {
    MBO_RETURN_IF_ERROR(ValidateFieldArgument(arg, expansion.syntax));
  }
  return absl::OkStatus();
}

absl::Status ValidateExpressionFields(const parser::Expr& expr, bool exec_fields) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    const absl::Status status = ValidatePredicateFields(expr, exec_fields);
    return status.ok() ? status
                       : absl::InvalidArgumentError(absl::StrCat(expr.descriptor->name, ": ", status.message()));
  }
  if (expr.lhs != nullptr) {
    MBO_RETURN_IF_ERROR(ValidateExpressionFields(*expr.lhs, exec_fields));
  }
  if (expr.rhs != nullptr) {
    MBO_RETURN_IF_ERROR(ValidateExpressionFields(*expr.rhs, exec_fields));
  }
  return absl::OkStatus();
}

// Check actual field consumers, not text that only resembles a capture reference.
std::optional<std::string> UnusedCaptureName(
    const parser::Expr& expr,
    const std::optional<std::string>& tmpl,
    std::string_view summary_key,
    const std::vector<std::string>& columns,
    bool exec_fields) {
  for (const std::string& name : CollectCaptureNames(expr)) {
    if (!ExpressionReferencesCapture(expr, name, exec_fields)
        && !(tmpl.has_value() && fields::Template::Compile(*tmpl).ReferencesCapture(name))
        && !fields::Template::Compile(summary_key).ReferencesCapture(name)
        && absl::c_none_of(columns, [&](std::string_view column) {
             return fields::Template::Compile(absl::StrCat("{", column, "}")).ReferencesCapture(name);
           })) {
      return name;
    }
  }
  return std::nullopt;
}

}  // namespace

// Internal helpers for RunFind's global-flag resolution + JSON key quoting (TU-local).
namespace {

// --human[=iec|si|off] (and the --si alias): how sizes render in -ls and --summary. si = decimal
// (kB/MB, 1000^N) - the default, since it reads most human; iec = binary (KiB/MiB, 1024^N); off =
// raw bytes. Numeric synonyms: 1000 = si, 1024 = iec. Bare --human and --si both select si. The
// default when unset is style-scoped: the modern styles (xff, rg) show human (si), the find style
// shows raw bytes (find -ls compatibility). Last occurrence wins; nullopt means raw bytes.
std::optional<format::SizeUnits> ResolveHuman(
    const std::vector<std::string>& globals,
    std::optional<registry::Style> style) {
  std::optional<format::SizeUnits> units;
  if (style.has_value() && *style != registry::Style::kFind) {
    units = format::SizeUnits::kSi;  // the modern styles (xff, rg) default to human sizes (SI)
  }
  for (const std::string_view global : globals) {
    if (global == "--human" || global == "--human=si" || global == "--human=1000" || global == "--si") {
      units = format::SizeUnits::kSi;  // bare --human defaults to SI (KB/MB); --si is its alias
    } else if (global == "--human=iec" || global == "--human=1024") {
      units = format::SizeUnits::kIec;
    } else if (global == "--human=off") {
      units = std::nullopt;  // force raw bytes, even in the modern styles
    }
  }
  return units;
}

// The resolved --buffer cap for a column buffer: a row `window` and/or a `byte_budget` (0 =
// no byte cap). A byte-budget value clears the row cap to kAll so only the bytes bound.
struct BufferBound {
  std::size_t window;
  std::size_t byte_budget;
};

// --buffer=auto|off|all|N[k/M/G]|N<byte-unit>: how much to buffer to align columns (-ls, and
// the buffered --format=aligned/markdown tables). auto (=100) buffers the first 100 rows to
// compute widths then streams the rest at them; off / 0 disables buffering; all buffers the
// whole run; a row count N (optional decimal SI multiplier k/M/G/T) buffers N rows; a byte
// budget (N with a byte unit, e.g. 10MB / 10MiB) buffers until that many cell bytes, then
// streams. Last occurrence wins; values are validated by the global-option registry. `default_window` applies
// when no --buffer flag is present (-ls passes 100 = auto; the tables pass kAll = full align).
BufferBound ResolveBufferBound(const std::vector<std::string>& globals, std::size_t default_window) {
  BufferBound bound{.window = default_window, .byte_budget = 0};
  for (const std::string& global : globals) {
    if (global == "--buffer") {
      bound = {.window = 100, .byte_budget = 0};  // bare --buffer == --buffer=auto
    } else if (global.starts_with("--buffer=")) {
      const std::string_view value = std::string_view(global).substr(9);
      if (const std::optional<std::size_t> rows = format::ParseBufferWindow(value)) {
        bound = {.window = *rows, .byte_budget = 0};
      } else if (const std::optional<std::size_t> bytes = format::ParseByteBudget(value)) {
        bound = {.window = format::ColumnBuffer::kAll, .byte_budget = *bytes};  // bytes-only cap
      }
      // Invalid limits are rejected by cli::ValidateGlobalValue before execution.
    }
  }
  return bound;
}

// --top=N: with --summary, keep only the N largest groups by size. Last occurrence
// wins; zero removes the limit and restores alphabetical ordering. Malformed values
// are rejected before traversal by ValidateSummaryOptions.
std::optional<std::size_t> ResolveTop(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--top=";
  std::optional<std::size_t> top;
  for (const std::string& global : globals) {
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    if (std::size_t value = 0; absl::SimpleAtoi(std::string_view(global).substr(kPrefix.size()), &value)) {
      top = value == 0 ? std::nullopt : std::optional<std::size_t>(value);
    }
  }
  return top;
}

// --histogram-width=N: the cell width the tallest histogram bar fills (default 40). A non-positive
// or malformed value is rejected by the global-option registry; the last occurrence wins.
std::size_t ResolveHistogramWidth(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--histogram-width=";
  std::size_t width = 40;
  for (const std::string& global : globals) {
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    if (std::size_t value = 0; absl::SimpleAtoi(std::string_view(global).substr(kPrefix.size()), &value) && value > 0) {
      width = value;
    }
  }
  return width;
}

// --summary-precision=N: fraction digits for the --summary human size column (default 2,
// e.g. "12.34 MiB"). Values outside 0..9 are rejected before traversal so the
// column stays readable. Bytes stay integer regardless (12 B), with the fraction columns
// blanked so points line up (see format::SizeColumns).
unsigned ResolveSummaryPrecision(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--summary-precision=";
  unsigned precision = 2;
  for (const std::string& global : globals) {
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    if (std::uint32_t value = 0;
        absl::SimpleAtoi(std::string_view(global).substr(kPrefix.size()), &value) && value <= 9) {
      precision = value;
    }
  }
  return precision;
}

// A JSON string literal for `text` (quotes included): escapes the JSON-significant
// characters and any control byte as \uXXXX. Used for the --format=jsonl summary group key
// (type/extension names, which are normally plain but may carry odd bytes).
// --shards[=auto|SCHEME,...]: enable sharded-file collapsing and (optionally) restrict the schemes.
// Off unless a --shards appears; bare --shards / =auto recognizes every scheme (empty `schemes`);
// a comma list selects a subset. Last occurrence wins. An unknown scheme name is a usage error.
struct ShardsConfig {
  bool enabled = false;
  std::vector<shard::Scheme> schemes;  // empty = all schemes (auto)
};

absl::StatusOr<ShardsConfig> ResolveShards(const std::vector<std::string>& globals) {
  ShardsConfig cfg;
  for (const std::string& global : globals) {
    constexpr std::string_view kPrefix = "--shards";
    if (global != kPrefix && !global.starts_with("--shards=")) {
      continue;
    }
    cfg.enabled = true;
    cfg.schemes.clear();  // last --shards wins, and re-selects the scheme set
    if (global == kPrefix) {
      continue;  // bare --shards == auto (all schemes)
    }
    const std::string_view value = std::string_view(global).substr(std::string_view("--shards=").size());
    if (value == "auto") {
      continue;
    }
    for (const std::string_view name : absl::StrSplit(value, ',')) {
      if (name == "of") {
        cfg.schemes.push_back(shard::Scheme::kOf);
      } else if (name == "dotnum") {
        cfg.schemes.push_back(shard::Scheme::kDotNum);
      } else if (name == "underscore") {
        cfg.schemes.push_back(shard::Scheme::kUnderscore);
      } else {
        return absl::InvalidArgumentError(
            absl::StrCat("unknown --shards scheme '", name, "' (want auto, of, dotnum, or underscore)"));
      }
    }
  }
  return cfg;
}

// --shards-show=first|wildcard|count: how a collapsed shard set's one line reads. `first` (default)
// shows the representative (lowest-index) shard's path; `wildcard` shows the masked-index name
// (`f-???-of-003`); `count` shows the wildcard plus the shard count. Last occurrence wins; an
// unknown value is a usage error.
enum class ShardShow : std::uint8_t { kFirst, kWildcard, kCount };

absl::StatusOr<ShardShow> ResolveShardShow(const std::vector<std::string>& globals) {
  ShardShow show = ShardShow::kFirst;
  for (const std::string& global : globals) {
    constexpr std::string_view kPrefix = "--shards-show=";
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    const std::string_view value = std::string_view(global).substr(kPrefix.size());
    if (value == "first") {
      show = ShardShow::kFirst;
    } else if (value == "wildcard") {
      show = ShardShow::kWildcard;
    } else if (value == "count") {
      show = ShardShow::kCount;
    } else {
      return absl::InvalidArgumentError(
          absl::StrCat("unknown --shards-show value '", value, "' (want first, wildcard, or count)"));
    }
  }
  return show;
}

// --shards-dedup=first|mtime|error: how same-index duplicates (redundant regenerations differing
// only by tail) are resolved. first (default) keeps the lexicographically-first name; mtime keeps
// the newest; error fails the run when any set has duplicates. Last occurrence wins; an unknown
// value is a usage error.
absl::StatusOr<shard::Dedup> ResolveShardDedup(const std::vector<std::string>& globals) {
  shard::Dedup dedup = shard::Dedup::kFirst;
  for (const std::string& global : globals) {
    constexpr std::string_view kPrefix = "--shards-dedup=";
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    const std::string_view value = std::string_view(global).substr(kPrefix.size());
    if (value == "first") {
      dedup = shard::Dedup::kFirst;
    } else if (value == "mtime") {
      dedup = shard::Dedup::kMtime;
    } else if (value == "error") {
      dedup = shard::Dedup::kError;
    } else {
      return absl::InvalidArgumentError(
          absl::StrCat("unknown --shards-dedup value '", value, "' (want first, mtime, or error)"));
    }
  }
  return dedup;
}

// One output line for a collapsed shard set: the `prefix` (its directory) + the chosen display body,
// then a completeness / count annotation. An incomplete set always shows `(present/expected -
// INCOMPLETE)`; a complete set adds `(N shards)` only under `count`.
std::string_view ShardRepresentativePath(const shard::ShardSet& set) {
  return !set.members.empty() ? std::string_view(set.members.front().path)
                              : std::string_view(set.superfluous.front().path);
}

std::string RenderShardSet(const shard::ShardSet& set, std::string_view prefix, ShardShow show) {
  const std::string_view display =
      show == ShardShow::kFirst ? ShardRepresentativePath(set) : std::string_view(set.wildcard);
  std::string line = absl::StrCat(prefix, display);
  const std::size_t present = set.members.size();
  if (!set.complete) {
    absl::StrAppend(&line, " (", present, "/", present + set.missing.size(), " - INCOMPLETE)");
  } else if (show == ShardShow::kCount) {
    absl::StrAppend(&line, " (", present, " shards)");
  }
  return line;
}

// Rewrites each container without the members `-delete` matched (--archive-delete), returning the
// number of containers that could not be done - the driver's error count, so a failed rewrite is an
// exit code rather than a silent no-op.
//
// Grouped by container and applied once per container: a rewrite reads the whole archive and writes a
// new one, so doing it per member would rewrite the same file N times, each rewrite another window in
// which an interrupt leaves work half done.
//
// A member of a NESTED container is refused: its container is itself bytes inside another one, so
// rewriting it would mean rewriting the outer container around the new inner bytes - a different
// operation, and not one to do implicitly.
int FlushArchiveDeletions(
    const std::vector<std::string>& members,
    const archive::MemberPathOptions& member_path_options,
    const vfs::MutationPolicy& mutations,
    bool dry_run,
    EmitFn emit,
    WalkErrorFn on_error) {
  std::map<std::string, std::vector<std::string>> by_container;
  int errors = 0;
  for (const std::string& path : members) {
    const std::optional<archive::MemberPathParts> parts = archive::SplitMemberPath(path, member_path_options);
    if (!parts.has_value()) {
      ++errors;
      on_error(path, absl::InternalError("not a member path, so no container to rewrite"));
      continue;
    }
    if (archive::IsMemberPath(parts->container, member_path_options)) {
      ++errors;
      on_error(path, absl::UnimplementedError("a member of a container inside another container cannot be removed"));
      continue;
    }
    by_container[std::string(parts->container)].emplace_back(parts->member);
  }
  for (const auto& [container, names] : by_container) {
    if (dry_run) {
      // The same shape --dry-run uses for an ordinary -delete: say what would go, touch nothing.
      for (const std::string& name : names) {
        emit(absl::StrCat(container, member_path_options.separator, name, "\n"));
      }
      continue;
    }
    if (const absl::Status status = archive::RemoveContainerMembers(container, names, mutations); !status.ok()) {
      ++errors;
      on_error(container, status);
    }
  }
  return errors;
}

// One accumulator per --summary sink: {group key -> {count, total size}}.
using SummaryCells = std::map<std::string, std::pair<std::uint64_t, std::uint64_t>>;

using SummaryTables = std::vector<SummaryCells>;

struct SummaryScopeColumn {
  std::string scope;
  SummaryTables tables;
};

struct SummaryAccumulator {
  std::size_t sinks = 0;
  bool per_root = false;
  bool per_entry = false;
  std::map<std::string, std::map<std::string, SummaryTables, std::less<>>> partitions;

  SummaryTables& For(const Visit& visit) {
    auto& tables = partitions[per_root ? std::string(visit.root) : ""]
                             [per_entry ? std::string(RelativeTo(visit.path, visit.root)) : ""];
    tables.resize(sinks);
    return tables;
  }
};

void MergeSummaryTables(SummaryTables& target, const SummaryTables& source) {
  target.resize(std::max(target.size(), source.size()));
  for (std::size_t i = 0; i < source.size(); ++i) {
    for (const auto& [key, value] : source.at(i)) {
      auto& cell = target.at(i)[key];
      cell.first += value.first;
      cell.second += value.second;
    }
  }
}

SummaryTables CombinedSummaryTables(const SummaryAccumulator& accumulator) {
  SummaryTables result(accumulator.sinks);
  for (const auto& [root, entries] : accumulator.partitions) {
    for (const auto& [path, tables] : entries) {
      MergeSummaryTables(result, tables);
    }
  }
  return result;
}

struct SummaryRow {
  std::string key;
  std::uint64_t count = 0;
  std::uint64_t size = 0;
};

std::vector<SummaryRow> SummaryRows(SummaryMode mode, const SummaryCells& cells, std::optional<std::size_t> top) {
  std::vector<SummaryRow> rows;
  std::uint64_t total_count = 0;
  std::uint64_t total_size = 0;
  for (const auto& [key, value] : cells) {
    rows.push_back({.key = key, .count = value.first, .size = value.second});
    total_count += value.first;
    total_size += value.second;
  }
  if (top.has_value() && mode != SummaryMode::kOverall) {
    absl::c_sort(rows, [](const SummaryRow& left, const SummaryRow& right) {
      if (left.size != right.size) {
        return left.size > right.size;
      }
      if (left.count != right.count) {
        return left.count > right.count;
      }
      return left.key < right.key;
    });
    if (rows.size() > *top) {
      rows.resize(*top);
    }
  }
  if (mode != SummaryMode::kOverall || rows.empty()) {
    rows.push_back({.key = "total", .count = total_count, .size = total_size});
  }
  return rows;
}

bool SummaryHasSize(const SummarySpec& spec) {
  return spec.mode != SummaryMode::kTemplate || !fields::Template::Compile(spec.key_template).HasUnreducedExtraction();
}

std::string SummaryPercent(std::uint64_t value, std::uint64_t total, unsigned precision) {
  const double percent = total == 0 ? 0.0 : 100.0 * static_cast<double>(value) / static_cast<double>(total);
  return absl::StrFormat("%.*f", precision, percent);
}

std::string SummarySize(std::uint64_t size, std::optional<format::SizeUnits> human, unsigned precision) {
  if (!human.has_value()) {
    return format::Int(size, ',');
  }
  const auto parts = format::SizeColumns(size, *human, precision);
  return absl::StrCat(parts.number, " ", format::PadLeft(parts.suffix, *human == format::SizeUnits::kSi ? 2 : 3));
}

std::array<std::string, 4> SummaryColumns(
    const SummaryRow& row,
    const SummaryRow& total,
    std::optional<format::SizeUnits> human,
    unsigned precision,
    bool has_size = true) {
  return {
      format::Int(row.count, ','),
      absl::StrCat(SummaryPercent(row.count, total.count, precision), "%"),
      has_size ? SummarySize(row.size, human, precision) : "-",
      has_size ? absl::StrCat(SummaryPercent(row.size, total.size, precision), "%") : "-",
  };
}

std::string SummaryJson(const SummaryRow& row, const SummaryRow& total, unsigned precision, bool has_size = true) {
  std::string result =
      absl::StrCat("\"count\":", row.count, ",\"count_percent\":", SummaryPercent(row.count, total.count, precision));
  if (has_size) {
    absl::StrAppend(
        &result, ",\"bytes\":", row.size, ",\"size_percent\":", SummaryPercent(row.size, total.size, precision));
  }
  return result;
}

bool IsDelimitedSummary(render::Format format) {
  return format == render::Format::kCsv || format == render::Format::kTsv;
}

bool IsMachineSummary(render::Format format) {
  return format == render::Format::kJsonl || IsDelimitedSummary(format);
}

render::SummaryExportMetrics ExportMetrics(const SummaryRow& row, const SummaryRow& total, bool has_size) {
  return {
      .count = row.count,
      .total_count = total.count,
      .bytes =
          has_size ? std::optional<render::SummaryExportBytes>({.value = row.size, .total = total.size}) : std::nullopt,
  };
}

// Summary schemas are fixed by their grouping; reuse the listing Markdown encoder for cells.
class SummaryTable final {
 public:
  SummaryTable(
      std::vector<format::Align> alignments,
      std::vector<std::string> header,
      render::Format output_format,
      bool with_header)
      : plain_(alignments) {
    if (output_format == render::Format::kMarkdown) {
      markdown_.emplace(
          output_format, std::move(header), with_header, render::TableStream::kAll, 0, std::move(alignments));
    } else if (with_header) {
      plain_.AddRow(std::move(header));
    }
  }

  void AddRow(std::vector<std::string> cells) {
    if (markdown_.has_value()) {
      // The full-table window retains every row until Render().
      static_cast<void>(markdown_->AddDisplay(cells));
    } else {
      plain_.AddRow(std::move(cells));
    }
  }

  std::string Render() {
    return markdown_.has_value() ? absl::StrCat("\n", markdown_->Flush(), "\n") : plain_.Render();
  }

 private:
  format::Table plain_;
  std::optional<render::TableStream> markdown_;
};

std::string_view SummaryGrouping(SummaryMode mode) {
  using Name = std::pair<SummaryMode, std::string_view>;
  static constexpr auto kNames = mbo::container::MakeLimitedMap(
      Name{SummaryMode::kOff, "none"}, Name{SummaryMode::kOverall, "overall"}, Name{SummaryMode::kCompare, "compare"},
      Name{SummaryMode::kType, "type"}, Name{SummaryMode::kExt, "ext"}, Name{SummaryMode::kLanguage, "lang"},
      Name{SummaryMode::kMime, "mime"}, Name{SummaryMode::kUser, "user"}, Name{SummaryMode::kGroup, "group"},
      Name{SummaryMode::kHash, "hash"}, Name{SummaryMode::kHashVerification, "hash-verification"},
      Name{SummaryMode::kTemplate, "template"});
  return kNames.at(mode);
}

std::string SummaryIdentityJson(const SummarySpec& summary) {
  return absl::StrCat(
      R"("record":"summary","request":)", summary.request_index,
      ",\"summary\":", render::JsonValue(SummaryGrouping(summary.mode)),
      summary.mode == SummaryMode::kTemplate ? absl::StrCat(",\"template\":", render::JsonValue(summary.key_template))
                                             : "");
}

std::string_view SummaryTotalJson(bool is_total) {
  return is_total ? R"(,"is_total":true)" : R"(,"is_total":false)";
}

// Keep the aggregate label distinct without reserving a data key. Quote leading quotes as well
// so a literal quoted label cannot collide with the display spelling of an ambiguous key.
bool SummaryKeyNeedsQuotes(std::string_view key, bool is_total) {
  return !is_total && (key.empty() || key == "total" || key.starts_with('"'));
}

std::string SummaryDisplayKey(std::string_view key, bool is_total) {
  if (SummaryKeyNeedsQuotes(key, is_total)) {
    return render::JsonQuote(key);
  }
  return render::EscapeDisplayText(key);
}

struct SummaryPopulation {
  std::size_t shown = 0;
  std::size_t total = 0;

  bool Truncated() const { return shown < total; }

  std::string Json() const {
    return Truncated() ? absl::StrCat(",\"groups_shown\":", shown, ",\"groups_total\":", total) : "";
  }

  void EmitNote(render::Format format, EmitFn emit) const {
    if (Truncated()) {
      emit(
          absl::StrCat(
              format == render::Format::kMarkdown ? "- " : "", "Showing ", shown, " of ", total,
              " groups; totals and percentages include omitted groups.\n"));
    }
  }
};

SummaryPopulation SummaryGroups(SummaryMode mode, const SummaryCells& cells, std::size_t rows) {
  return {.shown = mode == SummaryMode::kOverall ? cells.size() : rows - 1, .total = cells.size()};
}

void EmitSummaryRows(
    const SummarySpec& summary,
    std::string_view scope,
    std::string_view root,
    const std::vector<SummaryRow>& rows,
    SummaryPopulation population,
    render::Format output_format,
    std::optional<format::SizeUnits> human,
    unsigned precision,
    bool has_size,
    bool with_header,
    EmitFn emit,
    const std::vector<std::string>& export_scopes) {
  if (rows.empty()) {
    return;
  }
  const auto& total = rows.back();
  if (IsDelimitedSummary(output_format)) {
    const render::SummaryExport exporter(export_scopes);
    for (std::size_t index = 0; index < rows.size(); ++index) {
      const auto& row = rows.at(index);
      emit(exporter.Row(
          {
              .request = summary.request_index,
              .summary = SummaryGrouping(summary.mode),
              .key_template = summary.key_template,
              .scope = scope.empty() ? "all" : scope,
              .root = root,
              .group = row.key,
              .is_total = index + 1 == rows.size(),
              .metrics = ExportMetrics(row, total, has_size),
          },
          output_format, precision));
    }
    return;
  }
  if (output_format == render::Format::kJsonl) {
    for (std::size_t index = 0; index < rows.size(); ++index) {
      const auto& row = rows.at(index);
      emit(
          absl::StrCat(
              "{", SummaryIdentityJson(summary), ",\"scope\":", render::JsonValue(scope.empty() ? "all" : scope),
              ",\"root\":", render::JsonValue(root), ",\"group\":", render::JsonValue(row.key), ",",
              SummaryJson(row, total, precision, has_size), population.Json(),
              SummaryTotalJson(index + 1 == rows.size()), "}\n"));
    }
    return;
  }
  SummaryTable table(
      {
          format::Align::kLeft,
          format::Align::kRight,
          format::Align::kRight,
          format::Align::kRight,
          format::Align::kRight,
      },
      {"Group", "Count", "% count", "Size", "% size"}, output_format, with_header);
  for (std::size_t index = 0; index < rows.size(); ++index) {
    const auto& row = rows.at(index);
    auto values = SummaryColumns(row, total, human, precision, has_size);
    std::vector<std::string> cells;
    cells.reserve(1 + values.size());
    cells.push_back(SummaryDisplayKey(row.key, index + 1 == rows.size()));
    cells.insert(cells.end(), std::make_move_iterator(values.begin()), std::make_move_iterator(values.end()));
    table.AddRow(std::move(cells));
  }
  emit(table.Render());
  population.EmitNote(output_format, emit);
}

std::string_view SummaryTitle(SummaryMode mode) {
  switch (mode) {
    case SummaryMode::kOff:
    case SummaryMode::kOverall: return "Summary";
    case SummaryMode::kCompare: return "Comparison summary";
    case SummaryMode::kType: return "Summary by file type";
    case SummaryMode::kExt: return "Summary by extension";
    case SummaryMode::kLanguage: return "Summary by language";
    case SummaryMode::kMime: return "Summary by MIME type";
    case SummaryMode::kUser: return "Summary by owner";
    case SummaryMode::kGroup: return "Summary by group";
    case SummaryMode::kHash: return "Summary by hash";
    case SummaryMode::kHashVerification: return "Hash verification summary";
    case SummaryMode::kTemplate: return "Summary by template";
  }
  return "Summary";
}

void EmitSummaryHeading(SummaryMode mode, const std::vector<std::string>& globals, EmitFn emit) {
  const auto format = ResolveFormat(globals);
  if (!IsMachineSummary(format) && !HasGlobal(globals, "--no-header")) {
    emit(absl::StrCat(format == render::Format::kMarkdown ? "\n## " : "", SummaryTitle(mode), "\n"));
  }
}

void EmitSummaries(
    const std::vector<std::string>& globals,
    const std::vector<SummarySpec>& summaries,
    const SummaryTables& tables,
    render::Format output_format,
    std::optional<format::SizeUnits> human,
    EmitFn emit,
    std::string_view scope = {},
    std::string_view root = {},
    const std::vector<std::string>& export_scopes = {}) {
  const auto top = ResolveTop(globals);
  const auto precision = ResolveSummaryPrecision(globals);
  const std::string_view scope_label = output_format == render::Format::kMarkdown ? "\n- Scope: " : "Summary scope: ";
  for (std::size_t i = 0; i < summaries.size(); ++i) {
    if (i > 0 && !IsMachineSummary(output_format)) {
      emit("\n");
    }
    EmitSummaryHeading(summaries.at(i).mode, globals, emit);
    if (!scope.empty() && !IsMachineSummary(output_format) && (i == 0 || output_format == render::Format::kMarkdown)) {
      emit(absl::StrCat(scope_label, scope, root.empty() ? "" : " (", root, root.empty() ? "" : ")", "\n"));
    }
    const auto rows = SummaryRows(summaries.at(i).mode, tables.at(i), top);
    EmitSummaryRows(
        summaries.at(i), scope, root, rows, SummaryGroups(summaries.at(i).mode, tables.at(i), rows.size()),
        output_format, human, precision, SummaryHasSize(summaries.at(i)), !HasGlobal(globals, "--no-header"), emit,
        export_scopes);
  }
}

void EmitScopedSummaries(
    const std::vector<std::string>& globals,
    const std::vector<SummarySpec>& summaries,
    const SummaryTables& tables,
    render::Format format,
    std::optional<format::SizeUnits> human,
    std::string_view scope,
    std::string_view root,
    EmitFn emit,
    const std::vector<std::string>& export_scopes = {}) {
  if (summaries.empty()) {
    return;
  }
  EmitSummaries(globals, summaries, tables, format, human, emit, scope, root, export_scopes);
}

SummaryRow SummaryTotal(const SummaryCells& cells) {
  SummaryRow total{.key = "total"};
  for (const auto& [key, value] : cells) {
    total.count += value.first;
    total.size += value.second;
  }
  return total;
}

SummaryRow SummaryCell(const SummaryCells& cells, const std::string& key) {
  const auto found = cells.find(key);
  return found == cells.end() ? SummaryRow{.key = key}
                              : SummaryRow{.key = key, .count = found->second.first, .size = found->second.second};
}

void EmitComparisonScopeHeading(const parser::Command& command, std::string_view scope, SummaryMode mode, EmitFn emit) {
  EmitSummaryHeading(mode, command.globals, emit);
  const bool markdown = ResolveFormat(command.globals) == render::Format::kMarkdown;
  const std::string_view scope_label = markdown ? "\n- Scope: " : "Summary scope: ";
  const std::string_view item_prefix = markdown ? "- " : "";
  emit(
      absl::StrCat(
          scope_label, scope, "\n", item_prefix, "Left: ", command.roots.at(0), "\n", item_prefix,
          "Right: ", command.roots.at(1), "\n"));
}

enum class SummaryRowOutput { kCells, kDisplay, kJson, kExport };

constexpr SummaryRowOutput SummaryOutputForFormat(render::Format format) {
  switch (format) {
    case render::Format::kPlain:
    case render::Format::kAligned: return SummaryRowOutput::kDisplay;
    case render::Format::kJsonl: return SummaryRowOutput::kJson;
    case render::Format::kCsv:
    case render::Format::kTsv: return SummaryRowOutput::kExport;
    default: return SummaryRowOutput::kCells;
  }
}

std::string ComparisonSummaryJsonPrefix(
    bool enabled,
    const SummarySpec& summary,
    std::string_view scope,
    const parser::Command& command,
    std::string_view key) {
  if (!enabled) {
    return {};
  }
  return absl::StrCat(
      "{", SummaryIdentityJson(summary), ",\"scope\":", render::JsonValue(scope),
      ",\"left_root\":", render::JsonValue(command.roots.at(0)),
      ",\"right_root\":", render::JsonValue(command.roots.at(1)), ",\"group\":", render::JsonValue(key));
}

struct ScopeRowContext {
  const std::vector<SummaryScopeColumn>& columns;
  const std::vector<SummaryRow>& totals;
  std::size_t sink;
  std::optional<format::SizeUnits> human;
  unsigned precision;
  bool has_size;
  SummaryRowOutput output;
  std::string population;
};

struct ComparisonSummaryRow {
  std::vector<std::string> cells;
  std::string json;
  render::SummaryExportRecord exported;
  render::ScopedTableRow display;
};

ComparisonSummaryRow MakeComparisonSummaryRow(
    render::SummaryExportRecord record,
    std::string json,
    const ScopeRowContext& context) {
  const std::string key(record.group);
  ComparisonSummaryRow result{
      .json = std::move(json),
      .exported = std::move(record),
  };
  if (context.output == SummaryRowOutput::kCells) {
    result.cells.reserve(1 + (4 * context.columns.size()));
    result.cells.push_back(SummaryDisplayKey(key, result.exported.is_total));
  } else if (context.output == SummaryRowOutput::kDisplay) {
    result.display.label = key;
    result.display.quote_label = SummaryKeyNeedsQuotes(key, result.exported.is_total);
    result.display.metrics.reserve(context.columns.size());
  }
  for (std::size_t column_index = 0; column_index < context.columns.size(); ++column_index) {
    const auto& column = context.columns.at(column_index);
    const auto& source = column.tables.at(context.sink);
    const auto& denominator = context.totals.at(column_index);
    const auto row = result.exported.is_total ? denominator : SummaryCell(source, key);
    const bool present = row.count != 0;
    if (context.output == SummaryRowOutput::kExport && present) {
      result.exported.scoped_metrics.emplace(column.scope, ExportMetrics(row, denominator, context.has_size));
    }
    if (context.output == SummaryRowOutput::kCells || context.output == SummaryRowOutput::kDisplay) {
      auto values = present ? SummaryColumns(row, denominator, context.human, context.precision, context.has_size)
                            : std::array<std::string, 4>{"-", "-", "-", "-"};
      if (context.output == SummaryRowOutput::kCells) {
        result.cells.insert(
            result.cells.end(), std::make_move_iterator(values.begin()), std::make_move_iterator(values.end()));
      } else {
        result.display.metrics.push_back(std::move(values));
      }
    } else if (context.output == SummaryRowOutput::kJson) {
      absl::StrAppend(&result.json, ",", render::JsonValue(column.scope), ":");
      absl::StrAppend(
          &result.json, present
                            ? absl::StrCat("{", SummaryJson(row, denominator, context.precision, context.has_size), "}")
                            : "null");
    }
  }
  if (context.output == SummaryRowOutput::kJson) {
    absl::StrAppend(&result.json, context.population, SummaryTotalJson(result.exported.is_total), "}\n");
  }
  return result;
}

void EmitComparisonScopeSummary(
    const parser::Command& command,
    const std::string& scope,
    const std::vector<SummarySpec>& summaries,
    const std::vector<SummaryScopeColumn>& columns,
    std::optional<registry::Style> style,
    EmitFn emit,
    std::size_t table_width) {
  const auto precision = ResolveSummaryPrecision(command.globals);
  const auto human = ResolveHuman(command.globals, style);
  const auto output_format = ResolveFormat(command.globals);
  const bool json = output_format == render::Format::kJsonl;
  const bool compact = output_format == render::Format::kPlain || output_format == render::Format::kAligned;
  const bool delimited = IsDelimitedSummary(output_format);
  const auto row_output = SummaryOutputForFormat(output_format);
  std::vector<std::string> export_scopes;
  export_scopes.reserve(columns.size());
  for (const auto& column : columns) {
    export_scopes.push_back(column.scope);
  }
  const render::SummaryExport exporter(export_scopes);
  const std::string_view note =
      output_format == render::Format::kMarkdown
          ? "- Percentages use each column group's full population.\n- Category counts pair entries once; "
            "category sizes include both sides. Side totals include only their own side.\n- `-` means no entries.\n"
          : "Percentages use each column group's full population; - means no entries.\n"
            "Category counts pair entries once; category sizes include both sides. Side totals include only their own "
            "side.\n\n";
  SummaryTables combined(summaries.size());
  std::vector<std::string> header{"Group"};
  std::vector<format::Align> alignments{format::Align::kLeft};
  for (const auto& column : columns) {
    MergeSummaryTables(combined, column.tables);
    for (const auto suffix : std::to_array<std::string_view>({" count", " % count", " size", " % size"})) {
      header.push_back(absl::StrCat(column.scope, suffix));
      alignments.push_back(format::Align::kRight);
    }
  }
  for (std::size_t sink = 0; sink < summaries.size(); ++sink) {
    const auto rows = SummaryRows(summaries.at(sink).mode, combined.at(sink), ResolveTop(command.globals));
    const auto population = SummaryGroups(summaries.at(sink).mode, combined.at(sink), rows.size());
    const std::string population_json = json ? population.Json() : std::string{};
    const bool has_size = SummaryHasSize(summaries.at(sink));
    std::vector<SummaryRow> totals;
    totals.reserve(columns.size());
    for (const auto& column : columns) {
      totals.push_back(SummaryTotal(column.tables.at(sink)));
    }
    SummaryTable table(alignments, header, output_format, !HasGlobal(command.globals, "--no-header"));
    std::vector<render::ScopedTableRow> display_rows;
    for (std::size_t index = 0; index < rows.size(); ++index) {
      const auto& key = rows.at(index).key;
      const bool total_row = index + 1 == rows.size();
      render::SummaryExportRecord exported{
          .request = summaries.at(sink).request_index,
          .summary = SummaryGrouping(summaries.at(sink).mode),
          .key_template = summaries.at(sink).key_template,
          .scope = scope,
          .left_root = command.roots.at(0),
          .right_root = command.roots.at(1),
          .group = key,
          .is_total = total_row,
      };
      auto rendered = MakeComparisonSummaryRow(
          std::move(exported), ComparisonSummaryJsonPrefix(json, summaries.at(sink), scope, command, key),
          {
              .columns = columns,
              .totals = totals,
              .sink = sink,
              .human = human,
              .precision = precision,
              .has_size = has_size,
              .output = row_output,
              .population = population_json,
          });
      if (delimited) {
        emit(exporter.Row(rendered.exported, output_format, precision));
      } else if (json) {
        emit(rendered.json);
      } else if (compact) {
        display_rows.push_back(std::move(rendered.display));
      } else {
        table.AddRow(std::move(rendered.cells));
      }
    }
    if (!json && !delimited) {
      EmitComparisonScopeHeading(command, scope, summaries.at(sink).mode, emit);
      if (compact) {
        std::vector<std::string> scopes;
        scopes.reserve(columns.size());
        for (const auto& column : columns) {
          scopes.push_back(column.scope);
        }
        emit(
            render::RenderScopedTable(
                scopes, std::move(display_rows), table_width, !HasGlobal(command.globals, "--no-header")));
      } else {
        emit(table.Render());
      }
      population.EmitNote(output_format, emit);
      emit(note);
    }
  }
}

// Accumulates one matched unit into every --summary sink. A {template} key that is an m// EXTRACTION
// contributes a value stream (one count per extracted line, size not attributed - a per-line key
// would double-count the file's size); every other key contributes one entry, whose size is
// meaningful. Shared by the two feeds a run has: the per-entry one during the walk, and the
// post-walk --shards one, where a whole logical set arrives as a single unit.
// The run-wide rendering settings a collected entry needs to build its field-render context. Bundled
// because they are resolved once before the walk and never vary per entry, so passing them one by one
// would make FeedCollections a parameter list nobody can read.
struct CollectionRenderDefaults {
  const vfs::FileSystem& fs;
  absl::TimeZone tz;
  std::string_view time_format;
  datetime::ZoneSuffix zone_suffix;
  std::string_view hash_algorithm;
  std::string_view hash_encoding;
  const std::map<std::string, std::string>& defines;
};

void FeedSummaries(
    const std::vector<SummarySpec>& specs,
    const std::vector<std::optional<fields::Template>>& templates,
    SummaryAccumulator& accumulator,
    const fields::RenderContext& key_ctx,
    const Visit& visit) {
  auto& cells_per_sink = accumulator.For(visit);
  for (std::size_t i = 0; i < specs.size(); ++i) {
    if (specs[i].mode == SummaryMode::kHashVerification) {
      continue;  // fed from the -hasheq verdict, not from the expression's matched result
    }
    SummaryCells& cells = cells_per_sink[i];
    const auto& tmpl = templates.at(i);
    if (!tmpl.has_value()) {
      std::pair<std::uint64_t, std::uint64_t>& agg = cells[MetadataSummaryKey(specs[i].mode, visit)];
      agg.first += 1;
      agg.second += visit.metadata.size;
      continue;
    }
    const std::optional<std::vector<std::string>> stream = tmpl->AsExtraction(key_ctx);
    if (!stream.has_value()) {
      std::pair<std::uint64_t, std::uint64_t>& agg = cells[tmpl->Render(key_ctx)];
      agg.first += 1;
      agg.second += visit.metadata.size;
      continue;
    }
    for (const std::string& key : *stream) {
      cells[key].first += 1;
    }
  }
}

// Feeds the verdict of the single -hasheq into each verification sink. This is deliberately
// separate from FeedSummaries: a failed verification normally makes the expression false, but it
// is precisely the result this reduction must count. No verdict means short-circuiting never
// reached -hasheq and therefore contributes nothing.
void FeedVerificationSummaries(
    const std::vector<SummarySpec>& specs,
    SummaryAccumulator& accumulator,
    const Visit& visit,
    std::optional<bool> verification) {
  if (!verification.has_value()) {
    return;
  }
  auto& cells_per_sink = accumulator.For(visit);
  for (std::size_t i = 0; i < specs.size(); ++i) {
    if (specs[i].mode != SummaryMode::kHashVerification) {
      continue;
    }
    auto& aggregate = cells_per_sink[i][*verification ? "verified" : "failed"];
    aggregate.first += 1;
    aggregate.second += visit.metadata.size;
  }
}

std::optional<std::uint64_t> HistogramValue(
    const HistogramSpec& spec,
    const Visit& visit,
    const vfs::FileSystem& fs,
    const ContentSnapshot& content) {
  if (spec.agg == HistAgg::kCount) {
    return 1;
  }
  if (spec.metric == HistMetric::kSize) {
    return visit.metadata.size;
  }
  if (visit.metadata.type != vfs::FileType::kRegular) {
    return std::nullopt;
  }
  return content.Lines(fs, visit.path);
}

// Accumulates one matched unit into every --histogram sink. An entry with no value for a spec is
// skipped rather than bucketed as zero: the bucket field may be unavailable (a lines bucket for a
// binary file), and so may the metric.
void FeedHistograms(
    const std::vector<HistogramSpec>& specs,
    std::vector<std::map<std::string, HistCell>>& cells_per_sink,
    const Visit& visit,
    const vfs::FileSystem& fs,
    const ContentSnapshot& content) {
  for (std::size_t i = 0; i < specs.size(); ++i) {
    const HistogramSpec& spec = specs[i];
    const std::optional<std::pair<std::string, std::string>> bucket = HistBucketKey(spec, visit, fs, content);
    if (!bucket.has_value()) {
      continue;
    }
    const std::optional<std::uint64_t> value = HistogramValue(spec, visit, fs, content);
    if (!value.has_value()) {
      continue;
    }
    HistCell& cell = cells_per_sink[i][bucket->first];
    if (cell.count == 0) {
      cell.label = bucket->second;  // display text, set once when the bucket is first seen
    }
    cell.min = cell.count == 0 ? *value : std::min(cell.min, *value);
    cell.max = cell.count == 0 ? *value : std::max(cell.max, *value);
    cell.sum += *value;
    cell.count += 1;
  }
}

// The run's collection store, budgeted from --buffer and marked active when the expression collects
// at all. --buffer bounds it the same way it bounds a column buffer: a row window or a byte budget.
// The default is NO cap, because a number picked here would be a guess; the budget exists so that a
// run which would exhaust memory says so instead of dying.
Collections MakeCollections(
    mbo::types::OptionalRef<const parser::Expr> expression,
    const std::vector<std::string>& globals) {
  Collections collections;
  if (!expression.has_value() || CollectSites(*expression).empty()) {
    return collections;
  }
  collections.SetActive(true);
  const BufferBound bound = ResolveBufferBound(globals, format::ColumnBuffer::kAll);
  collections.SetBudget(
      Collections::Budget{
          .rows = bound.window == format::ColumnBuffer::kAll ? 0 : bound.window,
          .bytes = bound.byte_budget,
      });
  return collections;
}

// The selected shard policy also applies when reductions consume explicit collections.
struct CollectionShardPolicy {
  const ShardsConfig& config;
  // Required only when shard grouping is enabled.
  mbo::types::OptionalRef<const shard::Matcher> matcher;
  shard::Dedup dedup;
};

struct CollectedShardDirectory {
  std::vector<shard::ShardFile> shards;
  std::map<std::string_view, std::reference_wrapper<const Collections::Entry>> by_name;
  std::vector<std::reference_wrapper<const Collections::Entry>> passthrough;
};

// Views borrow the collection's stable storage until its post-walk reduction finishes.
std::map<std::string, CollectedShardDirectory> GroupCollectedDirectories(
    const Collections::EntriesType& entries,
    const CollectionShardPolicy& policy) {
  const auto& matcher = *policy.matcher;
  std::map<std::string, CollectedShardDirectory> groups;
  for (const Collections::Entry& entry : entries) {
    const auto slash = entry.path.rfind('/');
    auto& group = groups[std::string(slash == std::string_view::npos ? "" : entry.path.substr(0, slash + 1))];
    const auto match = matcher.Decode(entry.name);
    const bool selected = match.has_value()
                          && (match->scheme == shard::Scheme::kCustom || policy.config.schemes.empty()
                              || absl::c_linear_search(policy.config.schemes, match->scheme));
    if (entry.metadata.type != vfs::FileType::kRegular || !selected) {
      group.passthrough.emplace_back(entry);
      continue;
    }
    group.by_name.try_emplace(entry.name, std::cref(entry));
    group.shards.push_back({
        .name = entry.name,
        .size = entry.metadata.size,
        .mode = entry.metadata.mode,
        .mtime = absl::ToUnixNanos(entry.metadata.mtime),
    });
  }
  return groups;
}

template<typename Feed>
int FeedCollectedShards(
    const Collections::EntriesType& entries,
    const CollectionShardPolicy& policy,
    const Feed& feed) {
  const auto& matcher = *policy.matcher;
  int errors = 0;
  for (const auto& [prefix, group] : GroupCollectedDirectories(entries, policy)) {
    for (const auto& set : shard::GroupShards(group.shards, matcher, policy.dedup)) {
      if (policy.dedup == shard::Dedup::kError) {
        errors += ReportShardDuplicateErrors(set, prefix);
      }
      Collections::Entry unit = group.by_name.at(ShardRepresentativePath(set)).get();
      unit.metadata.size = set.total_size;
      feed(unit, static_cast<std::int64_t>(set.members.size()));
    }
    for (const auto& entry : group.passthrough) {
      feed(entry.get(), std::nullopt);
    }
  }
  return errors;
}

// Both sinks consume the collected population, never a mixture of matches and collections.
// Each named collection is independent: an entry collected under two names contributes twice.
int FeedCollections(
    const Collections& collections,
    const CollectionRenderDefaults& defaults,
    const std::vector<SummarySpec>& summaries,
    const std::vector<std::optional<fields::Template>>& summary_templates,
    SummaryAccumulator& summary_cells,
    const std::vector<HistogramSpec>& histograms,
    std::vector<std::map<std::string, HistCell>>& histogram_cells,
    const CollectionShardPolicy& shards) {
  const auto feed = [&](const Collections::Entry& collected, std::optional<std::int64_t> shard_count) {
    const Visit visit = collected.AsVisit();
    const vfs::FileSystem& fs = visit.fs.has_value() ? *visit.fs : defaults.fs;
    const std::string link;  // {target} is not resolved for a collected entry
    const ContentSnapshot content;
    const fields::RenderContext key_ctx{
        .path = visit.path,
        .root = visit.root,
        .link_target = link,
        .metadata = visit.metadata,
        .depth = visit.depth,
        .fs = fs,
        .content = content,
        .tz = defaults.tz,
        .time_format = defaults.time_format,
        .zone_suffix = defaults.zone_suffix,
        .hash_algorithm = defaults.hash_algorithm,
        .hash_encoding = defaults.hash_encoding,
        .defines = defaults.defines,
        .shard_count = shard_count,
    };
    FeedSummaries(summaries, summary_templates, summary_cells, key_ctx, visit);
    FeedHistograms(histograms, histogram_cells, visit, fs, content);
  };
  int errors = 0;
  for (const std::string_view name : collections.Names()) {
    const auto& entries = collections.Entries(name);
    if (shards.config.enabled) {
      errors += FeedCollectedShards(entries, shards, feed);
    } else {
      for (const Collections::Entry& entry : entries) {
        feed(entry, std::nullopt);
      }
    }
  }
  return errors;
}

// The collection's post-walk step: refuse an INCOMPLETE collection, otherwise feed the reduction
// sinks from it. Returns 0 to carry on, or the exit code the driver must return.
//
// Overflow is a hard stop rather than a truncation because every sink downstream would otherwise
// report a plausible number computed over part of the walk, which is indistinguishable from a
// correct one - the same reason --max-results caps output without stopping the walk.
int FinishCollections(
    const Collections& collections,
    WalkErrorFn on_error,
    const std::vector<SummarySpec>& summaries,
    const std::vector<std::optional<fields::Template>>& summary_templates,
    SummaryAccumulator& summary_cells,
    const std::vector<HistogramSpec>& histograms,
    std::vector<std::map<std::string, HistCell>>& histogram_cells,
    const CollectionRenderDefaults& defaults,
    const CollectionShardPolicy& shards) {
  if (collections.Overflowed()) {
    const Collections::Budget budget = collections.CurrentBudget();
    on_error(
        "-collect",
        absl::ResourceExhaustedError(
            absl::StrCat(
                "the collection exceeded --buffer (",
                budget.rows != 0 ? absl::StrCat(budget.rows, " rows") : absl::StrCat(budget.bytes, " bytes"),
                "); raise --buffer or narrow the expression")));
    return 2;
  }
  if (collections.Active() && (!summaries.empty() || !histograms.empty())) {
    return FeedCollections(
        collections, defaults, summaries, summary_templates, summary_cells, histograms, histogram_cells, shards);
  }
  return 0;
}

}  // namespace

namespace {

enum class TreeCompareOutput { kStatus, kDiff };

enum class CompareIgnorePolicy { kRespective, kNone, kLeft, kRight, kUnion };

CompareIgnorePolicy ResolveCompareIgnorePolicy(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--compare-ignore=";
  CompareIgnorePolicy policy = CompareIgnorePolicy::kRespective;
  for (const std::string& global : globals) {
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    const std::string_view value = std::string_view(global).substr(kPrefix.size());
    policy = value == "none"    ? CompareIgnorePolicy::kNone
             : value == "left"  ? CompareIgnorePolicy::kLeft
             : value == "right" ? CompareIgnorePolicy::kRight
             : value == "union" ? CompareIgnorePolicy::kUnion
                                : CompareIgnorePolicy::kRespective;
  }
  return policy;
}

struct TreeCompareSelection {
  bool left_only = true;
  bool right_only = true;
  bool identical = false;
  bool different = true;
};

TreeCompareOutput ResolveTreeCompareOutput(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--compare=";
  TreeCompareOutput output = TreeCompareOutput::kStatus;
  for (const std::string& global : globals) {
    if (global.starts_with(kPrefix)) {
      output = global.substr(kPrefix.size()) == "diff" ? TreeCompareOutput::kDiff : TreeCompareOutput::kStatus;
    }
  }
  return output;
}

absl::StatusOr<TreeCompareSelection> ResolveTreeCompareSelection(const std::vector<std::string>& globals) {
  constexpr std::string_view kPrefix = "--compare-select=";
  TreeCompareSelection selection;
  for (const std::string& global : globals) {
    if (global == "--compare=summary") {
      selection = {.left_only = false, .right_only = false, .identical = false, .different = false};
      continue;
    }
    if (!global.starts_with(kPrefix)) {
      continue;
    }
    selection = {.left_only = false, .right_only = false, .identical = false, .different = false};
    const std::string_view value = std::string_view(global).substr(kPrefix.size());
    if (value.empty() || value == "none") {
      continue;
    }
    for (const std::string_view kind : absl::StrSplit(global.substr(kPrefix.size()), ',')) {
      if (kind == "all") {
        selection = {.left_only = true, .right_only = true, .identical = true, .different = true};
      } else if (kind == "left-only") {
        selection.left_only = true;
      } else if (kind == "right-only") {
        selection.right_only = true;
      } else if (kind == "identical") {
        selection.identical = true;
      } else if (kind == "different") {
        selection.different = true;
      } else {
        return absl::InvalidArgumentError(
            absl::StrCat(
                "unknown comparison result '", kind,
                "' (use left-only, right-only, identical, different, all, or none)"));
      }
    }
  }
  return selection;
}

absl::StatusOr<patch::Names> TreePatchNames(
    mbo::types::OptionalRef<const TreeCompareEntry> left,
    mbo::types::OptionalRef<const TreeCompareEntry> right,
    std::string_view relative_path,
    const patch::Paths& paths) {
  const auto logical = [relative_path](const TreeCompareEntry& entry) -> std::string_view {
    if (relative_path != ".") {
      return relative_path;
    }
    const std::string_view path = entry.path;
    const auto slash = path.find_last_of('/');
    return slash == std::string_view::npos ? path : path.substr(slash + 1);
  };
  patch::Names names;
  MBO_ASSIGN_OR_RETURN(names.left, paths.left.Map(logical(left ? *left : *right)));
  MBO_ASSIGN_OR_RETURN(names.right, paths.right.Map(logical(right ? *right : *left)));
  return names;
}

bool HasTreePatchContent(mbo::types::OptionalRef<const TreeCompareEntry> entry) {
  return entry && entry->metadata.type != vfs::FileType::kDirectory;
}

absl::StatusOr<std::string> ReadTreePatchContent(const TreeCompareEntry& entry) {
  if (entry.metadata.type == vfs::FileType::kSymlink) {
    return entry.fs->ReadLink(entry.path);
  }
  if (entry.metadata.type == vfs::FileType::kRegular) {
    return entry.fs->ReadContent(entry.path);
  }
  return absl::UnimplementedError("Git patches require regular files, symlinks, or directories");
}

std::string_view TreePatchMode(const TreeCompareEntry& entry) {
  if (entry.metadata.type == vfs::FileType::kSymlink) {
    return "120000";
  }
  return (entry.metadata.mode & 0111U) != 0 ? std::string_view("100755") : std::string_view("100644");
}

absl::StatusOr<ComparisonBytes> ReadTreePatchBytes(
    mbo::types::OptionalRef<const TreeCompareEntry> left,
    mbo::types::OptionalRef<const TreeCompareEntry> right) {
  ComparisonBytes bytes;
  if (HasTreePatchContent(left)) {
    MBO_ASSIGN_OR_RETURN(bytes.left, ReadTreePatchContent(*left));
  }
  if (HasTreePatchContent(right)) {
    MBO_ASSIGN_OR_RETURN(bytes.right, ReadTreePatchContent(*right));
  }
  return bytes;
}

absl::StatusOr<std::string> TreeEntryPatch(
    mbo::types::OptionalRef<const TreeCompareEntry> left,
    mbo::types::OptionalRef<const TreeCompareEntry> right,
    std::string_view relative_path,
    const mbo::diff::DiffOptions& options,
    const patch::Paths& paths,
    patch::Destinations& destinations,
    mbo::types::OptionalRef<const ComparisonBytes> prepared) {
  if (!HasTreePatchContent(left) && !HasTreePatchContent(right)) {
    return std::string();  // Git does not represent directory entries.
  }
  MBO_ASSIGN_OR_RETURN(const auto names, TreePatchNames(left, right, relative_path, paths));
  MBO_RETURN_IF_ERROR(destinations.Claim(names, left ? left->path : "", right ? right->path : ""));
  ComparisonBytes read_bytes;
  if (!prepared) {
    MBO_ASSIGN_OR_RETURN(read_bytes, ReadTreePatchBytes(left, right));
  }
  const ComparisonBytes& bytes = prepared ? *prepared : read_bytes;
  if (!HasTreePatchContent(left)) {
    return patch::AbsentSide(names, bytes.right, TreePatchMode(*right), false);
  }
  if (!HasTreePatchContent(right)) {
    return patch::AbsentSide(names, bytes.left, TreePatchMode(*left), true);
  }
  return patch::Update(
      names, {.content = bytes.left, .mode = TreePatchMode(*left)},
      {.content = bytes.right, .mode = TreePatchMode(*right)}, options);
}

using MatchedEntryFn = absl::FunctionRef<void(const Visit&)>;

absl::StatusOr<bool> ProbeEntryCaseSensitivity(const vfs::FileSystem& fs, const Visit& visit) {
  if (visit.metadata.type == vfs::FileType::kSymlink) {
    // A native path query can follow the link into another volume or fail on a dangling target.
    // Use its directory only after verifying that the directory belongs to the link's device.
    const auto parent = std::filesystem::path(visit.path).parent_path();
    const std::string parent_path = parent.empty() ? "." : parent.string();
    const auto metadata = fs.Stat(parent_path, true);
    if (metadata.ok() && metadata->type == vfs::FileType::kDirectory && metadata->dev == visit.metadata.dev) {
      return fs.IsCaseSensitive(parent_path);
    }
  }
  return fs.IsCaseSensitive(visit.path);
}

RunResult RunFindCore(
    const parser::Command& command,
    const std::vector<HistogramSpec>& histograms,
    absl::Span<const std::string> roots,
    const vfs::FileSystem& fs,
    EmitFn emit,
    WalkErrorFn on_error,
    std::optional<registry::Style> style,
    mbo::types::OptionalRef<const MatchedEntryFn> matched_entry,
    bool compare_listing,
    ExpressionFactory executor,
    mbo::types::OptionalRef<SummaryAccumulator> comparison_summaries = std::nullopt,
    std::size_t root_offset = 0);

constexpr std::array<std::string_view, 4> kComparisonCategories = {"left-only", "right-only", "different", "identical"};

struct TreeCompareCounts {
  std::map<std::string, std::array<SummaryRow, 4>> types;
  SummaryRow total{.key = "total"};

  void Add(
      std::size_t category,
      mbo::types::OptionalRef<const TreeCompareEntry> left,
      mbo::types::OptionalRef<const TreeCompareEntry> right) {
    const std::string_view left_type = left.has_value() ? TypeName(left->metadata.type) : "";
    const std::string_view right_type = right.has_value() ? TypeName(right->metadata.type) : "";
    const std::string type = left_type.empty() ? std::string(right_type)
                             : right_type.empty() || left_type == right_type
                                 ? std::string(left_type)
                                 : absl::StrCat(left_type, " -> ", right_type);
    const std::uint64_t size =
        (left.has_value() ? left->metadata.size : 0) + (right.has_value() ? right->metadata.size : 0);
    auto& row = types[type].at(category);
    row.key = kComparisonCategories.at(category);
    ++row.count;
    row.size += size;
    ++total.count;
    total.size += size;
  }
};

SummaryTables ComparisonContribution(const SummaryAccumulator& source, std::string_view path) {
  SummaryTables result(source.sinks);
  for (const auto& [root, entries] : source.partitions) {
    const auto found = entries.find(path == "." ? "" : path);
    if (found != entries.end()) {
      MergeSummaryTables(result, found->second);
    }
  }
  return result;
}

// A paired ordinary entry contributes one count and both sizes. When its grouping key changes
// (for example file type or hash), retain a single transition row rather than counting it twice.
// Extraction streams retain their own units, pairing matching keys by multiplicity.
SummaryTables PairSummaryContributions(const SummaryTables& left, const SummaryTables& right) {
  SummaryTables result = left;
  result.resize(std::max(left.size(), right.size()));
  for (std::size_t sink = 0; sink < right.size(); ++sink) {
    auto& cells = result.at(sink);
    const auto& other = right.at(sink);
    if (cells.size() == 1 && other.size() == 1 && cells.begin()->first != other.begin()->first) {
      const auto& [left_key, left_value] = *cells.begin();
      const auto& [right_key, right_value] = *other.begin();
      SummaryCells transition{
          {
              absl::StrCat(left_key, " -> ", right_key),
              {std::max(left_value.first, right_value.first), left_value.second + right_value.second},
          },
      };
      cells = std::move(transition);
      continue;
    }
    for (const auto& [key, value] : other) {
      auto& cell = cells[key];
      cell.first = std::max(cell.first, value.first);
      cell.second += value.second;
    }
  }
  return result;
}

// Ordinary side totals do not consume pair categories. Keep the per-entry path for
// category scopes and for reductions/effects outside the existing independent-filter audit.
bool CanAggregateComparisonTotals(
    const std::vector<std::string>& scopes,
    const std::vector<SummarySpec>& summaries,
    mbo::types::OptionalRef<const parser::Expr> expression) {
  return absl::c_none_of(
             scopes, [](std::string_view scope) { return absl::c_linear_search(kComparisonCategories, scope); })
         && absl::c_all_of(
             summaries,
             [](const SummarySpec& summary) {
               return summary.mode == SummaryMode::kOverall || summary.mode == SummaryMode::kType
                      || summary.mode == SummaryMode::kExt;
             })
         && (!expression || CanParallelMatch(*expression));
}

SummaryTables AggregatedComparisonColumn(
    std::string_view scope,
    const std::array<SummaryAccumulator, 2>& sides,
    std::size_t sinks) {
  if (scope == "left-total") {
    return CombinedSummaryTables(sides.at(0));
  }
  if (scope == "right-total") {
    return CombinedSummaryTables(sides.at(1));
  }
  return SummaryTables(sinks);
}

// Comparison pairs already arrive once in global path order. Both trees own these
// path bytes until after summary consumption; category labels have static storage.
struct ComparisonCategoryRecord {
  std::string_view path;
  std::string_view category;
};

std::vector<SummaryScopeColumn> ComparisonScopeColumns(
    const std::vector<std::string>& scopes,
    const std::array<SummaryAccumulator, 2>& sides,
    absl::Span<const ComparisonCategoryRecord> categories,
    std::size_t sinks) {
  const bool aggregated = !sides.at(0).per_entry && !sides.at(1).per_entry;
  std::vector<SummaryScopeColumn> columns;
  for (const auto& scope : scopes) {
    if (scope != "all" && scope != "root") {
      columns.push_back({
          .scope = scope,
          .tables = aggregated ? AggregatedComparisonColumn(scope, sides, sinks) : SummaryTables(sinks),
      });
    }
  }
  if (aggregated) {
    return columns;
  }
  for (const auto& [path, category] : categories) {
    const auto left = ComparisonContribution(sides.at(0), path);
    const auto right = ComparisonContribution(sides.at(1), path);
    for (auto& column : columns) {
      if (column.scope == "left-total") {
        MergeSummaryTables(column.tables, left);
      } else if (column.scope == "right-total") {
        MergeSummaryTables(column.tables, right);
      } else if (column.scope == category) {
        MergeSummaryTables(column.tables, PairSummaryContributions(left, right));
      }
    }
  }
  return columns;
}

void EmitTreeCompareSummary(
    const parser::Command& command,
    const TreeCompareCounts& counts,
    std::optional<registry::Style> style,
    EmitFn emit,
    const std::vector<std::string>& export_scopes) {
  const auto& globals = command.globals;
  const auto precision = ResolveSummaryPrecision(globals);
  const auto output_format = ResolveFormat(globals);
  const auto human = ResolveHuman(globals, style);
  const render::SummaryExport exporter(export_scopes);
  for (const auto& summary : ResolveSummaries(globals, true)) {
    if (summary.mode != SummaryMode::kCompare) {
      continue;
    }
    SummaryTable table(
        {
            format::Align::kLeft,
            format::Align::kLeft,
            format::Align::kRight,
            format::Align::kRight,
            format::Align::kRight,
            format::Align::kRight,
        },
        {"Type", "Status", "Results", "% results", "Combined size", "% size"}, output_format,
        !HasGlobal(globals, "--no-header"));
    const auto add_row = [&](std::string_view type, const SummaryRow& row, bool is_total) {
      if (IsDelimitedSummary(output_format)) {
        emit(exporter.Row(
            {
                .request = summary.request_index,
                .summary = SummaryGrouping(summary.mode),
                .scope = "compare",
                .left_root = command.roots.at(0),
                .right_root = command.roots.at(1),
                .type = type,
                .group = row.key,
                .is_total = is_total,
                .metrics = ExportMetrics(row, counts.total, true),
            },
            output_format, precision));
      } else if (output_format == render::Format::kJsonl) {
        emit(
            absl::StrCat(
                "{", SummaryIdentityJson(summary), R"(,"scope":"compare","left_root":)",
                render::JsonValue(command.roots.at(0)), ",\"right_root\":", render::JsonValue(command.roots.at(1)),
                ",\"type\":", render::JsonValue(type), ",\"group\":", render::JsonValue(row.key), ",",
                SummaryJson(row, counts.total, precision), SummaryTotalJson(is_total), "}\n"));
      } else {
        auto values = SummaryColumns(row, counts.total, human, precision);
        std::vector<std::string> cells;
        cells.reserve(2 + values.size());
        cells.emplace_back(type);
        cells.push_back(row.key);
        cells.insert(cells.end(), std::make_move_iterator(values.begin()), std::make_move_iterator(values.end()));
        table.AddRow(std::move(cells));
      }
    };
    for (const auto& [type, rows] : counts.types) {
      for (std::size_t i = 0; i < rows.size(); ++i) {
        SummaryRow row = rows.at(i);
        row.key = kComparisonCategories.at(i);
        add_row(type, row, false);
      }
    }
    add_row("all", counts.total, true);
    if (!IsMachineSummary(output_format)) {
      EmitSummaryHeading(summary.mode, globals, emit);
      emit(table.Render());
      emit(
          output_format == render::Format::kMarkdown
              ? "- Results count pairs once.\n- Combined size includes both sides.\n- Directory equality is "
                "entry-only.\n"
              : "Results count pairs once; combined size includes both sides. Directory equality is entry-only.\n\n");
    }
  }
}

// NOLINTNEXTLINE(readability-function-cognitive-complexity): cohesive two-tree merge dispatch
RunResult RunTreeCompare(
    const parser::Command& command,
    const std::vector<HistogramSpec>& histograms,
    const vfs::FileSystem& fs,
    EmitFn emit,
    WalkErrorFn on_error,
    std::optional<registry::Style> style,
    std::size_t table_width,
    ExpressionFactory executor) {
  if (command.roots.size() != 2) {
    on_error("--compare", absl::InvalidArgumentError("requires exactly two roots"));
    return RunResult{.errors = 2};
  }
  const auto diff_paths = patch::Paths::Resolve(command.globals);
  if (!diff_paths.ok()) {
    on_error("diff paths", diff_paths.status());
    return RunResult{.errors = 2};
  }
  patch::Destinations diff_destinations;
  const TreeCompareOutput output = ResolveTreeCompareOutput(command.globals);
  const render::Renderer status_renderer(render::Format::kPlain, ResolvePathEncoding(command.globals));
  const absl::StatusOr<TreeCompareSelection> selection_result = ResolveTreeCompareSelection(command.globals);
  if (!selection_result.ok()) {
    on_error("--compare-select", selection_result.status());
    return RunResult{.errors = 2};
  }
  const TreeCompareSelection selection = *selection_result;
  const auto output_format = ResolveFormat(command.globals);
  const bool emits_entries = selection.left_only || selection.right_only || selection.different || selection.identical;
  if (emits_entries && output_format != render::Format::kPlain
      && (output != TreeCompareOutput::kStatus || output_format != render::Format::kJsonl)) {
    on_error(
        "--format", absl::InvalidArgumentError(
                        "comparison status output requires --format=plain or jsonl; patches require plain; "
                        "use --compare-select=none to format only summaries"));
    return RunResult{.errors = 2};
  }
  if (output == TreeCompareOutput::kDiff && selection.identical) {
    on_error("--compare-select", absl::InvalidArgumentError("identical entries have no patch representation"));
    return RunResult{.errors = 2};
  }
  mbo::diff::DiffOptions diff_options;
  diff_options.output_format = mbo::diff::DiffOptions::OutputFormat::kUnified;
  diff_options.time_format = "";
  for (const std::string& global : command.globals) {
    constexpr std::string_view kAlgorithm = "--diff-algorithm=";
    constexpr std::string_view kContext = "--diff-context=";
    if (global.starts_with(kAlgorithm)) {
      const std::string_view value = std::string_view(global).substr(kAlgorithm.size());
      const std::optional<mbo::diff::DiffOptions::Algorithm> algorithm =
          mbo::diff::DiffOptions::ParseAlgorithmFlag(value);
      if (!algorithm.has_value()) {
        on_error("--diff-algorithm", absl::InvalidArgumentError(absl::StrCat("unknown diff algorithm '", value, "'")));
        return RunResult{.errors = 2};
      }
      diff_options.algorithm = *algorithm;
    } else if (global.starts_with(kContext)) {
      const std::string_view value = std::string_view(global).substr(kContext.size());
      if (!absl::SimpleAtoi(value, &diff_options.context_size)) {
        on_error("--diff-context", absl::InvalidArgumentError(absl::StrCat("invalid context size '", value, "'")));
        return RunResult{.errors = 2};
      }
    }
  }

  const auto scopes_result = ResolveSummaryScopes(command.globals, true);
  if (!scopes_result.ok()) {
    on_error("--summary-scope", scopes_result.status());
    return RunResult{.errors = 2};
  }
  std::array<SummaryAccumulator, 2> side_summaries;
  std::vector<ComparisonCategoryRecord> categories;
  std::array<ComparisonEntries, 2> entries;
  std::mutex callback_mutex;
  std::set<std::string> reported_errors;
  const auto run_side = [&](std::size_t side) {
    const auto collect_callback = [&](const Visit& visit) {
      const std::string_view relative = RelativeTo(visit.path, visit.root);
      entries.at(side).Add(
          relative.empty() ? "." : relative,
          TreeCompareEntry{
              .path = visit.path,
              .metadata =
                  {
                      .type = visit.metadata.type,
                      .source = visit.metadata.source,
                      .size = visit.metadata.size,
                      .mode = visit.metadata.mode,
                  },
              .fs = visit.fs_owner ? visit.fs : mbo::types::OptionalRef<const vfs::FileSystem>(fs),
              .fs_owner = visit.fs_owner,
          });
    };
    const auto emit_callback = [&](std::string_view text) {
      const std::scoped_lock lock(callback_mutex);
      emit(text);
    };
    const auto error_callback = [&](std::string_view path, absl::Status status) {
      const std::scoped_lock lock(callback_mutex);
      if (reported_errors.emplace(absl::StrCat(path, "\n", status.ToString())).second) {
        on_error(path, std::move(status));
      }
    };
    const MatchedEntryFn collect = collect_callback;
    const EmitFn synchronized_emit = emit_callback;
    const WalkErrorFn synchronized_error = error_callback;
    return RunFindCore(
        command, histograms, absl::MakeConstSpan(command.roots).subspan(side, 1), fs, synchronized_emit,
        synchronized_error, style, collect, /*compare_listing=*/true, executor, side_summaries.at(side), side);
  };
  // Each walk validates its options. Keep both diagnostics even if the first walk fails.
  const auto jobs = ResolveJobs(command.globals, style).value_or(1);
  const auto [left_run_result, right_result] = [&] {
    if (jobs == 1) {
      return std::pair{run_side(0), run_side(1)};
    }
    auto left = std::async(std::launch::async, run_side, 0);
    const auto right = run_side(1);
    return std::pair{left.get(), right};
  }();
  if (left_run_result.errors != 0 || right_result.errors != 0) {
    return RunResult{.errors = std::max(left_run_result.errors, right_result.errors)};
  }

  const bool retain_categories = side_summaries.at(0).per_entry || side_summaries.at(1).per_entry;
  const auto record_category = [&](std::string_view path, std::string_view category) {
    if (retain_categories) {
      categories.push_back({.path = path, .category = category});
    }
  };
  bool different = false;
  TreeCompareCounts counts;
  const auto emit_status = [&](std::string_view status, std::string_view relative_path) {
    if (output_format == render::Format::kJsonl) {
      emit(
          absl::StrCat(
              R"({"record":"comparison","status":)", render::JsonValue(status), R"(,"path":)",
              render::JsonValue(relative_path), R"(,"left_root":)", render::JsonValue(command.roots.at(0)),
              R"(,"right_root":)", render::JsonValue(command.roots.at(1)), "}\n"));
    } else {
      emit(absl::StrCat(status, "\t", status_renderer.Record(relative_path)));
    }
  };
  ParallelCompare comparisons(jobs, output == TreeCompareOutput::kDiff && selection.different);
  const auto selected = std::array{selection.left_only, selection.right_only, selection.different, selection.identical};
  const auto& left_entries = entries[0].Ordered();
  const auto& right_entries = entries[1].Ordered();
  if (retain_categories) {
    categories.reserve(std::max(left_entries.size(), right_entries.size()));
  }
  auto left = left_entries.begin();
  auto right = right_entries.begin();
  while (left != left_entries.end() || right != right_entries.end()) {
    std::vector<ComparisonPair> inputs;
    inputs.reserve(ParallelCompare::kBatchSize);
    while (inputs.size() < ParallelCompare::kBatchSize
           && (left != left_entries.end() || right != right_entries.end())) {
      if (right == right_entries.end() || (left != left_entries.end() && left->first < right->first)) {
        inputs.push_back({.path = left->first, .left = entries[0].Get(left->second)});
        ++left;
      } else if (left == left_entries.end() || right->first < left->first) {
        inputs.push_back({.path = right->first, .right = entries[1].Get(right->second)});
        ++right;
      } else {
        inputs.push_back(
            {.path = left->first, .left = entries[0].Get(left->second), .right = entries[1].Get(right->second)});
        ++left;
        ++right;
      }
    }
    const auto& results = comparisons.Compare(std::move(inputs));
    for (std::size_t index = 0; index < results.size(); ++index) {
      const auto& pair = comparisons.Inputs().at(index);
      const auto& result = results.at(index);
      if (!result.ok()) {
        on_error(pair.path, result.status());
        return RunResult{.errors = 1};
      }
      const std::size_t category = !pair.left ? 1 : !pair.right ? 0 : result->same ? 3 : 2;
      const auto category_name = kComparisonCategories.at(category);
      counts.Add(category, pair.left, pair.right);
      record_category(pair.path, category_name);
      different |= category != 3;
      if (!selected.at(category)) {
        continue;
      }
      if (output == TreeCompareOutput::kStatus) {
        emit_status(category_name, pair.path);
      } else {
        const auto patch = TreeEntryPatch(
            pair.left, pair.right, pair.path, diff_options, *diff_paths, diff_destinations,
            result->bytes ? mbo::types::OptionalRef<const ComparisonBytes>{*result->bytes}
                          : mbo::types::OptionalRef<const ComparisonBytes>{});
        if (!patch.ok()) {
          on_error(pair.path, patch.status());
          return RunResult{.errors = 1};
        }
        emit(*patch);
      }
    }
  }
  auto summaries = ResolveSummaries(command.globals, true);
  const bool has_summaries = !summaries.empty();
  std::erase_if(summaries, [](const SummarySpec& spec) { return spec.mode == SummaryMode::kCompare; });
  std::vector<std::string> export_scopes;
  if (!summaries.empty()) {
    export_scopes.reserve(scopes_result->size());
    for (const auto& selected_scope : *scopes_result) {
      if (selected_scope != "all" && selected_scope != "root") {
        export_scopes.push_back(selected_scope);
      }
    }
  }
  if (has_summaries && IsDelimitedSummary(ResolveFormat(command.globals))
      && !HasGlobal(command.globals, "--no-header")) {
    emit(render::SummaryExport(export_scopes).Header(ResolveFormat(command.globals)));
  }
  EmitTreeCompareSummary(command, counts, style, emit, export_scopes);
  if (summaries.empty()) {
    return RunResult{.errors = 0, .any_match = different};
  }
  const auto format = ResolveFormat(command.globals);
  const auto human = ResolveHuman(command.globals, style);
  const auto columns = ComparisonScopeColumns(*scopes_result, side_summaries, categories, summaries.size());
  std::vector<std::string> column_scopes;
  column_scopes.reserve(columns.size());
  for (const auto& column : columns) {
    column_scopes.push_back(column.scope);
  }
  bool emitted_columns = false;
  for (const auto& scope : *scopes_result) {
    if (scope == "all") {
      auto combined = CombinedSummaryTables(side_summaries.at(0));
      MergeSummaryTables(combined, CombinedSummaryTables(side_summaries.at(1)));
      EmitScopedSummaries(command.globals, summaries, combined, format, human, scope, "", emit, export_scopes);
    } else if (scope == "root") {
      for (std::size_t side = 0; side < side_summaries.size(); ++side) {
        EmitScopedSummaries(
            command.globals, summaries, CombinedSummaryTables(side_summaries.at(side)), format, human, scope,
            command.roots.at(side), emit, export_scopes);
      }
    } else if (!emitted_columns) {
      emitted_columns = true;
      EmitComparisonScopeSummary(
          command, absl::StrJoin(column_scopes, ","), summaries, columns, style, emit, table_width);
    }
  }
  return RunResult{.errors = 0, .any_match = different};
}

}  // namespace

namespace {

struct TypeOptions {
  std::vector<language::CatalogEdit> edits;
  std::vector<language::TypeRule> rules;
  bool list = false;
};

absl::StatusOr<TypeOptions> ResolveTypeOptions(absl::Span<const std::string> globals) {
  TypeOptions result;
  using enum cli::GlobalFlag::TypeEffect;
  for (const std::string_view argument : globals) {
    const auto flag = cli::LookupGlobalArgument(argument);
    if (!flag || flag->type_effect == kNone) {
      continue;
    }
    if (flag->type_effect == kList) {
      result.list = true;
      continue;
    }
    const auto equal = argument.find('=');
    if (equal == std::string_view::npos || equal + 1 == argument.size()) {
      return absl::InvalidArgumentError(absl::StrCat(flag->name, " requires a value"));
    }
    const std::string value(argument.substr(equal + 1));
    switch (flag->type_effect) {
      case kInclude:
      case kExclude: result.rules.push_back({.include = flag->type_effect == kInclude, .value = value}); break;
      case kAdd: result.edits.push_back({.kind = language::CatalogEdit::Kind::kAdd, .value = value}); break;
      case kClear: result.edits.push_back({.kind = language::CatalogEdit::Kind::kClear, .value = value}); break;
      case kNone:
      case kList: break;
    }
  }
  return result;
}

struct RunExecutions {
  std::optional<ExpressionExecution> serial;
  std::optional<ExpressionExecution> parallel;
  std::optional<ExpressionExecution> output;
  bool parallel_reuses_serial = false;

  mbo::types::OptionalRef<const ExpressionExecution> Parallel() const {
    const auto& execution = parallel_reuses_serial ? serial : parallel;
    return execution ? mbo::types::OptionalRef<const ExpressionExecution>{*execution}
                     : mbo::types::OptionalRef<const ExpressionExecution>{};
  }
};

absl::StatusOr<RunExecutions> PrepareRunExecutions(
    mbo::types::OptionalRef<const parser::Expr> serial,
    mbo::types::OptionalRef<const parser::Expr> parallel,
    mbo::types::OptionalRef<const parser::Expr> output,
    ExpressionFactory executor) {
  const auto prepare = [executor](mbo::types::OptionalRef<const parser::Expr> expression)
      -> absl::StatusOr<std::optional<ExpressionExecution>> {
    if (!expression || executor == nullptr) {
      return std::nullopt;
    }
    MBO_ASSIGN_OR_RETURN(auto execution, executor(*expression));
    return std::optional(std::move(execution));
  };
  const bool reuse = serial && parallel && ExprIdentity{*serial} == ExprIdentity{*parallel};
  MBO_ASSIGN_OR_RETURN(auto serial_execution, prepare(serial));
  MBO_ASSIGN_OR_RETURN(
      auto parallel_execution, prepare(reuse ? mbo::types::OptionalRef<const parser::Expr>{} : parallel));
  MBO_ASSIGN_OR_RETURN(auto output_execution, prepare(output));
  return RunExecutions{
      .serial = std::move(serial_execution),
      .parallel = std::move(parallel_execution),
      .output = std::move(output_execution),
      .parallel_reuses_serial = reuse,
  };
}

// Cohesive run dispatch; the visitor and post-walk sinks intentionally share this state.
// NOLINTNEXTLINE(readability-function-cognitive-complexity,readability-function-size,hicpp-function-size,google-readability-function-size)
RunResult RunFindCore(
    const parser::Command& command,
    const std::vector<HistogramSpec>& histograms,
    absl::Span<const std::string> roots,
    const vfs::FileSystem& fs,
    EmitFn emit,
    WalkErrorFn on_error,
    std::optional<registry::Style> style,
    mbo::types::OptionalRef<const MatchedEntryFn> matched_entry,
    bool compare_listing,
    ExpressionFactory executor,
    mbo::types::OptionalRef<SummaryAccumulator> comparison_summaries,
    std::size_t root_offset) {
  bool any_match = false;
  std::vector<std::string> mime_vocabulary_files;
  mime::ConflictPolicy mime_conflicts = mime::ConflictPolicy::kError;
  std::vector<std::string> language_db_files;
  language::ConflictPolicy language_conflicts = language::ConflictPolicy::kError;
  for (const std::string& global : command.globals) {
    constexpr std::string_view kVocabulary = "--mime-vocabulary=";
    constexpr std::string_view kConflicts = "--mime-conflicts=";
    constexpr std::string_view kLanguageDbPrefix = "--lang-db=";
    constexpr std::string_view kLanguageConflicts = "--lang-conflicts=";
    if (global.starts_with(kVocabulary)) {
      mime_vocabulary_files.emplace_back(std::string_view(global).substr(kVocabulary.size()));
    } else if (global.starts_with(kConflicts)) {
      const std::string_view value = std::string_view(global).substr(kConflicts.size());
      if (value == "first") {
        mime_conflicts = mime::ConflictPolicy::kFirst;
      }
      if (value == "last") {
        mime_conflicts = mime::ConflictPolicy::kLast;
      }
      if (value == "error") {
        mime_conflicts = mime::ConflictPolicy::kError;
      }
    } else if (global.starts_with(kLanguageDbPrefix)) {
      language_db_files.emplace_back(std::string_view(global).substr(kLanguageDbPrefix.size()));
    } else if (global.starts_with(kLanguageConflicts)) {
      const std::string_view value = std::string_view(global).substr(kLanguageConflicts.size());
      if (value == "first") {
        language_conflicts = language::ConflictPolicy::kFirst;
      }
      if (value == "last") {
        language_conflicts = language::ConflictPolicy::kLast;
      }
      if (value == "error") {
        language_conflicts = language::ConflictPolicy::kError;
      }
    }
  }
  if (const absl::Status status = mime::Configure(mime_vocabulary_files, mime_conflicts); !status.ok()) {
    on_error("--mime-vocabulary", status);
    return RunResult{.errors = 2};
  }
  auto type_options = ResolveTypeOptions(command.globals);
  if (!type_options.ok()) {
    on_error("--file-type", type_options.status());
    return RunResult{.errors = 2};
  }
  if (const absl::Status status = language::Configure(language_db_files, language_conflicts, type_options->edits);
      !status.ok()) {
    on_error("--lang-db", status);
    return RunResult{.errors = 2};
  }
  const auto type_filter = language::TypeFilter::Compile(type_options->rules);
  if (!type_filter.ok()) {
    on_error("--file-type", type_filter.status());
    return RunResult{.errors = 2};
  }
  if (type_options->list) {
    emit(language::ActiveCatalog().Listing());
    return RunResult{.any_match = true};
  }
  const mbo::types::OptionalRef<const parser::Expr> expression = parser::AsConstOptionalExpr(command.expression);
  if (command.rg && expression.has_value() && !IsRgFilterExpression(*expression)) {
    on_error("--rg", absl::InvalidArgumentError("--xff accepts file filters in rg mode, not actions"));
    return RunResult{.errors = 2};
  }
  const bool has_action = expression.has_value() && ContainsAction(*expression);
  // --implicit-print=yes|no overrides find's default-print rule (otherwise !has_action).
  const bool implicit_print = ResolveImplicitPrint(command.globals).value_or(!has_action && !compare_listing);
  const auto requested_safety = config::ResolveSafety(command.globals, command.safety_flags_expanded);
  if ((!requested_safety.temp_root.empty() || !requested_safety.output_root.empty())
      && !fs.SupportsDirectoryPolicies()) {
    on_error("safety", absl::PermissionDeniedError("filesystem does not support directory policies"));
    return RunResult{.errors = 2};
  }
  auto prepared_safety = requested_safety.PrepareDirectories();
  if (!prepared_safety.ok()) {
    on_error("safety", prepared_safety.status());
    return RunResult{.errors = 2};
  }
  const config::SafetyPolicy safety = *std::move(prepared_safety);
  if (expression.has_value()) {
    if (const auto blocked = BlockedAction(*expression, safety); blocked.has_value()) {
      on_error("safety", absl::PermissionDeniedError(*blocked));
      return RunResult{.errors = 2};
    }
  }
  if (ReadPackTarget(command.globals).has_value() && safety.Blocks(config::Capability::kArchiveWriting)) {
    on_error("--pack", absl::PermissionDeniedError("blocked writing"));
    return RunResult{.errors = 2};
  }

  // A NAME bound twice by -capture or -collect is a usage error before the walk (see
  // ReportDuplicateBindingName for why each one fails closed).
  if (expression.has_value() && ReportDuplicateBindingName(*expression, on_error)) {
    return RunResult{.errors = 2};  // do not traverse
  }
  WalkOptions options;
  options.symlinks = ResolveSymlinkMode(command.globals);
  options.sort = ResolveSort(command.globals, style);
  const absl::StatusOr<std::size_t> workers = ResolveJobs(command.globals, style);
  if (!workers.ok()) {
    on_error("--jobs", workers.status());
    return RunResult{.errors = 2};
  }
  options.workers = *workers;
  const render::Format format = ResolveFormat(command.globals);
  const render::PathEncoding path_encoding = ResolvePathEncoding(command.globals);
  // --color=auto|always|never: colorize the plain listing by file type. auto (the
  // default) colors only a real terminal with NO_COLOR unset; a pipe (or a test's
  // captured stdout) is not a tty, so it stays plain unless --color=always forces it.
  const bool colorize =
      format == render::Format::kPlain
      && color::Enabled(color::ResolveWhen(command.globals), ::isatty(STDOUT_FILENO) != 0, env::Has("NO_COLOR"));
  // Colouring can classify every visited regular file. Pin the configured immutable snapshot once
  // so that hot-path lookups neither take the registry mutex nor observe a later embedder/test run's
  // reconfiguration. Runs that do not emit colour retain the language database's lazy loading.
  const std::optional<language::LanguageSnapshot> language_snapshot =
      colorize ? std::optional(language::ActiveSnapshot()) : std::nullopt;
  // --color-scheme: the palette every colourised surface uses, resolved ONCE because colour is a
  // whole-run choice. The default (`auto`, i.e. ls OR xff) takes the terminal's own theme when there
  // is one - $LS_COLORS, or $LSCOLORS where only BSD's variable is set, which is the macOS case - and
  // xff's built-in scheme when there is not; see color::Scheme.
  const color::Palette palette = color::PaletteFor(
      color::ResolveScheme(command.globals), env::Get("LS_COLORS").value_or(""), env::Get("LSCOLORS").value_or(""));
  const std::optional<std::string> tmpl = ResolveTemplate(command.globals);
  // A -capture whose {capture.NAME} is never referenced ran a subprocess for
  // nothing (use -exec for pure side effects); flag it before traversing.
  if (expression.has_value()) {
    if (const std::optional<std::string> unused = UnusedCaptureName(
            *expression, tmpl, AllSummaryTemplates(command.globals), ResolveColumns(command.globals),
            HasGlobal(command.globals, "--exec-fields"));
        unused.has_value()) {
      on_error(
          "-capture", absl::FailedPreconditionError(
                          absl::StrCat("-capture '", *unused, "' is never referenced as {capture.", *unused, "}")));
      return RunResult{.errors = 2};  // do not traverse
    }
  }
  // Precompile the --template once; rendering each match then skips re-scanning.
  const std::optional<fields::Template> compiled_tmpl =
      tmpl.has_value() ? std::optional<fields::Template>(fields::Template::Compile(*tmpl)) : std::nullopt;
  // --columns=FIELD,... : the tabular column set (--format=csv/tsv/aligned/markdown). Validate
  // before the walk -- an unknown column, a non-tabular format, or a suppressed default listing
  // (an action / --implicit-print=no) is a usage error, not a silently-empty or moot table.
  // aligned/markdown are `buffered` (the whole table renders after the walk, once every column
  // width is known); csv/tsv stream a row at a time. All four support --columns + a header.
  const std::vector<std::string> columns = ResolveColumns(command.globals);
  // (i): an m// extraction yields a value stream, valid ONLY as a --summary key. In any per-entry
  // scalar render context -- an -exec/-printf/-grep command or format arg, --template, or a
  // --columns field -- a stream has no single value, so reject it up front (exit 2) rather than
  // silently newline-joining it. --summary handles the extraction key separately (kTemplate).
  {
    std::optional<std::string> extraction;
    if (expression.has_value()) {
      extraction = FindScalarExtraction(*expression, HasGlobal(command.globals, "--exec-fields"));
    }
    if (!extraction.has_value() && tmpl.has_value() && fields::Template::Compile(*tmpl).HasUnreducedExtraction()) {
      extraction = *tmpl;
    }
    for (const std::string& col : columns) {
      if (extraction.has_value()) {
        break;
      }
      if (fields::Template::Compile(absl::StrCat("{", col, "}")).HasUnreducedExtraction()) {
        extraction = col;
      }
    }
    if (extraction.has_value()) {
      on_error(
          "field template", absl::InvalidArgumentError(
                                absl::StrCat(
                                    "an m// extraction ('", *extraction,
                                    "') is only valid as a --summary key, not in a per-entry render context")));
      return RunResult{.errors = 2};
    }
  }
  const bool buffered = format == render::Format::kAligned || format == render::Format::kMarkdown;
  const bool is_tree = format == render::Format::kTree;
  const bool tabular = format == render::Format::kCsv || format == render::Format::kTsv || buffered;
  const bool tabular_summary = tabular && !ResolveSummaries(command.globals, compare_listing).empty();
  const bool tabular_reduction = tabular_summary || (buffered && !histograms.empty());
  if (tabular_reduction && !columns.empty()) {
    on_error(
        "--columns",
        absl::FailedPreconditionError(
            "summary and histogram tables have fixed columns; --columns selects fields for the default listing"));
    return RunResult{.errors = 2};
  }
  if ((tabular || is_tree || !columns.empty()) && !implicit_print && !tabular_reduction) {
    on_error(
        "--format", absl::FailedPreconditionError(
                        "tabular/tree output (--format=csv/tsv/aligned/markdown/tree) and --columns format the "
                        "default listing; an action like -ls / -printf / -exec produces its own output -- drop "
                        "the action, or drop --format / --columns"));
    return RunResult{.errors = 2};
  }
  if (!columns.empty() && !tabular) {
    on_error(
        "--columns",
        absl::FailedPreconditionError("--columns needs a tabular --format (csv, tsv, aligned, or markdown)"));
    return RunResult{.errors = 2};
  }
  for (const std::string& col : columns) {
    if (col.empty() || !fields::IsKnownField(col)) {
      on_error("--columns", absl::InvalidArgumentError(absl::StrCat("unknown column '", col, "'")));
      return RunResult{.errors = 2};
    }
  }
  // Precompile one field Template per column ({col}); each match renders them into a row.
  std::vector<fields::Template> column_templates;
  column_templates.reserve(columns.size());
  for (const std::string& col : columns) {
    column_templates.push_back(fields::Template::Compile(absl::StrCat("{", col, "}")));
  }
  const bool exec_fields = HasGlobal(command.globals, "--exec-fields");  // route -exec through the vocabulary
  const std::map<std::string, std::string> defines = ResolveDefines(command.globals);  // {def.NAME} values
  // --exclude=GLOB / --include=GLOB: a run-level gitignore-style filter. An ignored
  // entry is dropped before evaluation (a matched directory is pruned, not descended);
  // --include re-includes. Empty when neither flag is present (zero overhead).
  const ignore::PatternList ignore_patterns = BuildIgnorePatterns(command.globals);
  if (expression.has_value()) {
    const DepthOptions depth = ResolveDepthOptions(*expression);
    options.min_depth = depth.min_depth.value_or(options.min_depth);
    options.max_depth = depth.max_depth.value_or(options.max_depth);
    options.post_order = options.post_order || depth.post_order;
    options.single_filesystem = options.single_filesystem || depth.single_filesystem;
    options.ignore_readdir_race = depth.ignore_readdir_race.value_or(options.ignore_readdir_race);
  }
  // A malformed -size / -blocks value (unknown unit, an over-64-bit unit like Z/Y,
  // or a non-numeric count) is a usage error refused before the walk -- find rejects
  // bad -size at parse time too, rather than silently matching nothing.
  if (expression.has_value()) {
    if (const absl::Status size_status = ValidateSizeArgs(*expression); !size_status.ok()) {
      on_error("-size/-blocks", size_status);
      return RunResult{.errors = 2};  // do not traverse
    }
  }
  // --time-format=NAME: default spec for a time field with no {:qualifier}.
  const std::string time_format = ResolveTimeFormat(command.globals);
  const datetime::ZoneSuffix zone_suffix = ResolveZoneSuffix(command.globals);
  // --block-size=SIZE: bytes per -size block (a bare value / the 'b' suffix); find's
  // historical default is 512. A malformed SIZE is a usage error, refused here.
  const absl::StatusOr<std::uint64_t> block_size_result = ResolveBlockSize(command.globals);
  if (!block_size_result.ok()) {
    on_error("--block-size", block_size_result.status());
    return RunResult{.errors = 2};  // do not traverse
  }
  const std::uint64_t block_size = *block_size_result;
  // --sort=score ranks the listing by the -fuzzy score, so it needs a score to rank by and a
  // listing to reorder. Both are usage errors before the walk rather than a silent no-op: ordering
  // by a value nothing produced is a mistake, not an empty ordering.
  const bool rank_by_score = ResolveRankByScore(command.globals);
  if (!ResultShapingIsValid(expression, rank_by_score, is_tree, buffered, on_error)) {
    return RunResult{.errors = 2};  // do not traverse; the helper reported which rule failed
  }

  // --regextype=RE2|EXACT|PCRE2: the grammar is resolved by the parser and pre-compiled into each
  // matcher; here we only validate the selector for the whole run. PCRE2 when not built into this
  // binary, MATCH (reserved), and unknown values are usage errors, refused before the walk.
  if (const absl::Status regextype = ValidateRegextype(command.globals); !regextype.ok()) {
    on_error("--regextype", regextype);
    return RunResult{.errors = 2};  // do not traverse
  }
  // --count / -c: -grep emits a per-file matching-line count instead of the lines.
  GrepOptions grep_options = ResolveGrepOptions(command.globals, command.rg.has_value(), ::isatty(STDOUT_FILENO) != 0);
  const bool rg_auto_filename =
      command.rg && std::ranges::none_of(command.globals, [](std::string_view argument) {
        const auto flag = cli::LookupGlobalArgument(argument);
        using enum cli::GlobalFlag::GrepEffect;
        return flag.has_value() && (flag->grep_effect == kFilename || flag->grep_effect == kNoFilename);
      });
  if (command.rg) {
    grep_options.max_columns = command.rg->max_columns;
    grep_options.heading = command.rg->heading.value_or(grep_options.heading) && format != render::Format::kJsonl;
    grep_options.column = command.rg->column;
    grep_options.color = colorize;
  }
  const bool grep_suppresses_template = grep_options.output != GrepOptions::Output::kLines;
  // --context / --context-before / --context-after (grep -C/-B/-A): -grep context lines. Validated
  // here so a bad value is a usage error (exit 2) before the walk.
  const absl::StatusOr<GrepContext> grep_context_result = ResolveGrepContext(command.globals);
  if (!grep_context_result.ok()) {
    on_error("--context", grep_context_result.status());
    return RunResult{.errors = 2};
  }
  const GrepContext grep_context = *grep_context_result;
  const std::size_t grep_before = grep_context.before;
  const std::size_t grep_after = grep_context.after;
  // --diff-algorithm=naive|direct|myers: the engine -diff uses (mbo::diff). Last occurrence
  // wins; empty -> myers (the default). Validated here so a bad value is a usage error (exit 2)
  // before the walk rather than a silent fallback.
  std::string diff_algorithm;
  for (const std::string& global : command.globals) {
    constexpr std::string_view kDiffAlgo = "--diff-algorithm=";
    if (global.starts_with(kDiffAlgo)) {
      diff_algorithm = global.substr(kDiffAlgo.size());
    }
  }
  if (!diff_algorithm.empty() && !mbo::diff::DiffOptions::ParseAlgorithmFlag(diff_algorithm).has_value()) {
    on_error(
        "--diff-algorithm",
        absl::InvalidArgumentError(
            absl::StrCat("unknown diff algorithm '", diff_algorithm, "' (use naive, direct, or myers)")));
    return RunResult{.errors = 2};
  }
  // --diff-ignore=<tokens> / --diff-ignore-matching=REGEX: -diff normalization (mbo::diff). Last
  // occurrence of each wins; empty -> exact. Validated here (shared with the apply path) so a bad
  // token or regex is a usage error (exit 2) before the walk.
  std::string diff_ignore;
  std::string diff_ignore_matching;
  for (const std::string& global : command.globals) {
    constexpr std::string_view kDiffIgnore = "--diff-ignore=";
    constexpr std::string_view kDiffIgnoreMatching = "--diff-ignore-matching=";
    if (global.starts_with(kDiffIgnoreMatching)) {
      diff_ignore_matching = global.substr(kDiffIgnoreMatching.size());
    } else if (global.starts_with(kDiffIgnore)) {
      diff_ignore = global.substr(kDiffIgnore.size());
    }
  }
  if (const absl::Status status = ValidateDiffIgnore(diff_ignore, diff_ignore_matching); !status.ok()) {
    on_error("--diff-ignore", status);
    return RunResult{.errors = 2};
  }
  // --diff-format=u|c|n|y|unified|context|normal|side-by-side: the default -diff output format
  // (last occurrence wins; unset -> unified). A per-action -diff:STYLE letter still overrides it.
  // Validated here so a bad value is a usage error (exit 2) before the walk.
  const auto diff_format_result = ResolveDiffFormat(command.globals);
  if (!diff_format_result.ok()) {
    on_error("--diff-format", diff_format_result.status());
    return RunResult{.errors = 2};
  }
  const mbo::diff::DiffOptions::OutputFormat diff_format = *diff_format_result;
  const auto diff_paths = patch::Paths::Resolve(command.globals);
  if (!diff_paths.ok()) {
    on_error("diff paths", diff_paths.status());
    return RunResult{.errors = 2};
  }
  PatchDestinations diff_destinations;
  bool diff_output_failed = false;
  // --diff-context=N (and --context=N when symmetric): the default -diff context size (built-in 3).
  // --context feeds diff only when before==after (a single symmetric value a diff can represent);
  // --diff-context overrides --context regardless of order; a per-action -diff:uN overrides both.
  std::size_t diff_context = 3;
  if (grep_context.specified && grep_before == grep_after) {
    diff_context = grep_before;
  }
  for (const std::string& global : command.globals) {
    constexpr std::string_view kDiffContext = "--diff-context=";
    if (global.starts_with(kDiffContext)) {
      const std::string_view value = std::string_view(global).substr(kDiffContext.size());
      if (std::size_t parsed = 0; absl::SimpleAtoi(value, &parsed)) {
        diff_context = parsed;
      } else {
        on_error("--diff-context", absl::InvalidArgumentError(absl::StrCat("bad --diff-context value '", value, "'")));
        return RunResult{.errors = 2};
      }
    }
  }
  DiffConfigurations diff_configurations;
  if (expression) {
    auto prepared = PrepareDiffConfigurations(
        *expression, DiffDefaults{
                         .algorithm = diff_algorithm,
                         .ignore = diff_ignore,
                         .ignore_matching = diff_ignore_matching,
                         .format = diff_format,
                         .context = diff_context,
                     });
    if (!prepared.ok()) {
      on_error("--diff-ignore", prepared.status());
      return RunResult{.errors = 2};
    }
    diff_configurations = *std::move(prepared);
  }
  // The whole --archive surface, resolved as one value before the walk consumes it.
  const absl::StatusOr<ResolvedArchiveOptions> archive_options = ResolveArchiveOptions(command.globals, style);
  if (!archive_options.ok()) {
    on_error("--archive", archive_options.status());
    return RunResult{.errors = 2};
  }
  options.archive = archive_options->archive_dive;
  options.archive_depth = archive_options->archive_depth;
  const archive::MemberPathOptions member_path_options = archive_options->member_paths;
  // --hash-algorithm=ALGO / --hash-encoding=hex|base64: defaults for a bare -hash action and a
  // bare {hash} field (last occurrence wins; empty -> sha256 / hex). Validated here so a bad value
  // is a usage error (exit 2) before the walk; the explicit -hash:ALGO[/ENCODING] specs in the
  // expression are validated by ValidateHashArgs below.
  const HashDefaults hash_defaults = ReadHashDefaults(command.globals);
  const std::string& hash_algorithm = hash_defaults.algorithm;
  const std::string& hash_encoding = hash_defaults.encoding;
  if (!hash_algorithm.empty() && !hash::IsAlgorithm(hash_algorithm)) {
    on_error(
        "--hash-algorithm", absl::InvalidArgumentError(
                                absl::StrCat(
                                    "unknown hash algorithm '", hash_algorithm,
                                    "' (one of: ", absl::StrJoin(hash::AlgorithmNames(), ", "), ")")));
    return RunResult{.errors = 2};
  }
  if (!hash_encoding.empty() && !hash::ParseEncoding(hash_encoding).has_value()) {
    on_error(
        "--hash-encoding",
        absl::InvalidArgumentError(absl::StrCat("unknown hash encoding '", hash_encoding, "' (use hex or base64)")));
    return RunResult{.errors = 2};
  }
  if (expression.has_value()) {
    if (const absl::Status status = ValidateHashArgs(*expression); !status.ok()) {
      on_error("-hash", status);
      return RunResult{.errors = 2};
    }
  }
  // --summary (repeatable): reduce matches to a {count, total size} per group instead of printing
  // each one; each --summary is an independent table emitted after the walk. --summary={template}
  // keys group by a field template, compiled once per sink: an unreduced m// extraction key groups
  // per extracted line (a value stream folded into the counts); any other template (including a
  // reducer-terminated m// like `;join(...)`, which is scalar) one key per matched entry. A template
  // mixing an UNREDUCED extraction with other text has no single key and is a usage error refused
  // before the walk; a reduced extraction is scalar and mixes fine.
  std::vector<SummarySpec> summaries = ResolveSummaries(command.globals, compare_listing);
  if (compare_listing) {
    std::erase_if(summaries, [](const SummarySpec& summary) { return summary.mode == SummaryMode::kCompare; });
  } else if (absl::c_any_of(summaries, [](const SummarySpec& summary) {
               return summary.mode == SummaryMode::kCompare;
             })) {
    on_error("--summary=compare", absl::InvalidArgumentError("requires --compare"));
    return RunResult{.errors = 2};
  }
  const bool hash_verification_summary =
      absl::c_any_of(summaries, [](const SummarySpec& spec) { return spec.mode == SummaryMode::kHashVerification; });
  if (hash_verification_summary) {
    const std::size_t checks =
        expression.has_value() ? CountControl(*expression, registry::Control::kHashVerification) : 0;
    if (checks != 1) {
      on_error(
          "--summary=hash-verification",
          absl::InvalidArgumentError(absl::StrCat("requires exactly one -hasheq expression, found ", checks)));
      return RunResult{.errors = 2};
    }
  }
  std::vector<std::optional<fields::Template>> summary_templates(summaries.size());  // field-backed groupings
  for (std::size_t i = 0; i < summaries.size(); ++i) {
    const auto& spec = summaries.at(i);
    if (spec.mode != SummaryMode::kTemplate && spec.mode != SummaryMode::kHash) {
      continue;
    }
    // Hash grouping needs the visit's filesystem and the active hash defaults, just like {hash}.
    fields::Template tmpl = fields::Template::Compile(spec.mode == SummaryMode::kHash ? "{hash}" : spec.key_template);
    if (tmpl.HasUnreducedExtraction() && !tmpl.IsExtraction()) {
      on_error(
          "--summary", absl::InvalidArgumentError(
                           "a --summary key template must be a plain field or exactly one m// extraction, not a mix"));
      return RunResult{.errors = 2};
    }
    summary_templates[i] = std::move(tmpl);
  }
  // Resolve target demand once from compiled fields, never by scanning templates per entry.
  const bool listing_needs_link_target =
      (compiled_tmpl.has_value() && compiled_tmpl->NeedsLinkTarget())
      || std::ranges::any_of(column_templates, [](const fields::Template& field) { return field.NeedsLinkTarget(); });
  // --timezone=ZONE overrides the local zone for interpreting time-string args
  // (-newerXt), -daystart's midnight and civil-time output. An unknown explicit
  // zone is a usage error, refused before traversal even without a consumer.
  const bool needs_time_zone =
      (expression.has_value()
       && ExpressionNeedsTime(
           *expression, HasGlobal(command.globals, "--exec-fields"), grep_suppresses_template,
           TimeRequirement::kCivilZone))
      || (compiled_tmpl.has_value() && compiled_tmpl->NeedsTimeZone())
      || std::ranges::any_of(column_templates, [](const fields::Template& field) { return field.NeedsTimeZone(); })
      || std::ranges::any_of(
          summary_templates, [](const auto& field) { return field.has_value() && field->NeedsTimeZone(); });
  // UTC is only an unused placeholder when no consumer needs a zone. An explicit zone is
  // always validated. Resolve local time once before workers; there is no per-entry lazy lock.
  const absl::StatusOr<absl::TimeZone> tz_result = ResolveTimeZone(command.globals, needs_time_zone);
  if (!tz_result.ok()) {
    on_error("--timezone", tz_result.status());
    return RunResult{.errors = 2};  // do not traverse
  }
  const absl::TimeZone tz = *tz_result;
  // Capture one reference instant so every entry's age test (-mtime/-mmin) is
  // measured against the same clock. -daystart measures from today's local
  // midnight (in tz) instead of find's start time (the run's start).
  const bool daystart = expression.has_value() && ContainsControl(*expression, registry::Control::kDayStart);
  const absl::Time now = daystart ? datetime::StartOfDay(absl::Now(), tz) : absl::Now();
  const std::optional<format::SizeUnits> human =
      ResolveHuman(command.globals, style);  // --human: size units for --summary and -ls (xff -> human)
  // One {group -> {count, total size}} accumulator per --summary sink.
  const auto scopes_result = ResolveSummaryScopes(command.globals, compare_listing);
  if (!scopes_result.ok()) {
    on_error("--summary-scope", scopes_result.status());
    return RunResult{.errors = 2};
  }
  const auto& scopes = *scopes_result;
  SummaryAccumulator summary_cells{
      .sinks = summaries.size(),
      .per_root = compare_listing || absl::c_linear_search(scopes, "root"),
      .per_entry = !summaries.empty() && compare_listing
                   && absl::c_any_of(scopes, [](std::string_view scope) { return scope != "all" && scope != "root"; })
                   && !CanAggregateComparisonTotals(scopes, summaries, expression),
  };
  // --histogram (repeatable): a bar chart of the count per bucket, alongside or instead of
  // --summary. Both are reductions fed by one walk; a run with either suppresses the listing.
  std::vector<std::map<std::string, HistCell>> histogram_cells(histograms.size());  // one per spec
  // --shards: collapse each sharded-file set to one line. Like --summary it defers the listing
  // (buffered per directory, grouped after the walk), so it joins `any_reduction`.
  absl::StatusOr<ShardsConfig> shards_or = ResolveShards(command.globals);
  if (!shards_or.ok()) {
    on_error("--shards", shards_or.status());
    return RunResult{.errors = 2};
  }
  ShardsConfig shards = *std::move(shards_or);
  absl::StatusOr<ShardShow> shard_show_or = ResolveShardShow(command.globals);
  if (!shard_show_or.ok()) {
    on_error("--shards-show", shard_show_or.status());
    return RunResult{.errors = 2};
  }
  const ShardShow shard_show = *shard_show_or;
  absl::StatusOr<shard::Dedup> shard_dedup_or = ResolveShardDedup(command.globals);
  if (!shard_dedup_or.ok()) {
    on_error("--shards-dedup", shard_dedup_or.status());
    return RunResult{.errors = 2};
  }
  const shard::Dedup shard_dedup = *shard_dedup_or;
  // --shard-pattern=REGEX (repeatable): user custom schemes, tried before the built-ins. Collected
  // in order so the first-listed pattern wins on overlap.
  std::vector<std::string> shard_patterns;
  for (const std::string& global : command.globals) {
    constexpr std::string_view kPrefix = "--shard-pattern=";
    if (global.starts_with(kPrefix)) {
      shard_patterns.emplace_back(std::string_view(global).substr(kPrefix.size()));
    }
  }
  // Matcher over the custom patterns plus all built-in schemes (scheme restriction is applied per set
  // below). Make() can fail on a bad custom pattern; surface it as a usage error.
  const bool shard_status_enabled =
      expression.has_value() && ContainsControl(*expression, registry::Control::kShardStatus);
  std::optional<shard::Matcher> shard_matcher;
  if (shards.enabled || shard_status_enabled) {
    absl::StatusOr<shard::Matcher> matcher_or = shard::Matcher::Make({}, shard_patterns);
    if (!matcher_or.ok()) {
      on_error("--shard-pattern", matcher_or.status());
      return RunResult{.errors = 2};
    }
    shard_matcher = *std::move(matcher_or);
  }
  // Ordinary walks, collections and -top frontiers need no shard regex compilation.
  mbo::types::OptionalRef<const shard::Matcher> shard_matcher_ref;
  if (shard_matcher) {
    shard_matcher_ref.set_ref(*shard_matcher);
  }

  // Comparison pairs physical entries by relative path. Collapsing a side's reductions onto
  // its representative would assign changed shards to that representative's result category.
  // Keep scheme selection for -shard-status, but use physical entries throughout comparison.
  shards.enabled = shards.enabled && !compare_listing;

  // A matched file buffered for shard grouping, bucketed by directory (grouping is per-directory).
  // `name` owns the basename so a ShardFile view into it stays valid post-walk; `root` / `depth` /
  // `metadata` are the entry's, kept so a per-set reduction (--summary / --histogram in shard mode)
  // can synthesize a Visit from the representative shard.
  struct ShardBufFile {
    std::string name;
    std::uint64_t size = 0;
    std::uint32_t mode = 0;
    std::int64_t mtime = 0;  // Unix nanos, for --shards-dedup=mtime
    std::string root;
    int depth = 0;
    vfs::Metadata metadata;
  };

  std::map<std::string, std::vector<ShardBufFile>> shard_buckets;  // dir -> its matched files
  // --archive-extract: an exec-family action on an archive member writes the member to a temporary
  // file and hands the child that. Lives for the whole run because a `-exec ... +` batch and a -j
  // child both outlive the entry, and removes everything it made when the run ends.
  const ArchiveWrite archive_write = ResolveArchiveWrite(command.globals);
  const bool archive_extract = archive_write.extract;
  ExtractedMembers extracted_members(safety.FileMutations());
  // --archive-mount: serve a member from a read-only MOUNT of its container instead of a copy.
  // Preferred over extraction where the machine can mount; where it cannot, the provider answers
  // nothing, extraction takes over, and the reason is reported once after the walk.
  MountedContainers mounted_containers(absl::c_contains(command.globals, "--archive-mount"), safety.FileMutations());
  // --archive-delete: `-delete` on a member records it here instead of refusing; the containers are
  // rewritten after the walk (see the flush below), because a member cannot be removed from a
  // container the walk is reading at that moment.
  const bool archive_delete = archive_write.remove;
  std::vector<std::string> archive_deletions;
  // --pack=FILE: the matches become a NEW archive rather than a listing, so it is a sink like
  // --summary. Everything that can be checked without walking is checked here: a missing extra and an
  // output name that carries no writable format both cost a whole traversal if found out afterwards.
  const std::optional<std::string> pack_target = ReadPackTarget(command.globals);
  auto pack_mutations = safety.ArchiveMutations();
  if (pack_target && pack_mutations.directories) {
    const auto target = pack_mutations.directories->Resolve(*pack_target, pack_mutations);
    if (!target.ok()) {
      on_error(*pack_target, target.status());
      return RunResult{.errors = 2};
    }
    pack_mutations = target->policy;
    pack_mutations.dry_run = false;
    if (const auto allowed = pack_mutations.Write(); !allowed.ok()) {
      on_error(*pack_target, allowed);
      return RunResult{.errors = 2};
    }
  }
  if (pack_target && pack_mutations.block_overwrite) {
    const auto existing = fs.Stat(*pack_target, false);
    if (existing.ok()) {
      on_error(*pack_target, absl::PermissionDeniedError("blocked archive overwrite: destination already exists"));
      return RunResult{.errors = 2};
    }
    if (existing.status().code() != absl::StatusCode::kNotFound) {
      on_error(*pack_target, existing.status());
      return RunResult{.errors = 2};
    }
  }

  const absl::StatusOr<std::vector<archive::PackOption>> pack_options = ReadPackOptions(command.globals);
  if (!pack_options.ok()) {
    on_error("--pack-option", pack_options.status());
    return RunResult{.errors = 2};
  }
  const auto pack_duplicates = ResolvePackDuplicates(command.globals);
  if (!pack_duplicates.ok()) {
    on_error("--pack-duplicates", pack_duplicates.status());
    return RunResult{.errors = 2};
  }
  std::vector<archive::PackFile> pack_files;
  // The output's own identity, so the walk never packs the archive into itself. The basename is kept
  // beside the resolved path as a cheap gate: canonicalizing every match would put a syscall on the
  // hot path to answer a question almost every entry answers "no" to by name alone.
  std::string pack_identity;
  std::string_view pack_basename;
  bool pack_saw_member = false;
  if (pack_target.has_value()) {
    if (!archive::ContainerPackingAvailable()) {
      on_error("--pack", absl::UnimplementedError("this binary was built without archive support"));
      return RunResult{.errors = 2};
    }
    if (archive::ContainerPackFormatFor(*pack_target).empty()) {
      on_error(
          "--pack", absl::InvalidArgumentError(
                        absl::StrCat(
                            "cannot tell the archive format from '", *pack_target, "'; expected a name ending in .",
                            absl::StrJoin(archive::ContainerPackFormats(), ", ."))));
      return RunResult{.errors = 2};
    }
    if (const absl::Status names = CheckPackOptionNames(*pack_options); !names.ok()) {
      on_error("--pack-option", names);
      return RunResult{.errors = 2};
    }
    pack_identity = PackIdentity(*pack_target);
    const std::string_view::size_type slash = pack_identity.rfind('/');
    pack_basename = slash == std::string_view::npos ? std::string_view(pack_identity)
                                                    : std::string_view(pack_identity).substr(slash + 1);
  }
  const bool any_reduction = !summaries.empty() || !histograms.empty() || shards.enabled || pack_target.has_value();
  if (command.rg && grep_options.match_output && !any_reduction
      && ((format != render::Format::kPlain && format != render::Format::kJsonl) || !columns.empty()
          || compiled_tmpl)) {
    on_error(
        "--rg",
        absl::InvalidArgumentError("content output requires plain or jsonl without listing columns or templates"));
    return RunResult{.errors = 2};
  }
  std::optional<MatchOutput> rg_output;
  ignore::PatternList rg_globs;
  bool rg_positive_glob = false;
  if (command.rg) {
    for (const auto& glob : command.rg->globs) {
      if (!rg_globs.Add(glob, true)) {
        on_error("--glob", absl::InvalidArgumentError("invalid or empty glob"));
        return RunResult{.errors = 2};
      }
      rg_positive_glob = rg_positive_glob || !glob.starts_with('!');
    }
    const auto mode = parser::ResolveCaseMode(command.globals, registry::Style::kXff);
    auto prepared =
        PrepareRgOutput(command, fs, mode == parser::CaseMode::kInsensitive, mode == parser::CaseMode::kSmart);
    if (!prepared.ok()) {
      on_error("--rg", prepared.status());
      return RunResult{.errors = 2};
    }
    rg_output.emplace(*std::move(prepared));
  }
  std::optional<MatchOutput> match_output;
  if (!command.rg && grep_options.match_output && implicit_print && !any_reduction) {
    if (!expression.has_value()) {
      on_error("--match-output", absl::InvalidArgumentError("requires a content predicate such as -rxc or -content"));
      return RunResult{.errors = 2};
    }
    if ((format != render::Format::kPlain && format != render::Format::kJsonl) || !columns.empty()
        || compiled_tmpl.has_value()) {
      on_error(
          "--match-output",
          absl::InvalidArgumentError("requires plain or jsonl output without listing columns or templates"));
      return RunResult{.errors = 2};
    }
    auto prepared = PrepareMatchOutput(*expression);
    if (!prepared.ok()) {
      on_error("--match-output", prepared.status());
      return RunResult{.errors = 2};
    }
    match_output.emplace(*std::move(prepared));
  }

  const absl::StatusOr<std::optional<std::size_t>> max_results = ResolveMaxResults(command.globals);
  if (!max_results.ok()) {
    on_error("--max-results", max_results.status());
    return RunResult{.errors = 2};
  }
  // --archive-aggregate: what a reduction counts when the walk dives. Only `members` needs the walk to
  // open a container before its own entry is visited (see WalkOptions::mount_before_visit), and only
  // when there is a reduction to feed, so an ordinary run never pays for it.
  const absl::StatusOr<ArchiveAggregate> archive_aggregate = ResolveArchiveAggregate(command.globals);
  if (!archive_aggregate.ok()) {
    on_error("--archive-aggregate", archive_aggregate.status());
    return RunResult{.errors = 2};
  }
  if (any_reduction && options.archive != ArchiveDive::kNone && *archive_aggregate == ArchiveAggregate::kMembers) {
    options.mount_before_visit = true;
  }
  int errors = 0;
  // The normalized fuzzy quality composed by the evaluator and read by {fuzzy} / --sort=score.
  // Run-scoped rather than per-entry so the phases can share it; cleared before each evaluation.
  std::optional<int> fuzzy_score;
  fuzzy::ScoreWorkspace fuzzy_workspace;
  // The -hasheq verdict for the entry currently being evaluated. Kept independently from matched:
  // a failed check must still reach --summary=hash-verification.
  std::optional<bool> hash_verification;
  // -first N budgets, one per instance, for the whole run (see EvalContext::first_counts).
  FirstCounts first_counts;
  // -collect[:NAME]: the entries held back for the post-walk reduction. `collect_names` is read from
  // the AST (presence is SYNTACTIC, like find's implicit -print: a -collect in a branch that never
  // runs still switches the summary's source, and the summary is then legitimately empty).
  Collections collections = MakeCollections(expression, command.globals);
  const bool group_matched_shards =
      shards.enabled && (!collections.Active() || (summaries.empty() && histograms.empty()));

  // --dry-run: route deletions through a previewing wrapper, so -delete reports
  // what it would remove without touching the filesystem.
  const ControlledFileSystem controlled_fs(fs, safety, emit);
  const bool dry_run = HasGlobal(command.globals, "--dry-run");
  const vfs::FileSystem& walk_fs = controlled_fs;
  // --ignore-files: honor per-directory .ignore / .xffignore files (off by default,
  // find-compatible; -u / --no-ignore forces it off). Reads through walk_fs, so a
  // --dry-run still consults them. Inactive is zero overhead.
  // -g / --gitignore: on forces .gitignore, auto enables it only when a search root
  // is inside a git repo (probe once, before the walk). -u / --no-ignore still wins:
  // ResolveGitignoreMode returns kOff then, so the repo probe and the global-excludes
  // read below are skipped too.
  const GitignoreMode gitignore_mode = ResolveGitignoreMode(command.globals, style);
  const CompareIgnorePolicy compare_ignore_policy =
      compare_listing ? ResolveCompareIgnorePolicy(command.globals) : CompareIgnorePolicy::kRespective;
  const bool no_ignore = HasGlobal(command.globals, "--no-ignore") || HasGlobal(command.globals, "-u");
  const bool configured_gitignore_on =
      gitignore_mode == GitignoreMode::kOn || (gitignore_mode == GitignoreMode::kAuto && AnyRootInRepo(walk_fs, roots));
  bool gitignore_on = configured_gitignore_on;
  bool skip_vcs_gitignore_on = configured_gitignore_on;
  if (compare_listing && !no_ignore) {
    if (compare_ignore_policy == CompareIgnorePolicy::kNone) {
      gitignore_on = false;
    } else if (
        compare_ignore_policy == CompareIgnorePolicy::kLeft || compare_ignore_policy == CompareIgnorePolicy::kRight
        || compare_ignore_policy == CompareIgnorePolicy::kUnion) {
      gitignore_on = true;
      skip_vcs_gitignore_on = true;
    }
  }
  // --skip-vcs[=LIST] / --no-skip-vcs: the VCS metadata dir names to prune. Resolved once (needs
  // gitignore_on for the -g -> .git default) and validated here, so a bad token is a usage error
  // (exit 2) refused before the walk.
  const absl::StatusOr<absl::flat_hash_set<std::string>> skip_vcs =
      ResolveSkipVcs(command.globals, skip_vcs_gitignore_on);
  if (!skip_vcs.ok()) {
    on_error("--skip-vcs", skip_vcs.status());
    return RunResult{.errors = 2};
  }
  const absl::flat_hash_set<std::string>& skip_vcs_names = *skip_vcs;
  // git's global excludes (core.excludesFile, else ~/.config/git/ignore): the lowest
  // ignore layer, resolved once when gitignore is on. Read through walk_fs so --dry-run
  // still consults it; empty (a no-op) otherwise.
  ignore::PatternList global_excludes;
  if (gitignore_on) {
    const repo::GitConfigEnv git_env{
        .home = env::Get("HOME").value_or(""),
        .xdg_config_home = env::Get("XDG_CONFIG_HOME").value_or(""),
    };
    if (const std::optional<std::string> path = repo::GlobalExcludesPath(walk_fs, git_env)) {
      if (const absl::StatusOr<std::string> content = walk_fs.ReadContent(*path); content.ok()) {
        global_excludes = ignore::PatternList::Parse(*content);
      }
    }
  }
  IgnoreFileCache ignore_files(
      walk_fs, ResolveIgnoreFileNames(command.globals, gitignore_on, style), gitignore_on, std::move(global_excludes));
  // --ignore-file=PATH: explicit ignore files, each rooted at its own directory. Independent of
  // -g, but disabled by --no-ignore. Consulted below CLI --exclude but above the auto
  // .gitignore stack (an explicitly named file outranks auto-discovery, below a direct glob).
  const RootedIgnoreFiles rooted_ignore_files =
      no_ignore ? RootedIgnoreFiles{} : RootedIgnoreFiles::FromGlobals(walk_fs, command.globals);
  const auto compare_ignore_files = ReadCompareIgnoreFiles(walk_fs, command.globals, root_offset);
  if (!compare_ignore_files.ok()) {
    on_error("--compare-ignore-file", compare_ignore_files.status());
    return RunResult{.errors = 2};
  }
  const bool compare_explicit_ignore = !no_ignore && !compare_ignore_files->empty();

  // -ok confirmation: prompt to stderr, read a line from stdin, affirmative on y/Y (like find).
  const auto confirm = [](std::string_view prompt) -> bool {
    std::cerr << prompt;
    std::string line;
    if (!std::getline(std::cin, line)) {
      return false;  // EOF or closed stdin -> decline
    }
    return !line.empty() && (line[0] == 'y' || line[0] == 'Y');
  };

  std::map<std::string, std::unique_ptr<vfs::OutputFile>> file_sinks;
  std::set<std::string> previewed_files;
  const auto emit_file = [&](std::string_view file, std::string_view record) {
    if (safety.dry_run) {
      if (previewed_files.insert(std::string(file)).second) {
        auto mutations = safety.FileMutations();
        if (mutations.directories) {
          const auto target = mutations.directories->Resolve(file, mutations);
          if (!target.ok()) {
            ++errors;
            on_error(file, target.status());
            return;
          }
          mutations = target->policy;
        }
        mutations.dry_run = false;
        const auto existing = fs.Stat(file, false);
        if (const auto allowed = mutations.Write(existing.ok()); !allowed.ok()) {
          ++errors;
          on_error(file, allowed);
          return;
        }
        if (!existing.ok() && existing.status().code() != absl::StatusCode::kNotFound) {
          ++errors;
          on_error(file, existing.status());
        } else if (existing.ok() && mutations.block_overwrite) {
          ++errors;
          on_error(file, absl::AlreadyExistsError("blocked overwrite: output already exists"));
        } else {
          emit(absl::StrCat("would ", existing.ok() ? "overwrite " : "create ", file, "\n"));
        }
      }
      return;
    }
    auto sink = file_sinks.find(std::string(file));
    if (sink == file_sinks.end()) {
      auto opened = walk_fs.OpenOutput(file, false);
      if (!opened.ok()) {
        ++errors;
        on_error(file, opened.status());
        return;
      }
      sink = file_sinks.emplace(std::string(file), *std::move(opened)).first;
    }
    if (const absl::Status status = sink->second->Write(record); !status.ok()) {
      ++errors;
      on_error(file, status);
    }
  };

  // -ls aligned output: each -ls row's cells feed a ColumnBuffer (per --buffer), whose
  // ready output is emitted as it forms and whose remainder is flushed after the walk.
  // Built once here so the computed column widths span the whole run. The visitor is
  // single-threaded, so the buffer needs no synchronisation.
  std::vector<format::Align> ls_aligns;
  std::vector<std::size_t> ls_mins;
  for (const LsColumn& column : LsColumns()) {
    ls_aligns.push_back(column.align);
    ls_mins.push_back(column.min_width);
  }
  const BufferBound ls_bound = ResolveBufferBound(command.globals, 100);  // -ls default: auto=100
  format::ColumnBuffer ls_buffer(std::move(ls_aligns), std::move(ls_mins), ls_bound.window, ls_bound.byte_budget);
  const auto emit_ls_row = [&ls_buffer, &emit](std::vector<std::string> cells) {
    if (const std::string ready = ls_buffer.Add(std::move(cells)); !ready.empty()) {
      emit(ready);
    }
  };

  // `-exec/-execdir ... +`: each batch node's matched items accrue here during the
  // walk and run at the end. Outer key the Expr node; inner key the directory ("" =
  // -exec's single global batch, the entry's dir = -execdir's per-dir batches). The
  // visitor is single-threaded, so no synchronisation is needed.
  ExecBatches exec_batches;

  // -j>1: `-exec/-execdir ... ;` children run concurrently on this bounded runner.
  // Its numeric cap matches the directory-read worker count, but the two pools
  // are independent. It is wired into the context only when workers > 1; at -j 1
  // (and the in-process default) the actions stay synchronous and this stays idle.
  exec::ParallelExec parallel_exec(options.workers);

  // Impossible-task policy (design.md "Exit-code model"): a predicate that cannot be
  // evaluated correctly on an entry's filesystem (e.g. -Btime where birth time is
  // unrecorded) signals via control.unsupported. By default that is a hard error
  // (exit 2); --skip-unsupported downgrades it to a warning and skips the entry.
  // Reported once per run (a representative path) rather than once per entry, so a
  // whole btime-less tree does not flood stderr.
  const bool skip_unsupported = HasGlobal(command.globals, "--skip-unsupported");
  bool unsupported_reported = false;

  // FS-native name matching (design.md "macOS / cross-platform correctness"; #45):
  // the xff style matches -name/-path the way the entry's own volume resolves
  // names, so a lookup the OS would satisfy case-insensitively (APFS/HFS+ default,
  // NTFS) also matches here. --exact opts out (verbatim byte-exact), and the find
  // style is always byte-exact (drop-in faithful). When active, each entry's volume
  // is probed once (cached by device id; the visitor is single-threaded, so the
  // cache needs no synchronisation), and a case-folding volume sets fold_name_case.
  const bool fs_native_case = style == registry::Style::kXff && !HasGlobal(command.globals, "--exact")
                              && expression.has_value() && NeedsNativeCase(*expression);
  const auto uniform_native_case = fs_native_case ? walk_fs.UniformCaseSensitivity() : std::nullopt;
  const bool uniform_fold_name_case = uniform_native_case && !*uniform_native_case;
  absl::flat_hash_map<std::uint64_t, bool> case_sensitive_by_dev;
  // --hidden / --no-hidden (style-scoped default): whether to drop hidden dotfiles.
  const bool skip_hidden = ResolveSkipHidden(command.globals, style);

  // The header row (the column names, or the single default `path`) prints unless --no-header,
  // and only for the implicit path listing (not a --summary or explicit-action stream).
  const bool table_header_shown = implicit_print && !any_reduction && !HasGlobal(command.globals, "--no-header");

  // Buffered tabular output (--format=aligned/markdown) streams each match's cells through a
  // TableStream: it buffers up to the --buffer window (default all = full alignment) to size the
  // columns, then emits the header + rule + rows and streams the rest at the locked widths. The
  // visitor is single-threaded, so no lock.
  // --sort=score: the ranked listing. Only ENTRY output goes here - headers, dry-run previews,
  // -exec output and the summaries keep streaming, because they are not the listing being ranked
  // (and -exec has already run its command by then, so buffering its output would misreport when
  // it happened). Pairs are {score, rendered text}; entries the fuzzy matcher never scored sort
  // last, keeping them visible rather than dropping them.
  std::vector<std::pair<int, std::string>> ranked;
  // Entry output goes through here so ranking is one decision in one place rather than a condition
  // repeated at every print branch. Without --sort=score it is exactly `emit`.
  const auto emit_entry = [&ranked, &emit, rank_by_score, &fuzzy_score](std::string_view text) {
    if (rank_by_score) {
      ranked.emplace_back(fuzzy_score.value_or(std::numeric_limits<int>::min()), std::string(text));
    } else {
      emit(text);
    }
  };
  render::RawRecordBuffer action_records('\n');
  std::optional<render::RawRecordBuffer> raw_records;
  if (format == render::Format::kNul
      || (format == render::Format::kPlain && path_encoding == render::PathEncoding::kRaw && !colorize)) {
    raw_records.emplace(format == render::Format::kNul ? '\0' : '\n');
  }
  std::optional<render::EncodedRecordBuffer> encoded_records;
  if (!raw_records) {
    encoded_records.emplace(format, path_encoding);
  }
  // Retain only the cell-vector allocation; individual values are released immediately after emission.
  std::vector<std::string> column_cells;
  std::optional<render::TableStream> table_stream;
  if (buffered) {
    std::vector<std::string> table_columns = columns.empty() ? std::vector<std::string>{"path"} : columns;
    const BufferBound bound = ResolveBufferBound(command.globals, render::TableStream::kAll);  // tables: all
    table_stream.emplace(format, std::move(table_columns), table_header_shown, bound.window, bound.byte_budget);
  }

  // --format=tree splices each matched path into a shared-prefix structure (its ancestors become
  // branch nodes), rendered depth-first after the walk. --unicode picks box-drawing vs ASCII.
  std::optional<render::Tree> tree;
  if (is_tree) {
    tree.emplace(ResolveUnicode(command.globals));
  }

  // Streaming tabular (csv/tsv) emits its one-time header row here; the buffered formats emit
  // theirs inside TableStream, so Header() / EncodeTabularRow() return "" and this is a no-op.
  if (table_header_shown) {
    const std::string header = columns.empty() ? render::Renderer(format, path_encoding).Header()
                                               : render::EncodeTabularRow(format, columns);  // the column names
    if (!header.empty()) {
      emit(header);
    }
  }

  // The walk's whole view of archives: hand it a container path, get a filesystem over the members
  // or the InvalidArgument that means "an ordinary file after all". Passed unconditionally because
  // `options.archive` decides whether it is ever called.
  const auto mount_container = MakeContainerMounter(member_path_options, archive_options->sniff_any);
  std::size_t listed_results = 0;
  int rg_errors = 0;

  const auto rg_glob_decision = [&](const Visit& visit) {
    auto relative = visit.path;
    if (relative.starts_with(visit.root)) {
      relative.remove_prefix(visit.root.size());
      if (relative.starts_with('/')) {
        relative.remove_prefix(1);
      }
    }
    if (relative.empty()) {
      relative = visit.name;
    }
    return rg_globs.Match(relative, visit.metadata.type == vfs::FileType::kDirectory);
  };

  const bool discovery_filters = !type_options->rules.empty() || (command.rg && !command.rg->globs.empty());
  const auto type_selected = [&](const Visit& visit) {
    if (!discovery_filters) {
      return true;
    }
    // Discovery filters never override an explicitly named file. Archive members
    // are discovered inputs even when a container filesystem starts at depth zero.
    if (visit.depth == 0 && visit.metadata.type == vfs::FileType::kRegular
        && visit.metadata.source != vfs::Source::kArchiveMember) {
      return true;
    }
    const auto decision = rg_glob_decision(visit);
    return decision != ignore::Decision::kIgnore && (!rg_positive_glob || decision != ignore::Decision::kDefault)
           && (decision == ignore::Decision::kInclude || type_filter->Includes(visit.name));
  };

  bool rg_emitted_file = false;
  const auto emit_rg_file = [&](std::string_view text) {
    if (text.empty()) {
      return;
    }
    if (grep_options.heading && grep_options.filename && grep_options.output == GrepOptions::Output::kLines) {
      if (rg_emitted_file) {
        emit("\n");
      }
      rg_emitted_file = true;
    }
    emit(text);
  };
  // Completes the run-level consequences of one fully evaluated entry. Deferred result-set
  // predicates (-top / -shard-status) call this after selection; ordinary entries call it from the walk.
  // Keeping it outside the visitor is what makes replay use precisely the same listing/reduction
  // path rather than a second, subtly different renderer.
  // NOLINTNEXTLINE(readability-function-cognitive-complexity): one extracted sink dispatch shared by walk and replay
  const auto finish_entry = [&](const Visit& visit, std::map<std::string, std::string>& outputs, bool matched,
                                std::optional<bool> verification, ContentSnapshot content,
                                mbo::types::OptionalRef<const ContentResult> prepared = {}) {
    if (matched && rg_output) {
      if (!type_selected(visit)) {
        return;
      }
      Control control;
      const auto discard = [](std::string_view) {};
      EvalContext context{
          .visit = visit,
          .emit = grep_options.match_output && implicit_print && !any_reduction
                          && (!max_results->has_value() || listed_results < **max_results)
                      ? EmitFn(emit_rg_file)
                      : EmitFn(discard),
          .fs = visit.fs.has_value() ? *visit.fs : walk_fs,
          .now = now,
          .grep = grep_options,
          .grep_json = format == render::Format::kJsonl,
          .grep_before = grep_before,
          .grep_after = grep_after,
          .control = control,
          .content = std::move(content),
      };
      if (!grep_options.match_output || !implicit_print || any_reduction
          || (max_results->has_value() && listed_results >= **max_results)) {
        context.grep.quiet = true;
      }
      if (rg_auto_filename) {
        // A single file root needs no prefix; its archive members are distinct input files.
        context.grep.filename = roots.size() != 1 || visit.depth != 0;
      }
      const auto selected = prepared ? prepared->selected : EmitRgOutput(*rg_output, *command.rg, context);
      if (prepared && selected.ok()) {
        context.emit(prepared->Text());
      }
      content = std::move(context.content);
      if (!selected.ok()) {
        on_error(visit.path, selected.status());
        ++rg_errors;
        matched = false;
      } else {
        matched = *selected;
      }
    }
    if (matched) {
      any_match = true;
      if (matched_entry.has_value()) {
        (*matched_entry)(visit);
      }
    }
    const bool counted =
        *archive_aggregate == ArchiveAggregate::kBoth
        || (*archive_aggregate == ArchiveAggregate::kMembers && !visit.dived)
        || (*archive_aggregate == ArchiveAggregate::kContainer && visit.metadata.source != vfs::Source::kArchiveMember);
    if (counted) {
      FeedVerificationSummaries(summaries, summary_cells, visit, verification);
    }
    if (matched && any_reduction) {
      if (pack_target.has_value()) {
        const std::string_view root_name =
            command.root_names.empty() ? std::string_view() : command.root_names.at(root_offset + visit.root_index);
        if (visit.metadata.source == vfs::Source::kArchiveMember) {
          pack_saw_member = true;
        } else if (root_name.empty() && visit.path == visit.root && visit.metadata.type == vfs::FileType::kDirectory) {
          // The root directory itself is not an archive member.
        } else if (visit.name != pack_basename || PackIdentity(visit.path) != pack_identity) {
          std::string name = PackMemberName(visit.path, visit.root);
          if (!root_name.empty()) {
            name = visit.path == visit.root && visit.metadata.type == vfs::FileType::kDirectory
                       ? std::string(root_name)
                       : absl::StrCat(root_name, "/", name);
          }
          pack_files.push_back({
              .source = std::string(visit.path),
              .name = std::move(name),
              .is_directory = visit.metadata.type == vfs::FileType::kDirectory,
          });
        }
      }
      if (group_matched_shards) {
        const std::string_view path = visit.path;
        const std::string_view::size_type slash = path.rfind('/');
        const std::string_view dir = slash == std::string_view::npos ? std::string_view() : path.substr(0, slash);
        const std::string_view base = slash == std::string_view::npos ? path : path.substr(slash + 1);
        shard_buckets[std::string(dir)].push_back({
            .name = std::string(base),
            .size = visit.metadata.size,
            .mode = visit.metadata.mode,
            .mtime = absl::ToUnixNanos(visit.metadata.mtime),
            .root = std::string(visit.root),
            .depth = visit.depth,
            .metadata = visit.metadata,
        });
      }
      if (!shards.enabled && counted && !collections.Active()) {
        const std::string link;
        const fields::RenderContext key_ctx{
            .path = visit.path,
            .root = visit.root,
            .link_target = link,
            .metadata = visit.metadata,
            .depth = visit.depth,
            .fs = visit.fs.has_value() ? *visit.fs : walk_fs,
            .content = content,
            .tz = tz,
            .time_format = time_format,
            .zone_suffix = zone_suffix,
            .hash_algorithm = hash_algorithm,
            .hash_encoding = hash_encoding,
            .defines = defines,
            .outputs = outputs,
            .fuzzy_score = fuzzy_score,
        };
        FeedSummaries(summaries, summary_templates, summary_cells, key_ctx, visit);
        FeedHistograms(histograms, histogram_cells, visit, *visit.fs, content);
      }
    } else if (matched && implicit_print && (!max_results->has_value() || listed_results < **max_results)) {
      ++listed_results;
      if (rg_output && grep_options.match_output) {
        return;
      }
      if (match_output.has_value()) {
        Control control;
        EvalContext context{
            .visit = visit,
            .emit = emit,
            .fs = visit.fs.has_value() ? *visit.fs : walk_fs,
            .now = now,
            .grep = grep_options,
            .grep_json = format == render::Format::kJsonl,
            .grep_before = grep_before,
            .grep_after = grep_after,
            .control = control,
            .content = std::move(content),
        };
        if (prepared) {
          emit(prepared->Text());
        } else {
          EmitMatchOutput(*match_output, context);
        }
        return;
      }
      const std::string_view entry_color = colorize ? palette.CodeFor(
                                                          visit.name, visit.metadata.type, visit.metadata.mode,
                                                          language_snapshot->TerminalColorForName(visit.name))
                                                    : std::string_view();
      if (is_tree) {
        tree->Add(visit.path);
      } else if (buffered && column_templates.empty() && !compiled_tmpl.has_value()) {
        emit(table_stream->Add({std::string(visit.path)}));
      } else if (!column_templates.empty() || compiled_tmpl.has_value()) {
        std::string link;
        if (listing_needs_link_target && visit.metadata.type == vfs::FileType::kSymlink) {
          if (const absl::StatusOr<std::string> target = walk_fs.ReadLink(visit.path); target.ok()) {
            link = *target;
          }
        }
        const fields::RenderContext ctx{
            .path = visit.path,
            .root = visit.root,
            .link_target = link,
            .metadata = visit.metadata,
            .depth = visit.depth,
            .fs = visit.fs.has_value() ? *visit.fs : walk_fs,
            .content = content,
            .tz = tz,
            .time_format = time_format,
            .zone_suffix = zone_suffix,
            .hash_algorithm = hash_algorithm,
            .hash_encoding = hash_encoding,
            .defines = defines,
            .outputs = outputs,
            .fuzzy_score = fuzzy_score,
        };
        if (!column_templates.empty()) {
          column_cells.reserve(column_templates.size());
          for (const fields::Template& column : column_templates) {
            column_cells.push_back(column.Render(ctx));
          }
          if (buffered) {
            emit(table_stream->Add(column_cells));
          } else if (encoded_records) {
            encoded_records->EmitRow(column_cells, emit_entry);
          } else {
            // Preserve the existing empty-record callback for non-tabular API configurations.
            emit_entry(render::EncodeTabularRow(format, column_cells));
          }
          column_cells.clear();
        } else {
          emit_entry(compiled_tmpl->Render(ctx) + "\n");
        }
      } else if (raw_records) {
        raw_records->EmitRecord(visit.path, emit_entry);
      } else if (encoded_records) {
        encoded_records->EmitRecord(visit.path, emit_entry, entry_color);
      }
    }
  };

  std::vector<DeferredCandidate> deferred_candidates;
  const DeferredDecisions initial_deferred_decisions;
  std::size_t deferred_order = 0;
  std::vector<ExprIdentity> deferred_nodes;
  if (expression.has_value()) {
    AppendDeferredNodes(*expression, deferred_nodes);
  }
  std::map<ExprIdentity, std::size_t> deferred_node_order;
  for (std::size_t index = 0; index < deferred_nodes.size(); ++index) {
    deferred_node_order.emplace(deferred_nodes[index], index);
  }
  // Keep columns conservative: metadata-free tabular output still has an unresolved
  // multi-directory Linux cost. Qualify template admission separately.
  const bool listing_stat_metadata = !column_templates.empty() || (compiled_tmpl && compiled_tmpl->NeedsStatMetadata());
  const bool full_metadata = colorize || any_reduction || matched_entry.has_value() || listing_stat_metadata
                             || collections.Active() || !deferred_nodes.empty();
  // Template score collection is independent of filesystem metadata. Preserve the
  // previous output contract even when lexical/context fields avoid eager stats.
  const bool collect_fuzzy_score =
      full_metadata || rank_by_score || compiled_tmpl.has_value() || !column_templates.empty();
  options.metadata = full_metadata            ? MetadataDemand::kAlways
                     : expression.has_value() ? ExpressionMetadata(*expression)
                                              : MetadataDemand::kNever;
  const bool birth_time =
      matched_entry.has_value()
      || (expression.has_value()
          && ExpressionNeedsTime(*expression, exec_fields, grep_suppresses_template, TimeRequirement::kBirthTime))
      || (compiled_tmpl.has_value() && compiled_tmpl->NeedsBirthTime())
      || absl::c_any_of(column_templates, [](const fields::Template& field) { return field.NeedsBirthTime(); })
      || absl::c_any_of(summary_templates, [](const auto& item) { return item.has_value() && item->NeedsBirthTime(); });
  options.metadata_fields = birth_time ? vfs::MetadataFields::kBirthTime : vfs::MetadataFields::kBasic;
  options.retain_directory_for_stat =
      options.metadata == MetadataDemand::kOnDemand && expression && CanRetainDirectoryForStat(*expression);
  // Only independent audited predicates enter the matcher pool. Keep traversal controls,
  // side effects and every unclassified feature in the ordinary coordinator evaluator.
  mbo::types::OptionalRef<const parser::Expr> parallel_expression;
  mbo::types::OptionalRef<const parser::Expr> parallel_output;
  // Output/reductions may require eager metadata without making the filter stateful.
  // Workers still accept only audited metadata-free predicates; owned entries carry the
  // already resolved metadata back to the coordinator for summaries and rendering.
  const bool parallel_allowed =
      options.workers > 1 && !fs_native_case && !collections.Active() && deferred_nodes.empty();
  if (parallel_allowed && expression.has_value()) {
    if (CanParallelMatch(*expression)) {
      parallel_expression.set_ref(*expression);
    } else if (
        expression->kind == parser::Expr::Kind::kAnd && CanParallelMatch(*expression->lhs)
        && expression->rhs->kind == parser::Expr::Kind::kPredicate && expression->rhs->descriptor->path_output) {
      parallel_expression.set_ref(*expression->lhs);
      parallel_output.set_ref(*expression->rhs);
    }
  }
  // Rg supplies its own content search. A native expression, when present, must still be audited.
  const bool parallel_rg = parallel_allowed && rg_output && (!expression || parallel_expression);
  const bool parallel_native = parallel_expression && HasContentMatch(*parallel_expression);
  const bool use_match_pool = parallel_rg || parallel_native;
  const auto executions = PrepareRunExecutions(
      expression, use_match_pool ? parallel_expression : mbo::types::OptionalRef<const parser::Expr>{},
      use_match_pool ? parallel_output : mbo::types::OptionalRef<const parser::Expr>{}, executor);
  if (!executions.ok()) {
    on_error("expression preparation", executions.status());
    return RunResult{.errors = 2};
  }
  const auto& serial_execution = executions->serial;
  const auto path_listing =
      serial_execution && !full_metadata && !implicit_print && !command.rg && (!fs_native_case || uniform_native_case)
          ? serial_execution->AsPathListing()
          : std::nullopt;
  options.read_only_listing = path_listing && !skip_hidden && skip_vcs_names.empty() && ignore_patterns.empty()
                              && !compare_explicit_ignore && !rooted_ignore_files.Active() && !ignore_files.Active();
  const auto& output_execution = executions->output;
  const auto serial_evaluator =
      serial_execution ? std::optional(serial_execution->MakeWorker(ExpressionWorkerRole::kCoordinator)) : std::nullopt;
  const auto output_evaluator =
      output_execution ? std::optional(output_execution->MakeWorker(ExpressionWorkerRole::kCoordinator)) : std::nullopt;
  std::optional<ParallelMatch> parallel_match;
  if (use_match_pool) {
    std::optional<ParallelContentOutput> content_output;
    if (rg_output || match_output) {
      content_output.emplace(
          ParallelContentOutput{
              .output = rg_output ? *rg_output : *match_output,
              .rg = command.rg ? mbo::types::OptionalRef<const parser::RgSearch>{*command.rg}
                               : mbo::types::OptionalRef<const parser::RgSearch>{},
              .grep = grep_options,
              .json = format == render::Format::kJsonl,
              .automatic_filename = rg_output.has_value() && rg_auto_filename,
              .root_count = roots.size(),
              .before = grep_before,
              .after = grep_after,
          });
      // Selection still runs when match output is disabled; avoid constructing unused line records.
      if (rg_output && (!grep_options.match_output || !implicit_print || any_reduction)) {
        content_output->grep.quiet = true;
      }
    }
    content::Derivation derivation;
    // Preserve lazy work for outputs that may never be consumed. A worker only derives from
    // bytes it already loaded; streaming and serial/archive paths keep their existing reads.
    if (!max_results->has_value()) {
      const auto encoding = hash::ParseEncoding(hash_encoding).value_or(hash::Encoding::kHex);
      if (any_reduction && !shards.enabled && !collections.Active()) {
        for (const auto& field : summary_templates) {
          if (field) {
            derivation.Include(field->ContentDerivation(hash_algorithm, encoding));
          }
        }
        derivation.lines |= std::ranges::any_of(histograms, [](const HistogramSpec& spec) {
          return spec.bucket == HistBucket::kLinesRange
                 || (spec.agg != HistAgg::kCount && spec.metric == HistMetric::kLines);
        });
      } else if (implicit_print && !is_tree && !match_output && !(rg_output && grep_options.match_output)) {
        if (column_templates.empty() && compiled_tmpl) {
          derivation.Include(compiled_tmpl->ContentDerivation(hash_algorithm, encoding));
        }
        for (const auto& field : column_templates) {
          derivation.Include(field.ContentDerivation(hash_algorithm, encoding));
        }
      }
    }
    parallel_match.emplace(
        parallel_expression, options.workers, collect_fuzzy_score, std::move(content_output), executions->Parallel(),
        std::move(derivation));
  }
  std::vector<OwnedVisit> pending_matches;
  // Decision-only batches retain no file bytes or rendered line records. Give them more work
  // between coordinator barriers; keep content-output batches smaller because a line is unbounded.
  const std::size_t match_batch_size = rg_output || match_output ? 256 : 1'024;
  // One collecting batch overlaps a matcher generation. Slot counts stay fixed;
  // text admission includes the owned capacity, with one oversized input alone.
  static constexpr std::size_t kPendingMatchTextBytes = 1'048'576;
  std::size_t pending_match_bytes = 0;
  bool matches_running = false;
  const auto publish_matches = [&] {
    if (!matches_running) {
      return;
    }
    matches_running = false;
    for (std::size_t index = 0; index < parallel_match->Entries().size(); ++index) {
      const auto& result = parallel_match->AwaitResult(index);
      const auto& evaluated = result.evaluation;
      const Visit visit = parallel_match->Entries().at(index).AsVisit();
      fuzzy_score = evaluated.fuzzy;
      if (evaluated.matched && parallel_output.has_value()) {
        Control control;
        EvalContext context{
            .visit = visit,
            .emit = emit,
            .fs = *visit.fs,
            .now = now,
            .tz = tz,
            .control = control,
            .path_records = action_records,
        };
        if (output_evaluator) {
          output_evaluator->Evaluate(context);
        } else {
          Evaluate(*parallel_output, context);
        }
      }
      std::map<std::string, std::string> outputs;
      finish_entry(
          visit, outputs, evaluated.matched, std::nullopt, parallel_match->TakeDerived(index),
          result.content ? mbo::types::OptionalRef<const ContentResult>{*result.content}
                         : mbo::types::OptionalRef<const ContentResult>{});
      parallel_match->ReleaseResult(index);
    }
    parallel_match->Wait();
  };
  const auto submit_matches = [&] {
    publish_matches();
    if (!pending_matches.empty()) {
      pending_matches = parallel_match->Start(std::move(pending_matches), true);
      pending_matches.clear();
      pending_match_bytes = 0;
      matches_running = true;
      if (!parallel_match->CollectNextBatch()) {
        publish_matches();
      }
    }
  };
  const auto flush_matches = [&] {
    submit_matches();
    publish_matches();
  };
  const auto reserve_match_slot = [&] {
    if (pending_matches.size() == pending_matches.capacity()) {
      pending_matches.reserve(std::min(match_batch_size, std::max(16UZ, 2 * pending_matches.capacity())));
    }
  };
  // Keep the shared matcher inside both callbacks. A separate call adds work
  // to every selected entry on walks that still need discovery filters.
  const auto visit_listing = [&] [[gnu::always_inline]] (const Visit& visit) {
    if (path_listing->Matches(visit, uniform_fold_name_case)) {
      if (path_listing->terminator == '\0') {
        // Walk borrows the entire string, including a readable trailing NUL.
        emit(std::string_view(visit.path.data(), visit.path.size() + 1));
      } else {
        action_records.EmitRecord(visit.path, path_listing->terminator, emit);
      }
      any_match = true;
    }
    return WalkAction::kContinue;
  };
  // Without discovery or pruning filters, select the listing visitor once
  // for the walk. Filtered entries use the same listing logic after selection.
  const auto walk = [&](Visitor general, WalkErrorFn report) {
    const Visitor visitor = options.read_only_listing && !discovery_filters ? Visitor(visit_listing) : general;
    return Walk(walk_fs, roots, options, visitor, report, mount_container);
  };
  const absl::Status status = walk(
      // NOLINTNEXTLINE(readability-function-cognitive-complexity): cohesive dispatch
      [&](const Visit& visit) {
        const auto rg_included = [&] { return command.rg && rg_glob_decision(visit) == ignore::Decision::kInclude; };
        // An rg include overrides hidden/ignore defaults only for matching entries. A hidden
        // ancestor that does not match still prunes its descendants, matching rg traversal.
        // Hidden filter: unless hidden files are included, drop a dotfile (basename
        // starting with '.') before any evaluation or output. A hidden directory is
        // pruned (its whole subtree skipped); a hidden file is skipped. Depth 0 is an
        // explicitly named search root, always entered -- so `xff .git` still descends.
        if (skip_hidden && visit.depth > 0 && !visit.name.empty() && visit.name.front() == '.' && !rg_included()) {
          return visit.metadata.type == vfs::FileType::kDirectory ? WalkAction::kPrune : WalkAction::kContinue;
        }
        // VCS metadata filter: prune version-control plumbing directories (--skip-vcs; `-g` implies
        // `.git`), like ripgrep / fd. Git never lists `.git` in a .gitignore -- it excludes its own
        // plumbing implicitly -- so the ignore rules alone never drop it. At any depth and
        // deliberately independent of the hidden filter, so hidden files the user keeps (`.bazelrc`,
        // `.gitignore`, ...) still show; only VCS plumbing is dropped. Depth 0 is an explicitly named
        // root, always entered, so `xff .git` still descends. `skip_vcs_names` holds the metadata
        // names (`.git`, `.hg`, ...); it is empty (this filter off) unless --skip-vcs or -g is active.
        if (!skip_vcs_names.empty() && visit.depth > 0 && skip_vcs_names.contains(visit.name) && !rg_included()) {
          return visit.metadata.type == vfs::FileType::kDirectory ? WalkAction::kPrune : WalkAction::kContinue;
        }
        // Ignore filter: drop an ignored entry before any evaluation or output. A
        // matched directory is pruned (its subtree is never walked, so this is also
        // the fast path); a matched file is simply skipped. The search root itself
        // (empty relative path) is never filtered -- the user named it. CLI
        // --exclude/--include has highest precedence, then --compare-ignore-file sources, then --ignore-file sources
        // (rooted at the file's own dir), then the auto per-directory ignore-file stack
        // (--ignore-files / -g); each later layer decides only where the earlier ones are silent.
        const bool compare_auto_ignore =
            compare_listing && compare_ignore_policy != CompareIgnorePolicy::kNone && ignore_files.Active();
        if (!ignore_patterns.empty() || compare_explicit_ignore || rooted_ignore_files.Active() || compare_auto_ignore
            || (!compare_listing && ignore_files.Active())) {
          const bool is_dir = visit.metadata.type == vfs::FileType::kDirectory;
          const std::string_view rel = RelativeTo(visit.path, visit.root);
          if (!rel.empty()) {
            ignore::Decision decision = ignore_patterns.Match(rel, is_dir);
            if (decision == ignore::Decision::kDefault && compare_explicit_ignore) {
              decision = compare_ignore_files->Match(rel, is_dir);
            }
            if (decision == ignore::Decision::kDefault && rooted_ignore_files.Active()) {
              decision = rooted_ignore_files.Decide(AbsoluteDir(visit.path), is_dir);
            }
            if (decision == ignore::Decision::kDefault && compare_auto_ignore) {
              const auto from_policy = [&](std::size_t side) {
                return ignore_files.DecideUsingRoot(visit.path, visit.root, command.roots.at(side), is_dir);
              };
              switch (compare_ignore_policy) {
                case CompareIgnorePolicy::kNone:
                case CompareIgnorePolicy::kRespective:
                  decision = ignore_files.Decide(visit.path, visit.root, is_dir);
                  break;
                case CompareIgnorePolicy::kLeft: decision = from_policy(0); break;
                case CompareIgnorePolicy::kRight: decision = from_policy(1); break;
                case CompareIgnorePolicy::kUnion: {
                  const ignore::Decision left = from_policy(0);
                  const ignore::Decision right = from_policy(1);
                  decision = left == ignore::Decision::kIgnore || right == ignore::Decision::kIgnore
                                 ? ignore::Decision::kIgnore
                             : left == ignore::Decision::kInclude || right == ignore::Decision::kInclude
                                 ? ignore::Decision::kInclude
                                 : ignore::Decision::kDefault;
                  break;
                }
              }
            } else if (decision == ignore::Decision::kDefault && !compare_listing && ignore_files.Active()) {
              decision = ignore_files.Decide(visit.path, visit.root, is_dir);
            }
            if (decision == ignore::Decision::kIgnore) {
              return is_dir ? WalkAction::kPrune : WalkAction::kContinue;
            }
          }
        }
        const bool parallel_entry =
            parallel_match && !visit.dived && !visit.fs_owner && visit.metadata.source != vfs::Source::kArchiveMember;
        if (!type_selected(visit)) {
          return WalkAction::kContinue;
        }
        if (path_listing) {
          return visit_listing(visit);
        }
        if (parallel_entry) {
          // The last constructed slot is a transit record until its actual text
          // capacity is admitted. Only a full predecessor needs an ownership move.
          reserve_match_slot();
          pending_matches.emplace_back(visit);
          const auto text_bytes = pending_matches.back().TextStorageBytes();
          if (pending_matches.size() > 1
              && text_bytes > kPendingMatchTextBytes - std::min(pending_match_bytes, kPendingMatchTextBytes)) {
            OwnedVisit entry(std::move(pending_matches.back()));
            pending_matches.pop_back();
            submit_matches();
            reserve_match_slot();
            pending_matches.push_back(std::move(entry));
          }
          pending_match_bytes += text_bytes;
          if (pending_matches.size() >= match_batch_size || pending_match_bytes >= kPendingMatchTextBytes) {
            submit_matches();
          }
          return WalkAction::kContinue;
        }
        if (parallel_match) {
          flush_matches();  // Emit queued host results before this serial archive entry.
        }
        Control control;
        std::vector<std::string> captures;           // -regex groups for this entry; consumed by gated -exec {0}..{N}
        std::map<std::string, std::string> outputs;  // -capture results for this entry; read by {capture.NAME}
        // Resolve native case only when a reached predicate needs the distinction. No device
        // observation is required when exact and folded glob results already agree.
        std::optional<bool> native_fold;
        const auto resolve_name_case = [&] {
          if (native_fold) {
            return *native_fold;
          }
          control.metadata_error = visit.EnsureMetadata();
          if (!control.metadata_error.ok()) {
            return false;
          }
          auto [it, inserted] = case_sensitive_by_dev.try_emplace(visit.metadata.dev, true);
          if (inserted) {
            it->second = ProbeEntryCaseSensitivity(walk_fs, visit).value_or(true);
          }
          native_fold = !it->second;
          return *native_fold;
        };
        // The entry's colour, from the one palette this run resolved: used by the plain listing below
        // and by -ls's name column, so the two cannot disagree about what a file looks like.
        const std::string_view entry_color = colorize ? palette.CodeFor(
                                                            visit.name, visit.metadata.type, visit.metadata.mode,
                                                            language_snapshot->TerminalColorForName(visit.name))
                                                      : std::string_view();
        // -fuzzy / -ifuzzy leave their score here for {fuzzy}; cleared per entry so a name that runs
        // no fuzzy test renders empty rather than inheriting the previous entry's score.
        fuzzy_score.reset();
        hash_verification.reset();
        // Ordinary entries do not need deferred memo storage; unresolved result-set
        // predicates keep their own memo while sharing the immutable initial decisions.
        std::optional<EvaluationMemo> evaluation_memo;
        std::optional<DeferredEvaluation> deferred;
        if (!deferred_nodes.empty()) {
          deferred.emplace(
              DeferredEvaluation{
                  .decisions = initial_deferred_decisions,
                  .memo = evaluation_memo.emplace(),
              });
        }
        EvalContext eval_context{
            .visit = visit,
            .emit = emit,
            .emit_file = emit_file,
            .dry_run = safety.dry_run,
            .archive_mutations = safety.ArchiveMutations(),
            .emit_ls_row = emit_ls_row,
            .ls_color = entry_color,
            .ls_size_units = human,
            // The entry's OWN filesystem, so a predicate that reads a member reads it out of the
            // container rather than looking for `a.tar!x` on disk and finding nothing.
            .fs = visit.fs.has_value() ? *visit.fs : walk_fs,
            .now = now,
            .tz = tz,
            .time_format = time_format,
            .zone_suffix = zone_suffix,
            .block_size = block_size,
            .fold_name_case = uniform_fold_name_case,
            .resolve_name_case = fs_native_case && !uniform_native_case
                                     ? std::optional<absl::FunctionRef<bool()>>(resolve_name_case)
                                     : std::nullopt,
            .fuzzy_score = collect_fuzzy_score ? mbo::types::OptionalRef{fuzzy_score}
                                               : mbo::types::OptionalRef<std::optional<int>>{},
            .fuzzy_workspace = fuzzy_workspace,
            .hash_verification = hash_verification_summary ? mbo::types::OptionalRef{hash_verification}
                                                           : mbo::types::OptionalRef<std::optional<bool>>{},
            .deferred = deferred ? mbo::types::OptionalRef{*deferred} : mbo::types::OptionalRef<DeferredEvaluation>{},
            .grep = grep_options,
            .grep_json = format == render::Format::kJsonl,
            .grep_before = grep_before,
            .grep_after = grep_after,
            .diff_algorithm = diff_algorithm,
            .diff_ignore = diff_ignore,
            .diff_ignore_matching = diff_ignore_matching,
            .diff_format = diff_format,
            .diff_context = diff_context,
            .diff_configurations = diff_configurations,
            .diff_paths = *diff_paths,
            .diff_destinations = diff_destinations,
            .hash_algorithm = hash_algorithm,
            .hash_encoding = hash_encoding,
            .control = control,
            .exec_fields = exec_fields,
            .captures =
                exec_fields ? mbo::types::OptionalRef{captures} : mbo::types::OptionalRef<std::vector<std::string>>{},
            .defines = defines,
            .outputs = outputs,
            .first_counts = first_counts,
            .collections = collections,
            .confirm = confirm,
            .exec_batches = exec_batches,
            .parallel_exec = options.workers > 1 ? mbo::types::OptionalRef{parallel_exec}
                                                 : mbo::types::OptionalRef<exec::ParallelExec>{},
            .extract = archive_extract ? mbo::types::OptionalRef{extracted_members}
                                       : mbo::types::OptionalRef<ExtractedMembers>{},
            .mounts = mounted_containers,
            .archive_deletions = archive_delete ? mbo::types::OptionalRef{archive_deletions}
                                                : mbo::types::OptionalRef<std::vector<std::string>>{},
            .path_records = action_records,
        };
        const EvaluationResult evaluated = serial_evaluator ? serial_evaluator->Evaluate(eval_context)
                                           : expression     ? EvaluateDeferred(*expression, eval_context)
                                                            : EvaluationResult{.matched = true};
        if (!control.output_error.ok()) {
          diff_output_failed = true;
          ++errors;
          on_error(visit.path, control.output_error);
          return WalkAction::kStop;
        }
        if (!control.metadata_error.ok()) {
          if (!(options.ignore_readdir_race && absl::IsNotFound(control.metadata_error))) {
            ++errors;
            on_error(visit.path, control.metadata_error);
          }
          return WalkAction::kContinue;
        }
        if (evaluated.deferred) {
          deferred_candidates.push_back({
              .entry = OwnedVisit(visit),
              .captures = std::move(captures),
              .outputs = std::move(outputs),
              .memo = std::move(evaluation_memo).value(),
              .decisions = {},
              .hash_verification = hash_verification,
              .waiting_at = evaluated.waiting_at.value(),
              .score = evaluated.fuzzy.value_or(0),
              .order = deferred_order++,
          });
        } else {
          if (evaluated.unknown) {
            ++errors;
            on_error(
                visit.path, absl::FailedPreconditionError(
                                "incomplete dry run: command result unavailable; remaining expression skipped"));
          } else {
            finish_entry(visit, outputs, evaluated.matched, hash_verification, std::move(eval_context.content));
          }
        }
        if (!control.mutation_error.ok()) {
          ++errors;
          on_error(visit.path, control.mutation_error);
        }
        if (!control.unsupported.empty() && !unsupported_reported) {
          unsupported_reported = true;  // once per run, not per entry
          if (skip_unsupported) {
            on_error(visit.path, absl::FailedPreconditionError(absl::StrCat(control.unsupported, " (skipped)")));
          } else {
            on_error(
                visit.path, absl::FailedPreconditionError(
                                absl::StrCat(control.unsupported, "; use --skip-unsupported to skip such entries")));
            ++errors;  // impossible task -> hard error (exit 2)
          }
        }
        if (control.quit) {
          return WalkAction::kStop;
        }
        if (control.prune) {
          return WalkAction::kPrune;
        }
        return WalkAction::kContinue;
      },
      [&](std::string_view path, absl::Status error_status) {
        flush_matches();  // Earlier content errors/output precede this traversal error.
        ++errors;
        on_error(path, error_status);
      });
  if (!status.ok()) {
    ++errors;  // Fatal traversal error (none today; per-path errors handled above).
  }

  flush_matches();
  if (diff_output_failed) {
    return RunResult{.errors = errors, .any_match = any_match};
  }

  // Resolve one deferred frontier at a time. A decision may expose another result-set predicate
  // farther right; replay stops there and the next round resolves that node's independent cohort.
  // Completed-prefix memo entries keep stateful tests and actions before each frontier single-shot.
  while (!deferred_candidates.empty()) {
    const auto scheme_allowed = [&](shard::Scheme scheme) {
      return scheme == shard::Scheme::kCustom || shards.schemes.empty()
             || absl::c_linear_search(shards.schemes, scheme);
    };
    errors += ResolveDeferredRound(
        deferred_candidates, deferred_node_order, shard_matcher_ref, shard_dedup, scheme_allowed,
        /*report_dedup_errors=*/!group_matched_shards);
    std::vector<DeferredCandidate> next_round;
    next_round.reserve(deferred_candidates.size());
    for (DeferredCandidate& candidate : deferred_candidates) {
      const Visit visit = candidate.entry.AsVisit();
      Control control;
      bool fold_name_case = uniform_fold_name_case;
      if (fs_native_case && !uniform_native_case) {
        auto [it, inserted] = case_sensitive_by_dev.try_emplace(visit.metadata.dev, true);
        if (inserted) {
          it->second = walk_fs.IsCaseSensitive(visit.path).value_or(true);
        }
        fold_name_case = !it->second;
      }
      const std::string_view entry_color = colorize ? palette.CodeFor(
                                                          visit.name, visit.metadata.type, visit.metadata.mode,
                                                          language_snapshot->TerminalColorForName(visit.name))
                                                    : std::string_view();
      fuzzy_score.reset();
      DeferredEvaluation deferred{.decisions = candidate.decisions, .memo = candidate.memo};
      EvalContext eval_context{
          .visit = visit,
          .emit = emit,
          .emit_file = emit_file,
          .dry_run = safety.dry_run,
          .archive_mutations = safety.ArchiveMutations(),
          .emit_ls_row = emit_ls_row,
          .ls_color = entry_color,
          .ls_size_units = human,
          .fs = visit.fs.has_value() ? *visit.fs : walk_fs,
          .now = now,
          .tz = tz,
          .time_format = time_format,
          .zone_suffix = zone_suffix,
          .block_size = block_size,
          .fold_name_case = fold_name_case,
          .fuzzy_score = fuzzy_score,
          .fuzzy_workspace = fuzzy_workspace,
          .hash_verification = hash_verification_summary ? mbo::types::OptionalRef{candidate.hash_verification}
                                                         : mbo::types::OptionalRef<std::optional<bool>>{},
          .deferred = deferred,
          .grep = grep_options,
          .grep_json = format == render::Format::kJsonl,
          .grep_before = grep_before,
          .grep_after = grep_after,
          .diff_algorithm = diff_algorithm,
          .diff_ignore = diff_ignore,
          .diff_ignore_matching = diff_ignore_matching,
          .diff_format = diff_format,
          .diff_context = diff_context,
          .diff_configurations = diff_configurations,
          .diff_paths = *diff_paths,
          .diff_destinations = diff_destinations,
          .hash_algorithm = hash_algorithm,
          .hash_encoding = hash_encoding,
          .control = control,
          .exec_fields = exec_fields,
          .captures = exec_fields ? mbo::types::OptionalRef{candidate.captures}
                                  : mbo::types::OptionalRef<std::vector<std::string>>{},
          .defines = defines,
          .outputs = candidate.outputs,
          .first_counts = first_counts,
          .collections = collections,
          .confirm = confirm,
          .exec_batches = exec_batches,
          .parallel_exec = options.workers > 1 ? mbo::types::OptionalRef{parallel_exec}
                                               : mbo::types::OptionalRef<exec::ParallelExec>{},
          .extract = archive_extract ? mbo::types::OptionalRef{extracted_members}
                                     : mbo::types::OptionalRef<ExtractedMembers>{},
          .mounts = mounted_containers,
          .archive_deletions = archive_delete ? mbo::types::OptionalRef{archive_deletions}
                                              : mbo::types::OptionalRef<std::vector<std::string>>{},
          .path_records = action_records,
      };
      const EvaluationResult evaluated =
          serial_evaluator ? serial_evaluator->Evaluate(eval_context) : EvaluateDeferred(*expression, eval_context);
      if (!control.output_error.ok()) {
        ++errors;
        on_error(visit.path, control.output_error);
        return RunResult{.errors = errors, .any_match = any_match};
      }
      if (evaluated.deferred) {
        candidate.waiting_at = evaluated.waiting_at.value();
        candidate.score = evaluated.fuzzy.value_or(0);
        next_round.push_back(std::move(candidate));
      } else {
        if (evaluated.unknown) {
          ++errors;
          on_error(
              visit.path, absl::FailedPreconditionError(
                              "incomplete dry run: command result unavailable; remaining expression skipped"));
        } else {
          finish_entry(
              visit, candidate.outputs, evaluated.matched, candidate.hash_verification,
              std::move(eval_context.content));
        }
      }
      if (!control.mutation_error.ok()) {
        ++errors;
        on_error(visit.path, control.mutation_error);
      }
      if (!control.unsupported.empty() && !unsupported_reported) {
        unsupported_reported = true;
        if (skip_unsupported) {
          on_error(visit.path, absl::FailedPreconditionError(absl::StrCat(control.unsupported, " (skipped)")));
        } else {
          on_error(
              visit.path, absl::FailedPreconditionError(
                              absl::StrCat(control.unsupported, "; use --skip-unsupported to skip such entries")));
          ++errors;
        }
      }
    }
    deferred_candidates = std::move(next_round);
  }

  // Flush any -ls rows still buffered for alignment (a run shorter than the --buffer
  // window, or --buffer=all). No-op when -ls was not used or nothing remains.
  if (const std::string ls_tail = ls_buffer.Flush(); !ls_tail.empty()) {
    emit(ls_tail);
  }

  // Flush the buffered tabular formats (--format=aligned/markdown): emit whatever the
  // TableStream still holds (a run shorter than the --buffer window, or --buffer=all), plus a
  // header-only table when nothing matched. A no-op once the window already streamed everything.
  if (rank_by_score) {
    EmitRanked(ranked, emit);
  }
  if (table_stream.has_value()) {
    if (const std::string table = table_stream->Flush(); !table.empty()) {
      emit(table);
    }
  }

  // Render the tree (--format=tree) now that every matched path has been spliced in.
  if (tree.has_value()) {
    if (const std::string rendered = tree->Render(); !rendered.empty()) {
      emit(rendered);
    }
  }

  // -j>1: reap every concurrent `-exec/-execdir ... ;` child still running. find's
  // `;` form is a predicate -- a nonzero exit makes only the action false, it does
  // NOT affect find's exit status (verified against BSD/GNU find) -- so the drained
  // failure count is intentionally discarded here, keeping -j N identical to the
  // synchronous -j 1 path. The `+` batch form is the one that does count failures,
  // and it runs through exec_batches just below. A no-op when nothing was launched.
  parallel_exec.Drain();

  // `-exec/-execdir ... +`: now that the walk is done, run each batch node's
  // accumulated items in ARG_MAX chunks -- -exec once over the global ("") bucket,
  // -execdir once per directory bucket (cwd = that dir). A nonzero exit is a
  // per-command error, as for `;`.
  for (const auto& [node, by_dir] : exec_batches) {
    const parser::Expr& expr = node.Get();
    const bool execdir = expr.descriptor->execute_in_directory;
    for (const auto& [dir, items] : by_dir) {
      const bool ok = execdir ? exec::ExecuteBatchInDir(expr.args, items, dir) : exec::ExecuteBatch(expr.args, items);
      if (!ok) {
        ++errors;
        on_error(expr.descriptor->name, absl::UnknownError("batched command exited non-zero"));
      }
    }
  }

  // --archive-mount: say ONCE that mounting could not happen, so a run that silently extracted
  // instead is not mistaken for one that mounted. Not an error: falling back is the flag's
  // documented behaviour, which is what makes it safe to keep in a config file.
  if (!mounted_containers.DegradeReason().empty()) {
    std::cerr << absl::StreamFormat("xff: --archive-mount: %s\n", mounted_containers.DegradeReason());
  }

  // --archive-delete: rewrite each container without the members `-delete` matched. Grouped by
  // container and applied once per container, so an archive is rewritten a single time however many
  // of its members matched - and only now, with the walk (and its open readers) finished.
  if (!archive_deletions.empty()) {
    errors += FlushArchiveDeletions(
        archive_deletions, member_path_options, safety.ArchiveMutations(), dry_run, emit, on_error);
  }

  // --pack: write the archive, now that the walk has produced every member and released the readers
  // it held. All or nothing by construction (the writer renames into place), so an error here leaves
  // no file behind and an existing one untouched.
  if (pack_target.has_value()) {
    if (pack_saw_member) {
      ++errors;
      on_error(
          "--pack", absl::UnimplementedError(
                        absl::StrCat(
                            "refusing to write ", *pack_target,
                            ": the expression matched a member of another archive, and re-packing members is not"
                            " supported yet; narrow the expression or turn diving off with -z-")));
    } else {
      const absl::Status packed = PackOrPreview(
          *pack_target, pack_files,
          archive::PackOptions{
              .options = *pack_options,
              .duplicates = *pack_duplicates,
              .mutations = safety.ArchiveMutations(),
          },
          dry_run, emit);
      if (!packed.ok()) {
        ++errors;
        on_error("--pack", packed);
      }
    }
  }

  // --shards: group each directory's matches into logical sets once (reused by the listing below).
  // When --summary / --histogram are also active, each set feeds them as ONE aggregated unit (its
  // size is the set total, {shard} its shard count) and each non-shard file as itself, so the
  // reductions aggregate per logical set. The walk skipped the per-file feed in shard mode.
  struct GroupedDir {
    std::string prefix;
    std::vector<shard::ShardSet> sets;
    std::vector<std::string> passthrough;  // non-shard basenames (owned), sorted
  };

  std::vector<GroupedDir> shard_groups;
  if (group_matched_shards) {
    const auto scheme_allowed = [&](shard::Scheme scheme) {
      return scheme == shard::Scheme::kCustom || shards.schemes.empty()
             || absl::c_linear_search(shards.schemes, scheme);
    };
    // Accumulate one logical unit into the summary / histogram sinks, mirroring the per-file feed the
    // walk skips in shard mode. `visit` carries the unit's size (a set's total); `shard_count`
    // populates {shard} (nullopt for a non-shard file). A kLines histogram reads the representative
    // only (per-set line summing is a v2 concern with the reassembled view).
    // Feed one logical unit (a set, or a non-shard file) into both sinks; `shard_count` -> {shard}.
    const auto feed_unit = [&](const Visit& visit, std::optional<std::int64_t> shard_count) {
      const std::string link;
      const ContentSnapshot content;
      const fields::RenderContext key_ctx{
          .path = visit.path,
          .root = visit.root,
          .link_target = link,
          .metadata = visit.metadata,
          .depth = visit.depth,
          .fs = visit.fs.has_value() ? *visit.fs : walk_fs,
          .content = content,
          .tz = tz,
          .time_format = time_format,
          .zone_suffix = zone_suffix,
          .hash_algorithm = hash_algorithm,
          .hash_encoding = hash_encoding,
          .defines = defines,
          .shard_count = shard_count,
      };
      FeedSummaries(summaries, summary_templates, summary_cells, key_ctx, visit);
      FeedHistograms(histograms, histogram_cells, visit, *visit.fs, content);
    };
    const bool feed = !summaries.empty() || !histograms.empty();
    for (const auto& [dir, files] : shard_buckets) {
      GroupedDir group;
      group.prefix = dir.empty() ? std::string() : absl::StrCat(dir, "/");
      std::vector<shard::ShardFile> shard_files;
      std::map<std::string_view, const ShardBufFile*> by_name;
      for (const ShardBufFile& file : files) {
        by_name.emplace(file.name, &file);
        const std::optional<shard::Match> match = shard_matcher->Decode(file.name);
        if (file.metadata.type == vfs::FileType::kRegular && match.has_value() && scheme_allowed(match->scheme)) {
          shard_files.push_back({.name = file.name, .size = file.size, .mode = file.mode, .mtime = file.mtime});
        } else {
          group.passthrough.push_back(file.name);
        }
      }
      group.sets = shard::GroupShards(shard_files, *shard_matcher, shard_dedup);
      const auto synth = [&walk_fs](const ShardBufFile& rec, std::string_view path, const vfs::Metadata& md) {
        return Visit{
            .path = path,
            .name = rec.name,
            .root = rec.root,
            .depth = rec.depth,
            .metadata = md,
            .fs = walk_fs,
        };
      };
      for (const shard::ShardSet& set : group.sets) {
        // --shards-dedup=error: a same-index duplicate is ambiguous, so report it and fail the run.
        if (shard_dedup == shard::Dedup::kError) {
          errors += ReportShardDuplicateErrors(set, group.prefix);
        }
        if (feed) {
          const ShardBufFile& rec = *by_name.at(ShardRepresentativePath(set));
          vfs::Metadata md = rec.metadata;
          md.size = set.total_size;  // {size} and size-based buckets aggregate across the set
          const std::string path = absl::StrCat(group.prefix, rec.name);
          feed_unit(synth(rec, path, md), static_cast<std::int64_t>(set.members.size()));
        }
      }
      if (feed) {
        for (const std::string& name : group.passthrough) {
          const ShardBufFile& rec = *by_name.at(name);
          const std::string path = absl::StrCat(group.prefix, rec.name);
          feed_unit(synth(rec, path, rec.metadata), std::nullopt);
        }
      }
      absl::c_sort(group.passthrough);
      shard_groups.push_back(std::move(group));
    }
  }

  if (const int collect_status = FinishCollections(
          collections, on_error, summaries, summary_templates, summary_cells, histograms, histogram_cells,
          CollectionRenderDefaults{
              .fs = walk_fs,
              .tz = tz,
              .time_format = time_format,
              .zone_suffix = zone_suffix,
              .hash_algorithm = hash_algorithm,
              .hash_encoding = hash_encoding,
              .defines = defines,
          },
          CollectionShardPolicy{.config = shards, .matcher = shard_matcher_ref, .dedup = shard_dedup});
      collect_status != 0) {
    return RunResult{.errors = collect_status + rg_errors, .any_match = any_match};
  }

  if (comparison_summaries.has_value()) {
    *comparison_summaries = std::move(summary_cells);
  } else {
    if (IsDelimitedSummary(format) && !summaries.empty() && !HasGlobal(command.globals, "--no-header")) {
      emit(render::SummaryExport().Header(format));
    }
    for (const std::string& scope : scopes) {
      if (scope == "all") {
        if (absl::c_any_of(
                command.globals, [](std::string_view flag) { return flag.starts_with("--summary-scope="); })) {
          EmitScopedSummaries(
              command.globals, summaries, CombinedSummaryTables(summary_cells), format, human, scope, "", emit);
        } else {
          EmitSummaries(command.globals, summaries, CombinedSummaryTables(summary_cells), format, human, emit);
        }
      } else {
        for (const std::string& root : roots) {
          SummaryTables tables(summaries.size());
          if (const auto found = summary_cells.partitions.find(root); found != summary_cells.partitions.end()) {
            for (const auto& [path, source] : found->second) {
              MergeSummaryTables(tables, source);
            }
          }
          EmitScopedSummaries(command.globals, summaries, tables, format, human, "root", root, emit);
        }
      }
    }
  }

  // --histogram: after any --summary table, emit each histogram's bars (or jsonl rows), in the
  // order the flags were given. Bars scale to the tallest bucket; --top keeps the N tallest.
  // Unicode block bars on a UTF-8 locale (--unicode), ASCII '#' otherwise.
  if (!histograms.empty()) {
    const bool unicode = ResolveUnicode(command.globals);
    const std::optional<std::size_t> top = ResolveTop(command.globals);
    const unsigned precision = ResolveSummaryPrecision(command.globals);
    const std::size_t bar_width = ResolveHistogramWidth(command.globals);

    struct Bar {
      std::string label;
      HistValue value;
    };

    for (std::size_t i = 0; i < histograms.size(); ++i) {
      const bool numeric = IsNumericBucket(histograms[i].bucket);
      std::vector<Bar> bars;
      double max_scale = 0;
      // The map iterates in key order, i.e. the ascending range order for a numeric bucket.
      for (const auto& [key, cell] : histogram_cells[i]) {
        HistValue value = HistMeasureValue(histograms[i].agg, cell, precision);
        max_scale = std::max(max_scale, value.scale);
        bars.push_back(Bar{.label = cell.label, .value = std::move(value)});
      }
      // A categorical bucket sorts by bar height (tallest first) and honors --top; a numeric-range
      // bucket keeps the ascending range order (a distribution) and shows every range.
      if (!numeric) {
        absl::c_sort(bars, [](const Bar& lhs, const Bar& rhs) {
          if (lhs.value.scale > rhs.value.scale) {
            return true;
          }
          if (lhs.value.scale < rhs.value.scale) {
            return false;
          }
          return lhs.label < rhs.label;
        });
        if (top.has_value() && bars.size() > *top) {
          bars.resize(*top);
        }
      }
      if (format == render::Format::kJsonl) {
        for (const Bar& bar : bars) {
          emit(
              absl::StrCat(
                  "{\"histogram\":", render::JsonValue(histograms[i].label),
                  ",\"bucket\":", render::JsonValue(bar.label), ",\"value\":", bar.value.json, "}\n"));
        }
        continue;
      }
      if (format == render::Format::kMarkdown) {
        const bool with_header = !HasGlobal(command.globals, "--no-header");
        if (with_header) {
          emit(absl::StrCat("\n## Histogram ", histograms[i].label, "\n"));
        }
        render::TableStream table(
            format, {"bucket", "value"}, with_header, render::TableStream::kAll, 0,
            {format::Align::kLeft, format::Align::kRight});
        for (const Bar& bar : bars) {
          static_cast<void>(table.Add({bar.label, bar.value.text}));
        }
        emit(absl::StrCat("\n", table.Flush(), "\n"));
        continue;
      }
      // Text bars: the label left-padded to the widest, the value right-aligned, then the bar. The
      // bar is last so its Unicode width never disturbs the aligned columns.
      std::size_t label_width = 0;
      std::size_t value_width = 0;
      for (const Bar& bar : bars) {
        label_width = std::max(label_width, bar.label.size());
        value_width = std::max(value_width, bar.value.text.size());
      }
      for (const Bar& bar : bars) {
        const double fraction = max_scale == 0 ? 0.0 : bar.value.scale / max_scale;
        emit(
            absl::StrCat(
                bar.label, std::string(label_width - bar.label.size(), ' '), "  ",
                format::PadLeft(bar.value.text, value_width), "  ", HistogramBar(fraction, bar_width, unicode), "\n"));
      }
    }
  }

  // --shards: collapse each directory's matched files into logical shard sets (one line per set) and
  // list the non-shard matches unchanged. A file whose scheme is not selected is treated as non-shard.
  // --shards-show picks each set's line (representative path / wildcard / wildcard + count), and an
  // incomplete set is annotated `(present/expected - INCOMPLETE)`; see RenderShardSet.
  if (!shards.enabled) {
    return RunResult{.errors = errors + rg_errors, .any_match = any_match};
  }
  // The one-line listing prints only when no --summary / --histogram is active; those aggregate the
  // sets and are the terminal output (like --summary replacing the plain listing). The sets were
  // grouped once above (shard_groups), so this just renders them per --shards-show and lists the
  // non-shard matches unchanged.
  if (!summaries.empty() || !histograms.empty()) {
    return RunResult{.errors = errors + rg_errors, .any_match = any_match};
  }
  for (const GroupedDir& group : shard_groups) {
    for (const shard::ShardSet& set : group.sets) {
      emit(absl::StrCat(RenderShardSet(set, group.prefix, shard_show), "\n"));
    }
    for (const std::string& name : group.passthrough) {  // already sorted
      emit(absl::StrCat(group.prefix, name, "\n"));
    }
  }
  return RunResult{.errors = errors + rg_errors, .any_match = any_match};
}

bool HasSummaryExportOutput(const parser::Expr& expression, bool dry_run) {
  if (expression.descriptor.has_value()) {
    const auto& descriptor = *expression.descriptor;
    const bool silent_diff = descriptor.binding == registry::Binding::kStyle && expression.diff_style == "none";
    if ((descriptor.stdout_output && !silent_diff)
        || (dry_run && (descriptor.writes_file || descriptor.safety != registry::Safety::kNone))) {
      return true;
    }
  }
  return (expression.lhs && HasSummaryExportOutput(*expression.lhs, dry_run))
         || (expression.rhs && HasSummaryExportOutput(*expression.rhs, dry_run));
}

absl::Status ValidateSummaryExport(const parser::Command& command, bool compare) {
  if (!IsDelimitedSummary(ResolveFormat(command.globals)) || ResolveSummaries(command.globals, compare).empty()) {
    return absl::OkStatus();
  }
  const bool dry_run = HasGlobal(command.globals, "--dry-run");
  const bool pack_preview = dry_run && std::ranges::any_of(command.globals, [](std::string_view flag) {
                              return flag.starts_with("--pack=");
                            });
  if (pack_preview || (command.expression && HasSummaryExportOutput(*command.expression, dry_run))) {
    return absl::InvalidArgumentError(
        "CSV/TSV summary export cannot mix action output or dry-run previews into its rows");
  }
  if (compare) {
    MBO_ASSIGN_OR_RETURN(const auto selection, ResolveTreeCompareSelection(command.globals));
    if (selection.left_only || selection.right_only || selection.identical || selection.different) {
      return absl::InvalidArgumentError(
          "CSV/TSV summary export requires --compare-select=none; --compare=summary selects it automatically");
    }
  }
  return absl::OkStatus();
}

std::set<registry::ModifierConsumer> ReductionConsumers(
    const std::vector<SummarySpec>& summaries,
    const std::vector<HistogramSpec>& histograms,
    render::Format format) {
  using registry::ModifierConsumer;
  std::set<ModifierConsumer> consumers;
  if (!summaries.empty()
      || std::ranges::any_of(histograms, [](const HistogramSpec& spec) { return spec.agg == HistAgg::kMean; })) {
    consumers.insert(ModifierConsumer::kPrecisionReduction);
  }
  if (std::ranges::any_of(histograms, [](const HistogramSpec& spec) { return !IsNumericBucket(spec.bucket); })
      || std::ranges::any_of(
          summaries, [](const SummarySpec& summary) { return summary.mode != SummaryMode::kCompare; })) {
    consumers.insert(ModifierConsumer::kRankedReduction);
  }
  if (!histograms.empty() && (format == render::Format::kPlain || format == render::Format::kAligned)) {
    consumers.insert(ModifierConsumer::kHistogramBars);
  }
  return consumers;
}

bool IsTreeComparison(const std::vector<std::string>& globals) {
  return absl::c_any_of(
      globals, [](std::string_view global) { return global == "--compare" || global.starts_with("--compare="); });
}

std::set<registry::ModifierConsumer> HashConsumers(hash::DefaultUsage defaults) {
  std::set<registry::ModifierConsumer> consumers;
  if (defaults.algorithm) {
    consumers.insert(registry::ModifierConsumer::kHashAlgorithm);
  }
  if (defaults.encoding) {
    consumers.insert(registry::ModifierConsumer::kHashEncoding);
  }
  return consumers;
}

std::set<registry::ModifierConsumer> PredicateHashConsumers(
    const parser::Expr& expr,
    bool exec_fields,
    bool grep_suppresses_template) {
  std::set<registry::ModifierConsumer> consumers;
  if (expr.grep_template != nullptr && !grep_suppresses_template) {
    consumers.merge(HashConsumers(expr.grep_template->HashDefaultsUsed()));
  }
  if (expr.descriptor->binding == registry::Binding::kHash) {
    const auto spec = hash::ParseSpec(expr.hash_spec, "sha256");
    if (spec.has_value()) {
      consumers.merge(HashConsumers(spec->defaults));
    }
  }
  const auto& expansion = expr.descriptor->argument_fields;
  if (expansion.syntax == registry::ArgumentFields::Syntax::kNone || (expansion.requires_exec_fields && !exec_fields)
      || expansion.first >= expr.args.size()) {
    return consumers;
  }
  const absl::Span<const std::string> args = expr.args;
  for (const std::string& arg :
       args.subspan(expansion.first, expansion.remaining ? args.size() - expansion.first : 1)) {
    if (expansion.syntax == registry::ArgumentFields::Syntax::kPrintf) {
      for (const auto& field : fields::PrintfTemplates(arg)) {
        consumers.merge(HashConsumers(field.HashDefaultsUsed()));
      }
    } else {
      consumers.merge(HashConsumers(fields::Template::Compile(arg).HashDefaultsUsed()));
    }
  }
  return consumers;
}

std::set<registry::ModifierConsumer> ExpressionConsumers(
    const parser::Expr& expr,
    bool grep_suppresses_template,
    mbo::diff::DiffOptions::OutputFormat diff_format,
    bool exec_fields) {
  using registry::ModifierConsumer;
  std::set<ModifierConsumer> consumers;
  if (expr.descriptor.has_value()) {
    consumers.merge(PredicateHashConsumers(expr, exec_fields, grep_suppresses_template));
    const ModifierConsumer consumer = expr.descriptor->modifier_consumer;
    if (consumer != ModifierConsumer::kNone) {
      consumers.insert(consumer);
    }
    if (consumer == ModifierConsumer::kGrep && !grep_suppresses_template) {
      consumers.insert(ModifierConsumer::kGrepLines);
    }
    if (consumer == ModifierConsumer::kFileDiff) {
      consumers.insert(ModifierConsumer::kDiffComputation);
      if (expr.diff_style != "none") {
        consumers.insert(ModifierConsumer::kDiffPaths);
      }
      const DiffDefaultDependencies defaults = InspectDiffDefaults(expr.diff_style, diff_format);
      if (defaults.format) {
        consumers.insert(ModifierConsumer::kDefaultDiffFormat);
      }
      if (defaults.context) {
        consumers.insert(ModifierConsumer::kFileDiffContext);
        consumers.insert(ModifierConsumer::kDiffContext);
      }
    }
    if (consumer == ModifierConsumer::kShardStatus) {
      consumers.insert(ModifierConsumer::kShardGrouping);
    }
  }
  if (expr.lhs) {
    consumers.merge(ExpressionConsumers(*expr.lhs, grep_suppresses_template, diff_format, exec_fields));
  }
  if (expr.rhs) {
    consumers.merge(ExpressionConsumers(*expr.rhs, grep_suppresses_template, diff_format, exec_fields));
  }
  return consumers;
}

// Validate formats shared by summary and histogram output before any actions run.
absl::Status ValidateReductionFormat(const std::vector<std::string>& globals, bool compare, bool has_histograms) {
  const bool has_summary = !ResolveSummaries(globals, compare).empty();
  if (has_summary || has_histograms) {
    const auto format = ResolveFormat(globals);
    if (has_summary && !has_histograms && IsDelimitedSummary(format)) {
      return absl::OkStatus();
    }
    if (format != render::Format::kPlain && format != render::Format::kAligned && format != render::Format::kJsonl
        && format != render::Format::kMarkdown) {
      return absl::InvalidArgumentError(
          absl::StrCat(
              has_summary ? "summary tables" : "histograms",
              " require --format=plain, aligned, jsonl, or markdown; "
              "CSV/TSV support summaries only; nul and tree are listing formats"));
    }
  }
  return absl::OkStatus();
}

bool HasBuiltinContentOutput(const parser::Expr& expr, bool count) {
  if (expr.kind == parser::Expr::Kind::kPredicate) {
    return expr.descriptor->content_output && (count || expr.grep_template == nullptr);
  }
  return (expr.lhs && HasBuiltinContentOutput(*expr.lhs, count))
         || (expr.rhs && HasBuiltinContentOutput(*expr.rhs, count));
}

// Refuse ignored or misleading reduction controls before either comparison side can run actions.
absl::Status ValidateSummaryOptions(const std::vector<std::string>& globals, bool compare, bool has_histograms) {
  for (const std::string& global : globals) {
    constexpr std::string_view kPrecision = "--summary-precision=";
    constexpr std::string_view kTop = "--top=";
    if (global.starts_with(kPrecision)) {
      unsigned value = 0;
      if (!absl::SimpleAtoi(std::string_view(global).substr(kPrecision.size()), &value) || value > 9) {
        return absl::InvalidArgumentError("--summary-precision requires an integer from 0 through 9");
      }
    } else if (global.starts_with(kTop)) {
      std::size_t value = 0;
      if (!absl::SimpleAtoi(std::string_view(global).substr(kTop.size()), &value)) {
        return absl::InvalidArgumentError("--top requires a non-negative integer; 0 removes the limit");
      }
    } else if (global.starts_with("--buffer=")) {
      const std::string_view value = std::string_view(global).substr(9);
      if (!format::ParseBufferWindow(value).has_value() && !format::ParseByteBudget(value).has_value()) {
        return absl::InvalidArgumentError("--buffer requires auto, off, all, a row count, or a byte budget");
      }
    } else if (global.starts_with("--histogram-width=")) {
      std::size_t value = 0;
      if (!absl::SimpleAtoi(std::string_view(global).substr(18), &value) || value == 0) {
        return absl::InvalidArgumentError("--histogram-width requires a positive integer");
      }
    } else if (!compare && global.starts_with("--compare-select=")) {
      return absl::InvalidArgumentError("--compare-select requires --compare");
    }
  }
  return ValidateReductionFormat(globals, compare, has_histograms);
}

absl::Status ValidateCompareIgnoreOption(const std::vector<std::string>& globals, bool compare) {
  if (!compare) {
    for (const std::string& global : globals) {
      const auto flag = cli::LookupGlobalArgument(global);
      if (global.starts_with("--compare-ignore=")
          || (flag && flag->compare_ignore_scope != cli::GlobalFlag::CompareIgnoreScope::kNone)) {
        return absl::InvalidArgumentError(
            absl::StrCat(std::string_view(global).substr(0, global.find('=')), " requires --compare"));
      }
    }
  }
  return absl::OkStatus();
}

std::set<registry::ModifierConsumer> OutputHashConsumers(
    const parser::Command& command,
    const std::vector<SummarySpec>& summaries,
    bool listing) {
  std::set<registry::ModifierConsumer> consumers;
  for (const SummarySpec& summary : summaries) {
    if (summary.mode == SummaryMode::kTemplate) {
      consumers.merge(HashConsumers(fields::Template::Compile(summary.key_template).HashDefaultsUsed()));
    }
    if (summary.mode == SummaryMode::kHash) {
      consumers.merge(HashConsumers({.algorithm = true, .encoding = true}));
    }
  }
  if (!listing) {
    return consumers;
  }
  const auto columns = ResolveColumns(command.globals);
  for (const std::string& column : columns) {
    consumers.merge(HashConsumers(fields::Template::Compile(absl::StrCat("{", column, "}")).HashDefaultsUsed()));
  }
  if (columns.empty()) {
    if (const auto tmpl = ResolveTemplate(command.globals); tmpl.has_value()) {
      consumers.merge(HashConsumers(fields::Template::Compile(*tmpl).HashDefaultsUsed()));
    }
  }
  return consumers;
}

absl::StatusOr<std::set<registry::ModifierConsumer>> ArchiveModifierConsumers(
    const std::vector<std::string>& globals,
    registry::Style style,
    const std::vector<SummarySpec>& summaries,
    const std::vector<HistogramSpec>& histograms,
    bool shard_grouping) {
  using registry::ModifierConsumer;
  MBO_ASSIGN_OR_RETURN(const auto options, ResolveArchiveOptions(globals, style));
  std::set<ModifierConsumer> consumers;
  if (options.archive_dive == ArchiveDive::kNone) {
    return consumers;
  }
  consumers.insert(ModifierConsumer::kArchiveTraversal);
  if (options.archive_dive == ArchiveDive::kAll) {
    consumers.insert(ModifierConsumer::kArchiveNestedTraversal);
  }
  // Match RunFindCore's reduction-dependent mounting, including packing and shards.
  // A comparison-result table alone does not feed an ordinary reduction.
  const bool summary =
      std::ranges::any_of(summaries, [](const SummarySpec& spec) { return spec.mode != SummaryMode::kCompare; });
  if (summary || !histograms.empty() || shard_grouping || ReadPackTarget(globals).has_value()) {
    consumers.insert(ModifierConsumer::kArchiveReduction);
  }
  return consumers;
}

struct ExpressionResources {
  std::size_t content_fields = 0;
  bool column_buffer = false;
  bool command_batches = false;
  std::vector<std::string_view> expensive;
};

// Own the accumulation while walking the AST once; do not repeatedly copy a growing result
// vector at each parent of a deeply nested expression.
class ExpressionResourceInspector final {
 public:
  ExpressionResourceInspector(bool exec_fields, bool grep_suppresses_template)
      : exec_fields_(exec_fields), grep_suppresses_template_(grep_suppresses_template) {}

  ExpressionResources Inspect(const parser::Expr& expr) && {
    Visit(expr);
    return std::move(resources_);
  }

 private:
  void Visit(const parser::Expr& expr) {
    if (expr.kind != parser::Expr::Kind::kPredicate) {
      if (expr.lhs != nullptr) {
        Visit(*expr.lhs);
      }
      if (expr.rhs != nullptr) {
        Visit(*expr.rhs);
      }
      return;
    }
    const registry::Descriptor& descriptor = *expr.descriptor;
    if (descriptor.cost == registry::Cost::kExpensive) {
      resources_.expensive.push_back(descriptor.name);
    }
    resources_.column_buffer |= descriptor.buffers_columns;
    resources_.command_batches |= expr.exec_batch;
    if (!grep_suppresses_template_ && expr.grep_template != nullptr) {
      resources_.content_fields += expr.grep_template->ContentFieldCount();
    }
    const registry::ArgumentFields& fields = descriptor.argument_fields;
    if (fields.syntax == registry::ArgumentFields::Syntax::kNone || (fields.requires_exec_fields && !exec_fields_)
        || fields.first >= expr.args.size()) {
      return;
    }
    const absl::Span<const std::string> arguments = expr.args;
    for (const std::string& argument :
         arguments.subspan(fields.first, fields.remaining ? arguments.size() - fields.first : 1)) {
      if (fields.syntax == registry::ArgumentFields::Syntax::kPrintf) {
        for (const fields::Template& field : fields::PrintfTemplates(argument)) {
          resources_.content_fields += field.ContentFieldCount();
        }
      } else {
        resources_.content_fields += fields::Template::Compile(argument).ContentFieldCount();
      }
    }
  }

  bool exec_fields_;
  bool grep_suppresses_template_;
  ExpressionResources resources_;
};

std::string DescribeColumnBuffer(const BufferBound& bound) {
  if (bound.byte_budget != 0) {
    return absl::StrCat(bound.byte_budget, " cell bytes; later rows stream");
  }
  if (bound.window == 0) {
    return "off";
  }
  if (bound.window == format::ColumnBuffer::kAll) {
    return "all rows";
  }
  return absl::StrCat(bound.window, " rows; later rows stream");
}

std::size_t ListingAndSummaryContentFields(
    const std::vector<std::string>& globals,
    bool listing,
    render::Format format,
    const std::vector<SummarySpec>& summaries) {
  std::size_t count = 0;
  const auto columns = ResolveColumns(globals);
  const auto text = ResolveTemplate(globals);
  if (listing && format != render::Format::kTree) {
    if (!columns.empty()) {
      for (const std::string& column : columns) {
        count += fields::Template::Compile(absl::StrCat("{", column, "}")).ContentFieldCount();
      }
    } else if (text.has_value()) {
      count += fields::Template::Compile(*text).ContentFieldCount();
    }
  }
  for (const SummarySpec& summary : summaries) {
    if (summary.mode == SummaryMode::kHash) {
      ++count;
    } else if (summary.mode == SummaryMode::kTemplate) {
      count += fields::Template::Compile(summary.key_template).ContentFieldCount();
    }
  }
  return count;
}

struct RetentionView {
  bool compare;
  bool listing;
  bool pack;
  bool shards;
  render::Format format;
  bool has_summaries;
  bool has_histograms;
  absl::Span<const std::string> scopes;
  bool deferred;
};

std::string DescribeRetainedResources(
    const parser::Command& command,
    const RetentionView& state,
    const ExpressionResources& resources) {
  const auto& globals = command.globals;
  const auto expression = parser::AsConstOptionalExpr(command.expression);
  const auto columns = ResolveColumns(globals);
  const auto text = ResolveTemplate(globals);
  std::string output;
  if (state.compare) {
    absl::StrAppend(
        &output, "comparison-state\tboth matched inventories; statuses follow both completed walks\n",
        "comparison-reads\tpaired regular-file content may be read on both sides\n");
  }
  if (state.has_summaries || state.has_histograms) {
    absl::StrAppend(&output, "reduction-state\taggregation keys and values; output follows aggregation\n");
  }
  if (state.compare && state.has_summaries
      && absl::c_any_of(state.scopes, [](std::string_view scope) { return scope != "all" && scope != "root"; })) {
    absl::StrAppend(&output, "comparison-summary-state\tper-entry contributions and result categories\n");
  }
  if (state.listing && (!text.has_value() || !columns.empty())
      && (state.format == render::Format::kAligned || state.format == render::Format::kMarkdown)) {
    absl::StrAppend(
        &output, "listing-column-buffer\t",
        DescribeColumnBuffer(ResolveBufferBound(globals, format::ColumnBuffer::kAll)), "\n");
  }
  if (resources.column_buffer) {
    absl::StrAppend(&output, "action-column-buffer\t", DescribeColumnBuffer(ResolveBufferBound(globals, 100)), "\n");
  }
  const Collections collections = MakeCollections(expression, globals);
  if (collections.Active()) {
    const auto budget = collections.CurrentBudget();
    absl::StrAppend(
        &output, "collection-state\tmatched entries until post-walk sinks; row cap ",
        budget.rows == 0 ? "unlimited" : std::to_string(budget.rows), "; path/name/root byte cap ",
        budget.bytes == 0 ? "unlimited" : std::to_string(budget.bytes), "\n");
  }
  if (state.deferred) {
    absl::StrAppend(&output, "deferred-expression-state\tcandidates retained for result-set selection\n");
  }
  if (ResolveRankByScore(globals)) {
    absl::StrAppend(&output, "ranking-state\tentry output retained until traversal completes\n");
  }
  if (state.listing && state.format == render::Format::kTree) {
    absl::StrAppend(
        &output, "tree-output-state\tmatching paths and ancestor branches retained until traversal completes\n");
  }
  if (resources.command_batches) {
    absl::StrAppend(&output, "command-batch-state\tmatched paths retained for post-walk commands\n");
  }
  if (state.shards) {
    absl::StrAppend(&output, "shard-state\tphysical entries retained for grouping\n");
  }
  if (state.pack) {
    absl::StrAppend(&output, "archive-pack-state\tentry plan retained; packing reads member content\n");
  }
  return output;
}

}  // namespace

absl::Status ValidateCommandFields(const parser::Command& command) {
  if (const auto tmpl = ResolveTemplate(command.globals); tmpl.has_value()) {
    MBO_RETURN_IF_ERROR(fields::Template::Compile(*tmpl).Validate());
  }
  for (const std::string& column : ResolveColumns(command.globals)) {
    MBO_RETURN_IF_ERROR(fields::Template::Compile(absl::StrCat("{", column, "}")).Validate());
  }
  for (const SummarySpec& summary : ResolveSummaries(command.globals)) {
    if (summary.mode == SummaryMode::kTemplate) {
      MBO_RETURN_IF_ERROR(fields::Template::Compile(summary.key_template).Validate());
    }
  }
  return command.expression != nullptr
             ? ValidateExpressionFields(*command.expression, HasGlobal(command.globals, "--exec-fields"))
             : absl::OkStatus();
}

absl::StatusOr<std::set<registry::ModifierConsumer>> ActiveModifierConsumers(
    const parser::Command& command,
    registry::Style style) {
  using registry::ModifierConsumer;
  const bool grep_suppresses_template = GrepSuppressesTemplate(command.globals);
  MBO_ASSIGN_OR_RETURN(const auto diff_format, ResolveDiffFormat(command.globals));
  std::set<ModifierConsumer> consumers =
      command.expression
          ? ExpressionConsumers(
                *command.expression, grep_suppresses_template, diff_format, HasGlobal(command.globals, "--exec-fields"))
          : std::set<ModifierConsumer>{};
  const bool compare = IsTreeComparison(command.globals);
  MBO_ASSIGN_OR_RETURN(const auto histograms, ResolveHistograms(command.globals));
  MBO_ASSIGN_OR_RETURN(const auto shards, ResolveShards(command.globals));
  const auto summaries = ResolveSummaries(command.globals, compare);
  const bool has_action = command.expression && ContainsAction(*command.expression);
  const bool listing = ResolveImplicitPrint(command.globals).value_or(!has_action && !compare) && summaries.empty()
                       && histograms.empty() && !shards.enabled && !ReadPackTarget(command.globals).has_value();
  if (listing && ResolveGrepOptions(command.globals).match_output) {
    consumers.insert(ModifierConsumer::kGrep);
    if (!grep_suppresses_template) {
      consumers.insert(ModifierConsumer::kGrepLines);
    }
  }
  if (command.rg || consumers.contains(ModifierConsumer::kGrep)) {
    consumers.insert(ModifierConsumer::kGrepSelection);
  }
  consumers.merge(OutputHashConsumers(command, summaries, listing));
  if (compare && ResolveTreeCompareOutput(command.globals) == TreeCompareOutput::kDiff) {
    consumers.insert(ModifierConsumer::kDiffComputation);
    consumers.insert(ModifierConsumer::kDiffPaths);
    consumers.insert(ModifierConsumer::kDiffContext);
  }
  MBO_ASSIGN_OR_RETURN(const auto context, ResolveGrepContext(command.globals));
  const bool explicit_diff_context =
      std::ranges::any_of(command.globals, [](std::string_view flag) { return flag.starts_with("--diff-context="); });
  if (consumers.contains(ModifierConsumer::kGrepLines)
      || (consumers.contains(ModifierConsumer::kFileDiffContext) && context.specified && context.before == context.after
          && !explicit_diff_context)) {
    consumers.insert(ModifierConsumer::kSharedContext);
  }
  consumers.merge(ReductionConsumers(summaries, histograms, ResolveFormat(command.globals)));
  MBO_ASSIGN_OR_RETURN(
      auto archive_consumers,
      ArchiveModifierConsumers(command.globals, style, summaries, histograms, shards.enabled && !compare));
  consumers.merge(archive_consumers);
  if (shards.enabled && !compare) {
    consumers.insert(ModifierConsumer::kShardGrouping);
    if (summaries.empty() && histograms.empty()) {
      consumers.insert(ModifierConsumer::kShardListing);
    }
  }
  return consumers;
}

namespace {

absl::StatusOr<std::string> ExplainExpressionPreparation(mbo::types::OptionalRef<const parser::Expr> expression) {
  if (!expression) {
    return "expression-executor\tnone (no native expression)\n";
  }
  MBO_ASSIGN_OR_RETURN(const auto execution, PrepareExpressionExecution(*expression));
  const auto& details = execution.Preparation();
  return absl::StrCat(
      "expression-executor\tprepared-recursive\n",
      "expression-preparation-scope\tresolved native expression; before worker/output splitting\n",
      "expression-source-nodes\t", details.nodes, "\n", "expression-prepared-operands\t", details.operands, "\n",
      "expression-matcher-slots\t", details.matcher_slots, "\n", "expression-owned-bytes\t", details.owned_bytes,
      " (prepared records; excludes source AST, regex backends, adapters, allocator headers and workers)\n",
      "expression-optimizer\tdisabled; source order preserved\n",
      "expression-coordinator-matchers\toriginal compiled matchers\n",
      "expression-worker-matchers\tprivate, initialized on first use\n");
}

}  // namespace

absl::StatusOr<std::string> ExplainResources(const parser::Command& command, std::optional<registry::Style> style) {
  const auto& globals = command.globals;
  const bool compare = absl::c_any_of(
      globals, [](std::string_view global) { return global == "--compare" || global.starts_with("--compare="); });
  MBO_ASSIGN_OR_RETURN(const auto workers, ResolveJobs(globals, style));
  MBO_ASSIGN_OR_RETURN(const auto histograms, ResolveHistograms(globals));
  MBO_RETURN_IF_ERROR(ValidateSummaryOptions(globals, compare, !histograms.empty()));
  MBO_RETURN_IF_ERROR(ValidateSummaryScopeDriver(globals, compare));
  MBO_ASSIGN_OR_RETURN(const auto scopes, ResolveSummaryScopes(globals, compare));
  MBO_ASSIGN_OR_RETURN(const auto shards, ResolveShards(globals));
  auto summaries = ResolveSummaries(globals, compare);
  std::erase_if(summaries, [](const SummarySpec& summary) { return summary.mode == SummaryMode::kCompare; });
  const auto expression = parser::AsConstOptionalExpr(command.expression);
  MBO_ASSIGN_OR_RETURN(const auto preparation, ExplainExpressionPreparation(expression));
  const bool has_action = expression.has_value() && ContainsAction(*expression);
  const bool pack = ReadPackTarget(globals).has_value();
  const bool reduction = !summaries.empty() || !histograms.empty() || shards.enabled || pack;
  const bool listing = ResolveImplicitPrint(globals).value_or(!has_action && !compare) && !reduction;
  const auto format = ResolveFormat(globals);
  ExpressionResources resources;
  std::vector<ExprIdentity> deferred;
  if (expression.has_value()) {
    resources = ExpressionResourceInspector(HasGlobal(globals, "--exec-fields"), GrepSuppressesTemplate(globals))
                    .Inspect(*expression);
    AppendDeferredNodes(*expression, deferred);
  }
  resources.content_fields += ListingAndSummaryContentFields(globals, listing, format, summaries);
  const auto line_histograms = absl::c_count_if(histograms, [](const HistogramSpec& histogram) {
    return histogram.bucket == HistBucket::kLinesRange
           || (histogram.agg != HistAgg::kCount && histogram.metric == HistMetric::kLines);
  });
  std::string output = absl::StrCat(
      "\n# execution resources: static inspection, not measured usage\n", "walks\t", compare ? 2 : 1, "\n",
      "directory-workers-per-walk\t", workers, "\n", "eligible-command-workers-per-walk\t", workers,
      " (independent semicolon-form child pool)\n",
      "evaluation\tordered coordinator; eligible content uses independent workers\n",
      "traversal-state\tdirectory listings, read-ahead, and traversal stack\n", "content-field-occurrences\t",
      resources.content_fields, " (hash/lines segments, not predicted read calls)\n", "line-histogram-consumers\t",
      line_histograms, "\n", "expensive-primaries\t",
      resources.expensive.empty() ? "none" : absl::StrJoin(resources.expensive, ","),
      " (registry cost tier, not a content-read classification)\n");
  absl::StrAppend(&output, preparation);
  if (command.rg) {
    const auto grep = ResolveGrepOptions(globals, true);
    const bool streaming = grep.quiet || !grep.match_output || !listing || grep.output != GrepOptions::Output::kLines;
    absl::StrAppend(
        &output, "rg-search\t",
        streaming ? "streamed line selection; longest line retained" : "line output materialized per file",
        "; patterns prepared once, RE2 state per worker; stdin and legacy sources may be buffered\n");
  }
  absl::StrAppend(
      &output, DescribeRetainedResources(
                   command,
                   RetentionView{
                       .compare = compare,
                       .listing = listing,
                       .pack = pack,
                       .shards = shards.enabled,
                       .format = format,
                       .has_summaries = !summaries.empty(),
                       .has_histograms = !histograms.empty(),
                       .scopes = scopes,
                       .deferred = !deferred.empty(),
                   },
                   resources));
  absl::StrAppend(
      &output, "limits\t--buffer is not a process-memory cap or a comparison-inventory bound\n",
      "uncertainty\tbranches, matches, backends, ignore/config discovery and archive probing affect actual reads; "
      "no byte, peak-memory, or latency estimate is made\n");
  return output;
}

RunResult RunFind(
    const parser::Command& command,
    const vfs::FileSystem& fs,
    EmitFn emit,
    WalkErrorFn on_error,
    std::optional<registry::Style> style,
    std::size_t table_width,
    ExpressionFactory executor) {
  if (!command.root_names.empty() && command.root_names.size() != command.roots.size()) {
    on_error("--root", absl::InvalidArgumentError("root names must match the root operands"));
    return RunResult{.errors = 2};
  }
  if (const absl::Status status = ValidateCommandFields(command); !status.ok()) {
    on_error("field template", status);
    return RunResult{.errors = 2};
  }
  const bool compare = absl::c_any_of(command.globals, [](std::string_view global) {
    return global == "--compare" || global.starts_with("--compare=");
  });
  if (command.rg && compare) {
    on_error("--rg", absl::InvalidArgumentError("rg search cannot be combined with tree comparison"));
    return RunResult{.errors = 2};
  }
  if (const absl::Status status = ValidateCompareIgnoreOption(command.globals, compare); !status.ok()) {
    on_error("--compare-ignore", status);
    return RunResult{.errors = 2};
  }
  const auto output_format = ResolveFormat(command.globals);
  const bool grep_suppresses_template = GrepSuppressesTemplate(command.globals);
  if (output_format != render::Format::kPlain && output_format != render::Format::kJsonl && command.expression
      && HasBuiltinContentOutput(*command.expression, grep_suppresses_template)) {
    on_error(
        "--format", absl::InvalidArgumentError(
                        "built-in content output requires --format=plain or jsonl; "
                        "an explicit -grep:FORMAT template produces authored output"));
    return RunResult{.errors = 2};
  }
  absl::StatusOr<std::vector<HistogramSpec>> histograms_or = ResolveHistograms(command.globals);
  if (!histograms_or.ok()) {
    on_error("--histogram", histograms_or.status());
    return RunResult{.errors = 2};
  }
  const std::vector<HistogramSpec> histograms = *std::move(histograms_or);
  if (const absl::Status status = ValidateSummaryOptions(command.globals, compare, !histograms.empty()); !status.ok()) {
    on_error("options", status);
    return RunResult{.errors = 2};
  }
  if (const absl::Status status = ValidateSummaryExport(command, compare); !status.ok()) {
    on_error("--format", status);
    return RunResult{.errors = 2};
  }
  if (const absl::Status status = ValidateSummaryScopeDriver(command.globals, compare); !status.ok()) {
    on_error("--summary-scope", status);
    return RunResult{.errors = 2};
  }
  if (compare) {
    return RunTreeCompare(command, histograms, fs, emit, on_error, style, table_width, executor);
  }
  return RunFindCore(
      command, histograms, command.roots, fs, emit, on_error, style, mbo::types::OptionalRef<const MatchedEntryFn>{},
      /*compare_listing=*/false, executor);
}

namespace {

// Display strings for the flavor feature-map, one per resolver's value type.
std::string_view GitignoreName(GitignoreMode mode) {
  switch (mode) {
    case GitignoreMode::kAuto: return "auto";
    case GitignoreMode::kOff: return "off";
    case GitignoreMode::kOn: return "on";
  }
  return "off";
}

std::string_view HiddenName(bool skip) {
  return skip ? "skip" : "show";
}

std::string_view HumanName(std::optional<format::SizeUnits> units) {
  if (!units.has_value()) {
    return "bytes";
  }
  return *units == format::SizeUnits::kSi ? "si" : "iec";
}

std::string_view SortName(SortOrder order) {
  switch (order) {
    case SortOrder::kNone: return "none";
    case SortOrder::kDir: return "per-dir";
    case SortOrder::kSubtree: return "subtree";
    case SortOrder::kTree: return "tree";
    case SortOrder::kRoots: return "roots";
    case SortOrder::kGlobal: return "global";
  }
  return "none";
}

std::string_view CaseName(parser::CaseMode mode) {
  switch (mode) {
    case parser::CaseMode::kInsensitive: return "insensitive";
    case parser::CaseMode::kSensitive: return "sensitive";
    case parser::CaseMode::kSmart: return "smart";
  }
  return "sensitive";
}

constexpr auto kFlavorFacets = std::to_array<FlavorFacet>({
    {
        .behavior = "ignore files (.gitignore/.ignore)",
        .flag = "-g / --gitignore, --no-ignore",
        .value = [](const std::vector<std::string>& globals,
                    registry::Style style) { return GitignoreName(ResolveGitignoreMode(globals, style)); },
    },
    {
        .behavior = "hidden dotfiles",
        .flag = "--hidden / --no-hidden",
        .value = [](const std::vector<std::string>& globals,
                    registry::Style style) { return HiddenName(ResolveSkipHidden(globals, style)); },
    },
    {
        .behavior = "sizes",
        .flag = "--human",
        .value = [](const std::vector<std::string>& globals,
                    registry::Style style) { return HumanName(ResolveHuman(globals, style)); },
    },
    {
        .behavior = "traversal order",
        .flag = "--sort",
        .value = [](const std::vector<std::string>& globals,
                    registry::Style style) { return SortName(ResolveSort(globals, style)); },
    },
    {
        .behavior = "letter case",
        .flag = "--case, -i, -s[+|-]",
        .value = [](const std::vector<std::string>& globals,
                    registry::Style style) { return CaseName(parser::ResolveCaseMode(globals, style)); },
    },
});

}  // namespace

absl::Span<const FlavorFacet> FlavorFacets() {
  return kFlavorFacets;
}

}  // namespace xff::engine
