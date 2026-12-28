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

// POSIX (opendir/lstat/st_atim/d_type/...) and statx() are hidden by glibc
// under the strict `-std=c++23` we build with; request them explicitly. No
// effect on macOS, whose headers expose POSIX regardless of language mode.
#if defined(__linux__) && !defined(_GNU_SOURCE)
# define _GNU_SOURCE 1
#endif

#include "xff/vfs/local_fs.h"

#include <dirent.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#include "mbo/status/status_macros.h"
#include "xff/vfs/mutations.h"
#if defined(__APPLE__)
# include <sys/attr.h>
# include <sys/mount.h>  // statfs + f_fstypename (BSD/macOS report the name directly)
# include <sys/param.h>
#else
# include <sys/sysmacros.h>  // makedev for statx device identity
# include <sys/vfs.h>        // statfs + f_type magic (Linux reports a number, not a name)
#endif

#include <algorithm>
#include <array>
#include <cerrno>
#include <climits>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <fstream>
#include <limits>
#include <memory>
#include <optional>
#include <ranges>
#include <span>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

#include "absl/cleanup/cleanup.h"
#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/strings/match.h"
#include "absl/strings/str_cat.h"
#include "absl/time/time.h"
#include "mbo/container/segmented_vector.h"
#include "xff/vfs/darwin_bulk.h"
#include "xff/vfs/entry.h"
#include "xff/vfs/filesystem.h"

namespace xff::vfs {
namespace {

#if !defined(_PC_CASE_SENSITIVE)
// The same conservative constant already backs LocalFs::IsCaseSensitive.
constexpr bool kUniformCaseSensitive = true;
#endif

// A short buffer or owning long fallback gives syscalls a terminated copy of arbitrary views.
// The unused short-buffer tail stays uninitialized. View() ends immediately before the terminator.
class TerminatedStatPath final {
 public:
  explicit TerminatedStatPath(std::string_view path) : size_(path.size()) {
    if (size_ < short_.size()) {
      std::ranges::copy(path, short_.begin());
      short_.at(size_) = '\0';
    } else {
      long_.assign(path);
    }
  }

  ~TerminatedStatPath() = default;
  TerminatedStatPath(const TerminatedStatPath&) = delete;
  TerminatedStatPath& operator=(const TerminatedStatPath&) = delete;
  TerminatedStatPath(TerminatedStatPath&&) = delete;
  TerminatedStatPath& operator=(TerminatedStatPath&&) = delete;

  std::string_view View() const {
    return size_ < short_.size() ? std::string_view(short_.data(), size_) : std::string_view(long_);
  }

 private:
  std::array<char, 512> short_;
  std::string long_;
  const std::size_t size_;
};

FileType TypeFromMode(mode_t mode) {
  if (S_ISREG(mode)) {
    return FileType::kRegular;
  }
  if (S_ISDIR(mode)) {
    return FileType::kDirectory;
  }
  if (S_ISLNK(mode)) {
    return FileType::kSymlink;
  }
  if (S_ISBLK(mode)) {
    return FileType::kBlockDevice;
  }
  if (S_ISCHR(mode)) {
    return FileType::kCharDevice;
  }
  if (S_ISFIFO(mode)) {
    return FileType::kFifo;
  }
  if (S_ISSOCK(mode)) {
    return FileType::kSocket;
  }
  return FileType::kUnknown;
}

FileType TypeFromDirent(unsigned char d_type) {
  switch (d_type) {
    case DT_BLK: return FileType::kBlockDevice;
    case DT_CHR: return FileType::kCharDevice;
    case DT_DIR: return FileType::kDirectory;
    case DT_FIFO: return FileType::kFifo;
    case DT_LNK: return FileType::kSymlink;
    case DT_REG: return FileType::kRegular;
    case DT_SOCK: return FileType::kSocket;
    default: return FileType::kUnknown;
  }
}

std::string JoinPath(std::string_view dir, std::string_view name) {
  if (dir.empty()) {
    return std::string(name);
  }
  if (dir.back() == '/') {
    return absl::StrCat(dir, name);
  }
  return absl::StrCat(dir, "/", name);
}

#if defined(__APPLE__)
// XFF_HOST_IO: optional read-only native directory/attribute adapter; failures reopen normal enumeration.
absl::StatusOr<DirectoryMetadata> ReadDarwinDirectory(std::string_view dir) {
  const std::string directory(dir);
  // NOLINTNEXTLINE(cppcoreguidelines-pro-type-vararg): POSIX open is the required read-only ABI.
  const int descriptor = ::open(directory.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  if (descriptor < 0) {
    return absl::ErrnoToStatus(errno, "open directory for bulk metadata");
  }
  const absl::Cleanup close = [&] { ::close(descriptor); };
  struct attrlist attributes{
      .bitmapcount = ATTR_BIT_MAP_COUNT,
      .reserved = 0,
      .commonattr = internal::kBulkCommonAttributes,
      .volattr = 0,
      .dirattr = 0,
      .fileattr = internal::kBulkFileAttributes,
      .forkattr = 0,
  };
  alignas(8) std::array<std::byte, 65'536> buffer;
  mbo::container::SegmentedVector<Entry, {.segment_size = 4'096, .segment_reservation = 0}> entries;
  mbo::container::SegmentedVector<MetadataObservation, {.segment_size = 512, .segment_reservation = 0}> observations;
  while (true) {
    const int count = ::getattrlistbulk(descriptor, &attributes, buffer.data(), buffer.size(), FSOPT_PACK_INVAL_ATTRS);
    if (count < 0) {
      return absl::ErrnoToStatus(errno, "read bulk directory metadata");
    }
    if (count == 0) {
      return DirectoryMetadata{
          .entries = std::vector<Entry>(std::from_range, std::views::as_rvalue(entries)),
          .observations = std::vector<MetadataObservation>(std::from_range, std::views::as_rvalue(observations)),
      };
    }
    std::size_t offset = 0;
    for (int index = 0; index < count; ++index) {
      MBO_ASSIGN_OR_RETURN(auto record, internal::DecodeDarwinBulkRecord(std::span(buffer).subspan(offset)));
      offset += record.bytes;
      if (record.name == "." || record.name == "..") {
        continue;
      }
      if (record.metadata) {
        // A sidecar is useful only after the first complete observation. Preserve preceding
        // positions when that happens; directories with none keep the ordinary stat path.
        while (observations.size() < entries.size()) {
          observations.push_back(MetadataObservation{.status = absl::UnavailableError("")});
        }
        observations.push_back(MetadataObservation{.value = *record.metadata});
      } else if (!observations.empty()) {
        observations.push_back(MetadataObservation{.status = absl::UnavailableError("")});
      }
      entries.push_back(Entry{.name = std::move(record.name), .type = record.type});
    }
  }
}
#endif

#if defined(__linux__) && defined(STATX_BTIME)
absl::Time StatxTime(const struct statx_timestamp& value) {
  return absl::FromUnixSeconds(value.tv_sec) + absl::Nanoseconds(value.tv_nsec);
}

Metadata MetadataFromStatx(const struct statx& st, std::optional<absl::Time> btime) {
  return {
      .type = TypeFromMode(st.stx_mode),
      .size = st.stx_size,
      .blocks = st.stx_blocks,
      .mode = st.stx_mode,
      .nlink = st.stx_nlink,
      .uid = st.stx_uid,
      .gid = st.stx_gid,
      .ino = st.stx_ino,
      .dev = static_cast<std::uint64_t>(makedev(st.stx_dev_major, st.stx_dev_minor)),
      .atime = StatxTime(st.stx_atime),
      .mtime = StatxTime(st.stx_mtime),
      .ctime = StatxTime(st.stx_ctime),
      .btime = btime,
  };
}
#endif

Metadata MetadataFromStat(const struct stat& st, std::optional<absl::Time> btime) {
  Metadata md;
  md.type = TypeFromMode(st.st_mode);
  md.size = static_cast<std::uint64_t>(st.st_size);
  md.blocks = static_cast<std::uint64_t>(st.st_blocks);  // 512-byte blocks, for -ls
  md.mode = static_cast<std::uint32_t>(st.st_mode);
  md.nlink = static_cast<std::uint64_t>(st.st_nlink);
  md.uid = static_cast<std::uint32_t>(st.st_uid);
  md.gid = static_cast<std::uint32_t>(st.st_gid);
  md.ino = static_cast<std::uint64_t>(st.st_ino);
  md.dev = static_cast<std::uint64_t>(st.st_dev);
#if defined(__APPLE__)
  md.atime = absl::TimeFromTimespec(st.st_atimespec);
  md.mtime = absl::TimeFromTimespec(st.st_mtimespec);
  md.ctime = absl::TimeFromTimespec(st.st_ctimespec);
#else
  md.atime = absl::TimeFromTimespec(st.st_atim);
  md.mtime = absl::TimeFromTimespec(st.st_mtim);
  md.ctime = absl::TimeFromTimespec(st.st_ctim);
#endif
  md.btime = btime;
  return md;
}

#if !defined(__APPLE__)
struct FsMagic {
  std::uint64_t magic;
  std::string_view name;
};

// A stable subset of the kernel's filesystem magic numbers mapped to the names
// GNU find reports (Linux `statfs` yields a number, not a name like BSD/macOS).
// These constants are kernel ABI (see `linux/magic.h`) and inlined so we do not
// depend on a given kernel header exposing every one. An unrecognised magic
// falls back to a hex string, so `-fstype` simply will not match a name we do
// not know -- which is the correct outcome rather than a wrong match.
constexpr auto kFsMagics = std::to_array<FsMagic>({
    {.magic = 0x0000'6969, .name = "nfs"},     {.magic = 0x0000'9660, .name = "iso9660"},
    {.magic = 0x0000'9FA0, .name = "proc"},    {.magic = 0x0000'4D44, .name = "msdos"},
    {.magic = 0x0000'1CD1, .name = "devpts"},  {.magic = 0x0000'EF53, .name = "ext2/ext3"},
    {.magic = 0x0027'E0EB, .name = "cgroup"},  {.magic = 0x0102'1994, .name = "tmpfs"},
    {.magic = 0x5846'5342, .name = "xfs"},     {.magic = 0x6265'6572, .name = "sysfs"},
    {.magic = 0x6367'7270, .name = "cgroup2"}, {.magic = 0x6462'6720, .name = "debugfs"},
    {.magic = 0x6573'7546, .name = "fuse"},    {.magic = 0x7371'7368, .name = "squashfs"},
    {.magic = 0x794C'7630, .name = "overlay"}, {.magic = 0x8584'58F6, .name = "ramfs"},
    {.magic = 0x9123'683E, .name = "btrfs"},   {.magic = 0xCAFE'4A11, .name = "bpf"},
    {.magic = 0xF2F5'2010, .name = "f2fs"},
});
#endif

}  // namespace

absl::StatusOr<std::vector<Entry>> LocalFs::ReadDir(std::string_view dir) const {
  return ReadDirectory(dir, true);
}

absl::StatusOr<std::vector<Entry>> LocalFs::ReadDirNames(std::string_view dir) const {
  return ReadDirectory(dir, false);
}

bool LocalFs::SupportsDirectoryMetadata(std::size_t stat_workers) const {
#if defined(__APPLE__)
  return stat_workers <= 1;
#else
  static_cast<void>(stat_workers);
  return false;
#endif
}

absl::StatusOr<DirectoryMetadata> LocalFs::ReadDirMetadata(std::string_view dir, MetadataFields /*fields*/) const {
#if defined(__APPLE__)
  // Any unavailable/malformed/failed bulk result is discarded in full. Reopen from the start;
  // mixing readdir with an already-consumed bulk directory handle is undefined.
  // Embedded NULs change the subsequent joined stat path's native meaning. Keep ordinary
  // enumeration/stat for those spellings instead of attaching observations for another path.
  if (!absl::StrContains(dir, '\0')) {
    auto observed = ReadDarwinDirectory(dir);
    if (observed.ok()) {
      return observed;
    }
  }
#endif
  MBO_ASSIGN_OR_RETURN(auto entries, ReadDirNames(dir));
  return DirectoryMetadata{.entries = std::move(entries)};
}

namespace {

#if defined(__linux__) && defined(__GLIBC__) && (__GLIBC__ > 2 || __GLIBC_MINOR__ >= 30)
// Both listing formats use this scratch space. Only the reader calls the
// appenders below, which copy each name without re-entering the filesystem.
// Allocate on first use and keep the 32 KiB off the worker stack.
auto& DirectoryReadBuffer() {
  static thread_local const auto kBuffer = std::make_unique<std::array<char, 32UZ * 1'024>>();
  return *kBuffer;
}
#endif

// Local directory readers supply a native, NUL-terminated child name.
// XFF_HOST_IO: read basic fields from the directory already used for enumeration.
absl::StatusOr<Metadata> StatChild(int descriptor, const std::string& name, std::string_view path) {
  // A short basename must not make an overlong traversal path succeed.
  if (path.size() >= PATH_MAX) {
    return LocalFs{}.StatFields(path, false, MetadataFields::kBasic);
  }
  struct stat st{};
  if (::fstatat(descriptor, name.c_str(), &st, AT_SYMLINK_NOFOLLOW) != 0) {
    const int error = errno;
    return absl::ErrnoToStatus(error, absl::StrCat("lstat('", path, "')"));
  }
#if defined(__APPLE__)
  return MetadataFromStat(st, absl::TimeFromTimespec(st.st_birthtimespec));
#else
  return MetadataFromStat(st, std::nullopt);
#endif
}

// The two listing formats share record validation and error handling. Each
// appender owns the name before the next read can overwrite the native buffer.
template<typename Append, typename Retain = std::nullopt_t>
// XFF_HOST_IO: read a native directory through a private, read-only descriptor.
absl::Status ForEachDirectoryName(std::string_view dir, const Append& append, const Retain& retain = std::nullopt) {
  const std::string dir_str(dir);
  const auto consume = [&](std::string_view name, unsigned char type) {
    if (name != "." && name != "..") {
      append(name, TypeFromDirent(type));
    }
  };
#if defined(__linux__) && defined(__GLIBC__) && (__GLIBC__ > 2 || __GLIBC_MINOR__ >= 30)
  // NOLINTNEXTLINE(cppcoreguidelines-pro-type-vararg): POSIX open is the required read-only ABI.
  const int descriptor = ::open(dir_str.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NONBLOCK);
  if (descriptor < 0) {
    return absl::ErrnoToStatus(errno, absl::StrCat("opendir('", dir, "')"));
  }
  absl::Cleanup close = [descriptor] { ::close(descriptor); };
  auto& buffer = DirectoryReadBuffer();
  for (;;) {
    const auto bytes = ::getdents64(descriptor, buffer.data(), buffer.size());
    if (bytes <= 0) {
      // glibc readdir treats an unlinked open directory as end of input.
      if (bytes < 0 && errno != ENOENT) {
        return absl::ErrnoToStatus(errno, absl::StrCat("readdir('", dir, "')"));
      }
      break;
    }
    std::string_view block(buffer.data(), static_cast<std::size_t>(bytes));
    while (!block.empty()) {
      constexpr std::size_t kName = offsetof(dirent64, d_name);
      if (block.size() <= kName) {
        return absl::DataLossError("truncated directory record");
      }
      decltype(dirent64::d_reclen) size;
      std::memcpy(&size, block.substr(offsetof(dirent64, d_reclen)).data(), sizeof(size));
      if (size <= kName || size > block.size()) {
        return absl::DataLossError("invalid directory record length");
      }
      const auto field = block.substr(kName, size - kName);
      const auto end = field.find('\0');
      if (end == std::string_view::npos) {
        return absl::DataLossError("unterminated directory name");
      }
      consume(field.substr(0, end), static_cast<unsigned char>(block[offsetof(dirent64, d_type)]));
      block.remove_prefix(size);
    }
  }
  if constexpr (std::is_same_v<Retain, std::nullopt_t>) {
    std::move(close).Invoke();
  } else {
    retain(descriptor, std::move(close));
  }
#else
  DIR* dirp = ::opendir(dir_str.c_str());
  if (dirp == nullptr) {
    return absl::ErrnoToStatus(errno, absl::StrCat("opendir('", dir, "')"));
  }

  absl::Cleanup close = [dirp] { ::closedir(dirp); };
  errno = 0;
  // Thread-safe here: each directory is opened and iterated by exactly one worker, so this DIR* is
  // never shared across threads. readdir is only unsafe for threads sharing a stream (readdir_r, the
  // per-stream alternative, is deprecated).
  // NOLINTNEXTLINE(concurrency-mt-unsafe)
  for (const struct dirent* de = ::readdir(dirp); de != nullptr; de = ::readdir(dirp)) {
    // d_name is a fixed C char[] field; the array-to-pointer decay is inherent to reading it.
    // NOLINTNEXTLINE(cppcoreguidelines-pro-bounds-array-to-pointer-decay,hicpp-no-array-decay)
    consume(de->d_name, de->d_type);
    errno = 0;
  }
  const int read_errno = errno;
  if (read_errno != 0) {
    return absl::ErrnoToStatus(read_errno, absl::StrCat("readdir('", dir, "')"));
  }
  if constexpr (std::is_same_v<Retain, std::nullopt_t>) {
    std::move(close).Invoke();
  } else {
    retain(dirfd(dirp), std::move(close));
  }
#endif
  return absl::OkStatus();
}

}  // namespace

absl::StatusOr<std::vector<Entry>> LocalFs::ReadDirectory(std::string_view dir, bool include_paths) {
  mbo::container::SegmentedVector<Entry, {.segment_size = 4'096, .segment_reservation = 0}> entries;
  MBO_RETURN_IF_ERROR(ForEachDirectoryName(dir, [&](std::string_view name, FileType type) {
    auto& entry = entries.emplace_back();
    if (include_paths) {
      entry.path = JoinPath(dir, name);
    }
    entry.name.assign(name);
    entry.type = type;
  }));
  return std::vector<Entry>(std::from_range, std::views::as_rvalue(entries));
}

absl::StatusOr<DirectoryNames> LocalFs::ReadCompactNames(std::string_view dir) const {
  DirectoryNames names;
  MBO_RETURN_IF_ERROR(ForEachDirectoryName(dir, [&](std::string_view name, FileType type) {
    auto& entry = names.emplace_back();
    entry.name.assign(name);
    entry.type = type;
  }));
  return names;
}

absl::StatusOr<LazyDirectory> LocalFs::ReadLazyDirectory(std::string_view dir) const {
  LazyDirectory listing;
  MBO_RETURN_IF_ERROR(ForEachDirectoryName(
      dir,
      [&](std::string_view name, FileType type) {
        auto& entry = listing.names.emplace_back();
        entry.name.assign(name);
        entry.type = type;
      },
      [&](int descriptor, auto close) {
        if (descriptor >= 0) {
          listing.stat = [descriptor, close = std::move(close)](const std::string& name, std::string_view path) {
            return StatChild(descriptor, name, path);
          };
        }
      }));
  return listing;
}

absl::StatusOr<Metadata> LocalFs::Stat(std::string_view path, bool follow_symlinks) const {
  return StatFields(path, follow_symlinks, MetadataFields::kBirthTime);
}

absl::StatusOr<Metadata> LocalFs::StatFields(std::string_view path, bool follow_symlinks, MetadataFields fields) const {
  const TerminatedStatPath terminated(path);
  const std::string_view path_str = terminated.View();
  std::optional<absl::Time> btime;
#if defined(__linux__) && defined(STATX_BTIME)
  if (fields == MetadataFields::kBirthTime) {
    // One lookup supplies ordinary fields and birth time. Zero-initialize for MSan,
    // whose interceptors do not yet mark the kernel-written statx fields initialized.
    struct statx extended{};
    const int flags = follow_symlinks ? 0 : AT_SYMLINK_NOFOLLOW;
    // XFF_HOST_IO: owned NUL-terminated stat path. NOLINTNEXTLINE(bugprone-suspicious-stringview-data-usage)
    if (::statx(AT_FDCWD, path_str.data(), flags, STATX_BASIC_STATS | STATX_BTIME, &extended) == 0) {
      if ((extended.stx_mask & STATX_BTIME) != 0U) {
        btime = StatxTime(extended.stx_btime);
      }
      if ((extended.stx_mask & STATX_BASIC_STATS) == STATX_BASIC_STATS) {
        return MetadataFromStatx(extended, btime);
      }
    }
  }
  // Older kernels, restricted syscalls and incomplete attribute sets retain the
  // portable stat fallback. Preserve any birth time already supplied above.
#else
  static_cast<void>(fields);
#endif
  struct stat st{};
  // XFF_HOST_IO: owned NUL-terminated stat path. NOLINTNEXTLINE(bugprone-suspicious-stringview-data-usage)
  const int rc = follow_symlinks ? ::stat(path_str.data(), &st) : ::lstat(path_str.data(), &st);
  if (rc != 0) {
    return absl::ErrnoToStatus(errno, absl::StrCat(follow_symlinks ? "stat('" : "lstat('", path, "')"));
  }
#if defined(__APPLE__)
  btime = absl::TimeFromTimespec(st.st_birthtimespec);
#endif
  return MetadataFromStat(st, btime);
}

absl::Status LocalFs::RemoveControlled(std::string_view path, const MutationPolicy& policy) const {
  return RemoveHostEntry(path, policy);
}

absl::StatusOr<std::unique_ptr<OutputFile>> LocalFs::OpenControlledOutput(
    std::string_view path,
    bool exclusive,
    const MutationPolicy& policy) const {
  return OpenHostOutput(path, exclusive, policy);
}

absl::Status LocalFs::Remove(std::string_view path) const {
  return RemoveHostEntry(path, {});
}

absl::StatusOr<std::unique_ptr<OutputFile>> LocalFs::OpenOutput(std::string_view path, bool exclusive) const {
  return OpenHostOutput(path, exclusive, {});
}

absl::Status LocalFs::WriteContent(std::string_view path, std::string_view content) const {
  MBO_ASSIGN_OR_RETURN(const auto output, OpenOutput(path, false));
  return output->Write(content);
}

bool LocalFs::Access(std::string_view path, AccessMode mode) const {
  const int flag = mode == AccessMode::kRead ? R_OK : (mode == AccessMode::kWrite ? W_OK : X_OK);
  // XFF_HOST_IO: LocalFs implements the VFS access probe at the POSIX boundary.
  return ::access(std::string(path).c_str(), flag) == 0;
}

absl::StatusOr<std::string> LocalFs::ReadLink(std::string_view path) const {
  const std::string path_str(path);
  std::string buffer(1'024, '\0');
  for (;;) {
    const ssize_t len = ::readlink(path_str.c_str(), buffer.data(), buffer.size());
    if (len < 0) {
      return absl::ErrnoToStatus(errno, absl::StrCat("readlink('", path, "')"));
    }
    if (static_cast<std::string::size_type>(len) < buffer.size()) {
      buffer.resize(static_cast<std::string::size_type>(len));
      return buffer;
    }
    buffer.resize(buffer.size() * 2);  // target may have been truncated; grow and retry
  }
}

absl::StatusOr<std::string> LocalFs::FsType(std::string_view path) const {
  const std::string path_str(path);
  struct statfs sfs{};
  if (::statfs(path_str.c_str(), &sfs) != 0) {
    return absl::ErrnoToStatus(errno, absl::StrCat("statfs('", path, "')"));
  }
#if defined(__APPLE__)
  // f_fstypename is a fixed C char[] field; the array-to-pointer decay is inherent to reading it.
  // NOLINTNEXTLINE(cppcoreguidelines-pro-bounds-array-to-pointer-decay,hicpp-no-array-decay)
  return std::string(sfs.f_fstypename);  // BSD/macOS report the type name directly
#else
  const std::uint64_t magic = static_cast<std::uint64_t>(sfs.f_type) & 0xFFFF'FFFFULL;
  for (const FsMagic& entry : kFsMagics) {
    if (entry.magic == magic) {
      return std::string(entry.name);
    }
  }
  return absl::StrCat("0x", absl::Hex(magic));  // unknown magic: a non-matching sentinel
#endif
}

std::optional<bool> LocalFs::UniformCaseSensitivity() const {
#if defined(_PC_CASE_SENSITIVE)
  return std::nullopt;
#else
  return kUniformCaseSensitive;
#endif
}

absl::StatusOr<bool> LocalFs::IsCaseSensitive(std::string_view path) const {
#if defined(_PC_CASE_SENSITIVE)
  // macOS / BSD expose the volume's case rule directly: pathconf returns 1 for a
  // case-sensitive volume and 0 for a case-folding one. A -1 return is either an
  // error (errno set) or an indeterminate answer (errno left at 0); both fall back
  // to the conservative case-sensitive default (error propagated; indeterminate
  // reported as case-sensitive), which is always find-faithful.
  const std::string path_str(path);
  errno = 0;
  const long rc = ::pathconf(path_str.c_str(), _PC_CASE_SENSITIVE);  // NOLINT(google-runtime-int)
  if (rc < 0) {
    if (errno != 0) {
      return absl::ErrnoToStatus(errno, absl::StrCat("pathconf(_PC_CASE_SENSITIVE, '", path, "')"));
    }
    return true;  // indeterminate -> conservative byte-exact
  }
  return rc != 0;
#else
  // Linux / glibc has no _PC_CASE_SENSITIVE. ext4 / xfs / btrfs are case-sensitive
  // by default; per-directory case folding (ext4 +F / statx STATX_ATTR_CASEFOLD) is
  // a future refinement. Report case-sensitive, which is also the safe default and
  // matches find's byte-exact matching.
  (void)path;
  return kUniformCaseSensitive;
#endif
}

absl::StatusOr<std::string> LocalFs::ReadContent(std::string_view path) const {
  const std::string path_str(path);
  // O_CLOEXEC so the fd is not leaked into -exec'd children; open() is variadic by declaration.
  // NOLINTNEXTLINE(cppcoreguidelines-pro-type-vararg,hicpp-vararg)
  const int fd = ::open(path_str.c_str(), O_RDONLY | O_CLOEXEC);
  if (fd < 0) {
    return absl::ErrnoToStatus(errno, absl::StrCat("open('", path, "')"));
  }
  std::string content;
  // read() initializes the returned byte range; unused capacity is never inspected.
  std::array<char, std::size_t{64} * 1'024> buffer;
  for (;;) {
    const ssize_t count = ::read(fd, buffer.data(), buffer.size());
    if (count < 0) {
      const int read_errno = errno;
      ::close(fd);
      return absl::ErrnoToStatus(read_errno, absl::StrCat("read('", path, "')"));
    }
    if (count == 0) {
      break;  // end of file
    }
    content.append(buffer.data(), static_cast<std::string::size_type>(count));
  }
  ::close(fd);
  return content;
}

absl::StatusOr<std::string> LocalFs::ReadContentRange(std::string_view path, std::uint64_t offset, std::size_t length)
    const {
  const std::string path_str(path);
  // O_CLOEXEC so the fd is not leaked into -exec'd children; open() is variadic by declaration.
  // NOLINTNEXTLINE(cppcoreguidelines-pro-type-vararg,hicpp-vararg)
  const int fd = ::open(path_str.c_str(), O_RDONLY | O_CLOEXEC);
  if (fd < 0) {
    return absl::ErrnoToStatus(errno, absl::StrCat("open('", path, "')"));
  }
  if (length == 0) {
    ::close(fd);
    return std::string();
  }
  if (offset > static_cast<std::uint64_t>(std::numeric_limits<off_t>::max())) {
    ::close(fd);
    return absl::OutOfRangeError(absl::StrCat("read offset is not representable for '", path, "': ", offset));
  }

  std::string content;
  int read_error = 0;
  // XFF_ABI_POINTER: std::string::resize_and_overwrite requires this writable buffer callback.
  content.resize_and_overwrite(length, [&](char* buffer, std::size_t) noexcept -> std::size_t {
    std::size_t total = 0;
    while (total < length) {
      const auto max_offset = static_cast<std::uint64_t>(std::numeric_limits<off_t>::max());
      // LCOV_EXCL_START: a host file cannot supply bytes past off_t's maximum offset.
      // Keep this defensive addition-overflow guard even though real pread cannot reach it.
      if (total > max_offset - offset) {
        break;
      }
      // LCOV_EXCL_STOP
      const std::size_t chunk = std::min(length - total, static_cast<std::size_t>(std::numeric_limits<ssize_t>::max()));
      const ssize_t count =
          ::pread(fd, std::span<char>(buffer, length).subspan(total).data(), chunk, static_cast<off_t>(offset + total));
      if (count < 0) {
        if (errno == EINTR) {  // LCOV_EXCL_BR_LINE: requires interrupting the individual pread syscall.
          continue;            // LCOV_EXCL_LINE
        }
        read_error = errno;
        break;
      }
      if (count == 0) {
        break;
      }
      total += static_cast<std::size_t>(count);
    }
    return total;  // Only initialized bytes become string content, including short reads and EOF.
  });
  ::close(fd);
  if (read_error != 0) {
    return absl::ErrnoToStatus(read_error, absl::StrCat("pread('", path, "')"));
  }
  return content;
}

}  // namespace xff::vfs
