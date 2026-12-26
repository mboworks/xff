// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

#include "xff/matching/mime/mime.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "absl/log/check.h"
#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/strings/ascii.h"
#include "absl/strings/match.h"
#include "absl/strings/str_cat.h"
#include "absl/synchronization/mutex.h"
#include "mbo/status/status_macros.h"
#include "mbo/types/optional_ref.h"
#include "nlohmann/json.hpp"
#include "xff/matching/mime/database.h"
#include "xff/matching/ordered_json/ordered_json.h"
#include "xff/vfs/local_fs.h"

namespace xff::mime {

struct TypeIndex {
  // An empty user vocabulary can legitimately have no extension claims.
  // Keep its identity separate from the read-only core table.
  enum class Source { kMerged, kCore, kCompiled };
  Source source = Source::kMerged;
  std::map<std::string, std::string, std::less<>> extensions;
  CompiledDatabase compiled;
};

namespace {

// --mime-conflicts=first|last observes the order of media types in a file.
// Nested fields keep the same JSON representation as before.
using Json = nlohmann::ordered_json;

constexpr std::string_view kFallback = "application/octet-stream";
constexpr auto kStringFields = std::to_array<std::string_view>({"description", "source", "charset"});

struct Vocabulary {
  struct Record {
    std::string_view description;
    std::string_view source;
    std::string_view charset;
    std::optional<bool> compressible;
    std::vector<std::string_view> aliases;
    std::vector<std::string_view> extensions;
  };

  std::map<std::string, Record, std::less<>> types;
  TypeIndex index;
  std::vector<TypeInfo> views;
  std::vector<std::unique_ptr<const vocabulary::Members>> layers;
};

struct State {
  // Only selection and publication require the mutex. A prepared predicate
  // keeps a reference to one immutable index for its entire execution.
  absl::Mutex mutex;
  std::optional<TypeIndex> direct ABSL_GUARDED_BY(mutex);
  mbo::types::OptionalRef<const TypeIndex> selected ABSL_GUARDED_BY(mutex);
  std::vector<std::unique_ptr<const Vocabulary>> snapshots ABSL_GUARDED_BY(mutex);
  mbo::types::OptionalRef<const Vocabulary> active ABSL_GUARDED_BY(mutex);
  mbo::types::OptionalRef<const Vocabulary> default_vocabulary ABSL_GUARDED_BY(mutex);
  std::size_t default_database_count ABSL_GUARDED_BY(mutex) = 0;
};

State& GlobalState() {
  static State state;
  return state;
}

std::string Lower(std::string_view value) {
  return absl::AsciiStrToLower(value);
}

constexpr auto kEntries = std::to_array<std::pair<std::string_view, std::string_view>>({
    {"7z", "application/x-7z-compressed"},
    {"avi", "video/x-msvideo"},
    {"bmp", "image/bmp"},
    {"bz2", "application/x-bzip2"},
    {"css", "text/css"},
    {"csv", "text/csv"},
    {"flac", "audio/flac"},
    {"gif", "image/gif"},
    {"gz", "application/gzip"},
    {"htm", "text/html"},
    {"html", "text/html"},
    {"ico", "image/vnd.microsoft.icon"},
    {"jpeg", "image/jpeg"},
    {"jpg", "image/jpeg"},
    {"js", "text/javascript"},
    {"json", "application/json"},
    {"md", "text/markdown"},
    {"mkv", "video/x-matroska"},
    {"mov", "video/quicktime"},
    {"mp3", "audio/mpeg"},
    {"mp4", "video/mp4"},
    {"ogg", "audio/ogg"},
    {"otf", "font/otf"},
    {"pdf", "application/pdf"},
    {"png", "image/png"},
    {"rar", "application/vnd.rar"},
    {"svg", "image/svg+xml"},
    {"tar", "application/x-tar"},
    {"tif", "image/tiff"},
    {"tiff", "image/tiff"},
    {"toml", "application/toml"},
    {"ttf", "font/ttf"},
    {"txt", "text/plain"},
    {"wasm", "application/wasm"},
    {"wav", "audio/wav"},
    {"webm", "video/webm"},
    {"webp", "image/webp"},
    {"woff", "font/woff"},
    {"woff2", "font/woff2"},
    {"xml", "application/xml"},
    {"xz", "application/x-xz"},
    {"yaml", "application/yaml"},
    {"yml", "application/yaml"},
    {"zip", "application/zip"},
});

Vocabulary CoreVocabulary() {
  Vocabulary vocabulary;
  for (const auto& [extension, type] : kEntries) {
    vocabulary.types.try_emplace(std::string(type));
    vocabulary.index.extensions.emplace(extension, type);
  }
  vocabulary.types[std::string(kFallback)];
  return vocabulary;
}

absl::Status JsonError(std::string_view layer, std::string_view message) {
  return absl::InvalidArgumentError(absl::StrCat("MIME vocabulary '", layer, "': ", message));
}

absl::StatusOr<std::vector<std::string_view>> StringList(
    const Json& object,
    std::string_view field,
    std::string_view layer,
    std::string_view type) {
  const auto found = object.find(field);
  if (found == object.end()) {
    return std::vector<std::string_view>{};
  }
  if (!found->is_array()) {
    return JsonError(layer, absl::StrCat(type, ".", field, " must be an array of strings"));
  }
  std::vector<std::string_view> result;
  for (const Json& value : *found) {
    if (!value.is_string()) {
      return JsonError(layer, absl::StrCat(type, ".", field, " must contain only strings"));
    }
    result.push_back(value.get_ref<const std::string&>());
  }
  return result;
}

absl::Status ApplyStringFields(
    Vocabulary::Record& info,
    const Json& value,
    std::string_view layer,
    std::string_view type) {
  for (const std::string_view field : kStringFields) {
    const auto found = value.find(field);
    if (found == value.end()) {
      continue;
    }
    if (!found->is_string()) {
      return JsonError(layer, absl::StrCat(type, ".", field, " must be a string"));
    }
    const std::string_view field_value = found->get_ref<const std::string&>();
    if (field == "description") {
      info.description = field_value;
    } else if (field == "source") {
      info.source = field_value;
    } else {
      info.charset = field_value;
    }
  }
  return absl::OkStatus();
}

absl::Status ApplyOptionalFields(
    Vocabulary::Record& info,
    const Json& value,
    std::string_view layer,
    std::string_view type) {
  if (const auto found = value.find("compressible"); found != value.end()) {
    if (!found->is_boolean()) {
      return JsonError(layer, absl::StrCat(type, ".compressible must be boolean"));
    }
    info.compressible = found->get<bool>();
  }
  if (value.contains("aliases")) {
    MBO_ASSIGN_OR_RETURN(info.aliases, StringList(value, "aliases", layer, type));
  }
  return absl::OkStatus();
}

class LayerProcessor {
 public:
  LayerProcessor(Vocabulary& vocabulary, std::string_view layer, ConflictPolicy conflicts)
      : vocabulary_(vocabulary), layer_(layer), conflicts_(conflicts) {}

  absl::Status Apply(const Database& database) {
    const auto& compiled = database.compiled;
    if (compiled.types.empty()) {
      return Apply(database.json);
    }
    // The generator has normalized the strings and resolved conflicting claims.
    // Merge them with preceding layers just like a user-supplied JSON layer.
    for (const auto& entry : compiled.types) {
      const std::string_view type = compiled.Text(entry.name);
      Vocabulary::Record record;
      if (const auto found = vocabulary_.types.find(type); found != vocabulary_.types.end()) {
        record = found->second;
      }
      if (entry.source != 0) {
        record.source = compiled.Text(entry.source);
      }
      if (entry.charset != 0) {
        record.charset = compiled.Text(entry.charset);
      }
      if (entry.compressible.has_value()) {
        record.compressible = entry.compressible;
      }
      if (entry.replaces_extensions) {
        replaced_types_.emplace_hint(replaced_types_.end(), type);
      }
      types_.emplace_hint(types_.end(), type, std::move(record));
    }
    for (const auto& extension : compiled.extensions) {
      const auto& entry = compiled.types[extension.type_index];
      claims_.emplace_hint(claims_.end(), compiled.Text(extension.suffix), compiled.Text(entry.name));
    }
    Commit();
    return absl::OkStatus();
  }

  absl::Status Apply(std::string_view text) {
    auto parsed = vocabulary::ParseObject(text, "media type");
    if (!parsed.ok()) {
      return JsonError(layer_, parsed.status().message());
    }
    root_ = *std::move(parsed);
    for (const auto& [name, value] : *root_) {
      MBO_RETURN_IF_ERROR(ApplyEntry(name, value));
    }
    Commit();
    return absl::OkStatus();
  }

 private:
  absl::StatusOr<std::vector<std::string_view>> Extensions(const Json& value, std::string_view type) {
    MBO_ASSIGN_OR_RETURN(auto extensions, StringList(value, "extensions", layer_, type));
    for (std::string_view& extension : extensions) {
      std::string normalized = Lower(extension);
      if (normalized.starts_with('.')) {
        normalized.erase(0, 1);
      }
      if (normalized.empty() || absl::StrContains(normalized, '/')) {
        return JsonError(layer_, absl::StrCat(type, " has invalid extension '", normalized, "'"));
      }
      if (normalized != extension) {
        normalized_.push_back(std::make_unique<const std::string>(std::move(normalized)));
        extension = *normalized_.back();
      }
    }
    return extensions;
  }

  absl::Status AddClaims(absl::Span<const std::string_view> extensions, std::string_view type) {
    for (const std::string_view extension : extensions) {
      const auto [claim, inserted] = claims_.emplace(extension, type);
      if (inserted || claim->second == type) {
        continue;
      }
      if (conflicts_ == ConflictPolicy::kError) {
        return JsonError(
            layer_, absl::StrCat("extension '", extension, "' is claimed by ", claim->second, " and ", type));
      }
      if (conflicts_ == ConflictPolicy::kLast) {
        claim->second = type;
      }
    }
    return absl::OkStatus();
  }

  absl::Status ApplyEntry(std::string_view raw_type, const Json& value) {
    const std::string type = Lower(raw_type);
    if (!absl::StrContains(type, '/') || !value.is_object()) {
      return JsonError(layer_, absl::StrCat("invalid media-type entry: ", raw_type));
    }
    Vocabulary::Record info;
    if (const auto found = vocabulary_.types.find(type); found != vocabulary_.types.end()) {
      info = found->second;
    }
    MBO_RETURN_IF_ERROR(ApplyStringFields(info, value, layer_, type));
    MBO_RETURN_IF_ERROR(ApplyOptionalFields(info, value, layer_, type));
    if (value.contains("extensions")) {
      MBO_ASSIGN_OR_RETURN(const auto extensions, Extensions(value, type));
      replaced_types_.insert(type);
      MBO_RETURN_IF_ERROR(AddClaims(extensions, type));
    }
    types_[type] = std::move(info);
    return absl::OkStatus();
  }

  void Commit() {
    if (!replaced_types_.empty()) {
      std::erase_if(
          vocabulary_.index.extensions, [&](const auto& claim) { return replaced_types_.contains(claim.second); });
    }
    for (auto& [type, info] : types_) {
      vocabulary_.types[type] = std::move(info);
    }
    vocabulary_.index.extensions.merge(claims_);
    // Only collisions with earlier layers remain after transferring the new keys.
    for (auto& [extension, type] : claims_) {
      vocabulary_.index.extensions.at(extension) = std::move(type);
    }
    if (root_) {
      vocabulary_.layers.push_back(std::move(root_));
    }
  }

  Vocabulary& vocabulary_;
  std::string_view layer_;
  ConflictPolicy conflicts_;
  std::map<std::string, std::string, std::less<>> claims_;
  std::map<std::string, Vocabulary::Record, std::less<>> types_;
  std::set<std::string, std::less<>> replaced_types_;
  std::unique_ptr<const vocabulary::Members> root_;
  std::vector<std::unique_ptr<const std::string>> normalized_;
};

absl::StatusOr<std::string> ReadFile(const std::string& path) {
  const vfs::LocalFs fs;
  const absl::StatusOr<std::string> content = fs.ReadContent(path);
  if (!content.ok()) {
    return absl::NotFoundError(absl::StrCat("cannot read MIME vocabulary: ", path));
  }
  return *content;
}

TypeInfo View(std::string_view type, const Vocabulary::Record& record) {
  return {
      .type = type,
      .description = record.description,
      .source = record.source,
      .charset = record.charset,
      .compressible = record.compressible,
      .aliases = record.aliases,
      .extensions = record.extensions,
  };
}

// MIME suffixes follow POSIX filename semantics. A leading or final dot
// alone has no useful extension. A slash ends any suffix in a parent path.
std::string_view Extension(std::string_view name) {
  const auto dot = name.find_last_of("./");
  if (dot == std::string_view::npos || dot == 0 || name[dot] != '.' || name[dot - 1] == '/') {
    return {};
  }
  return name.substr(dot + 1);
}

TypeInfo Lookup(const Vocabulary& vocabulary, std::string_view name) {
  const auto extension = Extension(name);
  if (!extension.empty()) {
    const auto found = vocabulary.index.extensions.find(Lower(extension));
    if (found != vocabulary.index.extensions.end()) {
      return View(found->second, vocabulary.types.at(found->second));
    }
  }
  return View(kFallback, vocabulary.types.at(std::string(kFallback)));
}

void Finalize(Vocabulary& vocabulary) {
  // Derive metadata only from the surviving claims. Earlier layers can lose
  // a suffix, and a later removal would invalidate a view of its erased key.
  for (const auto& [extension, type] : vocabulary.index.extensions) {
    vocabulary.types.at(type).extensions.push_back(extension);
  }
  vocabulary.views.reserve(vocabulary.types.size());
  for (const auto& [type, record] : vocabulary.types) {
    vocabulary.views.push_back(View(type, record));
  }
}

std::string_view FindType(const CompiledDatabase& table, std::string_view suffix) {
  using Claim = CompiledDatabase::Extension;
  decltype(Claim::prefix) prefix{};
  const auto part = suffix.substr(0, prefix.size());
  std::ranges::transform(part, prefix.begin(), [](char byte) { return absl::ascii_tolower(byte); });
  auto it = std::ranges::lower_bound(table.extensions, prefix, {}, &Claim::prefix);
  for (; it != table.extensions.end() && it->prefix == prefix; ++it) {
    if (absl::EqualsIgnoreCase(table.Text(it->suffix), suffix)) {
      return table.Text(table.types[it->type_index].name);
    }
  }
  return {};
}

bool CoversCore(const CompiledDatabase& table) {
  return std::ranges::all_of(kEntries, [&](const auto& item) { return !FindType(table, item.first).empty(); });
}

void EnsureConfigured(State& state) ABSL_EXCLUSIVE_LOCKS_REQUIRED(state.mutex) {
  if (state.active.has_value()) {
    return;
  }
  const auto databases = Databases();
  if (state.default_vocabulary && state.default_database_count == databases.size()) {
    state.active.set_ref(*state.default_vocabulary);
    return;
  }
  auto vocabulary = std::make_unique<Vocabulary>(CoreVocabulary());
  for (const Database& database : databases) {
    CHECK_OK(LayerProcessor(*vocabulary, database.name, ConflictPolicy::kLast).Apply(database));
  }
  Finalize(*vocabulary);
  state.snapshots.push_back(std::move(vocabulary));
  state.default_vocabulary.set_ref(*state.snapshots.back());
  state.default_database_count = databases.size();
  state.active.set_ref(*state.default_vocabulary);
}

const TypeIndex& SelectIndex(State& state) ABSL_EXCLUSIVE_LOCKS_REQUIRED(state.mutex) {
  if (state.active) {
    return state.active->index;
  }
  const auto databases = Databases();
  if (databases.empty()) {
    static const TypeIndex kCore{.source = TypeIndex::Source::kCore};
    return kCore;
  }
  // A complete single layer already contains the final answer for every
  // core extension. A partial or layered registry needs the normal merge.
  if (databases.size() == 1) {
    // The registry only grows. The first layer and its index are never replaced.
    if (state.direct) {
      return *state.direct;
    }
    const CompiledDatabase& table = databases.front().compiled;
    if (CoversCore(table)) {
      return state.direct.emplace(TypeIndex{.source = TypeIndex::Source::kCompiled, .compiled = table});
    }
  }
  EnsureConfigured(state);
  return state.active->index;
}

}  // namespace

std::string_view TypeInfo::Category() const {
  return type.substr(0, type.find('/'));
}

absl::Status Configure(absl::Span<const std::string> files, ConflictPolicy conflicts) {
  if (files.empty()) {
    State& state = GlobalState();
    const absl::MutexLock lock(state.mutex);
    // Default type lookups need no metadata catalog. Leave both selections
    // lazy. Explicit files below still have to be validated before walking.
    state.selected.reset();
    state.active.reset();
    return absl::OkStatus();
  }
  Vocabulary vocabulary = CoreVocabulary();
  for (const Database& database : Databases()) {
    MBO_RETURN_IF_ERROR(LayerProcessor(vocabulary, database.name, ConflictPolicy::kLast).Apply(database));
  }
  for (const std::string& file : files) {
    MBO_ASSIGN_OR_RETURN(const std::string text, ReadFile(file));
    MBO_RETURN_IF_ERROR(LayerProcessor(vocabulary, file, conflicts).Apply(text));
  }
  Finalize(vocabulary);
  State& state = GlobalState();
  const absl::MutexLock lock(state.mutex);
  auto snapshot = std::make_unique<const Vocabulary>(std::move(vocabulary));
  state.snapshots.push_back(std::move(snapshot));
  state.active.set_ref(*state.snapshots.back());
  state.selected.set_ref(state.active->index);
  return absl::OkStatus();
}

TypeInfo InfoForName(std::string_view name) {
  State& state = GlobalState();
  const absl::MutexLock lock(state.mutex);
  EnsureConfigured(state);
  return Lookup(*state.active, name);
}

std::string_view TypeForName(std::string_view name) {
  return ActiveTypes().TypeForName(name);
}

TypeSnapshot ActiveTypes() {
  State& state = GlobalState();
  const absl::MutexLock lock(state.mutex);
  if (!state.selected) {
    state.selected.set_ref(SelectIndex(state));
  }
  return TypeSnapshot(*state.selected);
}

std::string_view TypeSnapshot::TypeForName(std::string_view name) const {
  const auto extension = Extension(name);
  if (extension.empty()) {
    return kFallback;
  }
  const auto& index = index_.get();
  if (index.source == TypeIndex::Source::kCompiled) {
    const auto type = FindType(index.compiled, extension);
    return type.empty() ? kFallback : type;
  }
  const std::string suffix = Lower(extension);
  if (index.source == TypeIndex::Source::kMerged) {
    const auto found = index.extensions.find(suffix);
    return found == index.extensions.end() ? kFallback : std::string_view(found->second);
  }
  static_assert(std::ranges::is_sorted(kEntries));
  constexpr std::span kCore(kEntries);
  const auto it = std::ranges::lower_bound(kCore, suffix, {}, [](const auto& item) { return item.first; });
  return it == kCore.end() || it->first != suffix ? kFallback : it->second;
}

absl::Span<const TypeInfo> Types() {
  State& state = GlobalState();
  const absl::MutexLock lock(state.mutex);
  EnsureConfigured(state);
  return state.active->views;
}

}  // namespace xff::mime
