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

#include "xff/vfs/local_fs.h"

#include <fcntl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#if defined(__APPLE__)
# include <sys/xattr.h>
#endif

#include <algorithm>
#include <array>
#include <climits>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <limits>
#include <optional>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

#include "absl/status/status.h"
#include "absl/time/time.h"
#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "mbo/testing/matchers.h"
#include "mbo/testing/status.h"
#include "xff/vfs/entry.h"
#include "xff/vfs/mutations.h"

namespace xff::vfs {
namespace {

namespace fs = ::std::filesystem;
using ::mbo::testing::EqualsText;
using ::mbo::testing::IsOk;
using ::mbo::testing::IsOkAndHolds;
using ::mbo::testing::StatusIs;
using ::testing::AllOf;
using ::testing::Contains;
using ::testing::ElementsAreArray;
using ::testing::Eq;
using ::testing::Field;
using ::testing::Gt;
using ::testing::HasSubstr;
using ::testing::IsEmpty;
using ::testing::IsFalse;
using ::testing::IsTrue;
using ::testing::Not;
#if defined(__linux__)
using ::testing::Optional;
#endif
using ::testing::SizeIs;
using ::testing::UnorderedElementsAre;

// Builds a small tree under a per-test temp directory:
//   <root>/file.txt   ("hello", 5 bytes)
//   <root>/sub/       (directory)
//   <root>/link       (symlink -> file.txt)
struct LocalFsTest : ::testing::Test {
  void SetUp() override {
    root_ = fs::path(::testing::TempDir())
            / (std::string("xff_localfs_") + ::testing::UnitTest::GetInstance()->current_test_info()->name());
    std::error_code ec;
    fs::remove_all(root_, ec);
    ASSERT_THAT(fs::create_directories(root_), IsTrue());
    { std::ofstream(root_ / "file.txt") << "hello"; }
    fs::create_directory(root_ / "sub");
    fs::create_symlink("file.txt", root_ / "link");
  }

  void TearDown() override {
    if (socket_fd_ >= 0) {
      ::close(socket_fd_);
    }
    std::error_code ec;
    fs::remove_all(root_, ec);
  }

  std::string Path(std::string_view child) const { return (root_ / child).string(); }

  LocalFs local_fs_;
  fs::path root_;
  int socket_fd_ = -1;
};

TEST_F(LocalFsTest, ReadDirListsChildren) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto entries, local_fs_.ReadDir(root_.string()));
  EXPECT_THAT(
      entries,
      UnorderedElementsAre(
          Field(&Entry::name, Eq("file.txt")), Field(&Entry::name, Eq("sub")), Field(&Entry::name, Eq("link"))));
}

TEST_F(LocalFsTest, DirectoryObservationsRetainNamesAndCompleteNativeMetadata) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto listing, local_fs_.ReadDirMetadata(root_.string(), MetadataFields::kBasic));
  EXPECT_THAT(listing.entries, SizeIs(3));
  EXPECT_THAT(local_fs_.SupportsDirectoryMetadata(3), IsFalse());
#if defined(__APPLE__)
  EXPECT_THAT(local_fs_.SupportsDirectoryMetadata(1), IsTrue());
  ASSERT_THAT(listing.observations, SizeIs(listing.entries.size()));
  std::size_t observed = 0;
  for (std::size_t index = 0; index < listing.entries.size(); ++index) {
    EXPECT_THAT(listing.entries.at(index).path, IsEmpty());
    const auto& observation = listing.observations.at(index);
    if (!observation.status.ok()) {
      EXPECT_THAT(listing.entries.at(index).type, Not(Eq(FileType::kRegular)));
      continue;
    }
    ++observed;
    MBO_ASSERT_OK_AND_ASSIGN(const auto expected, local_fs_.Stat(Path(listing.entries.at(index).name), false));
    EXPECT_THAT(observation.value.type, Eq(expected.type));
    EXPECT_THAT(observation.value.source, Eq(expected.source));
    EXPECT_THAT(observation.value.size, Eq(expected.size));
    EXPECT_THAT(observation.value.blocks, Eq(expected.blocks));
    EXPECT_THAT(observation.value.mode, Eq(expected.mode));
    EXPECT_THAT(observation.value.nlink, Eq(expected.nlink));
    EXPECT_THAT(observation.value.uid, Eq(expected.uid));
    EXPECT_THAT(observation.value.gid, Eq(expected.gid));
    EXPECT_THAT(observation.value.ino, Eq(expected.ino));
    EXPECT_THAT(observation.value.dev, Eq(expected.dev));
    EXPECT_THAT(observation.value.atime, Eq(expected.atime));
    EXPECT_THAT(observation.value.mtime, Eq(expected.mtime));
    EXPECT_THAT(observation.value.ctime, Eq(expected.ctime));
    EXPECT_THAT(observation.value.btime, Eq(expected.btime));
  }
  EXPECT_THAT(observed, Eq(2));
#else
  EXPECT_THAT(local_fs_.SupportsDirectoryMetadata(1), IsFalse());
  EXPECT_THAT(listing.observations, IsEmpty());
#endif
  EXPECT_THAT(
      local_fs_.ReadDirMetadata(Path("missing"), MetadataFields::kBirthTime), StatusIs(absl::StatusCode::kNotFound));
  EXPECT_THAT(local_fs_.ReadDirMetadata(Path("file.txt"), MetadataFields::kBasic), Not(IsOk()));
}

#if defined(__APPLE__)
TEST_F(LocalFsTest, NativeSymlinkObservationMatchesEveryOrdinaryStatField) {
  constexpr auto kLinks = std::to_array<std::pair<std::string_view, std::string_view>>({
      {"dangling", "missing"},
      {"directory-link", "sub"},
      {"loop", "loop"},
  });
  for (const auto& [name, target] : kLinks) {
    fs::create_symlink(target, Path(name));
  }
  fs::create_symlink(Path("file.txt"), Path("absolute"));
  fs::create_symlink(std::string(180, 'x'), Path("long-dangling"));
  // XFF_HOST_IO: test-owned link fixture; no-follow linkat preserves the symlink inode itself.
  ASSERT_THAT(::linkat(AT_FDCWD, Path("link").c_str(), AT_FDCWD, Path("hard-link").c_str(), 0), Eq(0));
  MBO_ASSERT_OK_AND_ASSIGN(const auto original_link, local_fs_.Stat(Path("link"), false));
  MBO_ASSERT_OK_AND_ASSIGN(const auto hard_link, local_fs_.Stat(Path("hard-link"), false));
  ASSERT_THAT(original_link.type, Eq(FileType::kSymlink));
  EXPECT_THAT(hard_link.type, Eq(original_link.type));
  EXPECT_THAT(hard_link.ino, Eq(original_link.ino));
  EXPECT_THAT(hard_link.nlink, Eq(2));
  constexpr auto kFields = std::to_array<MetadataFields>({MetadataFields::kBasic, MetadataFields::kBirthTime});
  for (const auto fields : kFields) {
    SCOPED_TRACE(static_cast<int>(fields));
    MBO_ASSERT_OK_AND_ASSIGN(const auto listing, local_fs_.ReadDirMetadata(root_.string(), fields));
    ASSERT_THAT(listing.observations, SizeIs(listing.entries.size()));
    std::size_t checked = 0;
    for (std::size_t index = 0; index < listing.entries.size(); ++index) {
      if (listing.entries.at(index).type != FileType::kSymlink) {
        continue;
      }
      ++checked;
      const auto& observation = listing.observations.at(index);
      ASSERT_THAT(observation.status, IsOk());
      MBO_ASSERT_OK_AND_ASSIGN(const auto expected, local_fs_.Stat(Path(listing.entries.at(index).name), false));
      EXPECT_THAT(
          observation.value,
          AllOf(
              Field(&Metadata::type, Eq(expected.type)), Field(&Metadata::source, Eq(expected.source)),
              Field(&Metadata::size, Eq(expected.size)), Field(&Metadata::blocks, Eq(expected.blocks)),
              Field(&Metadata::mode, Eq(expected.mode)), Field(&Metadata::nlink, Eq(expected.nlink)),
              Field(&Metadata::uid, Eq(expected.uid)), Field(&Metadata::gid, Eq(expected.gid)),
              Field(&Metadata::ino, Eq(expected.ino)), Field(&Metadata::dev, Eq(expected.dev)),
              Field(&Metadata::atime, Eq(expected.atime)), Field(&Metadata::mtime, Eq(expected.mtime)),
              Field(&Metadata::ctime, Eq(expected.ctime)), Field(&Metadata::btime, Eq(expected.btime))));
    }
    EXPECT_THAT(checked, Eq(7));
  }
}
#endif

TEST_F(LocalFsTest, DirectoryWithoutCompleteObservationsKeepsOnlyNames) {
  ASSERT_THAT(local_fs_.Remove(Path("file.txt")), IsOk());
  ASSERT_THAT(local_fs_.Remove(Path("link")), IsOk());
  MBO_ASSERT_OK_AND_ASSIGN(const auto listing, local_fs_.ReadDirMetadata(root_.string(), MetadataFields::kBasic));
  EXPECT_THAT(listing.entries, UnorderedElementsAre(Field(&Entry::name, Eq("sub"))));
  EXPECT_THAT(listing.observations, IsEmpty());
}

TEST_F(LocalFsTest, EmbeddedNulDirectorySpellingsRetainTheOrdinaryStatPath) {
  const std::string directory = root_.string() + std::string("\0ignored", 8);
  MBO_ASSERT_OK_AND_ASSIGN(const auto listing, local_fs_.ReadDirMetadata(directory, MetadataFields::kBasic));
  EXPECT_THAT(listing.entries, SizeIs(3));
  EXPECT_THAT(listing.observations, IsEmpty());
  EXPECT_THAT(
      local_fs_.Stat(directory + "/file.txt", false), IsOkAndHolds(Field(&Metadata::type, Eq(FileType::kDirectory))));
}

#if defined(__APPLE__)
TEST_F(LocalFsTest, DirectoryObservationsCountResourceForkBlocksAndPreserveSparseAndHardlinkedFiles) {
  const std::string resource = Path("resource");
  { std::ofstream(resource) << "data"; }
  const std::string fork(8'192, 'r');
  ASSERT_THAT(::setxattr(resource.c_str(), "com.apple.ResourceFork", fork.data(), fork.size(), 0, 0), Eq(0));
  const std::string sparse = Path("sparse");
  { const std::ofstream stream(sparse); }
  fs::resize_file(sparse, 1'048'576);
  fs::create_hard_link(resource, Path("hardlink"));
  MBO_ASSERT_OK_AND_ASSIGN(const auto listing, local_fs_.ReadDirMetadata(root_.string(), MetadataFields::kBirthTime));
  ASSERT_THAT(listing.observations, SizeIs(listing.entries.size()));
  std::size_t checked = 0;
  for (std::size_t index = 0; index < listing.entries.size(); ++index) {
    if (listing.entries.at(index).type != FileType::kRegular) {
      if (listing.entries.at(index).type != FileType::kSymlink) {
        EXPECT_THAT(listing.observations.at(index).status, Not(IsOk()));
      }
      continue;
    }
    MBO_ASSERT_OK_AND_ASSIGN(const auto expected, local_fs_.Stat(Path(listing.entries.at(index).name), false));
    EXPECT_THAT(
        listing.observations.at(index),
        AllOf(
            Field(&MetadataObservation::status, IsOk()),
            Field(
                &MetadataObservation::value,
                AllOf(
                    Field(&Metadata::type, Eq(FileType::kRegular)), Field(&Metadata::size, Eq(expected.size)),
                    Field(&Metadata::blocks, Eq(expected.blocks)), Field(&Metadata::nlink, Eq(expected.nlink)),
                    Field(&Metadata::ino, Eq(expected.ino)), Field(&Metadata::btime, Eq(expected.btime))))));
    ++checked;
  }
  EXPECT_THAT(checked, Eq(4));
}
#endif

TEST_F(LocalFsTest, NameOnlyListingPreservesNamesTypesAndErrorsWithoutPaths) {
  EXPECT_THAT(local_fs_.SupportsNameOnlyListings(), IsTrue());
  MBO_ASSERT_OK_AND_ASSIGN(const auto entries, local_fs_.ReadDirNames(root_.string() + "/"));
  EXPECT_THAT(
      entries, UnorderedElementsAre(
                   AllOf(Field(&Entry::name, Eq("file.txt")), Field(&Entry::type, FileType::kRegular)),
                   AllOf(Field(&Entry::name, Eq("sub")), Field(&Entry::type, FileType::kDirectory)),
                   AllOf(Field(&Entry::name, Eq("link")), Field(&Entry::type, FileType::kSymlink))));
  for (const auto& entry : entries) {
    EXPECT_THAT(entry.path, IsEmpty());
    EXPECT_THAT(entry.source, Source::kLocalFs);
    EXPECT_THAT(entry.read_only, IsFalse());
  }
  EXPECT_THAT(local_fs_.ReadDirNames(Path("missing")), StatusIs(absl::StatusCode::kNotFound));
  EXPECT_THAT(local_fs_.ReadDirNames(Path("file.txt")), Not(IsOk()));
  EXPECT_THAT(local_fs_.ReadCompactNames(Path("missing")), StatusIs(absl::StatusCode::kNotFound));
  EXPECT_THAT(local_fs_.ReadCompactNames(Path("file.txt")), Not(IsOk()));
  EXPECT_THAT(local_fs_.ReadCompactNames(Path("sub")), IsOkAndHolds(IsEmpty()));
}

TEST_F(LocalFsTest, WideListingsRetainShortAndHeapBackedNamesAndEntryAttributes) {
  std::vector<std::string> expected_names = {"file.txt", "link", "sub"};
  expected_names.reserve(5'003);
  for (std::size_t index = 0; index < 5'000; ++index) {
    std::string name = index % 2 == 0 ? "short-" : std::string(180, 'a') + "-";
    name += std::to_string(index);
    ASSERT_THAT(local_fs_.WriteContent(Path(name), ""), IsOk());
    expected_names.push_back(std::move(name));
  }
  std::ranges::sort(expected_names);
  MBO_ASSERT_OK_AND_ASSIGN(auto entries, local_fs_.ReadDir(root_.string()));
  MBO_ASSERT_OK_AND_ASSIGN(auto names_only, local_fs_.ReadDirNames(root_.string()));
  MBO_ASSERT_OK_AND_ASSIGN(auto compact, local_fs_.ReadCompactNames(root_.string() + "/"));
  std::ranges::sort(entries, {}, &Entry::name);
  std::ranges::sort(names_only, {}, &Entry::name);
  std::ranges::sort(compact, {}, &DirectoryName::name);
  ASSERT_THAT(entries, SizeIs(expected_names.size()));
  ASSERT_THAT(names_only, SizeIs(expected_names.size()));
  ASSERT_THAT(compact, SizeIs(expected_names.size()));
  std::vector<std::string> actual_names;
  actual_names.reserve(entries.size());
  for (std::size_t index = 0; index < entries.size(); ++index) {
    const Entry& entry = entries.at(index);
    const Entry& name_only = names_only.at(index);
    actual_names.push_back(entry.name);
    EXPECT_THAT(entry.path, EqualsText(Path(entry.name)));
    EXPECT_THAT(entry.source, Source::kLocalFs);
    EXPECT_THAT(entry.read_only, IsFalse());
    EXPECT_THAT(name_only.name, EqualsText(entry.name));
    EXPECT_THAT(name_only.path, IsEmpty());
    EXPECT_THAT(name_only.type, entry.type);
    EXPECT_THAT(name_only.source, entry.source);
    EXPECT_THAT(name_only.read_only, IsFalse());
    EXPECT_THAT(compact.at(index).name, EqualsText(entry.name));
    EXPECT_THAT(compact.at(index).type, entry.type);
    EXPECT_THAT(compact.at(index).source, entry.source);
    const FileType expected_type = entry.name == "sub"    ? FileType::kDirectory
                                   : entry.name == "link" ? FileType::kSymlink
                                                          : FileType::kRegular;
    EXPECT_THAT(entry.type, expected_type);
  }
  EXPECT_THAT(actual_names, ElementsAreArray(expected_names));
}

TEST_F(LocalFsTest, WriteContentReplacesFile) {
  EXPECT_THAT(local_fs_.WriteContent(Path("file.txt"), "updated"), IsOk());
  EXPECT_THAT(local_fs_.ReadContent(Path("file.txt")), IsOkAndHolds("updated"));
}

TEST_F(LocalFsTest, WriteContentReportsOpenFailure) {
  EXPECT_THAT(
      local_fs_.WriteContent(Path("missing/sub/file.txt"), "data"),
      StatusIs(absl::StatusCode::kNotFound, HasSubstr("cannot open")));
}

#if defined(__linux__)
TEST_F(LocalFsTest, WriteContentReportsWriteFailure) {
  EXPECT_THAT(
      local_fs_.WriteContent("/dev/full", "data"),
      StatusIs(absl::StatusCode::kResourceExhausted, HasSubstr("cannot write")));
}
#endif

TEST_F(LocalFsTest, ReadDirTagsEntriesAsWritableLocal) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto entries, local_fs_.ReadDir(root_.string()));
  for (const Entry& entry : entries) {
    EXPECT_THAT(entry.source, Source::kLocalFs);
    EXPECT_THAT(entry.read_only, IsFalse());
    EXPECT_THAT(entry.path, Path(entry.name));
  }
}

TEST_F(LocalFsTest, StatAndReadDirRecognizeSpecialFileTypes) {
  ASSERT_THAT(::mkfifo(Path("pipe").c_str(), 0600), Eq(0));
#ifdef SOCK_CLOEXEC
  socket_fd_ = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
#else
  // macOS has no SOCK_CLOEXEC; mark the private test socket immediately below.
  // NOLINTNEXTLINE(android-cloexec-socket)
  socket_fd_ = ::socket(AF_UNIX, SOCK_STREAM, 0);
#endif
  ASSERT_THAT(socket_fd_, Gt(-1));
#ifndef SOCK_CLOEXEC
  // POSIX fcntl requires a variadic descriptor argument.
  // NOLINTNEXTLINE(cppcoreguidelines-pro-type-vararg,hicpp-vararg)
  ASSERT_THAT(::fcntl(socket_fd_, F_SETFD, FD_CLOEXEC), Eq(0));
#endif
  struct sockaddr_un address = {};
  address.sun_family = AF_UNIX;
  constexpr std::string_view kSocketName = "socket";
  // sun_path is the fixed C array required by sockaddr_un; copy() necessarily receives a pointer.
  // NOLINTNEXTLINE(cppcoreguidelines-pro-bounds-array-to-pointer-decay,hicpp-no-array-decay)
  kSocketName.copy(address.sun_path, sizeof(address.sun_path) - 1);
  // open() is variadic by declaration; O_CLOEXEC prevents leaking this temporary fd to children.
  // NOLINTNEXTLINE(cppcoreguidelines-pro-type-vararg,hicpp-vararg)
  const int original_dir = ::open(".", O_RDONLY | O_CLOEXEC);
  ASSERT_THAT(original_dir, Gt(-1));
  ASSERT_THAT(::chdir(root_.c_str()), Eq(0));
  // POSIX bind accepts the generic sockaddr view of the concrete sockaddr_un.
  // NOLINTNEXTLINE(cppcoreguidelines-pro-type-reinterpret-cast)
  const int bind_result = ::bind(socket_fd_, reinterpret_cast<const struct sockaddr*>(&address), sizeof(address));
  ASSERT_THAT(::fchdir(original_dir), Eq(0));
  ASSERT_THAT(::close(original_dir), Eq(0));
  ASSERT_THAT(bind_result, Eq(0));

  MBO_ASSERT_OK_AND_ASSIGN(const auto fifo, local_fs_.Stat(Path("pipe"), /*follow_symlinks=*/false));
  EXPECT_THAT(fifo.type, FileType::kFifo);
  MBO_ASSERT_OK_AND_ASSIGN(const auto socket, local_fs_.Stat(Path(kSocketName), /*follow_symlinks=*/false));
  EXPECT_THAT(socket.type, FileType::kSocket);
  MBO_ASSERT_OK_AND_ASSIGN(const auto device, local_fs_.Stat("/dev/null", /*follow_symlinks=*/false));
  EXPECT_THAT(device.type, FileType::kCharDevice);

  MBO_ASSERT_OK_AND_ASSIGN(const auto entries, local_fs_.ReadDir(root_.string() + "/"));
  EXPECT_THAT(
      entries, AllOf(Contains(Field(&Entry::type, FileType::kFifo)), Contains(Field(&Entry::type, FileType::kSocket))));
}

TEST_F(LocalFsTest, ReadDirOnMissingPathIsNotFound) {
  EXPECT_THAT(local_fs_.ReadDir(Path("nope")), StatusIs(absl::StatusCode::kNotFound));
}

TEST_F(LocalFsTest, ReadDirOnRegularFileFails) {
  EXPECT_THAT(local_fs_.ReadDir(Path("file.txt")), Not(IsOk()));
}

TEST_F(LocalFsTest, StatAcceptsNonTerminatedPathViewsAcrossScratchBoundaries) {
  constexpr auto kLengths = std::to_array<std::size_t>({255, 256, 257, 511, 512, 513, 767});
  constexpr auto kFields = std::to_array({MetadataFields::kBasic, MetadataFields::kBirthTime});
  const std::string file = Path("file.txt");
  for (const auto length : kLengths) {
    SCOPED_TRACE(length);
    ASSERT_THAT(file.size(), Gt(0));
    ASSERT_THAT(length, Gt(file.size()));
    const std::string spelling = std::string(length - file.size(), '/') + file;
    const std::vector<char> exact(spelling.begin(), spelling.end());
    const std::string suffixed = spelling + "/not-part-of-the-view";
    for (const auto fields : kFields) {
      MBO_ASSERT_OK_AND_ASSIGN(const auto exact_metadata, local_fs_.StatFields(std::string_view(exact), false, fields));
      EXPECT_THAT(exact_metadata.type, FileType::kRegular);
      EXPECT_THAT(exact_metadata.size, Eq(5));
      EXPECT_THAT(
          local_fs_.StatFields(std::string_view(suffixed).substr(0, spelling.size()), false, fields),
          IsOkAndHolds(Field(&Metadata::size, Eq(5))));
    }
  }
  EXPECT_THAT(local_fs_.StatFields({}, false, MetadataFields::kBasic), StatusIs(absl::StatusCode::kNotFound));
  EXPECT_THAT(
      local_fs_.StatFields(Path("missing"), false, MetadataFields::kBirthTime), StatusIs(absl::StatusCode::kNotFound));
}

TEST_F(LocalFsTest, StatRegularFile) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto md, local_fs_.Stat(Path("file.txt"), /*follow_symlinks=*/false));
  EXPECT_THAT(md.type, FileType::kRegular);
  EXPECT_THAT(md.size, 5U);
  EXPECT_THAT(md.nlink, Gt(0U));
  // mtime is populated (well after 2020-01-01, not a zero/epoch default).
  EXPECT_THAT(md.mtime, Gt(absl::FromUnixSeconds(1'577'836'800)));
}

TEST_F(LocalFsTest, MetadataMatchesNativeStatForFilesDirectoriesAndLinks) {
  for (const std::string_view name : {"file.txt", "sub", "link"}) {
    for (const bool follow : {false, true}) {
      const std::string path = Path(name);
      struct stat expected{};
      // XFF_HOST_IO: Compare the VFS metadata adapter with the native stat contract.
      ASSERT_THAT(follow ? ::stat(path.c_str(), &expected) : ::lstat(path.c_str(), &expected), Eq(0));
      MBO_ASSERT_OK_AND_ASSIGN(const auto actual, local_fs_.Stat(path, follow));
      EXPECT_THAT(actual.size, Eq(static_cast<std::uint64_t>(expected.st_size)));
      EXPECT_THAT(actual.blocks, Eq(static_cast<std::uint64_t>(expected.st_blocks)));
      EXPECT_THAT(actual.mode, Eq(static_cast<std::uint32_t>(expected.st_mode)));
      EXPECT_THAT(actual.nlink, Eq(static_cast<std::uint64_t>(expected.st_nlink)));
      EXPECT_THAT(actual.uid, Eq(static_cast<std::uint32_t>(expected.st_uid)));
      EXPECT_THAT(actual.gid, Eq(static_cast<std::uint32_t>(expected.st_gid)));
      EXPECT_THAT(actual.ino, Eq(static_cast<std::uint64_t>(expected.st_ino)));
      EXPECT_THAT(actual.dev, Eq(static_cast<std::uint64_t>(expected.st_dev)));
#if defined(__APPLE__)
      EXPECT_THAT(actual.atime, Eq(absl::TimeFromTimespec(expected.st_atimespec)));
      EXPECT_THAT(actual.mtime, Eq(absl::TimeFromTimespec(expected.st_mtimespec)));
      EXPECT_THAT(actual.ctime, Eq(absl::TimeFromTimespec(expected.st_ctimespec)));
#else
      EXPECT_THAT(actual.atime, Eq(absl::TimeFromTimespec(expected.st_atim)));
      EXPECT_THAT(actual.mtime, Eq(absl::TimeFromTimespec(expected.st_mtim)));
      EXPECT_THAT(actual.ctime, Eq(absl::TimeFromTimespec(expected.st_ctim)));
#endif
    }
  }
}

TEST_F(LocalFsTest, RelativeStatsKeepBasicFieldsAndNeverFollowLinks) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto listing, local_fs_.ReadLazyDirectory(root_.string()));
  ASSERT_THAT(listing.stat, IsTrue());
  EXPECT_THAT(listing.names, SizeIs(3));
  for (const std::string name : {"file.txt", "sub", "link"}) {
    SCOPED_TRACE(name);
    const auto path = Path(name);
    MBO_ASSERT_OK_AND_ASSIGN(const auto expected, local_fs_.StatFields(path, false, MetadataFields::kBasic));
    MBO_ASSERT_OK_AND_ASSIGN(const auto actual, listing.stat(name, path));
    EXPECT_THAT(actual.type, Eq(expected.type));
    EXPECT_THAT(actual.size, Eq(expected.size));
    EXPECT_THAT(actual.blocks, Eq(expected.blocks));
    EXPECT_THAT(actual.mode, Eq(expected.mode));
    EXPECT_THAT(actual.nlink, Eq(expected.nlink));
    EXPECT_THAT(actual.uid, Eq(expected.uid));
    EXPECT_THAT(actual.gid, Eq(expected.gid));
    EXPECT_THAT(actual.ino, Eq(expected.ino));
    EXPECT_THAT(actual.dev, Eq(expected.dev));
    EXPECT_THAT(actual.atime, Eq(expected.atime));
    EXPECT_THAT(actual.mtime, Eq(expected.mtime));
    EXPECT_THAT(actual.ctime, Eq(expected.ctime));
    EXPECT_THAT(actual.btime, Eq(expected.btime));
  }
}

TEST_F(LocalFsTest, LazyListingsRetainPathsInErrorsAndRejectMissingDirectories) {
  EXPECT_THAT(local_fs_.ReadLazyDirectory(Path("missing")), StatusIs(absl::StatusCode::kNotFound));
  MBO_ASSERT_OK_AND_ASSIGN(const auto listing, local_fs_.ReadLazyDirectory(root_.string()));
  ASSERT_THAT(listing.stat, IsTrue());
  EXPECT_THAT(
      listing.stat("missing", Path("missing")), StatusIs(absl::StatusCode::kNotFound, HasSubstr(Path("missing"))));
  const auto long_path = root_.string() + std::string(PATH_MAX, '/') + "file.txt";
  const auto expected = local_fs_.StatFields(long_path, false, MetadataFields::kBasic);
  ASSERT_THAT(expected, Not(IsOk()));
  EXPECT_THAT(listing.stat("file.txt", long_path), StatusIs(expected.status().code(), HasSubstr(long_path)));
}

TEST_F(LocalFsTest, BasicMetadataPreservesPortableFieldsAndErrors) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto basic, local_fs_.StatFields(Path("file.txt"), false, MetadataFields::kBasic));
  MBO_ASSERT_OK_AND_ASSIGN(const auto complete, local_fs_.Stat(Path("file.txt"), false));
  EXPECT_THAT(basic.type, Eq(complete.type));
  EXPECT_THAT(basic.size, Eq(complete.size));
  EXPECT_THAT(basic.mode, Eq(complete.mode));
  EXPECT_THAT(basic.ino, Eq(complete.ino));
  EXPECT_THAT(basic.dev, Eq(complete.dev));
  EXPECT_THAT(basic.mtime, Eq(complete.mtime));
  EXPECT_THAT(
      local_fs_.StatFields(Path("absent"), false, MetadataFields::kBasic), StatusIs(absl::StatusCode::kNotFound));
#if defined(__linux__)
  EXPECT_THAT(basic.btime, Eq(std::nullopt));
#endif
}

TEST_F(LocalFsTest, StatDirectory) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto md, local_fs_.Stat(Path("sub"), /*follow_symlinks=*/false));
  EXPECT_THAT(md.type, FileType::kDirectory);
}

TEST_F(LocalFsTest, StatSymlinkRespectsFollow) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto link, local_fs_.Stat(Path("link"), /*follow_symlinks=*/false));
  EXPECT_THAT(link.type, FileType::kSymlink);

  MBO_ASSERT_OK_AND_ASSIGN(const auto target, local_fs_.Stat(Path("link"), /*follow_symlinks=*/true));
  EXPECT_THAT(target.type, FileType::kRegular);
  EXPECT_THAT(target.size, 5U);
}

TEST_F(LocalFsTest, StatMissingPathIsNotFound) {
  EXPECT_THAT(local_fs_.Stat(Path("nope"), /*follow_symlinks=*/false), StatusIs(absl::StatusCode::kNotFound));
}

TEST_F(LocalFsTest, RemoveDeletesFileAndEmptyDirectory) {
  EXPECT_THAT(local_fs_.Remove(Path("file.txt")), IsOk());
  EXPECT_THAT(local_fs_.Stat(Path("file.txt"), /*follow_symlinks=*/false), StatusIs(absl::StatusCode::kNotFound));
  EXPECT_THAT(local_fs_.Remove(Path("sub")), IsOk());  // sub is an empty directory
  EXPECT_THAT(local_fs_.Stat(Path("sub"), /*follow_symlinks=*/false), StatusIs(absl::StatusCode::kNotFound));
}

TEST_F(LocalFsTest, RemoveMissingPathErrors) {
  EXPECT_THAT(local_fs_.Remove(Path("nope")), StatusIs(absl::StatusCode::kNotFound));
}

TEST_F(LocalFsTest, ReadContentReturnsFileBytes) {
  EXPECT_THAT(local_fs_.ReadContent(Path("file.txt")), IsOkAndHolds(Eq("hello")));
}

TEST_F(LocalFsTest, ReadContentPreservesEmptyAndPartialFinalChunks) {
  constexpr auto kSizes = std::to_array<std::size_t>({0, 1, 65'536, 65'553, 131'073});
  for (const std::size_t size : kSizes) {
    SCOPED_TRACE(size);
    std::string content(size, 'x');
    if (!content.empty()) {
      content.back() = 'z';
    }
    ASSERT_THAT(local_fs_.WriteContent(Path("chunks.bin"), content), IsOk());
    EXPECT_THAT(local_fs_.ReadContent(Path("chunks.bin")), IsOkAndHolds(Eq(content)));
  }
}

TEST_F(LocalFsTest, ReadContentMissingPathErrors) {
  EXPECT_THAT(local_fs_.ReadContent(Path("nope")), StatusIs(absl::StatusCode::kNotFound));
}

TEST_F(LocalFsTest, ReadContentRangeReturnsOnlyTheRequestedBytes) {
  EXPECT_THAT(local_fs_.ReadContentRange(Path("file.txt"), 1, 3), IsOkAndHolds("ell"));
  EXPECT_THAT(local_fs_.ReadContentRange(Path("file.txt"), 3, 10), IsOkAndHolds("lo"));
  EXPECT_THAT(local_fs_.ReadContentRange(Path("file.txt"), 5, 10), IsOkAndHolds(IsEmpty()));
  EXPECT_THAT(local_fs_.ReadContentRange(Path("file.txt"), 0, 0), IsOkAndHolds(IsEmpty()));
}

TEST_F(LocalFsTest, RangeReadReturnsOnlyInitializedBytesAcrossChunkAndEofBoundaries) {
  std::string bytes((3UZ * 64 * 1'024) + 17, 'a');
  for (std::size_t at = 0; at < bytes.size(); ++at) {
    bytes.at(at) = static_cast<char>('a' + (at % 26));
  }
  MBO_ASSERT_OK_AND_ASSIGN(auto output, TemporaryOutput::Create(Path("range.bin"), {}));
  EXPECT_THAT(output->Write(bytes), IsOk());

  struct Range final {
    std::size_t offset;
    std::size_t length;
  };

  const auto ranges = std::to_array<Range>({
      {.offset = 0, .length = 0},
      {.offset = 0, .length = 1},
      {.offset = 3, .length = 64UZ * 1'024},
      {.offset = 64UZ * 1'024, .length = 2UZ * 64 * 1'024},
      {.offset = bytes.size() - 17, .length = 1'024UZ * 1'024},
      {.offset = bytes.size(), .length = 10},
      {.offset = bytes.size() + 10, .length = 10},
  });
  for (const Range& range : ranges) {
    const std::string expected = range.offset >= bytes.size() ? "" : bytes.substr(range.offset, range.length);
    EXPECT_THAT(
        local_fs_.ReadContentRange(output->Path(), range.offset, range.length), IsOkAndHolds(EqualsText(expected)));
  }
}

TEST_F(LocalFsTest, ReadContentRangeReportsOpenAndOffsetErrors) {
  EXPECT_THAT(local_fs_.ReadContentRange(Path("nope"), 0, 1), StatusIs(absl::StatusCode::kNotFound));
  EXPECT_THAT(
      local_fs_.ReadContentRange(Path("file.txt"), std::numeric_limits<std::uint64_t>::max(), 1),
      StatusIs(absl::StatusCode::kOutOfRange, HasSubstr("not representable")));
  EXPECT_THAT(local_fs_.ReadContentRange(Path("sub"), 0, 1), Not(IsOk()));
}

TEST_F(LocalFsTest, AccessChecksEachRequestedPermissionAndMissingPaths) {
  EXPECT_THAT(local_fs_.Access(Path("file.txt"), AccessMode::kRead), IsTrue());
  EXPECT_THAT(local_fs_.Access(Path("file.txt"), AccessMode::kWrite), IsTrue());
  EXPECT_THAT(local_fs_.Access(Path("file.txt"), AccessMode::kExecute), IsFalse());
  EXPECT_THAT(local_fs_.Access(Path("nope"), AccessMode::kRead), IsFalse());
}

TEST_F(LocalFsTest, ReadLinkReturnsTheStoredTarget) {
  EXPECT_THAT(local_fs_.ReadLink(Path("link")), IsOkAndHolds(Eq("file.txt")));
}

TEST_F(LocalFsTest, ReadLinkRejectsARegularFile) {
  EXPECT_THAT(local_fs_.ReadLink(Path("file.txt")), Not(IsOk()));
}

TEST_F(LocalFsTest, FsTypeReportsTheContainingFilesystemAndRejectsMissingPaths) {
  EXPECT_THAT(local_fs_.FsType(root_.string()), IsOkAndHolds(Not(Eq(""))));
  EXPECT_THAT(local_fs_.FsType(Path("nope")), StatusIs(absl::StatusCode::kNotFound));
}

#if defined(__linux__)
TEST_F(LocalFsTest, ReadLinkGrowsItsBufferForALargeTarget) {
  const std::string target(1'500, 'x');
  std::error_code error;
  fs::create_symlink(target, root_ / "long-link", error);
  ASSERT_THAT(error, Eq(std::error_code()));
  EXPECT_THAT(local_fs_.ReadLink(Path("long-link")), IsOkAndHolds(Eq(target)));
}

TEST_F(LocalFsTest, ProcfsMetadataHasNoBirthTime) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto metadata, local_fs_.Stat("/proc/self/stat", /*follow_symlinks=*/false));
  EXPECT_THAT(metadata.btime, Eq(std::nullopt));
}

TEST_F(LocalFsTest, ReadDirRecognizesCharacterDeviceEntries) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto entries, local_fs_.ReadDir("/dev"));
  EXPECT_THAT(entries, Contains(Field(&Entry::type, FileType::kCharDevice)));
}

TEST_F(LocalFsTest, FsTypeUsesHexForAnUnmappedKernelMagic) {
  using ::testing::StartsWith;
  if (!fs::exists("/dev/mqueue")) {
    GTEST_SKIP() << "/dev/mqueue is not mounted";
  }
  EXPECT_THAT(local_fs_.FsType("/dev/mqueue"), IsOkAndHolds(StartsWith("0x")));
}
#endif

TEST_F(LocalFsTest, ReadContentRejectsADirectory) {
  EXPECT_THAT(local_fs_.ReadContent(Path("sub")), Not(IsOk()));
}

TEST_F(LocalFsTest, UniformCaseCapabilityPreservesTheExistingPlatformPolicy) {
#if defined(_PC_CASE_SENSITIVE)
  EXPECT_THAT(local_fs_.UniformCaseSensitivity(), Eq(std::nullopt));
#else
  EXPECT_THAT(local_fs_.UniformCaseSensitivity(), Optional(IsTrue()));
#endif
}

TEST_F(LocalFsTest, IsCaseSensitiveProbesTheVolume) {
  // The probe must succeed on a normal directory. The value depends on the volume
  // (case-sensitive ext4 vs case-folding APFS), so it is cross-checked against the
  // volume's actual behaviour in the next test rather than hard-coded here.
  EXPECT_THAT(local_fs_.IsCaseSensitive(root_.string()), IsOk());
}

TEST_F(LocalFsTest, IsCaseSensitiveAgreesWithTheVolumeBehaviour) {
  // file.txt exists in lower case; whether the upper-case name resolves to it is
  // exactly the volume's own case rule, so the probe must report the matching
  // value: a case-folding volume resolves FILE.TXT (not sensitive), a
  // case-sensitive one does not (sensitive).
  const bool upper_resolves = fs::exists(root_ / "FILE.TXT");
  EXPECT_THAT(local_fs_.IsCaseSensitive(root_.string()), IsOkAndHolds(Eq(!upper_resolves)));
}

TEST_F(LocalFsTest, ContentSourceStreamsHostBytesAndPreservesMissingFileErrors) {
  MBO_ASSERT_OK_AND_ASSIGN(const auto source, local_fs_.ContentSource(Path("file.txt")));
  EXPECT_THAT(ReadSourceBytes(*source, 100), IsOkAndHolds(Eq("hello")));
  MBO_ASSERT_OK_AND_ASSIGN(const auto missing, local_fs_.ContentSource(Path("nope")));
  EXPECT_THAT(missing->Open(), StatusIs(absl::StatusCode::kNotFound));
  EXPECT_THAT(local_fs_.ContainerCandidate(Path("file.txt")), IsFalse());
}

}  // namespace
}  // namespace xff::vfs
