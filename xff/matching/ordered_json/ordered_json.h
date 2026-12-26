// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

#ifndef XFF_MATCHING_ORDERED_JSON_ORDERED_JSON_H_
#define XFF_MATCHING_ORDERED_JSON_ORDERED_JSON_H_

#include <deque>
#include <memory>
#include <string>
#include <string_view>

#include "absl/status/statusor.h"
#include "nlohmann/json.hpp"

namespace xff::vocabulary {

struct Member {
  std::string name;
  nlohmann::ordered_json value;
};

// Preserve input order for first/last conflict handling. Repeated keys retain
// their first position and take the last value, as in ordered_json. A vocabulary
// retains the result so its string views outlive the parser and input text.
using Members = std::deque<Member>;

absl::StatusOr<std::unique_ptr<const Members>> ParseObject(std::string_view text, std::string_view key_kind);

}  // namespace xff::vocabulary

#endif  // XFF_MATCHING_ORDERED_JSON_ORDERED_JSON_H_
