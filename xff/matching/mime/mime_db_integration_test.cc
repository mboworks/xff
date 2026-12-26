// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

#include <string>

#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "mbo/testing/status.h"
#include "xff/matching/mime/database.h"
#include "xff/matching/mime/mime.h"

namespace xff::mime {
namespace {

using ::mbo::testing::IsOk;
using ::testing::Eq;
using ::testing::IsEmpty;
using ::testing::Not;
using ::testing::SizeIs;

struct MimeDbIntegrationTest : ::testing::Test {};

TEST_F(MimeDbIntegrationTest, CompiledLookupsAgreeWithEveryMergedClaim) {
  ASSERT_THAT(Configure({}, ConflictPolicy::kError), IsOk());
  const auto databases = Databases();
  ASSERT_THAT(databases, SizeIs(1));
  EXPECT_THAT(databases.front().json, IsEmpty());
  const auto& table = databases.front().compiled;
  ASSERT_THAT(table.extensions, Not(IsEmpty()));
  const auto prepared = ActiveTypes();
  for (const auto& extension : table.extensions) {
    const std::string file = std::string("file.").append(table.Text(extension.suffix));
    SCOPED_TRACE(file);
    const auto media = table.Text(table.types[extension.type_index].name);
    EXPECT_THAT(prepared.TypeForName(file), Eq(media));
    EXPECT_THAT(InfoForName(file).type, Eq(media));
  }
  EXPECT_THAT(prepared.TypeForName("file.JSoNLD"), Eq("application/ld+json"));
  EXPECT_THAT(prepared.TypeForName("file.json-unknown"), Eq("application/octet-stream"));
  EXPECT_THAT(prepared.TypeForName(".azw"), Eq("application/octet-stream"));
  EXPECT_THAT(prepared.TypeForName("dir/Title.AZW"), Eq("application/vnd.amazon.ebook"));
}

TEST_F(MimeDbIntegrationTest, LinkedDatabaseExtendsCoreAndCarriesMetadata) {
  EXPECT_THAT(Configure({}, ConflictPolicy::kError), IsOk());
  EXPECT_THAT(TypeForName("document.azw"), Eq("application/vnd.amazon.ebook"));
  const TypeInfo info = InfoForName("font.woff2");
  EXPECT_THAT(info.type, Eq("font/woff2"));
  EXPECT_THAT(info.Category(), Eq("font"));
  EXPECT_THAT(info.source, Eq("iana"));
  EXPECT_THAT(InfoForName("example.txt").compressible, Eq(true));
  EXPECT_THAT(InfoForName("example.css").charset, Eq("UTF-8"));
}

}  // namespace
}  // namespace xff::mime
