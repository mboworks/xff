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

#include "xff/matching/mime/mime.h"

#include <array>
#include <filesystem>
#include <fstream>
#include <string>
#include <string_view>
#include <utility>

#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "mbo/testing/status.h"

namespace xff::mime {
namespace {

using ::mbo::testing::IsOk;
using ::mbo::testing::StatusIs;
using ::testing::AllOf;
using ::testing::Contains;
using ::testing::ElementsAre;
using ::testing::Eq;
using ::testing::Field;
using ::testing::HasSubstr;
using ::testing::IsEmpty;

struct MimeTest : ::testing::Test {
  void TearDown() override { EXPECT_THAT(Configure({}, ConflictPolicy::kError), IsOk()); }

  static std::string Write(std::string_view text, std::string_view suffix = {}) {
    const std::filesystem::path path =
        std::filesystem::path(::testing::TempDir())
        / std::string(::testing::UnitTest::GetInstance()->current_test_info()->name()).append(suffix);
    std::ofstream(path) << text;
    return path.string();
  }
};

TEST_F(MimeTest, MapsKnownExtensions) {
  EXPECT_THAT(TypeForName("photo.jpg"), Eq("image/jpeg"));
  EXPECT_THAT(TypeForName("a/b/icon.png"), Eq("image/png"));
  EXPECT_THAT(TypeForName("notes.md"), Eq("text/markdown"));
  EXPECT_THAT(TypeForName("data.json"), Eq("application/json"));
}

TEST_F(MimeTest, ExtensionMatchIsCaseInsensitive) {
  EXPECT_THAT(TypeForName("PHOTO.JPG"), Eq("image/jpeg"));
  EXPECT_THAT(TypeForName("Clip.MP4"), Eq("video/mp4"));
}

TEST_F(MimeTest, UsesTheLastExtensionOfACompoundName) {
  EXPECT_THAT(TypeForName("archive.tar.gz"), Eq("application/gzip"));
}

TEST_F(MimeTest, UnknownExtensionFallsBackToOctetStream) {
  EXPECT_THAT(TypeForName("firmware.xyz"), Eq("application/octet-stream"));
}

TEST_F(MimeTest, NoExtensionOrDotfileFallsBackToOctetStream) {
  EXPECT_THAT(TypeForName("README"), Eq("application/octet-stream"));
  EXPECT_THAT(TypeForName(".bashrc"), Eq("application/octet-stream"));  // a dotfile has no extension
  EXPECT_THAT(TypeForName(""), Eq("application/octet-stream"));
}

TEST_F(MimeTest, PreparedTypesSurviveFailedAndSuccessfulReconfiguration) {
  const auto core = ActiveTypes();
  ASSERT_THAT(Configure({Write(R"({"application/Replaced":{"extensions":["TxT"]}})")}, ConflictPolicy::kError), IsOk());
  const auto first = ActiveTypes();
  EXPECT_THAT(first.TypeForName("file.TXT"), Eq("application/replaced"));
  EXPECT_THAT(Configure({Write("bad")}, ConflictPolicy::kError), StatusIs(absl::StatusCode::kInvalidArgument));
  EXPECT_THAT(ActiveTypes().TypeForName("file.txt"), Eq("application/replaced"));
  ASSERT_THAT(Configure({}, ConflictPolicy::kError), IsOk());
  EXPECT_THAT(ActiveTypes().TypeForName("file.txt"), Eq("text/plain"));
  EXPECT_THAT(core.TypeForName("file.txt"), Eq("text/plain"));
  EXPECT_THAT(first.TypeForName("file.txt"), Eq("application/replaced"));
}

TEST_F(MimeTest, ClearingEveryClaimKeepsTheMergedIndexEmpty) {
  std::string layer = "{";
  for (const auto& info : Types()) {
    if (layer.size() > 1) {
      layer.push_back(',');
    }
    layer.push_back('"');
    layer.append(info.type).append(R"(":{"extensions":[]})");
  }
  layer.push_back('}');
  ASSERT_THAT(Configure({Write(layer)}, ConflictPolicy::kError), IsOk());
  EXPECT_THAT(TypeForName("file.txt"), Eq("application/octet-stream"));
  EXPECT_THAT(InfoForName("file.txt").type, Eq("application/octet-stream"));
}

TEST_F(MimeTest, SuffixIsPartOfTheLastPathComponent) {
  const auto snapshot = ActiveTypes();
  for (const std::string_view path : {"dir.png/name", "dir.png/", "dir/.png", "dir/.", "..", "a.png."}) {
    SCOPED_TRACE(path);
    EXPECT_THAT(snapshot.TypeForName(path), Eq("application/octet-stream"));
    EXPECT_THAT(InfoForName(path).type, Eq("application/octet-stream"));
  }
  for (const std::string_view path : {"dir/.file.PnG", "dir.png/.file.png", "dir/..png", "file..png"}) {
    SCOPED_TRACE(path);
    EXPECT_THAT(snapshot.TypeForName(path), Eq("image/png"));
    EXPECT_THAT(InfoForName(path).type, Eq("image/png"));
  }
}

TEST_F(MimeTest, JsonLayerOverridesMappingAndSuppliesMetadata) {
  const std::string file = Write(R"({
    "application/x-widget": {
      "description": "Widget document",
      "source": "local",
      "charset": "UTF-8",
      "compressible": true,
      "aliases": ["application/widget"],
      "extensions": [".jpg", "widget"]
    }
  })");
  EXPECT_THAT(Configure({file}, ConflictPolicy::kError), IsOk());
  const TypeInfo info = InfoForName("photo.jpg");
  EXPECT_THAT(info.type, Eq("application/x-widget"));
  EXPECT_THAT(info.Category(), Eq("application"));
  EXPECT_THAT(info.description, Eq("Widget document"));
  EXPECT_THAT(info.charset, Eq("UTF-8"));
  EXPECT_THAT(info.compressible, Eq(true));
  EXPECT_THAT(info.aliases, ElementsAre("application/widget"));
  EXPECT_THAT(TypeForName("file.widget"), Eq("application/x-widget"));
}

TEST_F(MimeTest, PublishedMetadataViewsSurviveLaterSnapshots) {
  const std::string original_file = Write(R"({
    "application/x-original": {
      "description": "Original description",
      "aliases": ["application/original"],
      "extensions": ["original"]
    }
  })");
  EXPECT_THAT(Configure({original_file}, ConflictPolicy::kError), IsOk());
  const TypeInfo original = InfoForName("file.original");
  const absl::Span<const TypeInfo> original_types = Types();

  const std::string replacement_file = Write(R"({
    "application/x-replacement": {"extensions": ["original"]}
  })");
  EXPECT_THAT(Configure({replacement_file}, ConflictPolicy::kError), IsOk());
  EXPECT_THAT(TypeForName("file.original"), Eq("application/x-replacement"));
  EXPECT_THAT(original.type, Eq("application/x-original"));
  EXPECT_THAT(original.description, Eq("Original description"));
  EXPECT_THAT(original.aliases, ElementsAre("application/original"));
  EXPECT_THAT(original_types, Contains(Field(&TypeInfo::type, "application/x-original")));
}

TEST_F(MimeTest, TypeCatalogReusesThePublishedSnapshot) {
  const absl::Span<const TypeInfo> first = Types();
  const absl::Span<const TypeInfo> second = Types();
  EXPECT_THAT(second.data(), Eq(first.data()));
  EXPECT_THAT(second.size(), Eq(first.size()));
}

TEST_F(MimeTest, ConflictingClaimsAreStrictByDefaultWithExplicitFirstAndLastPolicies) {
  const std::string file = Write(R"({
    "application/x-z-first": {"extensions": ["same"]},
    "application/x-a-last": {"extensions": ["same"]}
  })");
  EXPECT_THAT(
      Configure({file}, ConflictPolicy::kError),
      StatusIs(absl::StatusCode::kInvalidArgument, HasSubstr("extension 'same' is claimed")));
  EXPECT_THAT(Configure({file}, ConflictPolicy::kFirst), IsOk());
  EXPECT_THAT(TypeForName("x.same"), Eq("application/x-z-first"));
  EXPECT_THAT(
      Types(),
      Contains(AllOf(Field(&TypeInfo::type, "application/x-a-last"), Field(&TypeInfo::extensions, IsEmpty()))));
  EXPECT_THAT(Configure({file}, ConflictPolicy::kLast), IsOk());
  EXPECT_THAT(TypeForName("x.same"), Eq("application/x-a-last"));
  EXPECT_THAT(
      Types(),
      Contains(AllOf(Field(&TypeInfo::type, "application/x-z-first"), Field(&TypeInfo::extensions, IsEmpty()))));
}

TEST_F(MimeTest, MissingMetadataIsEmptyRatherThanInvented) {
  const TypeInfo info = InfoForName("photo.jpg");
  EXPECT_THAT(info.description, IsEmpty());
  EXPECT_THAT(info.source, IsEmpty());
  EXPECT_THAT(info.charset, IsEmpty());
  EXPECT_THAT(info.compressible, Eq(std::nullopt));
}

TEST_F(MimeTest, RejectsEveryMalformedVocabularyShape) {
  constexpr auto kInvalid = std::to_array<std::pair<std::string_view, std::string_view>>({
      {"{", "invalid JSON"},
      {"[]", "top level must be an object"},
      {R"({"invalid": {}})", "invalid media-type entry"},
      {R"({"application/x-value": []})", "invalid media-type entry"},
      {R"({"application/x-value": {"description": 1}})", "description must be a string"},
      {R"({"application/x-value": {"compressible": "yes"}})", "compressible must be boolean"},
      {R"({"application/x-value": {"aliases": "alias"}})", "aliases must be an array"},
      {R"({"application/x-value": {"aliases": [1]}})", "aliases must contain only strings"},
      {R"({"application/x-value": {"extensions": "value"}})", "extensions must be an array"},
      {R"({"application/x-value": {"extensions": [1]}})", "extensions must contain only strings"},
      {R"({"application/x-value": {"extensions": [""]}})", "invalid extension"},
      {R"({"application/x-value": {"extensions": ["bad/name"]}})", "invalid extension"},
  });
  for (const auto& [json, message] : kInvalid) {
    SCOPED_TRACE(json);
    EXPECT_THAT(
        Configure({Write(json)}, ConflictPolicy::kError),
        StatusIs(absl::StatusCode::kInvalidArgument, HasSubstr(message)));
  }
}

TEST_F(MimeTest, DuplicateKeyRetainsFirstPositionWithTheLastValue) {
  const std::string file = Write(R"({
    "application/z": {"extensions": ["old"]},
    "application/a": {"extensions": ["shared"]},
    "application/z": {
      "extensions": ["shared"], "source": "obsolete", "source": "current",
      "unused": {"values": [{"extensions": ["ignored"]}]}
    }
  })");
  ASSERT_THAT(Configure({file}, ConflictPolicy::kFirst), IsOk());
  EXPECT_THAT(TypeForName("f.shared"), Eq("application/z"));
  EXPECT_THAT(InfoForName("f.shared").source, Eq("current"));
  EXPECT_THAT(TypeForName("f.old"), Eq("application/octet-stream"));
  EXPECT_THAT(TypeForName("f.ignored"), Eq("application/octet-stream"));
  ASSERT_THAT(Configure({file}, ConflictPolicy::kLast), IsOk());
  EXPECT_THAT(TypeForName("f.shared"), Eq("application/a"));
}

TEST_F(MimeTest, ValidatesOnlyTheFinalValueOfEachKeyAfterParsingTheWholeDocument) {
  const std::string file = Write(R"({"test/a":null,"test/a":{"extensions":["new"]}})");
  ASSERT_THAT(Configure({file}, ConflictPolicy::kError), IsOk());
  EXPECT_THAT(TypeForName("x.new"), Eq("test/a"));
  for (const std::string_view value : {"false", "[]", "null", "42"}) {
    SCOPED_TRACE(value);
    const std::string invalid = Write(R"({"test/a":{},"test/a":)" + std::string(value) + "}");
    EXPECT_THAT(
        Configure({invalid}, ConflictPolicy::kError),
        StatusIs(absl::StatusCode::kInvalidArgument, HasSubstr("invalid media-type entry: test/a")));
  }
  EXPECT_THAT(
      Configure({Write(R"({"test/a":false,)")}, ConflictPolicy::kError),
      StatusIs(absl::StatusCode::kInvalidArgument, HasSubstr("invalid JSON")));
  EXPECT_THAT(TypeForName("x.new"), Eq("test/a"));
}

TEST_F(MimeTest, MetadataListsOnlyClaimsThatSurviveAllLayers) {
  const auto original = Write(R"({"test/first":{"extensions":["keep","move"]}})", ".first");
  const auto override_file = Write(R"({"test/second":{"extensions":["move"]}})", ".second");
  const auto removal = Write(R"({"test/second":{"extensions":[]}})", ".third");
  ASSERT_THAT(Configure({original, override_file}, ConflictPolicy::kError), IsOk());
  const auto previous = InfoForName("f.move");
  EXPECT_THAT(InfoForName("f.keep").extensions, ElementsAre("keep"));
  EXPECT_THAT(previous.type, Eq("test/second"));
  ASSERT_THAT(Configure({original, override_file, removal}, ConflictPolicy::kError), IsOk());
  EXPECT_THAT(InfoForName("f.keep").extensions, ElementsAre("keep"));
  EXPECT_THAT(TypeForName("f.move"), Eq("application/octet-stream"));
  EXPECT_THAT(previous.extensions, ElementsAre("move"));
}

TEST_F(MimeTest, ReplacingSeveralTypesRemovesOnlyTheirOldExtensions) {
  const std::string file = Write(R"({
    "text/plain": {"extensions": ["plain"]},
    "image/jpeg": {"extensions": []},
    "image/png": {"source": "kept"}
  })");
  ASSERT_THAT(Configure({file}, ConflictPolicy::kError), IsOk());
  EXPECT_THAT(TypeForName("file.txt"), Eq("application/octet-stream"));
  EXPECT_THAT(TypeForName("file.jpeg"), Eq("application/octet-stream"));
  EXPECT_THAT(TypeForName("file.jpg"), Eq("application/octet-stream"));
  EXPECT_THAT(TypeForName("file.plain"), Eq("text/plain"));
  EXPECT_THAT(TypeForName("file.png"), Eq("image/png"));
  EXPECT_THAT(InfoForName("file.png").source, Eq("kept"));
}

TEST_F(MimeTest, AcceptsRepeatedClaimByTheSameType) {
  const std::string file = Write(R"({"application/x-same": {"extensions": ["same", "same"]}})");
  EXPECT_THAT(Configure({file}, ConflictPolicy::kError), IsOk());
  EXPECT_THAT(TypeForName("x.same"), Eq("application/x-same"));
}

}  // namespace
}  // namespace xff::mime
