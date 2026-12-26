// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

#include "xff/matching/ordered_json/ordered_json.h"

#include <string>

#include "absl/status/status.h"
#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "mbo/testing/status.h"

namespace xff::vocabulary {
namespace {

using ::mbo::testing::IsOkAndHolds;
using ::mbo::testing::StatusIs;
using ::testing::ElementsAre;
using ::testing::Eq;
using ::testing::Field;
using ::testing::HasSubstr;
using ::testing::IsEmpty;
using ::testing::IsFalse;
using ::testing::Pointee;

struct OrderedJsonTest : ::testing::Test {};

TEST_F(OrderedJsonTest, PreservesNestedValuesAndTheFirstPositionOfARepeatedKey) {
  ASSERT_OK_AND_ASSIGN(
      const auto members, ParseObject(
                              R"({
    "z": ["discarded"],
    "a": {"options": [true, {"value":"kept"}]},
    "z": {"id": 1, "id": 2}
  })",
                              "name"));
  ASSERT_THAT(*members, ElementsAre(Field(&Member::name, "z"), Field(&Member::name, "a")));
  EXPECT_THAT(members->front().value.at("id").get<int>(), Eq(2));
  EXPECT_THAT(members->back().value.at("options").at(1).at("value").get<std::string>(), Eq("kept"));
}

TEST_F(OrderedJsonTest, KeepsShortKeysStableAcrossGrowth) {
  std::string text = R"({"x":1,)";
  for (int i = 0; i < 1'024; ++i) {
    text.push_back('"');
    text.append(std::to_string(i)).append(R"(":{},)");
  }
  text.append(R"("x":false})");
  ASSERT_OK_AND_ASSIGN(const auto members, ParseObject(text, "name"));
  ASSERT_THAT(members->size(), Eq(1'025));
  EXPECT_THAT(members->front().name, Eq("x"));
  EXPECT_THAT(members->front().value.get<bool>(), IsFalse());
  EXPECT_THAT(members->back().name, Eq("1023"));
}

TEST_F(OrderedJsonTest, AcceptsEmptyObjectsAndRejectsOtherRootsOrTrailingSyntax) {
  EXPECT_THAT(ParseObject("{}", "name"), IsOkAndHolds(Pointee(IsEmpty())));
  EXPECT_THAT(
      ParseObject(R"([{"valid":{}}])", "name"),
      StatusIs(absl::StatusCode::kInvalidArgument, HasSubstr("object keyed by name")));
  EXPECT_THAT(
      ParseObject(R"({"valid":{}} trailing)", "name"),
      StatusIs(absl::StatusCode::kInvalidArgument, HasSubstr("invalid JSON")));
}

}  // namespace
}  // namespace xff::vocabulary
