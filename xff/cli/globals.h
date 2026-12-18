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

#ifndef XFF_CLI_GLOBALS_H_
#define XFF_CLI_GLOBALS_H_

#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/types/span.h"
#include "mbo/types/optional_ref.h"
#include "xff/registry/compatibility.h"
#include "xff/registry/consumers.h"
#include "xff/registry/mode.h"

namespace xff::cli {

// One allowed value of a flag that takes a `<PLACEHOLDER>` argument: the literal token
// and a short one-line meaning. A flag whose synopsis collapses a long value grammar to a
// placeholder (e.g. `--summary[=<GROUP>]`) lists its values here; the detail tier renders
// them as an aligned, wrapping `value  meaning` table, so the values stay documented
// without bloating the (never-wrapped) synopsis line.
struct ValueDoc {
  std::string_view value;    // the literal token, e.g. "ext"
  std::string_view meaning;  // one-line explanation, lower-case, no trailing period
  // Accepted but not LISTED: an alias whose canonical spelling is already shown (`md` for
  // `markdown`), or a name reserved for a better error elsewhere (`--regextype=MATCH`). The value
  // check accepts these; the help omits them, so one table stays the single source of truth for
  // both without the listing growing every synonym.
  bool hidden = false;
  std::optional<registry::CompatibilitySpelling> rg;
};

// One whole-run option ("global"), the flag counterpart of registry::Descriptor.
// Globals are processed by config / main, not by the expression parser, so they
// live here rather than in the registry; the help system and the planned man-page /
// .md generators enumerate them through Globals() the way they enumerate primaries
// through registry::All(), so the documentation cannot drift from the binary.
struct GlobalFlag {
  std::string_view name;     // primary lookup key, e.g. "--sort", "--jobs", "-H"
  std::string_view alias;    // alternate lookup key, or "" (e.g. "-j" for --jobs, "--tz")
  std::string_view display;  // human header, e.g. "-j N, -j=N, --jobs=N|all" or "--sort[=<ORDER>]"
  std::string_view group;    // short group key, e.g. "config", "traversal", "filter" (drives grouping)
  std::string_view header;   // display heading for the group, e.g. "Filter & Ignore" (shown at its first flag)
  std::string_view summary;  // one-line synopsis, lower-case, no trailing period
  // Optional multi-sentence explanation shown by `--help=NAME` and `--help=full` (the
  // long tier); empty falls back to the summary. `--help=all` shows the summary only.
  std::string_view details;
  // Optional allowed-value vocabulary for a flag whose synopsis carries a `<PLACEHOLDER>`
  // (e.g. `--summary[=<GROUP>]`). The detail tier renders these as an aligned, wrapping
  // `value  meaning` table above the explanation, so the value grammar stays off the
  // (never-wrapped) synopsis yet is fully documented. Empty = no value list.
  absl::Span<const ValueDoc> values;
  // The single source of truth for cross-references in the help system: a constexpr-backed
  // list of the expression primaries and other global flags whose behavior this flag changes
  // (e.g. {"-diff"} for --diff-format, {"-grep", "-diff"} for --context). Detailed help derives an
  // "Affects:" block here and the reverse "Affected by:" block on each named entry, so the two
  // directions cannot drift (help tests check every target resolves). Each target is a primary
  // name ("-diff") or a global name ("--context"); a leading-'@' category token is a planned
  // extension (not yet resolved) for when one flag affects a whole family at once.
  absl::Span<const std::string_view> affects;
  // Help-topic membership, e.g. "stats". A `--help=TOPIC` body pulls every flag tagged with its
  // topic straight from this table, so the topic's flag list is the SOT and cannot drift. Empty
  // means the flag belongs to no topic body (it still appears in the grouped `--help` options).
  std::string_view topic;
  // Optional topic to expand in focused help; must be an element of see_also.
  // Without it, expand only when topic membership + see_also names one distinct topic.
  std::string_view primary_expansion_topic;
  // Related help topics or exact flag spellings; backed by named constexpr arrays.
  absl::Span<const std::string_view> see_also;
  // The build-time "composable extra" this flag needs, e.g. "archive" (the `//xff:xff_archive` Bazel
  // flag + its `XFF_WITH_ARCHIVE` define). Empty = a core flag, always available. When set and that
  // extra is NOT compiled in (ExtraEnabled), the flag stays listed but is a hard error if used, and
  // the help system routes it into a separate "Extras (not built in)" group noting what to rebuild
  // with. The key alone is the SOT; the `--//xff:<extra>` hint is derived from it.
  std::string_view extra;
  // The chmod-style suffix signs a SHORT form accepts, as the literal spellings ("-z", "-z+",
  // "-z++"). IsKnownGlobal derives the accepted tokens from this, so a new sign-suffixed flag is
  // recognised by DECLARING it rather than by also editing a literal list somewhere else - the
  // drift that made `-Z` an "unknown option" until someone remembered.
  //
  // The suffix carries a LEVEL and nothing else (`-` off, none auto, `+` on, `++` on plus the
  // extra step); what each level MEANS is the flag's own business, and the families differ: `-g`
  // is a tri-state, `-z` is a nested ladder, `-Z` is that ladder with a capability added.
  absl::Span<const std::string_view> sign_forms;
  // How multiple occurrences combine. This is parser metadata, not merely documentation: config
  // diagnostics distinguish deliberate stacking from a likely-unnecessary override inside one
  // logical section. kKeyed accumulates different NAMEs but overrides the same NAME, as in
  // `--define=NAME=VALUE` and inline `--pack-option=NAME=VALUE`.
  enum class Repetition : std::uint8_t { kOverride, kAccumulate, kKeyed };
  Repetition repetition = Repetition::kOverride;
  // How a `name=VALUE` form is CHECKED, so a typo is a usage error rather than a silent default
  // (`--case=insensitve` used to match case-sensitively and look like it worked). Only kNone
  // accepts anything: it is the default because most valued flags take free text (a path, a
  // format, a regex, a comma list they validate themselves).
  //
  // kEnum checks against this flag's own `values` table, which is therefore the SOT for both the
  // help and the check - they cannot disagree. kEnumOrTemplate additionally accepts a value that
  // starts with `{`; the flag's own parser validates that documented template grammar. kBool /
  // kTristate check against the shared vocabulary (values::ParseBool / ParseTristate), which accepts
  // more spellings than the table documents (`yes` / `1` beside `on`), so those must NOT be checked
  // as an enum.
  // kEnumList accepts an empty list or comma-separated documented values.
  // kBuffer accepts a row window or byte budget; kPositiveInteger requires a nonzero size_t.
  enum class ValueCheck : std::uint8_t {
    kNone,
    kEnum,
    kEnumList,
    kEnumOrTemplate,
    kBool,
    kTristate,
    kBuffer,
    kWidth,
    kPositiveInteger,
    kFuzzy,
  };
  ValueCheck value_check = ValueCheck::kNone;
  bool cli_only = false;     // Requires command-line/bootstrap processing; rejected in config files.
  bool config_only = false;  // Accepted only through validated configuration files.
  // Optional modifier dependency for nonfatal explain diagnostics; affects remains help navigation.
  registry::ModifierConsumer required_consumer = registry::ModifierConsumer::kNone;
  // Typed effects for grep output controls. Aliases share the canonical entry's effect.
  enum class GrepEffect : std::uint8_t {
    kNone,
    kQuiet,
    kMatchOutput,
    kNoMatchOutput,
    kCountLines,
    kCountMatches,
    kFilesWithMatches,
    kFilesWithoutMatch,
    kOnlyMatching,
    kWholeLines,
    kInvertMatch,
    kPositiveMatch,
    kLineNumber,
    kNoLineNumber,
    kFilename,
    kNoFilename,
  };
  GrepEffect grep_effect = GrepEffect::kNone;
  enum class ContextEffect : std::uint8_t { kNone, kBoth, kBefore, kAfter };
  ContextEffect context_effect = ContextEffect::kNone;
  bool adds_root = false;
  // Shared filename-type filters and catalog edits, including rg compatibility options.
  enum class TypeEffect : std::uint8_t { kNone, kInclude, kExclude, kAdd, kClear, kList };
  TypeEffect type_effect = TypeEffect::kNone;
  // Canonical long globals are shared. Native short aliases are leading-only and
  // must not steal a compatibility spelling such as rg's -M or -H.
  registry::Modes modes = registry::Modes::kAll;
  registry::Modes alias_modes = registry::Modes::kAll;
  // A required value on a short alias: accepts -x VALUE, -x=VALUE and -xVALUE.
  // Normalization retains the alias spelling so mode restrictions survive config resolution.
  std::string_view alias_argument;
  bool canonicalize_alias = false;
  std::optional<registry::Mode> enters_mode;
  std::optional<registry::CompatibilitySpelling> rg;
  // Which comparison roots receive an explicit ignore file. None means this is not an ignore-file flag.
  enum class CompareIgnoreScope : std::uint8_t { kNone, kBoth, kLeft, kRight };
  CompareIgnoreScope compare_ignore_scope = CompareIgnoreScope::kNone;
};

struct GlobalAliasArgument {
  std::string token;
  bool consumes_next = false;
};

// The caller has already looked up a valued short alias. Empty/missing values fail here.
absl::StatusOr<GlobalAliasArgument> ParseGlobalAliasArgument(
    const GlobalFlag& flag,
    std::string_view token,
    std::optional<std::string_view> next);

// Check the spelling used, including alias-specific compatibility restrictions.
absl::Status ValidateGlobalMode(std::string_view token, registry::Mode mode);

template<typename Sink>
void AbslStringify(Sink& sink, const GlobalFlag& flag) {
  sink.Append(flag.name);
}

// Whether the build-time extra `key` (e.g. "archive") is compiled into this binary. Reads the
// `XFF_WITH_*` defines the Bazel `//xff:<extra>` flags add via select(); an unknown key is false.
// The single point that maps an extra key to its compile-time availability, shared by main (the
// used-but-unavailable hard error) and the help system (the "Extras (not built in)" grouping).
bool ExtraEnabled(std::string_view key);

// The Bazel flag label that turns the extra `key` on, e.g. "--//xff:xff_archive" - what an error
// message tells the user to rebuild with. Empty for an unknown extra, so a caller omits the hint
// rather than naming a flag that does not exist. Kept beside ExtraEnabled so the two cannot drift.
std::string_view ExtraBuildFlag(std::string_view key);

// The extras compiled into THIS binary, by key, in a stable order - what the notice line and any
// "which extras do I have" surface print. Empty for a lean build.
[[nodiscard]] std::vector<std::string> EnabledExtras();

// Native global options, in display order, projected from the full registry.
absl::Span<const GlobalFlag> Globals();

// The full registry also contains rg-only globals. Native help uses Globals();
// rg grammar/help use the compile-time projection of these same declarations.
absl::Span<const GlobalFlag> AllGlobals();
absl::Span<const registry::CompatibilityOption> CompatibilityOptions();
mbo::types::OptionalRef<const registry::CompatibilityOption> LookupCompatibilityOption(
    std::string_view name,
    registry::Mode mode);

// The global option named `name` (matching the canonical name or an alias), or no reference if
// none. `name` carries its leading dashes (e.g. "--sort", "-j").
mbo::types::OptionalRef<const GlobalFlag> LookupGlobal(
    std::string_view name,
    registry::Mode mode = registry::Mode::kXff);

// The global option represented by the complete argument `arg`, normalized to its registry entry.
// Accepts the same exact, valued, sign-suffixed, and compatibility forms as IsKnownGlobal. This is
// useful when callers need the canonical option identity rather than only a yes/no classification.
mbo::types::OptionalRef<const GlobalFlag> LookupGlobalArgument(
    std::string_view arg,
    registry::Mode mode = registry::Mode::kXff);

// Whether `arg` is a recognized whole-run global token, so `main` can reject an
// unknown leading option instead of silently ignoring it. Accepts: an exact name or
// alias; a valued `name=VALUE` / `alias=VALUE` form when the flag advertises a value
// (its `display` contains '='); and the compat
// aliases not in the table (`-0`, `-g+`, `-g-`). The meta flags `--help` / `--version`
// / `--man` / formatted full help are consumed before parsing and are not checked here.
bool IsKnownGlobal(std::string_view arg);

// Checks the VALUE of one `name=VALUE` global against the flag's declared vocabulary, so a
// mistyped value fails the run instead of silently selecting the default. Returns OK for a flag
// that takes free text (ValueCheck::kNone), for a token with no '=' (a bare or sign-suffixed
// form), and for an unknown flag (IsKnownGlobal reports that, with its own message).
//
// The error message lists the accepted values, generated from the flag's `values` table (or the
// shared vocabulary for a bool / tri-state), so it cannot drift from what the help prints.
absl::Status ValidateGlobalValue(std::string_view arg);

}  // namespace xff::cli

#endif  // XFF_CLI_GLOBALS_H_
