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
#include <map>
#include <optional>
#include <queue>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#include "gmock/gmock.h"
#include "gtest/gtest.h"

namespace xff::fuzzy {
namespace {

using ::testing::_;
using ::testing::AllOf;
using ::testing::Eq;
using ::testing::Ge;
using ::testing::Gt;
using ::testing::IsFalse;
using ::testing::IsNull;
using ::testing::IsTrue;
using ::testing::Le;
using ::testing::Lt;
using ::testing::NotNull;
using ::testing::Optional;

struct FuzzyTest : ::testing::Test {};

TEST_F(FuzzyTest, AutoUsesSymmetricWeightedEditsAndIncreasingBudgets) {
  EXPECT_THAT(AutoPercent("yellow", "yello", false), Optional(83));
  EXPECT_THAT(AutoPercent("yello", "yellow", false), Optional(83));
  EXPECT_THAT(AutoPercent("yellow", "zellow", false), Optional(96));
  EXPECT_THAT(AutoPercent("yellow", "yellwo", false), Optional(83));
  EXPECT_THAT(AutoPercent("yellow", "fallow", false, 1), Eq(std::nullopt));
  EXPECT_THAT(AutoPercent("yellow", "fallow", false, 2), Optional(67));
  EXPECT_THAT(AutoPercent("yellow", "fallaw", false, 2), Eq(std::nullopt));
  EXPECT_THAT(AutoPercent("yellow", "fallaw", false, 3), Optional(50));
  EXPECT_THAT(AutoPercent("y", "z", false), Optional(75));
  EXPECT_THAT(AutoPercent("a", "b", false), Eq(std::nullopt));
  EXPECT_THAT(AutoPercent("ab", "ac", false), Eq(std::nullopt));
  EXPECT_THAT(AutoPercent("ab", "ac", false, 3), Optional(50));
  EXPECT_THAT(AutoPercent("", "", false), Optional(100));
  EXPECT_THAT(AutoPercent("", "a", false), Eq(std::nullopt));
  EXPECT_THAT(AutoPercent("tmh", "the_main_header.h", false), Eq(std::nullopt));
  EXPECT_THAT(AutoPercent("abc", "abc", false, 0), Eq(std::nullopt));
}

TEST_F(FuzzyTest, AutoAllowsRepeatedEditsToTransposedCharacters) {
  // CA -> AC -> ABC costs two edits; restricted optimal-string-alignment
  // distance would incorrectly charge three. The unchanged suffix sets L=6.
  EXPECT_THAT(AutoPercent("CAXXX", "ABCXXX", false), Optional(67));
  EXPECT_THAT(AutoPercent("ABCXXX", "CAXXX", false), Optional(67));
  EXPECT_THAT(AutoPercent("ayxxx", "zaxxx", false), Optional(75));
  // A later similar character must not hide an earlier exact swap endpoint.
  EXPECT_THAT(AutoPercent("aay", "ayza", false, 3), Optional(50));
}

// Independent shortest-path oracle: apply actual edits to complete strings.
// The small alphabet includes the cheap y/z class; the spare length permits
// insertion/deletion around swaps without reproducing the production recurrence.
std::map<std::string, int> EditOracle(const std::string& source) {
  using Node = std::pair<int, std::string>;
  std::priority_queue<Node, std::vector<Node>, std::greater<>> pending;
  std::map<std::string, int> distances = {{source, 0}};
  pending.emplace(0, source);
  while (!pending.empty()) {
    const auto [cost, word] = pending.top();
    pending.pop();
    if (distances.at(word) != cost) {
      continue;
    }
    const auto visit = [&](std::string next, int added) {
      const auto found = distances.find(next);
      if (found == distances.end() || cost + added < found->second) {
        distances[next] = cost + added;
        pending.emplace(cost + added, std::move(next));
      }
    };
    for (std::size_t at = 0; at <= word.size(); ++at) {
      if (word.size() < 5) {
        for (const char chr : std::string_view("ayz")) {
          visit(word.substr(0, at) + chr + word.substr(at), 4);
        }
      }
      if (at == word.size()) {
        continue;
      }
      visit(word.substr(0, at) + word.substr(at + 1), 4);
      for (const char chr : std::string_view("ayz")) {
        auto next = word;
        next[at] = chr;
        visit(std::move(next), chr == word[at] ? 0 : chr != 'a' && word[at] != 'a' ? 1 : 4);
      }
      if (at + 1 < word.size()) {
        auto next = word;
        std::swap(next[at], next[at + 1]);
        visit(std::move(next), 4);
      }
    }
  }
  return distances;
}

TEST_F(FuzzyTest, AutoAgreesWithIndependentEditGraph) {
  std::vector<std::string> words = {""};
  for (int length = 1; length <= 4; ++length) {
    const auto previous = words;
    for (const auto& word : previous) {
      if (word.size() != static_cast<std::size_t>(length - 1)) {
        continue;
      }
      for (const char chr : std::string_view("ayz")) {
        words.push_back(word + chr);
      }
    }
  }
  for (const auto& lhs : words) {
    const auto distances = EditOracle(lhs);
    for (const auto& rhs : words) {
      const auto length = std::max(lhs.size(), rhs.size());
      for (int level = 1; level <= 3; ++level) {
        const auto budget = std::max<std::size_t>(
            1, level == 1   ? 2 * length / 3
               : level == 2 ? 4 * length / 3
                            : 2 * length);
        const auto cost = static_cast<std::size_t>(distances.at(rhs));
        std::optional<int> expected;
        if (length == 0) {
          expected = 100;
        } else if (!lhs.empty() && !rhs.empty() && cost <= budget) {
          const auto ceiling = 4 * length;
          expected = static_cast<int>((((ceiling - cost) * 100) + (ceiling / 2)) / ceiling);
        }
        EXPECT_THAT(AutoPercent(lhs, rhs, false, level), Eq(expected)) << lhs << "/" << rhs << " level " << level;
      }
    }
  }
}

TEST_F(FuzzyTest, AutoIsSymmetricAndLevelsAreMonotoneOnShortWords) {
  std::vector<std::string> words = {""};
  for (int length = 1; length <= 3; ++length) {
    const auto previous = words;
    for (const auto& word : previous) {
      if (word.size() != static_cast<std::size_t>(length - 1)) {
        continue;
      }
      for (const char chr : std::string_view("ayz")) {
        words.push_back(word + chr);
      }
    }
  }
  for (const auto& lhs : words) {
    for (const auto& rhs : words) {
      bool accepted = false;
      for (int level = 1; level <= 3; ++level) {
        const auto score = AutoPercent(lhs, rhs, false, level);
        EXPECT_THAT(score, Eq(AutoPercent(rhs, lhs, false, level))) << lhs << "/" << rhs << " level " << level;
        if (accepted) {
          EXPECT_THAT(score, Optional(Ge(0)));
        }
        accepted = score.has_value();
      }
    }
  }
}

TEST_F(FuzzyTest, CompiledExtendedQueryTruthAgreesWithRankedResults) {
  static constexpr auto kQueries = std::to_array<std::string_view>({
      "",           "itm",
      "hdn",        "zzzz",
      "'item",      "'item'",
      "^item",      ".txt$",
      "^item.txt$", "!item",
      "!'itm",      "item | hidden",
      "item !log",  "^item | ^hidden .txt$",
      "a\\ b",      "|",
      "$",          "^",
      "'",
  });
  static constexpr auto kCandidates = std::to_array<std::string_view>({
      "",
      "item.txt",
      "ITEM.TXT",
      "a/long/path/item.txt",
      ".hidden_item.log",
      "hidden.txt",
      "a b",
      " item.txt ",
  });
  for (const auto query : kQueries) {
    const FzfQuery compiled(query);
    for (const auto candidate : kCandidates) {
      for (const bool fold : {false, true}) {
        SCOPED_TRACE(std::string(query) + " / " + std::string(candidate));
        const auto ranked = compiled.Percent(candidate, fold);
        EXPECT_THAT(ranked, Eq(FzfPercent(query, candidate, fold)));
        if (compiled.Matches(candidate, fold)) {
          EXPECT_THAT(ranked, Optional(_));
        } else {
          EXPECT_THAT(ranked, Eq(std::nullopt));
        }
      }
    }
  }
}

TEST_F(FuzzyTest, TheCharactersMustAppearInOrder) {
  // The rule in one line: a subsequence, so the gaps are free but the ORDER is not.
  EXPECT_THAT(Matches("tmh", "the/main/header.h", /*fold_case=*/false), IsTrue());
  EXPECT_THAT(Matches("hmt", "the/main/header.h", /*fold_case=*/false), IsFalse());
}

TEST_F(FuzzyTest, EveryPatternCharacterHasToBeThere) {
  EXPECT_THAT(Matches("abc", "a-b-c", /*fold_case=*/false), IsTrue());
  EXPECT_THAT(Matches("abcd", "a-b-c", /*fold_case=*/false), IsFalse());
}

TEST_F(FuzzyTest, ARepeatedCharacterNeedsAsManyOccurrences) {
  // The greedy scan consumes each match, so `aa` needs two `a`s rather than matching one twice.
  EXPECT_THAT(Matches("aa", "banana", /*fold_case=*/false), IsTrue());
  EXPECT_THAT(Matches("aaaa", "banana", /*fold_case=*/false), IsFalse());
}

TEST_F(FuzzyTest, AnEmptyPatternMatchesAnythingAndAnEmptyTextOnlyAnEmptyPattern) {
  // Same as an empty glob: a pattern that constrains nothing matches everything.
  EXPECT_THAT(Matches("", "anything", /*fold_case=*/false), IsTrue());
  EXPECT_THAT(Matches("", "", /*fold_case=*/false), IsTrue());
  EXPECT_THAT(Matches("a", "", /*fold_case=*/false), IsFalse());
}

TEST_F(FuzzyTest, CaseFoldingIsTheCallersChoice) {
  EXPECT_THAT(Matches("RM", "README.md", /*fold_case=*/false), IsTrue());
  EXPECT_THAT(Matches("rm", "README.md", /*fold_case=*/false), IsFalse());
  EXPECT_THAT(Matches("rm", "README.md", /*fold_case=*/true), IsTrue());
  EXPECT_THAT(Matches("RM", "readme.md", /*fold_case=*/true), IsTrue());
}

TEST_F(FuzzyTest, TheWholeTextIsSearchedNotJustItsStart) {
  // An anchored match would be a prefix test; a fuzzy finder is expected to find `deep` in the tail.
  EXPECT_THAT(Matches("deep", "a/very/long/path/deep", /*fold_case=*/false), IsTrue());
}

TEST_F(FuzzyTest, SeparatorsAreOrdinaryCharacters) {
  // A pattern may spell the separator itself, which is what makes `s/f` mean "f under some s".
  EXPECT_THAT(Matches("s/f", "src/file.cc", /*fold_case=*/false), IsTrue());
  EXPECT_THAT(Matches("f/s", "src/file.cc", /*fold_case=*/false), IsFalse());
}

struct FuzzyScoreTest : ::testing::Test {
  // The only thing a score means is "better than that other one", so the assertions are comparisons.
  static int ScoreOf(std::string_view pattern, std::string_view text, bool fold_case = false) {
    const std::optional<int> score = Score(pattern, text, fold_case);
    return score.value_or(-1);
  }
};

TEST_F(FuzzyScoreTest, NoMatchScoresNothingAndAMatchingEmptyPatternScoresZero) {
  // nullopt rather than 0 for "no match", so a matching empty pattern (which constrains nothing and
  // therefore says nothing about quality) is not confused with a failure.
  EXPECT_THAT(Score("zzz", "the_main_header.h", false), Eq(std::nullopt));
  EXPECT_THAT(Score("", "anything", false), Optional(Eq(0)));
  EXPECT_THAT(Score("toolong", "short", false), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, PercentNormalizesScoresAcrossPatterns) {
  EXPECT_THAT(Percent("exact", "exact", false), Optional(Eq(100)));
  EXPECT_THAT(Percent("", "anything", false), Optional(Eq(100)));
  EXPECT_THAT(Percent("zzz", "anything", false), Eq(std::nullopt));
  EXPECT_THAT(Percent("foo", "far_out_of", false), Optional(AllOf(Ge(0), Lt(100))));
}

// The unchanged full alignment scorer is the normalization oracle. This intentionally pays
// for the old pattern-against-itself search instead of repeating the new closed-form ceiling.
std::optional<int> AlignmentNormalizedPercent(std::string_view pattern, std::string_view text, bool fold) {
  const auto score = Score(pattern, text, fold);
  if (!score.has_value()) {
    return std::nullopt;
  }
  if (pattern.empty()) {
    return 100;
  }
  const int ceiling = Score(pattern, pattern, fold).value_or(0);
  if (ceiling <= 0) {
    return std::nullopt;
  }
  const auto scaled = (static_cast<std::int64_t>(*score) * 100) / ceiling;
  return static_cast<int>(std::clamp<std::int64_t>(scaled, 0, 100));
}

TEST_F(FuzzyScoreTest, PreparedCeilingsRetainAlignmentScoresAndCaseSemantics) {
  // Repeated letters, camel-case boundaries and all separator kinds affect the bonus ceiling.
  std::vector<std::string> patterns{""};
  std::vector<std::string> frontier{""};
  static constexpr auto kAlphabet = std::to_array<char>({'a', 'A', '_', '.', '/'});
  for (int length = 0; length < 4; ++length) {
    std::vector<std::string> next;
    next.reserve(frontier.size() * kAlphabet.size());
    for (const std::string& prefix : frontier) {
      for (const char byte : kAlphabet) {
        next.push_back(prefix + byte);
      }
    }
    patterns.insert(patterns.end(), next.begin(), next.end());
    frontier = std::move(next);
  }
  patterns.push_back("a-b c");
  patterns.push_back("path/fileName.cc");
  patterns.push_back(std::string(160, 'a') + "_Tail");
  for (const std::string& pattern : patterns) {
    const FzfQuery compiled(pattern);
    const std::vector<std::string> texts{pattern, "a_A/a.a", "", "x" + pattern, pattern + "extra"};
    for (const std::string& text : texts) {
      for (const bool fold : {false, true}) {
        SCOPED_TRACE(pattern);
        SCOPED_TRACE(text);
        const auto expected = AlignmentNormalizedPercent(pattern, text, fold);
        EXPECT_THAT(Percent(pattern, text, fold), Eq(expected));
        // A space changes extended-query syntax, so only the plain term has this same oracle.
        if (!pattern.contains(' ')) {
          EXPECT_THAT(compiled.Percent(text, fold), Eq(expected));
        }
      }
    }
  }
}

TEST_F(FuzzyScoreTest, WorkspaceReusesRowsAcrossPatternsLengthsAndMoves) {
  ScoreWorkspace workspace;
  EXPECT_THAT(Score("", "empty needs no rows", false, workspace), Optional(Eq(0)));
  EXPECT_THAT(workspace.rows, IsNull());
  EXPECT_THAT(workspace.capacity, Eq(0));
  const FzfQuery query("fl | ^file .txt$");
  static constexpr auto kTexts = std::to_array<std::string_view>({
      "file.txt",
      "a/long_path/fileName.txt",
      "not-a-match",
      "",
      "FILE.TXT",
      "fl.txt",
  });
  static constexpr auto kPatterns = std::to_array<std::string_view>({"", "fl", "file", "F", "z", "aa"});
  for (int repeat = 0; repeat < 3; ++repeat) {
    for (const std::string_view text : kTexts) {
      for (const bool fold : {false, true}) {
        for (const std::string_view pattern : kPatterns) {
          SCOPED_TRACE(pattern);
          SCOPED_TRACE(text);
          EXPECT_THAT(Score(pattern, text, fold, workspace), Eq(Score(pattern, text, fold)));
          EXPECT_THAT(Percent(pattern, text, fold, workspace), Eq(AlignmentNormalizedPercent(pattern, text, fold)));
        }
        EXPECT_THAT(query.Percent(text, fold, workspace), Eq(query.Percent(text, fold)));
      }
    }
  }
  EXPECT_THAT(workspace.rows, NotNull());
  const std::size_t capacity = workspace.capacity;
  EXPECT_THAT(Score("f", "file", false, workspace), Optional(Eq(24)));
  EXPECT_THAT(workspace.capacity, Eq(capacity));
  auto moved = std::move(workspace);
  EXPECT_THAT(Score("fl", "file", false, moved), Eq(Score("fl", "file", false)));
  // A moved-from workspace can be used again; its retained scalar capacity must not mask an empty buffer.
  EXPECT_THAT(Score("a", "a", false, workspace), Optional(Eq(24)));
}

TEST_F(FuzzyScoreTest, ImmutableQuerySharesNoWorkspaceBetweenThreads) {
  const FzfQuery query("fl | foo");
  std::array<ScoreWorkspace, 2> workspaces;
  std::array<std::optional<int>, 2> observed;
  const auto evaluate = [&](std::size_t side, std::string_view text) {
    for (int repeat = 0; repeat < 1'000; ++repeat) {
      observed.at(side) = query.Percent(text, true, workspaces.at(side));
    }
  };
  std::thread left(evaluate, 0, "fileName.txt");
  std::thread right(evaluate, 1, "a/long/path/foo.cc");
  left.join();
  right.join();
  EXPECT_THAT(observed.at(0), Eq(query.Percent("fileName.txt", true)));
  EXPECT_THAT(observed.at(1), Eq(query.Percent("a/long/path/foo.cc", true)));
}

TEST_F(FuzzyScoreTest, LongCandidateGapsRetainLowQualityMatches) {
  const std::string prefix(1'500, 'a');
  const std::string text = prefix + "x";
  ScoreWorkspace workspace;
  EXPECT_THAT(Matches("x", text, false), IsTrue());
  EXPECT_THAT(Score("x", text, false, workspace), Optional(Eq(-1'484)));
  EXPECT_THAT(Percent("x", text, false, workspace), Optional(Eq(0)));
  const FzfQuery query("x");
  EXPECT_THAT(query.Matches(text, false), IsTrue());
  EXPECT_THAT(query.Percent(text, false, workspace), Optional(Eq(0)));
  const std::string separated = text + std::string(100, 'a') + "y";
  EXPECT_THAT(Score("xy", separated, false, workspace), Optional(Eq(-1'568)));
}

TEST_F(FuzzyScoreTest, GiantInputDoesNotIncreaseRetainedWorkspaceMemory) {
  ScoreWorkspace workspace;
  EXPECT_THAT(Score("a", "abc", false, workspace), Optional(Eq(24)));
  const std::size_t capacity = workspace.capacity;
  const std::string giant(ScoreWorkspace::kMaxRetainedCharacters + 1, 'a');
  EXPECT_THAT(Score("a", giant, false, workspace), Optional(Eq(24)));
  EXPECT_THAT(workspace.capacity, Eq(capacity));
  EXPECT_THAT(Score("ab", "a-b", false, workspace), Eq(Score("ab", "a-b", false)));
  EXPECT_THAT(workspace.capacity, Le(ScoreWorkspace::kMaxRetainedCharacters));
}

TEST_F(FuzzyScoreTest, FzfExtendedSearchCombinesSpaceSeparatedTerms) {
  // fzf's documented extended-search example: each space-separated term is required, while the
  // sigils choose prefix, suffix, and inverse-exact matching.
  // https://github.com/junegunn/fzf#search-syntax
  constexpr std::string_view query = "^music .mp3$ sbtrkt !fire";
  EXPECT_THAT(FzfPercent(query, "music-subtrakktor.mp3", true), Optional(Eq(75)));
  EXPECT_THAT(FzfPercent(query, "old-music-subtrakktor.mp3", true), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent(query, "music-fire-subtrakktor.mp3", true), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent(query, "music-subtrakktor.flac", true), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, FzfExtendedSearchSupportsDocumentedOrGroups) {
  // This is the compound OR example from fzf's search-syntax documentation.
  constexpr std::string_view query = "^core go$ | rb$ | py$";
  EXPECT_THAT(FzfPercent(query, "core.go", false), Optional(Eq(89)));
  EXPECT_THAT(FzfPercent(query, "core.rb", false), Optional(Eq(89)));
  EXPECT_THAT(FzfPercent(query, "core.py", false), Optional(Eq(89)));
  EXPECT_THAT(FzfPercent(query, "more.py", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent(query, "core.cc", false), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, FzfExtendedSearchDistinguishesAllTermOperators) {
  EXPECT_THAT(FzfPercent("'wild", "a-wild-card", false), Optional(AllOf(Ge(0), Le(100))));
  EXPECT_THAT(FzfPercent("'wild'", "a wild card", false), Optional(AllOf(Ge(0), Le(100))));
  EXPECT_THAT(FzfPercent("'wild'", "a-wilderness", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent("^music", "music-box", false), Optional(AllOf(Ge(0), Le(100))));
  EXPECT_THAT(FzfPercent(".mp3$", "music.mp3", false), Optional(AllOf(Ge(0), Le(100))));
  EXPECT_THAT(FzfPercent("^music.mp3$", "music.mp3", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("!fire", "music-water.mp3", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("!fire", "music-fire.mp3", false), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, FzfExtendedSearchMatchesUpstreamsCompoundParserCase) {
  // This combines every operator exactly as fzf's TestParseTermsExtended does. In particular,
  // `!'` means inverse FUZZY (not inverse exact), and each `|` extends only the adjacent OR set.
  // https://github.com/junegunn/fzf/blob/master/src/pattern_test.go
  constexpr std::string_view query = "aaa 'bbb ^ccc ddd$ !eee !'fff !^ggg !hhh$ | ^iii$ ^xxx | 'yyy | zzz$ | !ZZZ |";
  EXPECT_THAT(FzfPercent(query, "ccc-aaabbb-ddd", false), Optional(Eq(79)));
  // Immediate variations prove that the compound parser feeds the scoring model rather than merely
  // returning an in-range sentinel. Separating the exact `bbb` term improves its boundary bonus;
  // spreading `aaa` apart weakens its fuzzy alignment.
  EXPECT_THAT(FzfPercent(query, "ccc-aaa-bbb-ddd", false), Optional(Eq(83)));
  EXPECT_THAT(FzfPercent(query, "ccc-xaaxax-bbb-ddd", false), Optional(Eq(69)));
  EXPECT_THAT(FzfPercent(query, "ccc-aaabbb-x-ddd", false), Optional(Eq(79)));
  EXPECT_THAT(FzfPercent(query, "ccc-aaabbb-fff-ddd", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent(query, "ccc-aaabbb-eee-ddd", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent(query, "xxx-ccc-aaabbb-ddd", false), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, FzfAnchorsIgnoreCandidateEdgeWhitespaceLikeUpstream) {
  // fzf's PrefixMatch, SuffixMatch, and EqualMatch ignore candidate edge whitespace unless the
  // query explicitly begins or ends in whitespace. EqualMatch's own upstream test pins all three.
  // https://github.com/junegunn/fzf/blob/master/src/pattern_test.go#L83
  EXPECT_THAT(FzfPercent("^AbC$", "AbC", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("^AbC$", "  AbC  ", false), Optional(AllOf(Ge(0), Le(100))));
  EXPECT_THAT(FzfPercent("^AbC$", "ABC", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent("^music .mp3$", "  music-box.mp3  ", false), Optional(AllOf(Ge(0), Le(100))));
}

TEST_F(FuzzyScoreTest, FzfExtendedSearchPreservesEscapedSpaces) {
  EXPECT_THAT(FzfPercent("foo\\ bar baz", "prefix foo bar and baz", false), Optional(AllOf(Ge(0), Le(100))));
  EXPECT_THAT(FzfPercent("foo\\ bar baz", "foo_then_bar-baz", false), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, FzfExtendedSearchHandlesEmptyAndDegenerateTerms) {
  EXPECT_THAT(FzfPercent("", "anything", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("   ", "anything", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("! ^", "anything", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("''", "anything", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent("$", "a-dollar-$", false), Optional(AllOf(Ge(0), Le(100))));
  EXPECT_THAT(FzfPercent("foo |", "foo", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("| foo", "foo", false), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, FzfBoundaryTermsRequireBothWordEdges) {
  EXPECT_THAT(FzfPercent("'word'", "word", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("'word'", "word!", false), Optional(Eq(100)));
  EXPECT_THAT(FzfPercent("'word'", "!word", false), Optional(AllOf(Ge(0), Lt(100))));
  EXPECT_THAT(FzfPercent("'word'", "sword!", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent("'word'", "!words", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent("'longer'", "tiny", false), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, FzfAnchorsRejectCandidatesShorterThanTheirTerms) {
  EXPECT_THAT(FzfPercent("^long", "lo", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent("long$", "ng", false), Eq(std::nullopt));
  EXPECT_THAT(FzfPercent("^long$", "longer", false), Eq(std::nullopt));
}

TEST_F(FuzzyScoreTest, FzfScoringMatchesPublishedRealWorldCases) {
  // Candidate/query pairs maintained by fzf itself exercise camel humps, word boundaries, and path
  // separators. They are drawn from src/algo/algo_test.go in the upstream fzf repository.
  EXPECT_THAT(FzfPercent("oBZ", "fooBarbaz1", true), Optional(Eq(72)));
  EXPECT_THAT(FzfPercent("fbb", "foo bar baz", false), Optional(Eq(91)));
  EXPECT_THAT(FzfPercent("rdoc", "/AutomatorDocument.icns", true), Optional(Eq(90)));
  EXPECT_THAT(FzfPercent("zshc", "/man1/zshcompctl.1", false), Optional(Eq(93)));
  EXPECT_THAT(FzfPercent("zshc", "/.oh-my-zsh/cache", false), Optional(Eq(90)));
}

TEST_F(FuzzyScoreTest, FzfScoringOrdersNearbyBoundaryAndGapVariants) {
  const int camel = FzfPercent("oBZ", "fooBarbaz1", true).value_or(-1);
  const int underscores = FzfPercent("oBZ", "foo_bar_baz1", true).value_or(-1);
  const int long_gaps = FzfPercent("oBZ", "foo---bar---baz1", true).value_or(-1);
  EXPECT_THAT(camel, Eq(72));
  EXPECT_THAT(underscores, Eq(60));
  EXPECT_THAT(long_gaps, Eq(55));
  EXPECT_THAT(camel, Gt(underscores));
  EXPECT_THAT(underscores, Gt(long_gaps));
}

TEST_F(FuzzyScoreTest, LevenshteinPercentPinsConcreteSpellingSimilarities) {
  EXPECT_THAT(LevenshteinPercent("foo", "foo", false), Eq(100));
  EXPECT_THAT(LevenshteinPercent("foo", "fool", false), Eq(75));
  EXPECT_THAT(LevenshteinPercent("foo", "fof", false), Eq(67));
  EXPECT_THAT(LevenshteinPercent("foo", "ffo", false), Eq(67));
  EXPECT_THAT(LevenshteinPercent("foo", "ofo", false), Eq(33));
  EXPECT_THAT(LevenshteinPercent("foo", "oof", false), Eq(33));
  EXPECT_THAT(LevenshteinPercent("foo", "off", false), Eq(0));
  EXPECT_THAT(LevenshteinPercent("bar", "baz", false), Eq(67));
}

TEST_F(FuzzyScoreTest, LevenshteinPercentHandlesCaseAndEmptyStrings) {
  EXPECT_THAT(LevenshteinPercent("Foo", "foo", false), Eq(67));
  EXPECT_THAT(LevenshteinPercent("Foo", "foo", true), Eq(100));
  EXPECT_THAT(LevenshteinPercent("", "", false), Eq(100));
  EXPECT_THAT(LevenshteinPercent("", "foo", false), Eq(0));
  EXPECT_THAT(LevenshteinPercent("foo", "", false), Eq(0));
}

TEST_F(FuzzyScoreTest, LevenshteinPercentPinsClassicMultiEditCases) {
  EXPECT_THAT(LevenshteinPercent("kitten", "sitting", false), Eq(57));
  EXPECT_THAT(LevenshteinPercent("flaw", "lawn", false), Eq(50));
  EXPECT_THAT(LevenshteinPercent("intention", "execution", false), Eq(44));
}

TEST_F(FuzzyScoreTest, SequencePercentIsPlainSubsequenceCoverage) {
  EXPECT_THAT(SequencePercent("foo", "foo", false), Optional(Eq(100)));
  EXPECT_THAT(SequencePercent("foo", "fool", false), Optional(Eq(75)));
  EXPECT_THAT(SequencePercent("foo", "f_o_o", false), Optional(Eq(60)));
  EXPECT_THAT(SequencePercent("foo", "ofo", false), Eq(std::nullopt));
  EXPECT_THAT(SequencePercent("bar", "baz", false), Eq(std::nullopt));
  EXPECT_THAT(SequencePercent("", "", false), Optional(Eq(100)));
}

TEST_F(FuzzyScoreTest, SequencePercentHandlesLongPathAbbreviationsWithoutTermSyntax) {
  EXPECT_THAT(SequencePercent("s/m/h", "src/main/include/main_header.h", false), Optional(Eq(17)));
  EXPECT_THAT(SequencePercent("s/m/h", "src/helper/main.cc", false), Eq(std::nullopt));
  EXPECT_THAT(SequencePercent("a | b", "alpha | beta", false), Optional(Eq(42)));
}

TEST_F(FuzzyScoreTest, ShinglePercentPinsTheSmallPermutationTable) {
  EXPECT_THAT(ShinglePercent("foo", "foo", false), Eq(100));
  EXPECT_THAT(ShinglePercent("foo", "oof", false), Eq(33));
  EXPECT_THAT(ShinglePercent("foo", "ofo", false), Eq(33));
  EXPECT_THAT(ShinglePercent("foo", "off", false), Eq(0));
  EXPECT_THAT(ShinglePercent("foo", "fof", false), Eq(33));
  EXPECT_THAT(ShinglePercent("foo", "ffo", false), Eq(33));
}

TEST_F(FuzzyScoreTest, ShinglePercentHandlesCaseAndShortStrings) {
  EXPECT_THAT(ShinglePercent("Foo", "foo", false), Eq(33));
  EXPECT_THAT(ShinglePercent("Foo", "foo", true), Eq(100));
  EXPECT_THAT(ShinglePercent("", "", false), Eq(100));
  EXPECT_THAT(ShinglePercent("f", "f", false), Eq(100));
  EXPECT_THAT(ShinglePercent("f", "o", false), Eq(0));
  EXPECT_THAT(ShinglePercent("f", "ff", false), Eq(0));
}

TEST_F(FuzzyScoreTest, ShinglePercentPinsLongerSetOverlapCases) {
  EXPECT_THAT(ShinglePercent("night", "nacht", false), Eq(14));
  EXPECT_THAT(ShinglePercent("context", "contact", false), Eq(33));
  EXPECT_THAT(ShinglePercent("directory", "dictionary", false), Eq(21));
}

TEST_F(FuzzyScoreTest, WordStartsBeatCharactersBuriedInsideWords) {
  // The whole point of ranking: `tmh` typed as an abbreviation means the initials.
  EXPECT_THAT(ScoreOf("tmh", "the_main_header.h"), Gt(ScoreOf("tmh", "automath.hpp")));
  EXPECT_THAT(ScoreOf("rdme", "README.md", true), Gt(ScoreOf("rdme", "unrelated_me.txt", true)));
}

TEST_F(FuzzyScoreTest, ConsecutiveCharactersBeatScatteredOnes) {
  EXPECT_THAT(ScoreOf("abc", "xabcx"), Gt(ScoreOf("abc", "xaxbxcx")));
}

TEST_F(FuzzyScoreTest, AnEarlierMatchBeatsALaterOne) {
  EXPECT_THAT(ScoreOf("abc", "abc_zzzzzzzz"), Gt(ScoreOf("abc", "zzzzzzzz_abc")));
}

TEST_F(FuzzyScoreTest, MoreMatchedCharactersAlwaysWin) {
  // The per-character weight is far larger than any bonus, so a longer match cannot lose to a
  // shorter one that happens to sit on nicer boundaries.
  EXPECT_THAT(ScoreOf("main", "the_main_header.h"), Gt(ScoreOf("mh", "the_main_header.h")));
}

TEST_F(FuzzyScoreTest, ALaterAlignmentIsTakenWhenItIsTheBetterOne) {
  // `a_ab` holds two alignments of `ab`: the greedy one (the first `a`, then the only `b`, scattered)
  // and the adjacent pair at the end. Taking the better one is the whole reason scoring needs an
  // alignment search rather than the left-to-right scan Matches gets away with - here it must score
  // as well as `_ab` does, where only the good alignment exists.
  EXPECT_THAT(ScoreOf("ab", "a_ab"), Eq(ScoreOf("ab", "x_ab")));
}

TEST_F(FuzzyScoreTest, CamelCaseHumpsCountAsWordStarts) {
  // Folding, because a hump is by definition upper case and the pattern people type is not.
  EXPECT_THAT(ScoreOf("mh", "theMainHeader", true), Gt(ScoreOf("mh", "themainheader", true)));
}

TEST_F(FuzzyScoreTest, FoldingCaseChangesWhatMatchesNotHowItRanks) {
  EXPECT_THAT(Score("TMH", "the_main_header.h", false), Eq(std::nullopt));
  EXPECT_THAT(Score("TMH", "the_main_header.h", true), Optional(Eq(ScoreOf("tmh", "the_main_header.h"))));
}

TEST_F(FuzzyScoreTest, EveryScoredMatchIsAlsoAMatch) {
  // The two entry points must never disagree: whatever Matches accepts, Score must score.
  static constexpr std::array kCases = std::to_array<std::pair<std::string_view, std::string_view>>({
      {"tmh", "the_main_header.h"},
      {"abc", "aabbcc"},
      {"h", "h"},
      {"zz", "z"},
      {"", "anything"},
      {"xyz", "the_main_header.h"},
  });
  for (const auto& [pattern, text] : kCases) {
    if (Matches(pattern, text, false)) {
      EXPECT_THAT(Score(pattern, text, false), Optional(_)) << pattern << " / " << text;
    } else {
      EXPECT_THAT(Score(pattern, text, false), Eq(std::nullopt)) << pattern << " / " << text;
    }
  }
}

}  // namespace
}  // namespace xff::fuzzy
