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

#include "xff/engine/walk.h"

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

#include "absl/cleanup/cleanup.h"
#include "absl/functional/function_ref.h"
#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/strings/str_cat.h"
#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "mbo/status/status_macros.h"
#include "mbo/testing/matchers.h"
#include "mbo/testing/status.h"
#include "xff/vfs/entry.h"
#include "xff/vfs/filesystem.h"
#include "xff/vfs/local_fs.h"

namespace xff::engine {
namespace {

// gtest struct-fixture idioms suppressed file-wide: SetUp/TearDown are public overrides of the
// base's protected hooks; fixture state carries the private-style `_` suffix; and the data-heavy
// TEST_F bodies plus trivial local names (a one-line path lambda) trip cognitive-complexity and
// identifier-length. All are test conventions, not defects.
// NOLINTBEGIN(misc-override-with-different-visibility,readability-identifier-naming,readability-function-cognitive-complexity,readability-identifier-length)

namespace fs = ::std::filesystem;
using ::mbo::testing::EqualsText;
using ::mbo::testing::IsOk;
using ::mbo::testing::StatusIs;
using ::testing::AllOf;
using ::testing::ElementsAre;
using ::testing::Eq;
using ::testing::Ge;
using ::testing::Gt;
using ::testing::IsEmpty;
using ::testing::IsTrue;
using ::testing::Le;
using ::testing::Lt;
using ::testing::Not;
using ::testing::Pair;
using ::testing::UnorderedElementsAre;

// In-memory FileSystem for tests that need metadata the real filesystem won't
// reproduce locally (device ids for -xdev, symlink targets / loops for -L/-H).
// Nodes are added explicitly; each path gets a distinct inode for loop detection.
class FakeFs : public vfs::FileSystem {
 public:
  void AddDir(const std::string& path, std::uint64_t dev, std::vector<vfs::Entry> children) {
    nodes_[path] = Meta(vfs::FileType::kDirectory, dev, path);
    dirs_[path] = std::move(children);
  }

  void AddFile(const std::string& path, std::uint64_t dev) { nodes_[path] = Meta(vfs::FileType::kRegular, dev, path); }

  // A symlink with its own (link) metadata that resolves to `target` when followed.
  void AddSymlink(const std::string& path, std::uint64_t dev, const std::string& target) {
    nodes_[path] = Meta(vfs::FileType::kSymlink, dev, path);
    targets_[path] = target;
  }

  absl::StatusOr<std::vector<vfs::Entry>> ReadDir(std::string_view dir) const override {
    const auto it = dirs_.find(Resolve(std::string(dir)));
    if (it == dirs_.end()) {
      return absl::NotFoundError("FakeFs: no such directory");
    }
    return it->second;
  }

  absl::StatusOr<vfs::Metadata> Stat(std::string_view path, bool follow_symlinks) const override {
    const auto it = nodes_.find(follow_symlinks ? Resolve(std::string(path)) : std::string(path));
    if (it == nodes_.end()) {
      return absl::NotFoundError("FakeFs: no such path");
    }
    return it->second;
  }

  absl::Status Remove(std::string_view) const override { return absl::OkStatus(); }  // unused by walk tests

  bool Access(std::string_view, vfs::AccessMode) const override { return true; }  // unused by walk tests

  absl::StatusOr<std::string> ReadLink(std::string_view path) const override {
    const auto it = targets_.find(std::string(path));
    if (it == targets_.end()) {
      return absl::InvalidArgumentError("FakeFs: not a symlink");
    }
    return it->second;
  }

  absl::StatusOr<std::string> FsType(std::string_view) const override {
    return std::string("fakefs");
  }  // unused by walk tests

  absl::StatusOr<bool> IsCaseSensitive(std::string_view) const override { return true; }  // unused by walk tests

  absl::StatusOr<std::string> ReadContent(std::string_view) const override {
    return std::string();
  }  // unused by walk tests

 private:
  static vfs::Metadata Meta(vfs::FileType type, std::uint64_t dev, const std::string& path) {
    vfs::Metadata md;
    md.type = type;
    md.dev = dev;
    md.ino = std::hash<std::string>{}(path);  // distinct per path, for loop detection
    return md;
  }

  // Resolves one symlink level (sufficient for these tests).
  std::string Resolve(const std::string& path) const {
    const auto it = targets_.find(path);
    return it == targets_.end() ? path : it->second;
  }

  std::map<std::string, vfs::Metadata> nodes_;
  std::map<std::string, std::vector<vfs::Entry>> dirs_;
  std::map<std::string, std::string> targets_;
};

vfs::Entry DirEntry(const std::string& path, const std::string& name) {
  return vfs::Entry{.path = path, .name = name, .type = vfs::FileType::kDirectory};
}

vfs::Entry FileEntry(const std::string& path, const std::string& name) {
  return vfs::Entry{.path = path, .name = name, .type = vfs::FileType::kRegular};
}

vfs::Entry SymlinkEntry(const std::string& path, const std::string& name) {
  return vfs::Entry{.path = path, .name = name, .type = vfs::FileType::kSymlink};
}

// Exercises the optional listing capability through the same VFS seam as LocalFs.
// The fallback retains complete paths; the candidate deliberately cannot supply them.
class NameListingFs final : public FakeFs {
 public:
  explicit NameListingFs(bool enabled, bool observed = false) : enabled_(enabled), observed_(observed) {
    const std::string base = "/a_directory_prefix_longer_than_small_string_storage";
    AddDir(
        base, 1,
        {
            FileEntry(base + "/z-last.txt", "z-last.txt"),
            DirEntry(base + "/sub", "sub"),
            SymlinkEntry(base + "/link", "link"),
            {.path = base + "/unknown.txt", .name = "unknown.txt"},
            FileEntry(base + "/a-first.txt", "a-first.txt"),
        });
    AddDir(base + "/sub", 1, {FileEntry(base + "/sub/child.txt", "child.txt")});
    AddFile(base + "/sub/child.txt", 1);
    AddFile(base + "/z-last.txt", 1);
    AddFile(base + "/a-first.txt", 1);
    AddFile(base + "/unknown.txt", 1);
    AddSymlink(base + "/link", 1, base + "/sub");
  }

  absl::StatusOr<std::vector<vfs::Entry>> ReadDir(std::string_view dir) const override {
    MBO_ASSIGN_OR_RETURN(auto entries, FakeFs::ReadDir(dir));
    // A native listing preserves the traversed spelling through directory symlinks.
    for (auto& entry : entries) {
      entry.path = absl::StrCat(dir, dir.empty() || dir.back() == '/' ? "" : "/", entry.name);
    }
    return entries;
  }

  absl::StatusOr<vfs::Metadata> Stat(std::string_view path, bool follow_symlinks) const override {
    constexpr std::string_view kAlias = "/a_directory_prefix_longer_than_small_string_storage/link/";
    if (path.starts_with(kAlias)) {
      return FakeFs::Stat(
          absl::StrCat("/a_directory_prefix_longer_than_small_string_storage/sub/", path.substr(kAlias.size())),
          follow_symlinks);
    }
    return FakeFs::Stat(path, follow_symlinks);
  }

  bool SupportsNameOnlyListings() const override { return enabled_; }

  absl::StatusOr<std::vector<vfs::Entry>> ReadDirNames(std::string_view dir) const override {
    name_reads_.fetch_add(1, std::memory_order_relaxed);
    MBO_ASSIGN_OR_RETURN(auto entries, ReadDir(dir));
    for (auto& entry : entries) {
      entry.path.clear();
    }
    return entries;
  }

  bool SupportsDirectoryMetadata(std::size_t) const override { return observed_; }

  absl::StatusOr<vfs::DirectoryMetadata> ReadDirMetadata(std::string_view dir, vfs::MetadataFields fields)
      const override {
    observation_reads_.fetch_add(1, std::memory_order_relaxed);
    MBO_ASSIGN_OR_RETURN(auto entries, ReadDir(dir));
    std::vector<vfs::MetadataObservation> observations;
    observations.reserve(entries.size());
    for (const auto& entry : entries) {
      MBO_ASSIGN_OR_RETURN(const auto metadata, StatFields(entry.path, false, fields));
      observations.push_back(vfs::MetadataObservation{.value = metadata});
    }
    return vfs::DirectoryMetadata{.entries = std::move(entries), .observations = std::move(observations)};
  }

  std::size_t ObservationReadCount() const { return observation_reads_.load(std::memory_order_relaxed); }

  std::size_t NameReadCount() const { return name_reads_.load(std::memory_order_relaxed); }

 private:
  const bool enabled_;
  const bool observed_;
  mutable std::atomic<std::size_t> name_reads_{0};
  mutable std::atomic<std::size_t> observation_reads_{0};
};

struct NameListingTest : ::testing::Test {
  static std::vector<std::string> Observations(
      bool enabled,
      const WalkOptions& options,
      bool prune = false,
      bool observed = false) {
    const NameListingFs filesystem(enabled, observed);
    const auto roots = std::to_array<std::string>({"/a_directory_prefix_longer_than_small_string_storage"});
    std::vector<std::string> observations;
    EXPECT_THAT(
        Walk(
            filesystem, roots, options,
            [&](const Visit& visit) {
              // Both success and its cache remain bound to the current scratch path.
              EXPECT_THAT(visit.EnsureMetadata(), IsOk());
              EXPECT_THAT(visit.EnsureMetadata(), IsOk());
              observations.push_back(
                  absl::StrCat(
                      visit.path, "|", visit.name, "|", visit.depth, "|", visit.metadata.ino, "|",
                      static_cast<int>(visit.metadata.type)));
              return prune && visit.name == "sub" ? WalkAction::kPrune : WalkAction::kContinue;
            },
            [&](std::string_view path, absl::Status status) {
              observations.push_back(absl::StrCat("error|", path, "|", status.ToString()));
            }),
        IsOk());
    if (observed && options.metadata == MetadataDemand::kAlways) {
      EXPECT_THAT(filesystem.ObservationReadCount(), Gt(0));
    } else {
      EXPECT_THAT(filesystem.ObservationReadCount(), Eq(0));
    }
    return observations;
  }
};

struct DirectoryProbe final : FakeFs {
  bool SupportsNameOnlyListings() const override { return true; }

  absl::StatusOr<vfs::LazyDirectory> ReadLazyDirectory(std::string_view dir) const override {
    MBO_ASSIGN_OR_RETURN(auto names, ReadCompactNames(dir));
    events.push_back(absl::StrCat("open ", dir));
    absl::Cleanup close = [this] { events.emplace_back("closed"); };
    return vfs::LazyDirectory{
        .names = std::move(names),
        .stat =
            [this, close = std::move(close)](const std::string& name, std::string_view path) {
              events.push_back(absl::StrCat("stat ", name, " ", path));
              return Stat(path, false);
            },
    };
  }

  mutable std::vector<std::string> events;
};

TEST_F(NameListingTest, LazyLookupsShareOneDirectoryAndReleaseItBeforeDescent) {
  DirectoryProbe filesystem;
  filesystem.AddDir("/r", 1, {FileEntry("/r/a", "a"), FileEntry("/r/b", "b"), DirEntry("/r/sub", "sub")});
  filesystem.AddFile("/r/a", 1);
  filesystem.AddDir("/r/sub", 1, {FileEntry("/r/sub/c", "c")});
  filesystem.AddFile("/r/sub/c", 1);
  const auto roots = std::to_array<std::string>({"/r"});
  WalkOptions options{
      .sort = SortOrder::kDir,
      .metadata = MetadataDemand::kOnDemand,
      .metadata_fields = vfs::MetadataFields::kBasic,
      .retain_directory_for_stat = true,
  };
  const auto check = [&](bool consume, bool early_stop = false) {
    filesystem.events.clear();
    EXPECT_THAT(
        Walk(
            filesystem, roots, options,
            [&](const Visit& visit) {
              if (consume) {
                for (int attempt = 0; attempt < 2; ++attempt) {
                  if (visit.name == "b") {
                    EXPECT_THAT(visit.EnsureMetadata(), StatusIs(absl::StatusCode::kNotFound));
                  } else {
                    EXPECT_THAT(visit.EnsureMetadata(), IsOk());
                  }
                }
              }
              return early_stop && visit.name == "a" ? WalkAction::kStop : WalkAction::kContinue;
            },
            [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
        IsOk());
  };
  check(false);
  EXPECT_THAT(filesystem.events, ElementsAre("open /r", "closed", "open /r/sub", "closed"));
  check(true);
  EXPECT_THAT(
      filesystem.events,
      ElementsAre("open /r", "stat a /r/a", "stat b /r/b", "closed", "open /r/sub", "stat c /r/sub/c", "closed"));
  check(true, true);
  EXPECT_THAT(filesystem.events, ElementsAre("open /r", "stat a /r/a", "closed"));
  options.symlinks = SymlinkMode::kAll;
  check(true);
  EXPECT_THAT(filesystem.events, IsEmpty());
  options.symlinks = SymlinkMode::kNever;
  options.metadata_fields = vfs::MetadataFields::kBirthTime;
  check(true);
  EXPECT_THAT(filesystem.events, IsEmpty());
  options.metadata_fields = vfs::MetadataFields::kBasic;
  options.metadata = MetadataDemand::kNever;
  check(false);
  EXPECT_THAT(filesystem.events, IsEmpty());
}

TEST_F(NameListingTest, ReadAheadDoesNotRetainDirectoryHandles) {
  DirectoryProbe filesystem;
  filesystem.AddDir("/r", 1, {DirEntry("/r/a", "a"), DirEntry("/r/b", "b")});
  for (const std::string dir : {"/r/a", "/r/b"}) {
    filesystem.AddDir(dir, 1, {FileEntry(dir + "/leaf", "leaf")});
    filesystem.AddFile(dir + "/leaf", 1);
  }
  const auto roots = std::to_array<std::string>({"/r"});
  const WalkOptions options{
      .sort = SortOrder::kDir,
      .workers = 3,
      .metadata = MetadataDemand::kOnDemand,
      .metadata_fields = vfs::MetadataFields::kBasic,
      .retain_directory_for_stat = true,
  };
  std::vector<std::string> files;
  EXPECT_THAT(
      Walk(
          filesystem, roots, options,
          [&](const Visit& visit) {
            EXPECT_THAT(visit.EnsureMetadata(), IsOk());
            if (visit.name == "leaf") {
              files.emplace_back(visit.path);
            }
            return WalkAction::kContinue;
          },
          [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
      IsOk());
  EXPECT_THAT(files, ElementsAre("/r/a/leaf", "/r/b/leaf"));
  EXPECT_THAT(filesystem.events, ElementsAre("open /r", "closed"));
}

TEST_F(NameListingTest, FullPathObservationsKeepSymlinkFollowingOrderingAndLazyMetadata) {
  static constexpr auto kOrders = std::to_array({
      SortOrder::kNone,
      SortOrder::kDir,
      SortOrder::kSubtree,
      SortOrder::kTree,
      SortOrder::kRoots,
      SortOrder::kGlobal,
  });
  static constexpr auto kLinks = std::to_array({SymlinkMode::kNever, SymlinkMode::kRoots, SymlinkMode::kAll});
  static constexpr auto kDemands =
      std::to_array({MetadataDemand::kNever, MetadataDemand::kOnDemand, MetadataDemand::kAlways});
  for (const auto order : kOrders) {
    for (const auto links : kLinks) {
      for (const auto demand : kDemands) {
        for (const auto workers : {1UZ, 3UZ}) {
          const WalkOptions options{
              .symlinks = links,
              .sort = order,
              .workers = workers,
              .metadata = demand,
          };
          EXPECT_THAT(Observations(false, options, false, true), Eq(Observations(false, options)));
        }
      }
    }
  }
}

TEST_F(NameListingTest, MatchesCompletePathsAcrossOrderingDepthLinksAndWorkers) {
  static constexpr auto kOrders = std::to_array({
      SortOrder::kNone,
      SortOrder::kDir,
      SortOrder::kSubtree,
      SortOrder::kTree,
      SortOrder::kRoots,
      SortOrder::kGlobal,
  });
  static constexpr auto kLinks = std::to_array({SymlinkMode::kNever, SymlinkMode::kRoots, SymlinkMode::kAll});
  static constexpr auto kDemands =
      std::to_array({MetadataDemand::kNever, MetadataDemand::kOnDemand, MetadataDemand::kAlways});
  for (const auto order : kOrders) {
    for (const auto links : kLinks) {
      for (const auto demand : kDemands) {
        for (const auto workers : {1UZ, 3UZ}) {
          for (const bool post_order : {false, true}) {
            const WalkOptions options{
                .post_order = post_order,
                .symlinks = links,
                .sort = order,
                .workers = workers,
                .metadata = demand,
            };
            EXPECT_THAT(Observations(true, options), Observations(false, options));
          }
        }
      }
    }
  }
}

TEST_F(NameListingTest, SharedPrefixSurvivesGrowingAndShrinkingEntryNames) {
  NameListingFs filesystem(true);
  const std::string root = "/another_directory_prefix_longer_than_small_string_storage";
  const std::vector<std::string> names{std::string(160, 'a'), "b", std::string(320, 'c'), "d"};
  std::vector<vfs::Entry> children;
  std::vector<std::string> expected{root};
  for (const auto& name : names) {
    const std::string path = absl::StrCat(root, "/", name);
    children.push_back(FileEntry(path, name));
    filesystem.AddFile(path, 1);
    expected.push_back(path);
  }
  filesystem.AddDir(root, 1, std::move(children));
  const auto roots = std::to_array<std::string>({root});
  std::vector<std::string> paths;
  EXPECT_THAT(
      Walk(
          filesystem, roots, {.sort = SortOrder::kNone, .metadata = MetadataDemand::kOnDemand},
          [&](const Visit& visit) {
            EXPECT_THAT(visit.EnsureMetadata(), IsOk());
            EXPECT_THAT(std::string_view(visit.path.data(), visit.path.size() + 1).back(), Eq('\0'));
            paths.emplace_back(visit.path);
            return WalkAction::kContinue;
          },
          [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
      IsOk());
  EXPECT_THAT(paths, Eq(expected));
  EXPECT_THAT(filesystem.NameReadCount(), Eq(1));
}

TEST_F(NameListingTest, RootOnlyArchiveCallbackDoesNotDisableChildNames) {
  const NameListingFs filesystem(true);
  const auto roots = std::to_array<std::string>({"/a_directory_prefix_longer_than_small_string_storage"});
  const auto mount = [](std::string_view, const vfs::FileSystem&,
                        int) -> absl::StatusOr<std::unique_ptr<const vfs::FileSystem>> {
    ADD_FAILURE() << "Archive callback must stay disconnected when diving is off";
    return absl::UnimplementedError("not an archive");
  };
  EXPECT_THAT(
      Walk(
          filesystem, roots, {.metadata = MetadataDemand::kNever, .archive = ArchiveDive::kRoots},
          [](const Visit&) { return WalkAction::kContinue; },
          [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }, mount),
      IsOk());
  EXPECT_THAT(filesystem.NameReadCount(), Gt(0));
}

TEST_F(NameListingTest, EmptyAndTrailingSlashRootsPreserveResolvedChildPaths) {
  static constexpr auto kRoots = std::to_array<std::string_view>({"", "root/", "root//"});
  for (const auto root : kRoots) {
    SCOPED_TRACE(root);
    NameListingFs filesystem(true);
    const std::string prefix(root);
    const std::string directory = prefix + "sub";
    filesystem.AddDir(
        prefix, 1,
        {
            FileEntry(prefix + "known", "known"),
            {.path = prefix + "unknown", .name = "unknown"},
            DirEntry(directory, "sub"),
        });
    filesystem.AddFile(prefix + "known", 1);
    filesystem.AddFile(prefix + "unknown", 1);
    filesystem.AddDir(directory, 1, {FileEntry(directory + "/nested", "nested")});
    filesystem.AddFile(directory + "/nested", 1);
    const auto roots = std::to_array<std::string>({prefix});
    std::vector<std::string> visited;
    EXPECT_THAT(
        Walk(
            filesystem, roots, {.sort = SortOrder::kDir, .metadata = MetadataDemand::kOnDemand},
            [&](const Visit& visit) {
              EXPECT_THAT(visit.EnsureMetadata(), IsOk());
              visited.emplace_back(visit.path);
              return WalkAction::kContinue;
            },
            [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
        IsOk());
    EXPECT_THAT(visited, ElementsAre(prefix, prefix + "known", directory, prefix + "unknown", directory + "/nested"));
  }
}

TEST_F(NameListingTest, RecursiveArchivePolicyWithoutAMounterStillUsesNames) {
  const NameListingFs filesystem(true);
  const auto roots = std::to_array<std::string>({"/a_directory_prefix_longer_than_small_string_storage"});
  EXPECT_THAT(
      Walk(
          filesystem, roots, {.metadata = MetadataDemand::kNever, .archive = ArchiveDive::kAll},
          [](const Visit&) { return WalkAction::kContinue; },
          [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
      IsOk());
  EXPECT_THAT(filesystem.NameReadCount(), Gt(0));
}

TEST_F(NameListingTest, RootMountedNativeComponentsUseNameOrdering) {
  FakeFs host;
  const std::string container = "/a_directory_prefix_longer_than_small_string_storage";
  host.AddFile(container, 1);
  const auto roots = std::to_array<std::string>({container});
  std::vector<std::string> members;
  const auto mount = [&](std::string_view path, const vfs::FileSystem&,
                         int) -> absl::StatusOr<std::unique_ptr<const vfs::FileSystem>> {
    EXPECT_THAT(path, EqualsText(container));
    return std::make_unique<NameListingFs>(true);
  };
  EXPECT_THAT(
      Walk(
          host, roots, {.sort = SortOrder::kDir, .metadata = MetadataDemand::kNever, .archive = ArchiveDive::kRoots},
          [&](const Visit& visit) {
            if (visit.fs_owner) {
              EXPECT_THAT(visit.EnsureMetadata(), IsOk());
              members.emplace_back(visit.path);
            }
            return WalkAction::kContinue;
          },
          [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }, mount),
      IsOk());
  EXPECT_THAT(
      members, ElementsAre(
                   container + "/a-first.txt", container + "/link", container + "/sub", container + "/unknown.txt",
                   container + "/z-last.txt", container + "/sub/child.txt"));
}

TEST_F(NameListingTest, MountedNativeComponentsRetainOrderAndFilesystemOwnership) {
  FakeFs host;
  const std::string container = "/a_directory_prefix_longer_than_small_string_storage";
  host.AddDir("/host", 1, {FileEntry(container, "container")});
  host.AddFile(container, 1);
  const auto roots = std::to_array<std::string>({"/host"});
  std::vector<std::string> members;
  const auto mount = [&](std::string_view path, const vfs::FileSystem&,
                         int) -> absl::StatusOr<std::unique_ptr<const vfs::FileSystem>> {
    EXPECT_THAT(path, EqualsText(container));
    return std::make_unique<NameListingFs>(true);
  };
  EXPECT_THAT(
      Walk(
          host, roots,
          {.sort = SortOrder::kSubtree,
           .metadata = MetadataDemand::kNever,
           .archive = ArchiveDive::kAll,
           .mount_before_visit = true},
          [&](const Visit& visit) {
            if (visit.fs_owner) {
              EXPECT_THAT(visit.EnsureMetadata(), IsOk());
              members.emplace_back(visit.path);
            }
            return WalkAction::kContinue;
          },
          [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }, mount),
      IsOk());
  EXPECT_THAT(
      members, ElementsAre(
                   container + "/a-first.txt", container + "/link", container + "/unknown.txt",
                   container + "/z-last.txt", container + "/sub", container + "/sub/child.txt"));
}

TEST_F(NameListingTest, MissingEntriesKeepResolvedPathsAndCachedLazyErrors) {
  NameListingFs filesystem(true);
  const std::string root = "/a_directory_prefix_longer_than_small_string_storage";
  filesystem.AddDir(
      root, 1,
      {
          FileEntry(root + "/gone", "gone"),
          {.path = root + "/unknown", .name = "unknown"},
      });
  const auto roots = std::to_array<std::string>({root});
  std::vector<std::string> errors;
  std::vector<std::string> visited;
  EXPECT_THAT(
      Walk(
          filesystem, roots, {.sort = SortOrder::kDir, .metadata = MetadataDemand::kOnDemand},
          [&](const Visit& visit) {
            if (visit.depth == 1) {
              visited.emplace_back(visit.path);
              EXPECT_THAT(visit.EnsureMetadata(), StatusIs(absl::StatusCode::kNotFound));
              EXPECT_THAT(visit.EnsureMetadata(), StatusIs(absl::StatusCode::kNotFound));
            }
            return WalkAction::kContinue;
          },
          [&](std::string_view path, absl::Status status) {
            errors.emplace_back(path);
            EXPECT_THAT(status, StatusIs(absl::StatusCode::kNotFound));
          }),
      IsOk());
  EXPECT_THAT(visited, ElementsAre(EqualsText(root + "/gone")));
  EXPECT_THAT(errors, ElementsAre(EqualsText(root + "/unknown")));
}

TEST_F(NameListingTest, LazyTypeChangesSurviveWideCacheGrowthAndLaterDirectoryTraversal) {
  struct CountingFs final : FakeFs {
    absl::StatusOr<vfs::Metadata> Stat(std::string_view path, bool follow) const override {
      ++calls[std::string(path)];
      return FakeFs::Stat(path, follow);
    }

    mutable std::map<std::string, std::size_t> calls;
  };

  CountingFs filesystem;
  std::vector<vfs::Entry> children;
  children.reserve(131);
  // The listing's regular-file hint becomes a directory after the lazy metadata read.
  children.push_back(FileEntry("/root/changed", "changed"));
  filesystem.AddDir("/root/changed", 1, {FileEntry("/root/changed/nested", "nested")});
  filesystem.AddFile("/root/changed/nested", 1);
  // Change the type of subsequent leaves too. Only type changes and
  // failures grow the segmented cache past the first directory.
  for (std::size_t index = 0; index < 130; ++index) {
    const std::string name = absl::StrCat("item-", index);
    const std::string path = absl::StrCat("/root/", name);
    children.push_back(SymlinkEntry(path, name));
    filesystem.AddFile(path, 1);
  }
  filesystem.AddDir("/root", 1, std::move(children));
  const auto roots = std::to_array<std::string>({"/root"});
  std::vector<std::string> changed;
  std::size_t visited = 0;
  EXPECT_THAT(
      Walk(
          filesystem, roots, {.sort = SortOrder::kDir, .metadata = MetadataDemand::kOnDemand},
          [&](const Visit& visit) {
            ++visited;
            if (visit.path == "/root/changed") {
              EXPECT_THAT(visit.metadata.type, vfs::FileType::kRegular);
            } else if (visit.name.starts_with("item-")) {
              EXPECT_THAT(visit.metadata.type, vfs::FileType::kSymlink);
            }
            EXPECT_THAT(visit.EnsureMetadata(), IsOk());
            EXPECT_THAT(visit.EnsureMetadata(), IsOk());
            if (visit.path == "/root/changed") {
              EXPECT_THAT(visit.metadata.type, vfs::FileType::kDirectory);
            } else if (visit.name.starts_with("item-")) {
              EXPECT_THAT(visit.metadata.type, vfs::FileType::kRegular);
            }
            if (visit.path.starts_with("/root/changed")) {
              changed.emplace_back(visit.path);
            }
            return WalkAction::kContinue;
          },
          [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
      IsOk());
  EXPECT_THAT(visited, 133);
  EXPECT_THAT(changed, ElementsAre(EqualsText("/root/changed"), EqualsText("/root/changed/nested")));
  for (const auto& [path, calls] : filesystem.calls) {
    EXPECT_THAT(calls, 1) << path;
  }
}

TEST_F(NameListingTest, EagerEntriesKeepTheBasenameFallbackForEmptyListingNames) {
  FakeFs filesystem;
  filesystem.AddDir("/root", 1, {FileEntry("/root/file", ""), DirEntry("/root/sub", ""), {.path = "/root/unknown"}});
  filesystem.AddFile("/root/file", 1);
  filesystem.AddFile("/root/unknown", 1);
  filesystem.AddDir("/root/sub", 1, {});
  const auto roots = std::to_array<std::string>({"/root"});
  std::vector<std::string> names;
  EXPECT_THAT(
      Walk(
          filesystem, roots, {.sort = SortOrder::kDir, .metadata = MetadataDemand::kAlways},
          [&](const Visit& visit) {
            names.emplace_back(visit.name);
            return WalkAction::kContinue;
          },
          [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
      IsOk());
  EXPECT_THAT(names, ElementsAre(EqualsText("root"), EqualsText("file"), EqualsText("sub"), EqualsText("unknown")));
}

TEST_F(NameListingTest, UnsupportedBackendKeepsCompletePaths) {
  const FakeFs filesystem;
  EXPECT_THAT(filesystem.SupportsNameOnlyListings(), Not(IsTrue()));
  EXPECT_THAT(filesystem.ReadDirNames("missing"), Not(IsOk()));
}

TEST_F(NameListingTest, PruningAndDepthLimitsKeepTheSameEntries) {
  const WalkOptions options{.max_depth = 1, .sort = SortOrder::kDir, .workers = 3, .metadata = MetadataDemand::kNever};
  EXPECT_THAT(Observations(true, options, true), Observations(false, options, true));
  const WalkOptions prune{.sort = SortOrder::kDir, .workers = 3, .metadata = MetadataDemand::kOnDemand};
  EXPECT_THAT(Observations(true, prune, true), Observations(false, prune, true));
}

// Fixture tree:
//   <root>/a.txt
//   <root>/sub/b.txt
//   <root>/link -> a.txt
struct WalkTest : ::testing::Test {
  void SetUp() override {
    root_ = fs::path(::testing::TempDir())
            / (std::string("xff_walk_") + ::testing::UnitTest::GetInstance()->current_test_info()->name());
    std::error_code ec;
    fs::remove_all(root_, ec);
    ASSERT_THAT(fs::create_directories(root_ / "sub"), IsTrue());
    { std::ofstream(root_ / "a.txt") << "a"; }
    { std::ofstream(root_ / "sub" / "b.txt") << "b"; }
    fs::create_symlink("a.txt", root_ / "link");
  }

  void TearDown() override {
    std::error_code ec;
    fs::remove_all(root_, ec);
  }

  std::string Path(std::string_view child) const { return (root_ / child).string(); }

  struct Result {
    std::vector<std::pair<std::string, int>> seen;
    int errors = 0;
    absl::Status status;
  };

  Result Run(const WalkOptions& options, absl::FunctionRef<WalkAction(const Visit&)> control) const {
    return RunRoots({root_.string()}, options, control);
  }

  Result RunRoots(
      const std::vector<std::string>& roots,
      const WalkOptions& options,
      absl::FunctionRef<WalkAction(const Visit&)> control) const {
    Result result;
    result.status = Walk(
        fs_, roots, options,
        [&](const Visit& visit) {
          result.seen.emplace_back(std::string(visit.path), visit.depth);
          return control(visit);
        },
        [&](std::string_view, absl::Status) { ++result.errors; });
    return result;
  }

  vfs::LocalFs fs_;
  fs::path root_;
};

WalkAction Continue(const Visit& /*visit*/) {
  return WalkAction::kContinue;
}

TEST_F(WalkTest, VisitsWholeTreePreorder) {
  const Result result = Run(WalkOptions{}, Continue);
  EXPECT_THAT(result.status, IsOk());
  EXPECT_THAT(result.errors, 0);
  EXPECT_THAT(
      result.seen, UnorderedElementsAre(
                       Pair(root_.string(), 0), Pair(Path("a.txt"), 1), Pair(Path("sub"), 1),
                       Pair(Path("sub/b.txt"), 2), Pair(Path("link"), 1)));
}

TEST_F(WalkTest, ParallelVisitsWholeTreeAsSet) {
  const Result result = Run(WalkOptions{.workers = 8}, Continue);
  EXPECT_THAT(result.status, IsOk());
  EXPECT_THAT(result.errors, 0);
  EXPECT_THAT(
      result.seen, UnorderedElementsAre(
                       Pair(root_.string(), 0), Pair(Path("a.txt"), 1), Pair(Path("sub"), 1),
                       Pair(Path("sub/b.txt"), 2), Pair(Path("link"), 1)));
}

TEST_F(WalkTest, SortModesOrderUnderWorkers) {
  // A tree where a file (`z.txt`) sorts after the subdirectories, so the three
  // ordered modes are all distinct. Output is deterministic at any worker count.
  ASSERT_THAT(fs::create_directories(root_ / "order" / "m1"), IsTrue());
  ASSERT_THAT(fs::create_directories(root_ / "order" / "m2"), IsTrue());
  { std::ofstream(root_ / "order" / "a.txt") << "a"; }
  { std::ofstream(root_ / "order" / "z.txt") << "z"; }
  { std::ofstream(root_ / "order" / "m1" / "x.txt") << "x"; }
  { std::ofstream(root_ / "order" / "m2" / "y.txt") << "y"; }
  const std::string base = (root_ / "order").string();
  const auto p = [&](const std::string& rel) { return (root_ / "order" / rel).string(); };
  const auto paths = [](const Result& result) {
    std::vector<std::string> out;
    out.reserve(result.seen.size());
    for (const auto& [path, depth] : result.seen) {
      out.push_back(path);
    }
    return out;
  };

  // Sequential and parallel: the ordering guarantee must not depend on the worker count.
  static constexpr std::array kWorkerCounts = std::to_array<std::size_t>({1, 4});
  for (const std::size_t workers : kWorkerCounts) {
    EXPECT_THAT(
        paths(RunRoots({base}, WalkOptions{.sort = SortOrder::kTree, .workers = workers}, Continue)),
        ElementsAre(base, p("a.txt"), p("m1"), p("m1/x.txt"), p("m2"), p("m2/y.txt"), p("z.txt")))
        << "kTree, workers=" << workers;
    EXPECT_THAT(
        paths(RunRoots({base}, WalkOptions{.sort = SortOrder::kDir, .workers = workers}, Continue)),
        ElementsAre(base, p("a.txt"), p("m1"), p("m2"), p("z.txt"), p("m1/x.txt"), p("m2/y.txt")))
        << "kDir, workers=" << workers;
    EXPECT_THAT(
        paths(RunRoots({base}, WalkOptions{.sort = SortOrder::kSubtree, .workers = workers}, Continue)),
        ElementsAre(base, p("a.txt"), p("z.txt"), p("m1"), p("m1/x.txt"), p("m2"), p("m2/y.txt")))
        << "kSubtree, workers=" << workers;
  }
}

TEST_F(WalkTest, RootsAndGlobalSortRootOperands) {
  ASSERT_THAT(fs::create_directories(root_ / "roots-a"), IsTrue());
  ASSERT_THAT(fs::create_directories(root_ / "roots-z"), IsTrue());
  { std::ofstream(root_ / "roots-a" / "child.txt") << "a"; }
  { std::ofstream(root_ / "roots-z" / "child.txt") << "z"; }
  const std::string root_a = (root_ / "roots-a").string();
  const std::string root_z = (root_ / "roots-z").string();
  const auto paths = [](const Result& result) {
    std::vector<std::string> out;
    out.reserve(result.seen.size());
    for (const auto& [path, depth] : result.seen) {
      out.push_back(path);
    }
    return out;
  };

  EXPECT_THAT(
      paths(RunRoots({root_z, root_a}, WalkOptions{.sort = SortOrder::kRoots}, Continue)),
      ElementsAre(root_a, root_a + "/child.txt", root_z, root_z + "/child.txt"));
  EXPECT_THAT(
      paths(RunRoots({root_z, root_a}, WalkOptions{.sort = SortOrder::kGlobal}, Continue)),
      ElementsAre(root_a, root_a + "/child.txt", root_z, root_z + "/child.txt"));
}

TEST_F(WalkTest, RootIdentitySurvivesSortingAndRepeatedPaths) {
  const std::vector<std::string> roots{Path("sub/b.txt"), Path("a.txt"), Path("a.txt")};
  std::vector<std::pair<std::string, std::size_t>> seen;
  EXPECT_THAT(
      Walk(
          fs_, roots, WalkOptions{.sort = SortOrder::kRoots},
          [&](const Visit& visit) {
            seen.emplace_back(visit.path, visit.root_index);
            return WalkAction::kContinue;
          },
          [](std::string_view, absl::Status) {}),
      IsOk());
  EXPECT_THAT(seen, ElementsAre(Pair(Path("a.txt"), 1), Pair(Path("a.txt"), 2), Pair(Path("sub/b.txt"), 0)));
}

TEST_F(WalkTest, MaxDepthLimitsDescent) {
  const Result result = Run(WalkOptions{.min_depth = 0, .max_depth = 1}, Continue);
  EXPECT_THAT(
      result.seen, UnorderedElementsAre(
                       Pair(root_.string(), 0), Pair(Path("a.txt"), 1), Pair(Path("sub"), 1), Pair(Path("link"), 1)));
}

TEST_F(WalkTest, MaxDepthZeroVisitsRootsOnly) {
  const Result result = Run(WalkOptions{.min_depth = 0, .max_depth = 0}, Continue);
  EXPECT_THAT(result.seen, ElementsAre(Pair(root_.string(), 0)));
}

TEST_F(WalkTest, MinDepthSkipsShallowButStillDescends) {
  const Result result = Run(WalkOptions{.min_depth = 1, .max_depth = -1}, Continue);
  EXPECT_THAT(
      result.seen,
      UnorderedElementsAre(
          Pair(Path("a.txt"), 1), Pair(Path("sub"), 1), Pair(Path("sub/b.txt"), 2), Pair(Path("link"), 1)));
}

TEST_F(WalkTest, PruneSkipsDirectorySubtree) {
  const std::string sub = Path("sub");
  const Result result = Run(WalkOptions{}, [&](const Visit& visit) {
    return visit.path == sub ? WalkAction::kPrune : WalkAction::kContinue;
  });
  EXPECT_THAT(
      result.seen, UnorderedElementsAre(
                       Pair(root_.string(), 0), Pair(Path("a.txt"), 1), Pair(Path("sub"), 1), Pair(Path("link"), 1)));
}

TEST_F(WalkTest, StopHaltsWalk) {
  const Result result = Run(WalkOptions{}, [](const Visit& /*visit*/) { return WalkAction::kStop; });
  EXPECT_THAT(result.status, IsOk());
  EXPECT_THAT(result.seen, ElementsAre(Pair(root_.string(), 0)));
}

TEST_F(WalkTest, MissingRootReportsErrorAndContinues) {
  const Result result = RunRoots({Path("does-not-exist")}, WalkOptions{}, Continue);
  EXPECT_THAT(result.status, IsOk());
  EXPECT_THAT(result.seen, IsEmpty());
  EXPECT_THAT(result.errors, 1);
}

TEST_F(WalkTest, DepthVisitsPostOrder) {
  const Result result = Run(WalkOptions{.post_order = true}, Continue);
  EXPECT_THAT(result.status, IsOk());
  // Post-order visits the same set as pre-order...
  EXPECT_THAT(
      result.seen, UnorderedElementsAre(
                       Pair(root_.string(), 0), Pair(Path("a.txt"), 1), Pair(Path("sub"), 1),
                       Pair(Path("sub/b.txt"), 2), Pair(Path("link"), 1)));
  // ...but a directory comes after its contents: the root is visited last, and
  // sub/b.txt precedes sub. Sibling order is filesystem-defined, so only the
  // parent-after-child relationship is asserted.
  ASSERT_THAT(result.seen, Not(IsEmpty()));
  EXPECT_THAT(result.seen.back(), Pair(root_.string(), 0));
  const auto index_of = [&](std::string_view path) -> int {
    for (std::size_t i = 0; i < result.seen.size(); ++i) {
      if (result.seen[i].first == path) {
        return static_cast<int>(i);
      }
    }
    return -1;
  };
  EXPECT_THAT(index_of(Path("sub/b.txt")), Lt(index_of(Path("sub"))));
}

// Immutable tree data are safe for concurrent reads. This relaxed counter is
// instrumentation only: it never publishes state or controls worker execution.
class ReadCountingFs final : public FakeFs {
 public:
  explicit ReadCountingFs(std::size_t directories = 64) {
    std::vector<vfs::Entry> children;
    children.reserve(directories);
    for (std::size_t index = 0; index < directories; ++index) {
      const auto name = "dir_" + std::to_string(index);
      const auto path = "/r/" + name;
      children.push_back(DirEntry(path, name));
      AddDir(path, 1, {FileEntry(path + "/leaf", "leaf")});
      AddFile(path + "/leaf", 1);
    }
    AddDir("/r", 1, std::move(children));
  }

  absl::StatusOr<std::vector<vfs::Entry>> ReadDir(std::string_view path) const override {
    if (path != "/r") {
      reads_.fetch_add(1, std::memory_order_relaxed);
    }
    return FakeFs::ReadDir(path);
  }

  std::size_t ReadCount() const { return reads_.load(std::memory_order_relaxed); }

 private:
  mutable std::atomic<std::size_t> reads_{0};
};

struct WalkReadAheadTest : ::testing::Test {};

TEST_F(WalkReadAheadTest, EarlyStopBoundsSpeculativeSiblingReads) {
  static constexpr std::array kOrders = std::to_array({
      SortOrder::kNone,
      SortOrder::kDir,
      SortOrder::kTree,
      SortOrder::kGlobal,
      SortOrder::kSubtree,
  });
  const auto roots = std::to_array<std::string>({"/r"});
  for (const auto order : kOrders) {
    for (const std::size_t workers : {1UZ, 2UZ, 3UZ}) {
      SCOPED_TRACE(static_cast<int>(order));
      SCOPED_TRACE(workers);
      const ReadCountingFs fs;
      std::size_t files = 0;
      EXPECT_THAT(
          Walk(
              fs, roots, {.sort = order, .workers = workers},
              [&](const Visit& visit) {
                if (visit.metadata.type == vfs::FileType::kRegular) {
                  ++files;
                  return WalkAction::kStop;
                }
                return WalkAction::kContinue;
              },
              [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
          IsOk());
      EXPECT_THAT(files, 1);
      // Walk destroys and joins its pool before returning, so this includes all
      // queued reads, even those whose future was discarded after the stop.
      EXPECT_THAT(fs.ReadCount(), AllOf(Ge(1), Le(4 * workers)));
    }
  }
}

TEST_F(WalkReadAheadTest, MultipleWindowsPreserveSerialVisitOrder) {
  static constexpr std::array kOrders = std::to_array({
      SortOrder::kNone,
      SortOrder::kDir,
      SortOrder::kTree,
      SortOrder::kGlobal,
      SortOrder::kSubtree,
  });
  const auto roots = std::to_array<std::string>({"/r"});
  for (const auto order : kOrders) {
    SCOPED_TRACE(static_cast<int>(order));
    const ReadCountingFs fs;
    const auto record = [&](std::size_t workers) {
      std::string result;
      EXPECT_THAT(
          Walk(
              fs, roots, {.sort = order, .workers = workers},
              [&](const Visit& visit) {
                result.append(visit.path).push_back('\n');
                return WalkAction::kContinue;
              },
              [](std::string_view, absl::Status status) { EXPECT_THAT(status, IsOk()); }),
          IsOk());
      return result;
    };
    const auto expected = record(1);
    for (const std::size_t workers : {2UZ, 3UZ}) {
      SCOPED_TRACE(workers);
      EXPECT_THAT(record(workers), EqualsText(expected));
    }
  }
}

struct WalkFakeFsTest : ::testing::Test {
  std::vector<std::string> Seen(const WalkOptions& options) {
    std::vector<std::string> out;
    errors_ = 0;
    const absl::Status status = Walk(
        fs_, {"/r"}, options,
        [&](const Visit& visit) {
          out.emplace_back(visit.path);
          return WalkAction::kContinue;
        },
        [&](std::string_view, absl::Status) { ++errors_; });
    EXPECT_THAT(status, IsOk());
    return out;
  }

  FakeFs fs_;
  int errors_ = 0;
};

TEST_F(WalkFakeFsTest, XdevStopsAtDeviceBoundary) {
  // /r (dev 1) holds a.txt (dev 1) and the mount point mnt (dev 2), whose child
  // x.txt (dev 2) lives on the other filesystem.
  fs_.AddDir("/r", 1, {FileEntry("/r/a.txt", "a.txt"), DirEntry("/r/mnt", "mnt")});
  fs_.AddFile("/r/a.txt", 1);
  fs_.AddDir("/r/mnt", 2, {FileEntry("/r/mnt/x.txt", "x.txt")});
  fs_.AddFile("/r/mnt/x.txt", 2);
  // Default crosses the boundary; -xdev visits the mount point but not its contents.
  EXPECT_THAT(Seen(WalkOptions{}), UnorderedElementsAre("/r", "/r/a.txt", "/r/mnt", "/r/mnt/x.txt"));
  EXPECT_THAT(Seen(WalkOptions{.single_filesystem = true}), UnorderedElementsAre("/r", "/r/a.txt", "/r/mnt"));
}

TEST_F(WalkFakeFsTest, IgnoreReaddirRaceSkipsVanishedEntries) {
  // /r lists gone.txt, but no node exists for it -- it vanished between readdir
  // and stat, so the stat fails with NotFound (the readdir race).
  fs_.AddDir("/r", 1, {FileEntry("/r/gone.txt", "gone.txt")});
  Seen(WalkOptions{});
  EXPECT_THAT(errors_, 1) << "by default the vanished entry's failed stat is reported";
  Seen(WalkOptions{.ignore_readdir_race = true});
  EXPECT_THAT(errors_, 0) << "-ignore_readdir_race silently skips the ENOENT race";
}

TEST_F(WalkFakeFsTest, FollowAllDescendsSymlinkedDirectory) {
  // /r holds a regular file and lnk -> /t (an out-of-tree directory holding g).
  fs_.AddDir("/r", 1, {FileEntry("/r/a", "a"), SymlinkEntry("/r/lnk", "lnk")});
  fs_.AddFile("/r/a", 1);
  fs_.AddSymlink("/r/lnk", 1, "/t");
  fs_.AddDir("/t", 1, {FileEntry("/t/g", "g")});
  fs_.AddFile("/t/g", 1);
  // -P (default): lnk is a leaf symlink; its target is not entered.
  EXPECT_THAT(Seen(WalkOptions{}), UnorderedElementsAre("/r", "/r/a", "/r/lnk"));
  // -L: lnk resolves to the directory /t and is descended into.
  EXPECT_THAT(Seen(WalkOptions{.symlinks = SymlinkMode::kAll}), UnorderedElementsAre("/r", "/r/a", "/r/lnk", "/t/g"));
}

TEST_F(WalkFakeFsTest, FollowRootsOnlyFollowsTheOperand) {
  // The root operand /r is a symlink to /real; -H follows it, but not the symlink
  // /real/lnk encountered during descent.
  fs_.AddSymlink("/r", 1, "/real");
  fs_.AddDir("/real", 1, {FileEntry("/real/a", "a"), SymlinkEntry("/real/lnk", "lnk")});
  fs_.AddFile("/real/a", 1);
  fs_.AddSymlink("/real/lnk", 1, "/other");
  fs_.AddDir("/other", 1, {FileEntry("/other/z", "z")});
  fs_.AddFile("/other/z", 1);
  EXPECT_THAT(Seen(WalkOptions{.symlinks = SymlinkMode::kRoots}), UnorderedElementsAre("/r", "/real/a", "/real/lnk"));
}

TEST_F(WalkFakeFsTest, FollowAllDetectsFilesystemLoop) {
  // /r/loop is a symlink back to /r; following it under -L re-enters an ancestor.
  fs_.AddDir("/r", 1, {SymlinkEntry("/r/loop", "loop")});
  fs_.AddSymlink("/r/loop", 1, "/r");
  EXPECT_THAT(Seen(WalkOptions{.symlinks = SymlinkMode::kAll}), UnorderedElementsAre("/r", "/r/loop"));
  EXPECT_THAT(errors_, 1);  // the loop was reported, and the walk did not recurse forever
}

TEST_F(WalkFakeFsTest, CarriesOriginatingRootPerEntry) {
  // Two command-line roots; every visited entry reports the root it descends from
  // (find %H): a root operand reports itself, and descendants inherit it.
  fs_.AddDir("/r", 1, {FileEntry("/r/a", "a"), DirEntry("/r/sub", "sub")});
  fs_.AddFile("/r/a", 1);
  fs_.AddDir("/r/sub", 1, {FileEntry("/r/sub/b", "b")});
  fs_.AddFile("/r/sub/b", 1);
  fs_.AddDir("/s", 1, {FileEntry("/s/c", "c")});
  fs_.AddFile("/s/c", 1);

  std::vector<std::pair<std::string, std::string>> seen;  // (path, root)
  const absl::Status status = Walk(
      fs_, {"/r", "/s"}, WalkOptions{},
      [&](const Visit& visit) {
        seen.emplace_back(std::string(visit.path), std::string(visit.root));
        return WalkAction::kContinue;
      },
      [&](std::string_view, absl::Status) {});
  EXPECT_THAT(status, IsOk());
  EXPECT_THAT(
      seen, UnorderedElementsAre(
                Pair("/r", "/r"), Pair("/r/a", "/r"), Pair("/r/sub", "/r"), Pair("/r/sub/b", "/r"), Pair("/s", "/s"),
                Pair("/s/c", "/s")));
}

// NOLINTEND(misc-override-with-different-visibility,readability-identifier-naming,readability-function-cognitive-complexity,readability-identifier-length)

// Archive diving. The walk knows nothing about archives beyond calling the mounter, so the container's
// contents are just another FakeFs - what is under test is the WALK's half of the contract.
struct WalkMountTest : ::testing::Test {
  // A mounted filesystem holding `a.tar!one.txt`, `a.tar!dir` and `a.tar!dir/two.txt`, with the member
  // identities a real archive filesystem provides: one device, distinct inodes.
  static std::unique_ptr<const vfs::FileSystem> MountedTar() { return MountedTarAt("a.tar"); }

  // The same three members under an arbitrary container path, because a mounted filesystem is keyed
  // on the path the walk asked for: mid-walk that is `top/a.tar`, not the bare name.
  static std::unique_ptr<const vfs::FileSystem> MountedTarAt(std::string_view container) {
    const std::string dir = absl::StrCat(container, "!dir");
    const std::string one = absl::StrCat(container, "!one.txt");
    const std::string two = absl::StrCat(container, "!dir/two.txt");
    auto mounted = std::make_unique<FakeFs>();
    mounted->AddDir(std::string(container), 99, {Entry(dir, vfs::FileType::kDirectory), Entry(one)});
    mounted->AddFile(one, 99);
    mounted->AddDir(dir, 99, {Entry(two)});
    mounted->AddFile(two, 99);
    return mounted;
  }

  // A mounter with a real backend's manners: only a `.tar` is a container, everything else answers
  // InvalidArgument ("not an archive"), which is what keeps an ordinary file an ordinary file.
  static absl::StatusOr<std::unique_ptr<const vfs::FileSystem>> MountTars(std::string_view container) {
    if (!container.ends_with(".tar")) {
      return absl::InvalidArgumentError("not an archive");
    }
    return MountedTarAt(container);
  }

  static vfs::Entry Entry(std::string path, vfs::FileType type = vfs::FileType::kRegular) {
    const std::string::size_type slash = path.find_last_of("/!");
    std::string name = slash == std::string::npos ? path : path.substr(slash + 1);
    return vfs::Entry{.path = std::move(path), .name = std::move(name), .type = type};
  }

  // Walks `roots` with diving armed, recording each visit and counting reported errors.
  std::vector<std::pair<std::string, int>> Walked(
      const std::vector<std::string>& roots,
      const WalkOptions& options,
      absl::FunctionRef<WalkAction(const Visit&)> control,
      ContainerMounter mount) {
    std::vector<std::pair<std::string, int>> seen;
    const absl::Status status = Walk(
        fs_, roots, options,
        [&](const Visit& visit) {
          seen.emplace_back(std::string(visit.path), visit.depth);
          return control(visit);
        },
        [&](std::string_view, absl::Status) { ++errors_; }, mount);
    EXPECT_THAT(status, IsOk());
    return seen;
  }

  static WalkAction Keep(const Visit&) { return WalkAction::kContinue; }

  FakeFs fs_;
  int errors_ = 0;
};

TEST_F(WalkMountTest, AContainerNamedAsARootIsWalkedAsWellAsVisited) {
  // Dual identity: the container is still visited as the FILE it is, and its members follow one level
  // below - so an expression matching the tar by name or size behaves exactly as without diving.
  fs_.AddFile("a.tar", 1);
  EXPECT_THAT(
      Walked(
          {"a.tar"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kRoots}, Keep,
          [](std::string_view, const vfs::FileSystem&, int) {
            return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(MountedTar());
          }),
      // kDir order: a level's entries first, then each subtree - the members obey the same --sort the
      // rest of the walk does, because they go through the same child handling.
      ElementsAre(Pair("a.tar", 0), Pair("a.tar!dir", 1), Pair("a.tar!one.txt", 1), Pair("a.tar!dir/two.txt", 2)));
  EXPECT_THAT(errors_, 0);
}

TEST_F(WalkMountTest, AMembersNameIsItsOwnLastComponent) {
  // The name comes from the LISTING, not from splitting the path at '/': a top-level member's path
  // is `a.tar!one.txt`, so a slash-based basename would call it "a.tar!one.txt" and `-name one.txt`
  // would never match it (while `-name '*.txt'` would, which is how the bug hid).
  fs_.AddFile("a.tar", 1);
  std::vector<std::string> names;
  const absl::Status status = Walk(
      fs_, {"a.tar"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kRoots},
      [&names](const Visit& visit) {
        names.emplace_back(visit.name);
        return WalkAction::kContinue;
      },
      [](std::string_view, absl::Status) {},
      [](std::string_view, const vfs::FileSystem&, int) {
        return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(MountedTar());
      });
  EXPECT_THAT(status, IsOk());
  EXPECT_THAT(names, ElementsAre("a.tar", "dir", "one.txt", "two.txt"));
}

TEST_F(WalkMountTest, TheMounterLearnsWhetherTheContainerWasNamedOrMet) {
  // depth 0 means the path was NAMED on the command line, any other depth means the walk met it. That
  // is the distinction a mounter needs to gate the second cheaply (a name check before the reader) and
  // never the first: pointing xff at a file IS the request to look inside it.
  fs_.AddDir("top", 1, {Entry("top/a.tar")});
  fs_.AddFile("top/a.tar", 1);
  fs_.AddFile("b.tar", 1);
  std::vector<int> depths;
  const auto record = [&depths](std::string_view container, const vfs::FileSystem&, int depth) {
    depths.push_back(depth);
    return MountTars(container);
  };
  Walked({"b.tar", "top"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kAll}, Keep, record);
  EXPECT_THAT(depths, ElementsAre(0, 1));  // the named root, then the one met inside `top`
}

TEST_F(WalkMountTest, NotAnArchiveIsNotAnError) {
  // InvalidArgument is the answer for every ordinary file the walk offers, so it must be silent: the
  // file was already visited as itself, and reporting here would make every plain file an error.
  fs_.AddFile("notes.txt", 1);
  EXPECT_THAT(
      Walked(
          {"notes.txt"}, WalkOptions{.archive = ArchiveDive::kRoots}, Keep,
          [](std::string_view, const vfs::FileSystem&, int) {
            return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(absl::InvalidArgumentError("not an archive"));
          }),
      ElementsAre(Pair("notes.txt", 0)));
  EXPECT_THAT(errors_, 0);
}

TEST_F(WalkMountTest, AnUnreadableArchiveIsReported) {
  // The other half of that contract: a file that IS an archive but cannot be read is a real error.
  fs_.AddFile("broken.tar", 1);
  EXPECT_THAT(
      Walked(
          {"broken.tar"}, WalkOptions{.archive = ArchiveDive::kRoots}, Keep,
          [](std::string_view, const vfs::FileSystem&, int) {
            return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(absl::DataLossError("corrupt"));
          }),
      ElementsAre(Pair("broken.tar", 0)));
  EXPECT_THAT(errors_, 1);
}

TEST_F(WalkMountTest, RootsModeDoesNotDiveIntoArchivesFoundMidWalk) {
  // `roots` means "the archive I pointed you AT", not every archive in the tree - that is `all`.
  // Counting mounts proves the gate, not just the output.
  fs_.AddDir("top", 1, {Entry("top/a.tar")});
  fs_.AddFile("top/a.tar", 1);
  int mounts = 0;
  EXPECT_THAT(
      Walked(
          {"top"}, WalkOptions{.archive = ArchiveDive::kRoots}, Keep,
          [&mounts](std::string_view, const vfs::FileSystem&, int) {
            ++mounts;
            return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(MountedTar());
          }),
      ElementsAre(Pair("top", 0), Pair("top/a.tar", 1)));
  EXPECT_THAT(mounts, 0);
}

TEST_F(WalkMountTest, AllModeDivesIntoAnArchiveFoundMidWalk) {
  // The other half of the nesting: `all` mounts a container the walk MET, at the position a
  // directory of the same name would occupy. kDir order puts the level's entries first, so the tar
  // is listed with its siblings and its members follow as its subtree.
  fs_.AddDir("top", 1, {Entry("top/a.tar"), Entry("top/b.txt")});
  fs_.AddFile("top/a.tar", 1);
  fs_.AddFile("top/b.txt", 1);
  EXPECT_THAT(
      Walked(
          {"top"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kAll}, Keep,
          [](std::string_view container, const vfs::FileSystem&, int) { return MountTars(container); }),
      ElementsAre(
          Pair("top", 0), Pair("top/a.tar", 1), Pair("top/b.txt", 1), Pair("top/a.tar!dir", 2),
          Pair("top/a.tar!one.txt", 2), Pair("top/a.tar!dir/two.txt", 3)));
  EXPECT_THAT(errors_, 0);
}

TEST_F(WalkMountTest, PrunedSiblingsLeaveDirectoriesAndContainersInOrder) {
  fs_.AddDir(
      "top", 1,
      {
          Entry("top/a.txt"),
          Entry("top/b", vfs::FileType::kDirectory),
          Entry("top/c.tar"),
          Entry("top/d.tar"),
          Entry("top/e", vfs::FileType::kDirectory),
          Entry("top/f", vfs::FileType::kDirectory),
      });
  fs_.AddFile("top/a.txt", 1);
  fs_.AddDir("top/b", 1, {Entry("top/b/first")});
  fs_.AddFile("top/b/first", 1);
  fs_.AddFile("top/c.tar", 1);
  fs_.AddFile("top/d.tar", 1);
  fs_.AddDir("top/e", 1, {Entry("top/e/skipped")});
  fs_.AddFile("top/e/skipped", 1);
  fs_.AddDir("top/f", 1, {Entry("top/f/last")});
  fs_.AddFile("top/f/last", 1);

  for (const auto order : {SortOrder::kDir, SortOrder::kNone}) {
    for (const bool probe : {false, true}) {
      SCOPED_TRACE(static_cast<int>(order));
      SCOPED_TRACE(probe);
      EXPECT_THAT(
          Walked(
              {"top"}, {.sort = order, .workers = 3, .archive = ArchiveDive::kAll, .mount_before_visit = probe},
              [](const Visit& visit) {
                return visit.name == "c.tar" || visit.name == "e" ? WalkAction::kPrune : WalkAction::kContinue;
              },
              [](std::string_view container, const vfs::FileSystem&, int) { return MountTars(container); }),
          ElementsAre(
              Pair("top", 0), Pair("top/a.txt", 1), Pair("top/b", 1), Pair("top/c.tar", 1), Pair("top/d.tar", 1),
              Pair("top/e", 1), Pair("top/f", 1), Pair("top/b/first", 2), Pair("top/d.tar!dir", 2),
              Pair("top/d.tar!one.txt", 2), Pair("top/d.tar!dir/two.txt", 3), Pair("top/f/last", 2)));
      EXPECT_THAT(errors_, 0);
    }
  }
}

TEST_F(WalkMountTest, ArchiveDepthBoundsNestedContainers) {
  // --archive-depth counts CONTAINERS: at 1 the tar inside the tar stays a plain member, at 2 it is
  // opened in turn. The bound is what keeps a decompression bomb from unpacking itself level after
  // level, so it is pinned rather than left to the mounter's discretion.
  fs_.AddFile("a.tar", 1);
  const auto mount_nested = [](std::string_view container, const vfs::FileSystem&, int) {
    // Every `.tar` mounts, including `a.tar!one.tar`, so the depth cap is the ONLY thing that stops
    // the recursion here.
    if (!container.ends_with(".tar")) {
      return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(absl::InvalidArgumentError("not an archive"));
    }
    auto mounted = std::make_unique<FakeFs>();
    const std::string one = absl::StrCat(container, "!one.tar");
    mounted->AddDir(std::string(container), 99, {Entry(one)});
    mounted->AddFile(one, 99);
    return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(std::move(mounted));
  };
  EXPECT_THAT(
      Walked({"a.tar"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kAll}, Keep, mount_nested),
      ElementsAre(Pair("a.tar", 0), Pair("a.tar!one.tar", 1)));
  EXPECT_THAT(
      Walked(
          {"a.tar"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kAll, .archive_depth = 2}, Keep,
          mount_nested),
      ElementsAre(Pair("a.tar", 0), Pair("a.tar!one.tar", 1), Pair("a.tar!one.tar!one.tar", 2)));
  EXPECT_THAT(errors_, 0);
}

TEST_F(WalkMountTest, PruningAMidWalkContainerSkipsItsMembers) {
  // A container met mid-walk obeys -prune the same way one named as a root does, which is what lets
  // `-name '*.tar' -prune` mean "do not look inside" under `all` too.
  fs_.AddDir("top", 1, {Entry("top/a.tar")});
  fs_.AddFile("top/a.tar", 1);
  int mounts = 0;
  EXPECT_THAT(
      Walked(
          {"top"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kAll},
          [](const Visit& visit) { return visit.path == "top/a.tar" ? WalkAction::kPrune : WalkAction::kContinue; },
          [&mounts](std::string_view, const vfs::FileSystem&, int) {
            ++mounts;
            return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(MountedTar());
          }),
      ElementsAre(Pair("top", 0), Pair("top/a.tar", 1)));
  EXPECT_THAT(mounts, 0);
}

TEST_F(WalkMountTest, UnderSubtreeSortAMidWalkContainerLeadsItsOwnBlock) {
  // --sort=subtree emits the flat entries first and then each subtree contiguously. A container is a
  // subtree, so its members belong in the second block, not spliced into the first.
  fs_.AddDir("top", 1, {Entry("top/a.tar"), Entry("top/b.txt")});
  fs_.AddFile("top/a.tar", 1);
  fs_.AddFile("top/b.txt", 1);
  EXPECT_THAT(
      Walked(
          {"top"}, WalkOptions{.sort = SortOrder::kSubtree, .archive = ArchiveDive::kAll}, Keep,
          [](std::string_view container, const vfs::FileSystem&, int) { return MountTars(container); }),
      // ... and the members obey kSubtree in turn: the flat `one.txt` before the `dir` subtree.
      ElementsAre(
          Pair("top", 0), Pair("top/a.tar", 1), Pair("top/b.txt", 1), Pair("top/a.tar!one.txt", 2),
          Pair("top/a.tar!dir", 2), Pair("top/a.tar!dir/two.txt", 3)));
}

TEST_F(WalkMountTest, WithoutMountBeforeVisitNoEntryClaimsToBeDived) {
  // The default order opens a container only after its own entry was visited, so at visit time the
  // answer does not exist yet and the flag stays false even for the container that IS dived. That is
  // what keeps `-prune` able to skip the open entirely.
  fs_.AddFile("a.tar", 1);
  std::vector<std::pair<std::string, bool>> dived;
  Walked(
      {"a.tar"}, WalkOptions{.archive = ArchiveDive::kRoots},
      [&dived](const Visit& visit) {
        dived.emplace_back(std::string(visit.path), visit.dived);
        return WalkAction::kContinue;
      },
      [](std::string_view container, const vfs::FileSystem&, int) { return MountTars(container); });
  EXPECT_THAT(
      dived, ElementsAre(
                 Pair("a.tar", false), Pair("a.tar!dir", false), Pair("a.tar!one.txt", false),
                 Pair("a.tar!dir/two.txt", false)));
}

TEST_F(WalkMountTest, MountBeforeVisitTellsTheContainerItsMembersFollow) {
  // With the option on, the container is opened first, so its own entry knows the members follow -
  // which is what lets a reduction count them instead of it. Only the container says so: a member is
  // not itself a dived container, and neither is a plain file that is not an archive.
  fs_.AddDir("top", 1, {Entry("top/a.tar"), Entry("top/b.txt")});
  fs_.AddFile("top/a.tar", 1);
  fs_.AddFile("top/b.txt", 1);
  std::vector<std::pair<std::string, bool>> dived;
  Walked(
      {"top"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kAll, .mount_before_visit = true},
      [&dived](const Visit& visit) {
        dived.emplace_back(std::string(visit.path), visit.dived);
        return WalkAction::kContinue;
      },
      [](std::string_view container, const vfs::FileSystem&, int) { return MountTars(container); });
  EXPECT_THAT(
      dived, ElementsAre(
                 Pair("top", false), Pair("top/a.tar", true), Pair("top/b.txt", false), Pair("top/a.tar!dir", false),
                 Pair("top/a.tar!one.txt", false), Pair("top/a.tar!dir/two.txt", false)));
}

TEST_F(WalkMountTest, MountBeforeVisitSaysFalseWhenTheFileIsNotAnArchive) {
  // The answer is the OPEN's, not the name's: a `.tar` that will not open is walked as the plain file
  // it is, and must not claim members are coming.
  fs_.AddFile("broken.tar", 1);
  std::vector<bool> dived;
  Walked(
      {"broken.tar"}, WalkOptions{.archive = ArchiveDive::kRoots, .mount_before_visit = true},
      [&dived](const Visit& visit) {
        dived.push_back(visit.dived);
        return WalkAction::kContinue;
      },
      [](std::string_view, const vfs::FileSystem&, int) {
        return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(absl::InvalidArgumentError("not an archive"));
      });
  EXPECT_THAT(dived, ElementsAre(false));
}

TEST_F(WalkMountTest, MountBeforeVisitOpensEachContainerOncePerDive) {
  // The hoist must not turn one dive into two opens on the roots path: the open taken to answer the
  // visit is the one the dive then walks.
  fs_.AddFile("a.tar", 1);
  int mounts = 0;
  EXPECT_THAT(
      Walked(
          {"a.tar"}, WalkOptions{.archive = ArchiveDive::kRoots, .mount_before_visit = true}, Keep,
          [&mounts](std::string_view container, const vfs::FileSystem&, int) {
            ++mounts;
            return MountTars(container);
          }),
      ElementsAre(Pair("a.tar", 0), Pair("a.tar!dir", 1), Pair("a.tar!one.txt", 1), Pair("a.tar!dir/two.txt", 2)));
  EXPECT_THAT(mounts, 1);
}

TEST_F(WalkMountTest, PruningTheContainerSkipsItsMembersButKeepsTheFile) {
  // `-name '*.tar' -prune` must skip the diving without hiding the tar itself, exactly as pruning a
  // directory keeps the directory.
  fs_.AddFile("a.tar", 1);
  EXPECT_THAT(
      Walked(
          {"a.tar"}, WalkOptions{.archive = ArchiveDive::kRoots}, [](const Visit&) { return WalkAction::kPrune; },
          [](std::string_view, const vfs::FileSystem&, int) {
            return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(MountedTar());
          }),
      ElementsAre(Pair("a.tar", 0)));
}

TEST_F(WalkMountTest, QuittingInsideAnArchiveStopsTheWholeWalk) {
  // -quit is global: stopping inside a container must not merely end that container's listing.
  fs_.AddFile("a.tar", 1);
  fs_.AddFile("b.txt", 1);
  EXPECT_THAT(
      Walked(
          {"a.tar", "b.txt"}, WalkOptions{.sort = SortOrder::kDir, .archive = ArchiveDive::kRoots},
          [](const Visit& visit) { return visit.path == "a.tar!dir" ? WalkAction::kStop : WalkAction::kContinue; },
          [](std::string_view, const vfs::FileSystem&, int) {
            return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(MountedTar());
          }),
      ElementsAre(Pair("a.tar", 0), Pair("a.tar!dir", 1)));
}

TEST_F(WalkMountTest, MaxDepthCountsMemberLevels) {
  // Members are ordinary depth: -maxdepth 1 stops at the container's immediate members.
  fs_.AddFile("a.tar", 1);
  EXPECT_THAT(
      Walked(
          {"a.tar"}, WalkOptions{.max_depth = 1, .sort = SortOrder::kDir, .archive = ArchiveDive::kRoots}, Keep,
          [](std::string_view, const vfs::FileSystem&, int) {
            return absl::StatusOr<std::unique_ptr<const vfs::FileSystem>>(MountedTar());
          }),
      ElementsAre(Pair("a.tar", 0), Pair("a.tar!dir", 1), Pair("a.tar!one.txt", 1)));
}

}  // namespace
}  // namespace xff::engine
