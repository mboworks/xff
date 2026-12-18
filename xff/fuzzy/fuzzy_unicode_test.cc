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

#include <array>
#include <optional>
#include <string_view>

#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "xff/fuzzy/fuzzy.h"

namespace xff::fuzzy {
namespace {
using ::testing::Eq;
using ::testing::IsFalse;
using ::testing::IsTrue;
using ::testing::Optional;

struct FuzzyUnicodeTest : ::testing::Test {};

TEST_F(FuzzyUnicodeTest, CanonicalEquivalentsMatchAcrossEveryModel) {
  // U+0301 is an invisible combining acute accent; NFC composes it with e.
  constexpr std::string_view kComposed = "café";
  constexpr std::string_view kDecomposed = "cafe\u0301";
  EXPECT_THAT(Matches(kComposed, kDecomposed, false), IsTrue());
  EXPECT_THAT(Percent(kComposed, kDecomposed, false), Optional(100));
  EXPECT_THAT(FzfQuery(kDecomposed).Percent(kComposed, false), Optional(100));
  EXPECT_THAT(SequencePercent(kComposed, kDecomposed, false), Optional(100));
  EXPECT_THAT(LevenshteinPercent(kComposed, kDecomposed, false), Eq(100));
  EXPECT_THAT(ShinglePercent(kComposed, kDecomposed, false), Eq(100));
  EXPECT_THAT(AutoPercent(kComposed, kDecomposed, false), Optional(100));
}

TEST_F(FuzzyUnicodeTest, MatchingNeverAssemblesCharactersFromUnrelatedUtf8Bytes) {
  EXPECT_THAT(Matches("é", "Ã©", false), IsFalse());
  EXPECT_THAT(Percent("é", "Ã©", false), Eq(std::nullopt));
  EXPECT_THAT(FzfQuery("é").Matches("Ã©", false), IsFalse());
  EXPECT_THAT(SequencePercent("é", "Ã©", false), Eq(std::nullopt));
  EXPECT_THAT(LevenshteinPercent("é", "Ã©", false), Eq(0));
  EXPECT_THAT(ShinglePercent("é", "Ã©", false), Eq(0));
  EXPECT_THAT(AutoPercent("é", "Ã©", false), Eq(std::nullopt));
  // Invalid bytes remain opaque, distinct from valid scalars and U+FFFD.
  EXPECT_THAT(Matches("\xA9", "é", false), IsFalse());
  EXPECT_THAT(Matches("\xFF", "\xFF", true), IsTrue());
  EXPECT_THAT(Matches("\xFF", "�", true), IsFalse());
  EXPECT_THAT(Matches("\xFF", "\xFE", true), IsFalse());
}

TEST_F(FuzzyUnicodeTest, CaseFoldingSupportsExpansionsAndNonLatinScripts) {
  constexpr auto kPairs = std::to_array<std::array<std::string_view, 2>>({
      {"É", "é"},
      {"Straße", "STRASSE"},
      {"Σ", "ς"},
      {"МОСКВА", "москва"},
  });
  for (const auto& pair : kPairs) {
    EXPECT_THAT(Matches(pair[0], pair[1], true), IsTrue());
    EXPECT_THAT(FzfQuery(pair[0]).Percent(pair[1], true), Optional(100));
    EXPECT_THAT(SequencePercent(pair[0], pair[1], true), Optional(100));
    EXPECT_THAT(LevenshteinPercent(pair[0], pair[1], true), Eq(100));
    EXPECT_THAT(ShinglePercent(pair[0], pair[1], true), Eq(100));
    EXPECT_THAT(AutoPercent(pair[0], pair[1], true), Optional(100));
    EXPECT_THAT(Matches(pair[0], pair[1], false), IsFalse());
  }
}

TEST_F(FuzzyUnicodeTest, AutoCountsCharactersAndMakesAccentVariantsCheap) {
  EXPECT_THAT(AutoPercent("é", "e", false), Optional(75));
  EXPECT_THAT(AutoPercent("é", "e\u0301", false), Optional(100));
  EXPECT_THAT(AutoPercent("café", "cafe", false), Optional(94));
  EXPECT_THAT(AutoPercent("東京", "東亰", false), Eq(std::nullopt));
  EXPECT_THAT(AutoPercent("東京", "東亰", false, 3), Optional(50));
  EXPECT_THAT(AutoPercent("😀", "😃", false), Eq(std::nullopt));
  EXPECT_THAT(LevenshteinPercent("東京", "東亰", false), Eq(50));
  EXPECT_THAT(LevenshteinPercent("😀", "😃", false), Eq(0));
  EXPECT_THAT(Matches("é", "e", false), IsFalse());
}

TEST_F(FuzzyUnicodeTest, ExtendedQueriesUseUnicodeBoundariesAndAnchors) {
  EXPECT_THAT(FzfQuery("'é'").Matches("xé", false), IsFalse());
  EXPECT_THAT(FzfQuery("'é'").Matches("–é–", false), IsTrue());
  EXPECT_THAT(FzfQuery("^É$").Percent("\u2003é\u2003", true), Optional(100));
  EXPECT_THAT(FzfQuery("é !東京").Matches("café 東京", false), IsFalse());
  EXPECT_THAT(FzfQuery("é | 東京").Matches("東京", false), IsTrue());
  EXPECT_THAT(Percent("É", "xÉ", true), Percent("É", "xÉ", false));
  EXPECT_THAT(HasUppercase("É"), IsTrue());
  EXPECT_THAT(HasUppercase("é東京"), IsFalse());
  EXPECT_THAT(HasUppercase("ǅ"), IsTrue());  // Titlecase counts as uppercase for smart-case.
}
}  // namespace
}  // namespace xff::fuzzy
