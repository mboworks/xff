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

#ifndef XFF_CLI_BUFFERED_LISTING_OUTPUT_H_
#define XFF_CLI_BUFFERED_LISTING_OUTPUT_H_

#include <cstddef>
#include <ostream>
#include <streambuf>
#include <string_view>
#include <utility>

#include "absl/container/fixed_array.h"

namespace xff::cli {

// Batch non-interactive listing records before the existing stdout buffer. In particular,
// retain ostream flush semantics: stderr's tie flushes these bytes before diagnostics.
// Terminal-taking expressions and pagers keep their direct output behavior.
class BufferedListingOutput final : public std::streambuf {
 public:
  static constexpr std::size_t kCapacity = 4'096;
  enum class Batch : std::size_t { kStandard = kCapacity, kLarge = 65'536 };

  // Larger batches cut pipe handoffs on a serial walk and at high fan-out.
  // With a small reader pool the coordinator needs to resume sooner to feed it.
  // See the worker-count sweep in docs/benchmarks/serial-listing-output-20261223.md.
  static constexpr Batch BatchForJobs(std::size_t jobs) {
    return jobs == 1 || jobs >= 8 ? Batch::kLarge : Batch::kStandard;
  }

  explicit BufferedListingOutput(std::ostream& output, Batch batch = Batch::kStandard)
      : output_(output), original_(*output.rdbuf()), buffer_(std::to_underlying(batch)) {
    setp(buffer_.begin(), buffer_.end());
    output_.rdbuf(this);
  }

  ~BufferedListingOutput() override {
    // Admission requires the ordinary non-throwing stream policy. Restore any failed
    // state after rdbuf(), which otherwise clears it while restoring the original buffer.
    output_.flush();
    const auto state = output_.rdstate();
    output_.rdbuf(&original_);
    output_.clear(state);
  }

  BufferedListingOutput(const BufferedListingOutput&) = delete;
  BufferedListingOutput& operator=(const BufferedListingOutput&) = delete;
  BufferedListingOutput(BufferedListingOutput&&) = delete;
  BufferedListingOutput& operator=(BufferedListingOutput&&) = delete;

  // The CLI installs this buffer only on an untied, non-throwing stream
  // without unitbuf. Keep it installed so tied diagnostics still flush it.
  void WriteRecord(std::string_view record) {
    if (output_.good()
        && xsputn(record.data(), static_cast<std::streamsize>(record.size()))
               != static_cast<std::streamsize>(record.size())) {
      output_.setstate(std::ios_base::badbit);
    }
  }

 protected:
  int sync() override { return FlushBuffer() ? original_.pubsync() : -1; }

  int_type overflow(int_type value) override {
    if (!FlushBuffer()) {
      return traits_type::eof();
    }
    if (!traits_type::eq_int_type(value, traits_type::eof())) {
      *pptr() = traits_type::to_char_type(value);
      pbump(1);
    }
    return traits_type::not_eof(value);
  }

  // XFF_ABI_POINTER: std::streambuf requires this borrowed character-buffer override.
  std::streamsize xsputn(const char* data, std::streamsize count) override {
    if (count <= 0) {
      return 0;
    }
    // Keep individual large records on the direct path even in a larger batch.
    if (std::cmp_greater_equal(count, kCapacity)) {
      return FlushBuffer() ? original_.sputn(data, count) : 0;
    }
    if (count > epptr() - pptr() && !FlushBuffer()) {
      return 0;
    }
    traits_type::copy(pptr(), data, static_cast<std::size_t>(count));
    pbump(static_cast<int>(count));
    return count;
  }

 private:
  bool FlushBuffer() {
    const auto count = static_cast<std::streamsize>(pptr() - pbase());
    setp(pbase(), epptr());
    return count == 0 || original_.sputn(pbase(), count) == count;
  }

  std::ostream& output_;
  std::streambuf& original_;
  // Allocate only the selected batch on the heap. Unused bytes stay untouched.
  absl::FixedArray<char, 0> buffer_;
};

}  // namespace xff::cli

#endif  // XFF_CLI_BUFFERED_LISTING_OUTPUT_H_
