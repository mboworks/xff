// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

#include "xff/matching/ordered_json/ordered_json.h"

#include <cstddef>
#include <memory>
#include <string>
#include <string_view>
#include <utility>

#include "absl/container/flat_hash_map.h"
#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/strings/str_cat.h"
#include "nlohmann/json.hpp"

namespace xff::vocabulary {

absl::StatusOr<std::unique_ptr<const Members>> ParseObject(std::string_view text, std::string_view key_kind) {
  // ordered_json scans all existing keys on insertion. Take completed members
  // out of the outer object as they arrive. Nested values stay intact. End
  // insertion into the deque keeps even short strings stable for the index.
  using Json = nlohmann::ordered_json;
  using Event = Json::parse_event_t;
  auto members = std::make_unique<Members>();
  absl::flat_hash_map<std::string_view, std::size_t> positions;
  std::size_t current = 0;
  const auto collect = [&](int depth, Event event, Json& value) {
    if (depth != 1) {
      return true;
    }
    if (event == Event::key) {
      const auto& key = value.get_ref<const std::string&>();
      if (const auto found = positions.find(key); found != positions.end()) {
        current = found->second;
      } else {
        current = members->size();
        const Member& member = members->emplace_back(Member{.name = key});
        positions.emplace(member.name, current);
      }
    } else if (
        !members->empty() && (event == Event::object_end || event == Event::array_end || event == Event::value)) {
      (*members)[current].value = std::move(value);
      return false;
    }
    return true;
  };
  const Json root = Json::parse(text, collect, false);
  if (root.is_discarded()) {
    return absl::InvalidArgumentError("invalid JSON");
  }
  if (!root.is_object()) {
    return absl::InvalidArgumentError(absl::StrCat("top level must be an object keyed by ", key_kind));
  }
  return members;
}

}  // namespace xff::vocabulary
