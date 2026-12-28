// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

#include "xff/vfs/filesystem.h"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <utility>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "mbo/status/status_macros.h"
#include "xff/vfs/mutations.h"

namespace xff::vfs {

absl::StatusOr<std::vector<Entry>> FileSystem::ReadDirNames(std::string_view dir) const {
  return ReadDir(dir);
}

absl::StatusOr<DirectoryNames> FileSystem::ReadCompactNames(std::string_view dir) const {
  if (!SupportsNameOnlyListings()) {
    return absl::UnimplementedError("filesystem requires complete entry paths");
  }
  MBO_ASSIGN_OR_RETURN(auto entries, ReadDirNames(dir));
  DirectoryNames names;
  names.reserve(entries.size());
  for (auto& entry : entries) {
    names.emplace_back(std::move(entry.name), entry.type, entry.source);
  }
  return names;
}

absl::StatusOr<LazyDirectory> FileSystem::ReadLazyDirectory(std::string_view dir) const {
  MBO_ASSIGN_OR_RETURN(auto names, ReadCompactNames(dir));
  return LazyDirectory{.names = std::move(names)};
}

absl::StatusOr<DirectoryMetadata> FileSystem::ReadDirMetadata(std::string_view, MetadataFields) const {
  return absl::UnimplementedError("filesystem does not support directory metadata observations");
}

absl::StatusOr<Metadata> FileSystem::StatFields(std::string_view path, bool follow_symlinks, MetadataFields /*fields*/)
    const {
  return Stat(path, follow_symlinks);
}

absl::Status FileSystem::RemoveControlled(std::string_view path, const MutationPolicy& policy) const {
  if (policy.directories) {
    return absl::PermissionDeniedError("filesystem does not support directory-scoped mutations");
  }
  MBO_ASSIGN_OR_RETURN(const auto metadata, Stat(path, false));
  MBO_RETURN_IF_ERROR(metadata.type == FileType::kDirectory ? policy.DeleteDirectory() : policy.Delete());
  return Remove(path);
}

absl::StatusOr<std::unique_ptr<OutputFile>> FileSystem::OpenControlledOutput(
    std::string_view path,
    bool exclusive,
    const MutationPolicy& policy) const {
  if (policy.directories) {
    return absl::PermissionDeniedError("filesystem does not support directory-scoped mutations");
  }
  MBO_RETURN_IF_ERROR(policy.Write());
  return OpenOutput(path, exclusive || policy.block_overwrite);
}

absl::StatusOr<std::unique_ptr<OutputFile>> FileSystem::OpenOutput(std::string_view, bool) const {
  return absl::UnimplementedError("filesystem does not support output handles");
}

absl::StatusOr<std::string> FileSystem::ReadContentRange(
    std::string_view path,
    std::uint64_t offset,
    std::size_t length) const {
  MBO_ASSIGN_OR_RETURN(const std::string content, ReadContent(path));
  if (offset >= content.size() || length == 0) {
    return std::string();
  }
  const auto begin = static_cast<std::size_t>(offset);
  return content.substr(begin, std::min(length, content.size() - begin));
}

absl::Status FileSystem::WriteContent(std::string_view /*path*/, std::string_view /*content*/) const {
  return absl::UnimplementedError("filesystem backend does not support writing");
}

absl::StatusOr<SharedReadSource> FileSystem::ContentSource(std::string_view path) const {
  MBO_ASSIGN_OR_RETURN(std::string bytes, ReadContent(path));
  return MemoryReadSource(std::move(bytes));
}

}  // namespace xff::vfs
