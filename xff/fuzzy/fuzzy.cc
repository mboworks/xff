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

#include "xff/fuzzy/fuzzy.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>
#include <map>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

#include "absl/algorithm/container.h"
#include "absl/status/status.h"
#include "absl/strings/ascii.h"
#include "mbo/types/optional_ref.h"
#include "utf8proc.h"

namespace xff::fuzzy {

namespace {

struct Symbol {
  std::string_view bytes;
  bool word_start;
};

template<typename Char>
using Text = std::span<const Char>;

char32_t Value(char value) {
  return static_cast<unsigned char>(value);
}

char32_t Value(Symbol value);

bool IsAscii(std::string_view text) {
  return std::ranges::all_of(text, [](unsigned char chr) { return chr < 128; });
}

struct Scalar {
  char32_t value;
  std::size_t bytes;
};

Scalar Decode(std::string_view text) {
  std::array<utf8proc_uint8_t, 4> bytes{};
  const auto count = std::min(bytes.size(), text.size());
  for (std::size_t at = 0; at < count; ++at) {
    bytes.at(at) = static_cast<utf8proc_uint8_t>(text[at]);
  }
  utf8proc_int32_t scalar = 0;
  const auto length = utf8proc_iterate(bytes.data(), static_cast<utf8proc_ssize_t>(count), &scalar);
  // Invalid filename bytes are distinct opaque symbols, never replacement characters or
  // fragments of a valid UTF-8 scalar. Matching/output remain lossless on POSIX filesystems.
  return length > 0 ? Scalar{.value = static_cast<char32_t>(scalar), .bytes = static_cast<std::size_t>(length)}
                    : Scalar{.value = 0x110000U + static_cast<unsigned char>(text.front()), .bytes = 1};
}

utf8proc_category_t Category(char32_t chr) {
  return chr <= 0x10FFFF ? utf8proc_category(static_cast<utf8proc_int32_t>(chr)) : UTF8PROC_CATEGORY_CN;
}

bool IsSpace(char32_t chr) {
  const auto category = Category(chr);
  return (chr < 128 && absl::ascii_isspace(static_cast<unsigned char>(chr))) || category == UTF8PROC_CATEGORY_ZS
         || category == UTF8PROC_CATEGORY_ZL || category == UTF8PROC_CATEGORY_ZP;
}

bool StartsWord(char32_t before, char32_t chr) {
  if (before < 128 && chr < 128) {
    return before == '_' || before == '-' || before == '.' || before == '/'
           || absl::ascii_isspace(static_cast<unsigned char>(before))
           || (before >= 'a' && before <= 'z' && chr >= 'A' && chr <= 'Z');
  }
  const auto category = Category(before);
  return before == '_' || before == '-' || before == '.' || before == '/' || IsSpace(before)
         || category == UTF8PROC_CATEGORY_PD || category == UTF8PROC_CATEGORY_PC
         || (Category(before) == UTF8PROC_CATEGORY_LL
             && (Category(chr) == UTF8PROC_CATEGORY_LU || Category(chr) == UTF8PROC_CATEGORY_LT));
}

// utf8proc owns Unicode decomposition, canonical ordering, full case folding and NFC
// composition. Normalize one grapheme at a time to retain its original word-start bonus.
std::vector<utf8proc_int32_t> NormalizeCluster(std::string_view text, bool fold_case) {
  const auto options = static_cast<unsigned>(UTF8PROC_COMPOSE) | static_cast<unsigned>(UTF8PROC_STABLE)
                       | (fold_case ? static_cast<unsigned>(UTF8PROC_CASEFOLD) : 0U);
  const std::vector<utf8proc_uint8_t> bytes(text.begin(), text.end());
  std::vector<utf8proc_int32_t> result(text.size() * 4);
  auto length = utf8proc_decompose(
      bytes.data(), static_cast<utf8proc_ssize_t>(text.size()), result.data(),
      static_cast<utf8proc_ssize_t>(result.size()), options);
  if (std::cmp_greater(length, result.size())) {
    result.resize(static_cast<std::size_t>(length));
    length =
        utf8proc_decompose(bytes.data(), static_cast<utf8proc_ssize_t>(text.size()), result.data(), length, options);
  }
  length = utf8proc_normalize_utf32(result.data(), length, options);
  result.resize(static_cast<std::size_t>(length));
  return result;
}

// Text remains UTF-8. The index identifies character boundaries for the DP;
// spans refer to the owned, stable byte buffer, including opaque invalid bytes.
struct PreparedText {
  std::unique_ptr<std::string> bytes = std::make_unique<std::string>();
  std::vector<Symbol> symbols;
};

char32_t Value(Symbol value) {
  return Decode(value.bytes).value;
}

PreparedText PrepareAscii(std::string_view text, bool fold_case) {
  PreparedText result;
  *result.bytes = std::string(text);
  if (fold_case) {
    for (char& chr : *result.bytes) {
      chr = absl::ascii_tolower(chr);
    }
  }
  result.symbols.reserve(text.size());
  for (std::size_t at = 0; at < text.size(); ++at) {
    result.symbols.push_back({
        .bytes = std::string_view(*result.bytes).substr(at, 1),
        .word_start = at == 0 || StartsWord(Value(text[at - 1]), Value(text[at])),
    });
  }
  return result;
}

PreparedText PrepareUtf8(std::string_view text, bool fold_case) {
  PreparedText result;
  result.bytes->reserve(text.size());
  if (IsAscii(text)) {
    return PrepareAscii(text, fold_case);
  }

  struct Boundary {
    std::size_t offset;
    std::size_t length;
    bool word_start;
  };

  std::vector<Boundary> boundaries;
  std::size_t start = 0;
  char32_t before = 0;
  while (start < text.size()) {
    const Scalar first = Decode(text.substr(start));
    const bool word_start = start == 0 || StartsWord(before, first.value);
    if (first.value > 0x10FFFF) {
      boundaries.push_back({.offset = result.bytes->size(), .length = 1, .word_start = word_start});
      result.bytes->push_back(text[start]);
      before = first.value;
      start += first.bytes;
      continue;
    }
    std::size_t end = start + first.bytes;
    auto previous = static_cast<utf8proc_int32_t>(first.value);
    utf8proc_int32_t state = 0;
    while (end < text.size()) {
      const Scalar next = Decode(text.substr(end));
      if (next.value > 0x10FFFF
          || utf8proc_grapheme_break_stateful(previous, static_cast<utf8proc_int32_t>(next.value), &state)) {
        break;
      }
      previous = static_cast<utf8proc_int32_t>(next.value);
      end += next.bytes;
    }
    const auto normalized = NormalizeCluster(text.substr(start, end - start), fold_case);
    for (std::size_t at = 0; at < normalized.size(); ++at) {
      std::array<utf8proc_uint8_t, 4> encoded{};
      const auto count = static_cast<std::size_t>(utf8proc_encode_char(normalized[at], encoded.data()));
      boundaries.push_back({.offset = result.bytes->size(), .length = count, .word_start = at == 0 && word_start});
      for (std::size_t byte = 0; byte < count; ++byte) {
        result.bytes->push_back(static_cast<char>(encoded.at(byte)));
      }
    }
    before = first.value;
    start = end;
  }
  result.symbols.reserve(boundaries.size());
  for (const auto& boundary : boundaries) {
    result.symbols.push_back({
        .bytes = std::string_view(*result.bytes).substr(boundary.offset, boundary.length),
        .word_start = boundary.word_start,
    });
  }
  return result;
}

template<typename Fn>
auto WithTextPair(std::string_view pattern, std::string_view text, bool fold_case, Fn fn) {
  if (IsAscii(pattern) && IsAscii(text)) {
    return fn(Text<char>(pattern), Text<char>(text), fold_case);
  }
  const auto query = PrepareUtf8(pattern, fold_case);
  const auto candidate = PrepareUtf8(text, fold_case);
  return fn(Text<Symbol>(query.symbols), Text<Symbol>(candidate.symbols), false);
}

template<typename Char>
bool SameChar(Char have, Char want, bool fold_case) {
  if constexpr (std::is_same_v<Char, Symbol>) {
    return have.bytes == want.bytes;
  }
  return Value(have) == Value(want)
         || (fold_case
             && absl::ascii_tolower(static_cast<unsigned char>(Value(have)))
                    == absl::ascii_tolower(static_cast<unsigned char>(Value(want))));
}

template<typename Char>
bool MatchesImpl(Text<Char> pattern, Text<Char> text, bool fold_case) {
  std::size_t at = 0;
  for (const auto want : pattern) {
    while (at < text.size() && !SameChar(text[at], want, fold_case)) {
      ++at;
    }
    if (at == text.size()) {
      return false;
    }
    ++at;
  }
  return true;
}

// The weights. Deliberately small integers with a wide gap between "a character matched" and the
// bonuses, so a longer match always beats a shorter one and the bonuses only order matches of the
// same length. Tuned by the cases in fuzzy_test.cc, which are the real specification.
constexpr int kMatch = 16;       // per matched character
constexpr int kWordStart = 8;    // the character begins a word
constexpr int kConsecutive = 8;  // it follows the previous match immediately
constexpr int kGap = 1;          // per character skipped before a match
// Leave enough headroom for the gap subtraction before the max with the prior row.
// Valid long-gap scores can be below -1,000 and must remain distinct from no alignment.
constexpr int kUnmatched = std::numeric_limits<int>::min() + kGap;

template<typename Char>
bool IsWordStart(Text<Char> text, std::size_t at) {
  if constexpr (std::is_same_v<Char, Symbol>) {
    return text[at].word_start;
  } else {
    return at == 0 || StartsWord(Value(text[at - 1]), Value(text[at]));
  }
}

template<typename Char>
bool SameText(Text<Char> lhs, Text<Char> rhs, bool fold_case) {
  return lhs.size() == rhs.size()
         && std::equal(lhs.begin(), lhs.end(), rhs.begin(), [fold_case](Char lhs_char, Char rhs_char) {
              return SameChar(lhs_char, rhs_char, fold_case);
            });
}

template<typename Char>
std::optional<std::size_t> FindText(Text<Char> needle, Text<Char> haystack, bool fold_case) {
  if (needle.empty()) {
    return 0;
  }
  if (needle.size() > haystack.size()) {
    return std::nullopt;
  }
  for (std::size_t at = 0; at + needle.size() <= haystack.size(); ++at) {
    if (SameText(needle, haystack.subspan(at, needle.size()), fold_case)) {
      return at;
    }
  }
  return std::nullopt;
}

// Matching every pattern character against the same-length identical text has exactly one alignment.
// Its word-start/consecutive bonuses are independent of case folding; no dynamic-programming
// rows or alignment search are needed for this normalization ceiling.
template<typename Char>
std::int64_t SelfScore(Text<Char> pattern) {
  std::int64_t result = 0;
  for (std::size_t at = 0; at < pattern.size(); ++at) {
    result += kMatch + (at == 0 ? 0 : kConsecutive) + (IsWordStart(pattern, at) ? kWordStart : 0);
  }
  return result;
}

int NormalizeScore(int score, std::int64_t ceiling) {
  if (ceiling == 0) {
    return 100;  // The empty pattern matches without expressing a quality preference.
  }
  const std::int64_t scaled = (static_cast<std::int64_t>(score) * 100) / ceiling;
  return static_cast<int>(std::clamp<std::int64_t>(scaled, 0, 100));
}

ScoreWorkspace::Rows AllocateRows(std::size_t count) {
  // NOLINTNEXTLINE(cppcoreguidelines-avoid-c-arrays,modernize-avoid-c-arrays): C++20 owning dynamic overwrite storage.
  return std::make_unique_for_overwrite<int[]>(count);
}

template<typename Char>
std::optional<int> ScoreImpl(Text<Char> pattern, Text<Char> text, bool fold_case, ScoreWorkspace& workspace);

template<typename Char>
std::optional<int> PercentWithCeiling(
    Text<Char> pattern,
    Text<Char> text,
    bool fold_case,
    std::int64_t ceiling,
    mbo::types::OptionalRef<ScoreWorkspace> workspace = {}) {
  ScoreWorkspace local;
  const auto score = ScoreImpl(pattern, text, fold_case, workspace ? *workspace : local);
  return score ? std::optional(NormalizeScore(*score, ceiling)) : std::nullopt;
}

enum class TermKind { kFuzzy, kExact, kBoundary, kPrefix, kSuffix, kEqual };

struct QueryTerm {
  std::string text;
  std::int64_t ceiling = 0;
  PreparedText unicode;
  PreparedText folded;
  std::int64_t unicode_ceiling = 0;
  std::int64_t folded_ceiling = 0;
  TermKind kind = TermKind::kFuzzy;
  bool inverse = false;
};

using OrGroup = std::vector<QueryTerm>;

std::vector<std::string> SplitQuery(std::string_view query) {
  std::vector<std::string> words;
  std::string word;
  for (std::size_t at = 0; at < query.size(); ++at) {
    if (query[at] == '\\' && at + 1 < query.size() && query[at + 1] == ' ') {
      word.push_back(' ');
      ++at;
    } else if (query[at] == ' ') {
      if (!word.empty()) {
        words.push_back(std::move(word));
        word.clear();
      }
    } else {
      word.push_back(query[at]);
    }
  }
  if (!word.empty()) {
    words.push_back(std::move(word));
  }
  return words;
}

QueryTerm ParseTerm(std::string word) {
  QueryTerm term;
  if (!word.empty() && word.front() == '!') {
    term.inverse = true;
    term.kind = TermKind::kExact;
    word.erase(word.begin());
  }
  // Keep this precedence in lockstep with fzf's parseTerms: suffix is recognized before quote,
  // and a leading quote is considered before prefix. Combinations such as `!'fuzzy`, `'word'`,
  // and `^equal$` otherwise acquire subtly different meanings.
  const bool suffix = word != "$" && !word.empty() && word.back() == '$';
  if (suffix) {
    word.pop_back();
    term.kind = TermKind::kSuffix;
  }
  if (word.size() > 2 && word.front() == '\'' && word.back() == '\'') {
    word = word.substr(1, word.size() - 2);
    term.kind = TermKind::kBoundary;
  } else if (!word.empty() && word.front() == '\'') {
    word.erase(word.begin());
    term.kind = term.inverse ? TermKind::kFuzzy : TermKind::kExact;
  } else if (!word.empty() && word.front() == '^') {
    word.erase(word.begin());
    term.kind = suffix ? TermKind::kEqual : TermKind::kPrefix;
  }
  term.text = std::move(word);
  term.ceiling = SelfScore(Text<char>(term.text));
  term.unicode = PrepareUtf8(term.text, false);
  term.folded = PrepareUtf8(term.text, true);
  term.unicode_ceiling = SelfScore(Text<Symbol>(term.unicode.symbols));
  term.folded_ceiling = SelfScore(Text<Symbol>(term.folded.symbols));
  return term;
}

std::vector<OrGroup> ParseQuery(std::string_view query) {
  const std::vector<std::string> words = SplitQuery(query);
  std::vector<OrGroup> groups;
  OrGroup group;
  bool starts_next_group = false;
  bool after_bar = false;
  for (const std::string& word : words) {
    if (!group.empty() && !after_bar && word == "|") {
      starts_next_group = false;
      after_bar = true;
      continue;
    }
    after_bar = false;
    QueryTerm term = ParseTerm(word);
    if (term.text.empty()) {
      continue;
    }
    if (starts_next_group) {
      groups.push_back(std::move(group));
      group.clear();
    }
    group.push_back(std::move(term));
    starts_next_group = true;
  }
  if (!group.empty()) {
    groups.push_back(std::move(group));
  }
  return groups;
}

template<typename Char>
bool IsBoundary(Char chr) {
  const auto value = Value(chr);
  if (value < 128) {
    return !absl::ascii_isalnum(static_cast<unsigned char>(value));
  }
  const auto category = Category(value);
  return !(category >= UTF8PROC_CATEGORY_LU && category <= UTF8PROC_CATEGORY_ME) && category != UTF8PROC_CATEGORY_ND
         && category != UTF8PROC_CATEGORY_NL && category != UTF8PROC_CATEGORY_NO;
}

template<typename Char>
Text<Char> TrimAnchorWhitespace(Text<Char> pattern, Text<Char> text, bool leading, bool trailing) {
  if (leading && (pattern.empty() || !IsSpace(Value(pattern.front())))) {
    while (!text.empty() && IsSpace(Value(text.front()))) {
      text = text.subspan(1);
    }
  }
  if (trailing && (pattern.empty() || !IsSpace(Value(pattern.back())))) {
    while (!text.empty() && IsSpace(Value(text.back()))) {
      text = text.first(text.size() - 1);
    }
  }
  return text;
}

template<typename Char>
std::optional<int> PositiveTermPercent(
    const QueryTerm& term,
    Text<Char> text,
    bool fold_case,
    bool score,
    mbo::types::OptionalRef<ScoreWorkspace> workspace = {}) {
  const auto pattern = [&] -> Text<Char> {
    if constexpr (std::is_same_v<Char, char>) {
      return Text<char>(term.text);
    } else {
      return fold_case ? Text<Symbol>(term.folded.symbols) : Text<Symbol>(term.unicode.symbols);
    }
  }();
  const auto ceiling =
      std::is_same_v<Char, char> ? term.ceiling : (fold_case ? term.folded_ceiling : term.unicode_ceiling);
  const bool fold = std::is_same_v<Char, char> && fold_case;
  if (term.kind == TermKind::kFuzzy) {
    if (score) {
      return PercentWithCeiling(pattern, text, fold, ceiling, workspace);
    }
    return MatchesImpl(pattern, text, fold) ? std::optional(100) : std::nullopt;
  }
  const std::optional<std::size_t> found = FindText(pattern, text, fold);
  bool matched = found.has_value();
  switch (term.kind) {
    case TermKind::kFuzzy:
    case TermKind::kExact: break;
    case TermKind::kBoundary: {
      matched = false;
      for (std::size_t at = 0; at + pattern.size() <= text.size(); ++at) {
        if (SameText(pattern, text.subspan(at, pattern.size()), fold) && (at == 0 || IsBoundary(text[at - 1]))
            && (at + pattern.size() == text.size() || IsBoundary(text[at + pattern.size()]))) {
          matched = true;
          break;
        }
      }
      break;
    }
    case TermKind::kPrefix:
      text = TrimAnchorWhitespace(pattern, text, /*leading=*/true, /*trailing=*/false);
      matched = text.size() >= pattern.size() && SameText(pattern, text.subspan(0, pattern.size()), fold);
      break;
    case TermKind::kSuffix:
      text = TrimAnchorWhitespace(pattern, text, /*leading=*/false, /*trailing=*/true);
      matched = text.size() >= pattern.size() && SameText(pattern, text.subspan(text.size() - pattern.size()), fold);
      break;
    case TermKind::kEqual:
      text = TrimAnchorWhitespace(pattern, text, /*leading=*/true, /*trailing=*/true);
      matched = !pattern.empty() && SameText(pattern, text, fold);
      break;
  }
  if (!matched) {
    return std::nullopt;
  }
  return score ? PercentWithCeiling(pattern, text, fold, ceiling, workspace).value_or(100) : 100;
}

// One row of the search: the best score for the pattern prefix whose LAST character is `want`, with
// that character placed at each position of `text`. `previous` is the same row for the prefix one
// character shorter. The first character initializes `best` without reading `previous`. Split out of Score because the
// nesting, not the idea, is what made it hard to read.
template<typename Char>
void ScoreRow(
    Text<Char> text,
    Char want,
    bool fold_case,
    bool first,
    std::span<const int> previous,
    std::span<int> best) {
  if (first) {
    // Initialize every result before it becomes the previous row. The uninitialized other
    // half is never read here, so freshly allocated rows need no blanket initialization.
    for (std::size_t at = 0; at < text.size(); ++at) {
      best[at] = SameChar(text[at], want, fold_case)
                     ? kMatch + (IsWordStart(text, at) ? kWordStart : 0) - (kGap * static_cast<int>(at))
                     : kUnmatched;
    }
    return;
  }
  // `reachable` carries the best score of any earlier alignment of the previous character, already
  // charged the gap penalty for the distance travelled. Updating it as the position advances is what
  // keeps this linear in the text rather than quadratic.
  int reachable = kUnmatched;
  for (std::size_t at = 0; at < text.size(); ++at) {
    if (at > 0) {
      reachable = std::max(reachable - kGap, previous[at - 1]);
    }
    if (!SameChar(text[at], want, fold_case)) {
      best[at] = kUnmatched;
      continue;
    }
    const int here = kMatch + (IsWordStart(text, at) ? kWordStart : 0);
    const int consecutive = at > 0 && previous[at - 1] != kUnmatched ? previous[at - 1] + kConsecutive : kUnmatched;
    const int from = std::max(reachable, consecutive);
    best[at] = from == kUnmatched ? kUnmatched : from + here;
  }
}

template<typename Char>
std::optional<int> ScoreImpl(Text<Char> pattern, Text<Char> text, bool fold_case, ScoreWorkspace& workspace) {
  if (pattern.empty()) {
    return 0;  // matches, and says nothing about how well - see Matches
  }
  if (pattern.size() > text.size()) {
    return std::nullopt;
  }
  // Two rows are enough, because a pattern character can only follow the one before it.
  ScoreWorkspace::Rows temporary;
  std::span<int> rows;
  if (text.size() > ScoreWorkspace::kMaxRetainedCharacters) {
    temporary = AllocateRows(2 * text.size());
    rows = {temporary.get(), 2 * text.size()};
  } else {
    if (!workspace.rows || workspace.capacity < text.size()) {
      const std::size_t current = workspace.rows ? workspace.capacity : 0;
      const std::size_t capacity = std::min(ScoreWorkspace::kMaxRetainedCharacters, std::max(text.size(), 2 * current));
      workspace.rows = AllocateRows(2 * capacity);
      workspace.capacity = capacity;
    }
    rows = {workspace.rows.get(), 2 * workspace.capacity};
  }
  auto previous = rows.first(text.size());
  auto best = rows.subspan(text.size(), text.size());
  for (std::size_t i = 0; i < pattern.size(); ++i) {
    ScoreRow(text, pattern[i], fold_case, /*first=*/i == 0, previous, best);
    std::swap(previous, best);
  }
  const auto found = absl::c_max_element(previous);
  if (found == previous.end() || *found == kUnmatched) {
    return std::nullopt;
  }
  return *found;
}

}  // namespace

bool Matches(std::string_view pattern, std::string_view text, bool fold_case) {
  return WithTextPair(pattern, text, fold_case, [](auto query, auto candidate, bool fold) {
    return MatchesImpl(query, candidate, fold);
  });
}

std::optional<int> Score(std::string_view pattern, std::string_view text, bool fold_case) {
  ScoreWorkspace workspace;
  return Score(pattern, text, fold_case, workspace);
}

std::optional<int> Score(std::string_view pattern, std::string_view text, bool fold_case, ScoreWorkspace& workspace) {
  return WithTextPair(pattern, text, fold_case, [&](auto query, auto candidate, bool fold) {
    return ScoreImpl(query, candidate, fold, workspace);
  });
}

std::optional<int> Percent(std::string_view pattern, std::string_view text, bool fold_case) {
  ScoreWorkspace workspace;
  return Percent(pattern, text, fold_case, workspace);
}

std::optional<int> Percent(std::string_view pattern, std::string_view text, bool fold_case, ScoreWorkspace& workspace) {
  return WithTextPair(pattern, text, fold_case, [&](auto query, auto candidate, bool fold) {
    return PercentWithCeiling(query, candidate, fold, SelfScore(query), workspace);
  });
}

struct FzfQuery::Impl {
  std::vector<OrGroup> groups;
  bool ascii;
};

FzfQuery::FzfQuery(std::string_view query)
    : impl_(std::make_shared<const Impl>(Impl{.groups = ParseQuery(query), .ascii = IsAscii(query)})) {}

bool FzfQuery::Matches(std::string_view text, bool fold_case) const {
  const auto match = [&](auto candidate) {
    return absl::c_all_of(impl_->groups, [&](const OrGroup& group) {
      return absl::c_any_of(group, [&](const QueryTerm& term) {
        return term.inverse != PositiveTermPercent(term, candidate, fold_case, false).has_value();
      });
    });
  };
  if (impl_->ascii && IsAscii(text)) {
    return match(Text<char>(text));
  }
  const auto candidate = PrepareUtf8(text, fold_case);
  return match(Text<Symbol>(candidate.symbols));
}

std::optional<int> FzfPercent(std::string_view query, std::string_view text, bool fold_case) {
  return FzfQuery(query).Percent(text, fold_case);
}

std::optional<int> FzfQuery::Percent(std::string_view text, bool fold_case) const {
  ScoreWorkspace workspace;
  return Percent(text, fold_case, workspace);
}

std::optional<int> FzfQuery::Percent(std::string_view text, bool fold_case, ScoreWorkspace& workspace) const {
  const auto rank = [&](auto candidate) -> std::optional<int> {
    int query_score = 100;
    for (const OrGroup& group : impl_->groups) {
      std::optional<int> group_score;
      bool matched = false;
      for (const QueryTerm& term : group) {
        const std::optional<int> positive = PositiveTermPercent(term, candidate, fold_case, /*score=*/true, workspace);
        const bool term_matches = term.inverse ? !positive.has_value() : positive.has_value();
        if (!term_matches) {
          continue;
        }
        matched = true;
        const int score = positive.value_or(100);
        group_score = std::max(group_score.value_or(0), score);
      }
      if (!matched) {
        return std::nullopt;
      }
      query_score = std::min(query_score, group_score.value_or(100));
    }
    return query_score;
  };
  if (impl_->ascii && IsAscii(text)) {
    return rank(Text<char>(text));
  }
  const auto candidate = PrepareUtf8(text, fold_case);
  return rank(Text<Symbol>(candidate.symbols));
}

namespace {
template<typename Char>
std::optional<int> SequencePercentImpl(Text<Char> pattern, Text<Char> text, bool fold_case) {
  if (!MatchesImpl(pattern, text, fold_case)) {
    return std::nullopt;
  }
  if (text.empty()) {
    return 100;
  }
  return static_cast<int>(((pattern.size() * 100) + (text.size() / 2)) / text.size());
}

template<typename Char>
int LevenshteinPercentImpl(Text<Char> pattern, Text<Char> text, bool fold_case) {
  if (pattern.empty() && text.empty()) {
    return 100;
  }
  std::vector<std::size_t> previous(text.size() + 1);
  std::vector<std::size_t> current(text.size() + 1);
  for (std::size_t text_at = 0; text_at <= text.size(); ++text_at) {
    previous[text_at] = text_at;
  }
  for (std::size_t i = 1; i <= pattern.size(); ++i) {
    current[0] = i;
    for (std::size_t text_at = 1; text_at <= text.size(); ++text_at) {
      const std::size_t substitution =
          previous[text_at - 1] + (SameChar(pattern[i - 1], text[text_at - 1], fold_case) ? 0 : 1);
      current[text_at] = std::min({previous[text_at] + 1, current[text_at - 1] + 1, substitution});
    }
    previous.swap(current);
  }
  const std::size_t length = std::max(pattern.size(), text.size());
  const std::size_t same = length - previous.back();
  return static_cast<int>(((same * 100) + (length / 2)) / length);
}

template<typename Char>
int ShinglePercentImpl(Text<Char> pattern, Text<Char> text, bool fold_case) {
  const auto shingles = [fold_case](Text<Char> value) {
    std::vector<std::uint64_t> result;
    if (value.size() < 2) {
      return result;
    }
    result.reserve(value.size() - 1);
    for (std::size_t i = 1; i < value.size(); ++i) {
      const auto scalar = [fold_case](Char chr) -> std::uint64_t {
        return fold_case ? static_cast<unsigned char>(absl::ascii_tolower(static_cast<unsigned char>(Value(chr))))
                         : Value(chr);
      };
      result.push_back((scalar(value[i - 1]) << 32U) | scalar(value[i]));
    }
    absl::c_sort(result);
    result.erase(std::unique(result.begin(), result.end()), result.end());
    return result;
  };
  if (pattern.size() < 2 || text.size() < 2) {
    if (pattern.size() != text.size()) {
      return 0;
    }
    return pattern.empty() || SameChar(pattern.front(), text.front(), fold_case) ? 100 : 0;
  }
  const std::vector<std::uint64_t> lhs = shingles(pattern);
  const std::vector<std::uint64_t> rhs = shingles(text);
  std::size_t intersection = 0;
  auto left = lhs.begin();
  auto right = rhs.begin();
  while (left != lhs.end() && right != rhs.end()) {
    if (*left < *right) {
      ++left;
    } else if (*right < *left) {
      ++right;
    } else {
      ++intersection;
      ++left;
      ++right;
    }
  }
  const std::size_t count = lhs.size() + rhs.size() - intersection;
  return static_cast<int>(((intersection * 100) + (count / 2)) / count);
}

}  // namespace

std::optional<int> SequencePercent(std::string_view pattern, std::string_view text, bool fold_case) {
  return WithTextPair(pattern, text, fold_case, [](auto query, auto candidate, bool fold) {
    return SequencePercentImpl(query, candidate, fold);
  });
}

int LevenshteinPercent(std::string_view pattern, std::string_view text, bool fold_case) {
  return WithTextPair(pattern, text, fold_case, [](auto query, auto candidate, bool fold) {
    return LevenshteinPercentImpl(query, candidate, fold);
  });
}

int ShinglePercent(std::string_view pattern, std::string_view text, bool fold_case) {
  return WithTextPair(pattern, text, fold_case, [](auto query, auto candidate, bool fold) {
    return ShinglePercentImpl(query, candidate, fold);
  });
}

namespace {
// The cheap substitution classes are deliberately small and deterministic; no
// language, keyboard layout, transliteration, or visual-confusable heuristic.
char32_t SimilarityClass(char32_t chr) {
  if (chr == 'z') {
    return 'y';
  }
  if (chr == 'Z') {
    return 'Y';
  }
  if (chr < 128 || chr > 0x10FFFF) {
    return chr;
  }
  std::array<utf8proc_int32_t, 4> decomposition{};
  int boundary = 0;
  const auto size = utf8proc_decompose_char(
      static_cast<utf8proc_int32_t>(chr), decomposition.data(), static_cast<utf8proc_ssize_t>(decomposition.size()),
      static_cast<unsigned>(UTF8PROC_DECOMPOSE) | static_cast<unsigned>(UTF8PROC_STABLE), &boundary);
  if (size < 2 || std::cmp_greater(size, decomposition.size())) {
    return chr;
  }
  for (std::size_t at = 1; std::cmp_less(at, size); ++at) {
    const auto category = Category(static_cast<char32_t>(decomposition.at(at)));
    if (category != UTF8PROC_CATEGORY_MN && category != UTF8PROC_CATEGORY_MC && category != UTF8PROC_CATEGORY_ME) {
      return chr;
    }
  }
  return SimilarityClass(static_cast<char32_t>(decomposition.front()));
}

// Banded storage retains earlier rows for unrestricted transpositions. Entries
// outside the band cannot belong to an accepted path: their length difference
// alone costs more than the budget. O(L * budget) space, rather than an unbounded
// square matrix for long, almost-identical paths.
struct EditRow {
  std::size_t first = 0;
  std::vector<std::size_t> costs;

  std::size_t Get(std::size_t column, std::size_t infinity) const {
    return column >= first && column - first < costs.size() ? costs[column - first] : infinity;
  }
};

std::size_t DifferentCost(char32_t lhs_class, char32_t rhs_class) {
  return lhs_class == rhs_class ? 1 : 4;
}

std::size_t PreviousColumn(const std::vector<std::size_t>& columns, std::size_t first) {
  const auto before = std::lower_bound(columns.begin(), columns.end(), std::max<std::size_t>(first, 1));
  return before == columns.begin() ? 0 : *std::prev(before);
}

struct EditPosition {
  std::size_t row;
  std::size_t column;
};

struct EditTableView {
  Text<Symbol> pattern;
  Text<Symbol> text;
  const std::vector<EditRow>& rows;
  std::size_t infinity;

  std::size_t SwapCost(
      EditPosition current,
      std::array<std::size_t, 2> previous_rows,
      std::array<std::size_t, 2> previous_columns) const {
    std::size_t best = infinity;
    for (const auto query_at : previous_rows) {
      for (const auto text_at : previous_columns) {
        if (query_at == 0 || text_at == 0) {
          continue;
        }
        const auto removed = 4 * (current.row - query_at - 1);
        const auto inserted = 4 * (current.column - text_at - 1);
        const auto variations =
            static_cast<std::size_t>(!SameChar(pattern[query_at - 1], text[current.column - 1], false))
            + static_cast<std::size_t>(!SameChar(pattern[current.row - 1], text[text_at - 1], false));
        const auto cost = rows[query_at - 1].Get(text_at - 1, infinity) + removed + 4 + inserted + variations;
        best = std::min(best, cost);
      }
    }
    return best;
  }
};

std::size_t WeightedEditDistance(Text<Symbol> pattern, Text<Symbol> text, std::size_t band) {
  const std::size_t infinity = 4 * (pattern.size() + text.size());
  std::vector<char32_t> pattern_classes;
  std::vector<char32_t> text_classes;
  for (const auto chr : pattern) {
    pattern_classes.push_back(SimilarityClass(Value(chr)));
  }
  for (const auto chr : text) {
    text_classes.push_back(SimilarityClass(Value(chr)));
  }
  std::vector<EditRow> rows;
  rows.reserve(pattern.size() + 1);
  rows.push_back({.first = 0, .costs = std::vector<std::size_t>(std::min(text.size(), band) + 1)});
  for (std::size_t text_at = 0; text_at < rows.front().costs.size(); ++text_at) {
    rows.front().costs[text_at] = 4 * text_at;
  }
  std::map<char32_t, std::size_t> last_row;
  std::map<std::string_view, std::size_t> exact_last_row;
  // Candidate occurrence lists recover the last similar-class column outside the
  // active band, which the unrestricted recurrence needs for later swaps.
  // A swap can include cheap substitutions on its two endpoints. Ordinary
  // substitutions need no such path: two substitutions cost less than that swap.
  // Keep both exact and similar occurrences: a more recent similar character
  // must not hide an older exact endpoint whose swap avoids the extra unit.
  std::map<char32_t, std::vector<std::size_t>> columns;
  std::map<std::string_view, std::vector<std::size_t>> exact_columns;
  for (std::size_t text_at = 1; text_at <= text.size(); ++text_at) {
    columns[text_classes[text_at - 1]].push_back(text_at);
    exact_columns[text[text_at - 1].bytes].push_back(text_at);
  }
  for (std::size_t query_at = 1; query_at <= pattern.size(); ++query_at) {
    const std::size_t first = query_at > band ? query_at - band : 0;
    const std::size_t end = std::min(text.size(), query_at + band);
    EditRow row{.first = first, .costs = std::vector<std::size_t>(end - first + 1, infinity)};
    std::size_t last_column = PreviousColumn(columns[pattern_classes[query_at - 1]], first);
    std::size_t exact_last_column = PreviousColumn(exact_columns[pattern[query_at - 1].bytes], first);
    const EditTableView table{.pattern = pattern, .text = text, .rows = rows, .infinity = infinity};
    for (std::size_t text_at = first; text_at <= end; ++text_at) {
      if (text_at == 0) {
        row.costs[text_at - first] = 4 * query_at;
        continue;
      }
      const std::array previous_rows = {last_row[text_classes[text_at - 1]], exact_last_row[text[text_at - 1].bytes]};
      const std::array previous_columns = {last_column, exact_last_column};
      const bool same = SameChar(pattern[query_at - 1], text[text_at - 1], false);
      const std::size_t substitution =
          same ? 0 : DifferentCost(pattern_classes[query_at - 1], text_classes[text_at - 1]);
      if (same) {
        exact_last_column = text_at;
      }
      if (pattern_classes[query_at - 1] == text_classes[text_at - 1]) {
        last_column = text_at;
      }
      std::size_t cost = std::min({
          rows.back().Get(text_at, infinity) + 4,
          row.Get(text_at - 1, infinity) + 4,
          rows.back().Get(text_at - 1, infinity) + substitution,
      });
      cost = std::min(cost, table.SwapCost({.row = query_at, .column = text_at}, previous_rows, previous_columns));
      row.costs[text_at - first] = cost;
    }
    rows.push_back(std::move(row));
    last_row[pattern_classes[query_at - 1]] = query_at;
    exact_last_row[pattern[query_at - 1].bytes] = query_at;
  }
  return rows.back().Get(text.size(), infinity);
}

int EditPercent(std::size_t length, std::size_t cost) {
  const auto ceiling = 4 * length;
  return static_cast<int>((((ceiling - cost) * 100) + (ceiling / 2)) / ceiling);
}

std::optional<int> AutoPercentImpl(Text<Symbol> pattern, Text<Symbol> text, int level) {
  const std::size_t length = std::max(pattern.size(), text.size());
  if (length == 0) {
    return 100;
  }
  if (pattern.empty() || text.empty()) {
    return std::nullopt;
  }
  const std::size_t budget = std::max<std::size_t>(
      1, level == 1   ? 2 * length / 3
         : level == 2 ? 4 * length / 3
                      : 2 * length);
  const std::size_t band = budget / 4;
  if (length - std::min(pattern.size(), text.size()) > band) {
    return std::nullopt;
  }
  // Shared ends cannot improve an edit path. Trim them before retaining rows;
  // the tolerance and percentage still use the original normalized length.
  while (!pattern.empty() && !text.empty() && SameChar(pattern.front(), text.front(), false)) {
    pattern = pattern.subspan(1);
    text = text.subspan(1);
  }
  while (!pattern.empty() && !text.empty() && SameChar(pattern.back(), text.back(), false)) {
    pattern = pattern.first(pattern.size() - 1);
    text = text.first(text.size() - 1);
  }
  if (pattern.empty() || text.empty()) {
    const auto cost = 4 * std::max(pattern.size(), text.size());
    if (cost > budget) {
      return std::nullopt;
    }
    return EditPercent(length, cost);
  }
  const std::size_t cost = WeightedEditDistance(pattern, text, band);
  if (cost > budget) {
    return std::nullopt;
  }
  return EditPercent(length, cost);
}
}  // namespace

std::optional<int> AutoPercent(std::string_view pattern, std::string_view text, bool fold_case, int level) {
  if (level < 1 || level > 3) {
    return std::nullopt;
  }
  const auto query = PrepareUtf8(pattern, fold_case);
  const auto candidate = PrepareUtf8(text, fold_case);
  return AutoPercentImpl(Text<Symbol>(query.symbols), Text<Symbol>(candidate.symbols), level);
}

bool HasUppercase(std::string_view text) {
  while (!text.empty()) {
    const auto scalar = Decode(text);
    const auto category = Category(scalar.value);
    if (category == UTF8PROC_CATEGORY_LU || category == UTF8PROC_CATEGORY_LT) {
      return true;
    }
    text.remove_prefix(scalar.bytes);
  }
  return false;
}

absl::StatusOr<Config> ParseConfig(std::string_view value) {
  Config config;
  const auto colon = value.find(':');
  const auto name = value.substr(0, colon);
  if (name == "auto") {
    config.model = Model::kAuto;
  } else if (name == "fzf" || (colon == std::string_view::npos && name.ends_with('%'))) {
    config.model = Model::kFzf;
  } else if (name == "sequence") {
    config.model = Model::kSequence;
  } else if (name == "edit" || name == "levenshtein") {
    config.model = Model::kLevenshtein;
  } else if (name == "shingles") {
    config.model = Model::kShingles;
  } else {
    return absl::InvalidArgumentError(
        "unknown fuzzy model (use auto / fzf / sequence / levenshtein / shingles; edit aliases levenshtein)");
  }
  if (colon == std::string_view::npos && !name.ends_with('%')) {
    return config;
  }
  auto parameter = colon == std::string_view::npos ? value : value.substr(colon + 1);
  if (config.model == Model::kAuto) {
    if (parameter == "1" || parameter == "2" || parameter == "3") {
      config.level = parameter.front() - '0';
      return config;
    }
    return absl::InvalidArgumentError("auto fuzzy level must be 1, 2, or 3");
  }
  if (!parameter.ends_with('%') || parameter.size() < 2) {
    return absl::InvalidArgumentError("fuzzy threshold must be [MODEL:]PCT% (0% through 100%)");
  }
  parameter.remove_suffix(1);
  int percent = 0;
  for (const char digit : parameter) {
    if (digit < '0' || digit > '9') {
      return absl::InvalidArgumentError("fuzzy threshold must be [MODEL:]PCT% (0% through 100%)");
    }
    // Bound before multiplication, including arbitrarily long untrusted input.
    if (percent > 10 || (percent == 10 && digit > '0')) {
      return absl::InvalidArgumentError("fuzzy threshold must be between 0% and 100%");
    }
    percent = (percent * 10) + (digit - '0');
  }
  config.threshold = percent;
  return config;
}

}  // namespace xff::fuzzy
