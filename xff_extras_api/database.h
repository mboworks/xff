// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

#ifndef XFF_MATCHING_MIME_DATABASE_H_
#define XFF_MATCHING_MIME_DATABASE_H_

#include <array>
#include <cstdint>
#include <optional>
#include <span>
#include <string_view>
#include <vector>

namespace xff::mime {

// The optional built-in layer uses offsets into immutable static storage.
// This keeps the tables free of pointer relocations and startup constructors.
// The generator guarantees NUL-terminated ASCII strings, valid offsets and
// type indices, and unique, lowercase extensions sorted in byte order.
struct CompiledDatabase {
  struct Type {
    std::uint32_t name;
    std::uint32_t source;
    std::uint32_t charset;
    std::optional<bool> compressible;
    bool replaces_extensions;
  };

  struct Extension {
    // The leading bytes preserve bytewise order. Equal prefixes require an
    // exact suffix comparison, including any bytes past this small key.
    std::array<char, 4> prefix;
    std::uint32_t suffix;
    std::uint32_t type_index;
  };

  std::string_view strings;
  std::span<const Type> types;
  std::span<const Extension> extensions;

  std::string_view Text(std::uint32_t offset) const {
    const std::string_view tail = strings.substr(offset);
    return tail.substr(0, tail.find('\0'));
  }
};

struct Database {
  std::string_view name;
  std::string_view json;
  CompiledDatabase compiled;
};

void RegisterDatabase(Database database);

struct DatabaseRegistrar {
  explicit DatabaseRegistrar(Database database) { RegisterDatabase(database); }
};

std::vector<Database> Databases();

}  // namespace xff::mime

#endif  // XFF_MATCHING_MIME_DATABASE_H_
