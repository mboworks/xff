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

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <numeric>
#include <optional>
#include <ranges>
#include <set>
#include <span>
#include <string>
#include <string_view>
#include <thread>
#include <type_traits>
#include <utility>
#include <vector>

#include "absl/algorithm/container.h"
#include "absl/base/thread_annotations.h"
#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/synchronization/mutex.h"
#include "absl/types/span.h"
#include "mbo/container/segmented_vector.h"
#include "mbo/status/status_macros.h"
#include "mbo/types/optional_ref.h"
#include "xff/vfs/entry.h"
#include "xff/vfs/filesystem.h"

namespace xff::engine {
namespace {

// Final path component, tolerating a single trailing '/' (but not a lone "/").
std::string_view Basename(std::string_view path) {
  if (path.size() > 1 && path.back() == '/') {
    path.remove_suffix(1);
  }
  const std::string_view::size_type slash = path.rfind('/');
  return slash == std::string_view::npos ? path : path.substr(slash + 1);
}

// Complete observations live beside a listing instead of inside every sortable child.
using CompleteMetadata = vfs::MetadataObservation;

struct LazyMetadataPool {
  mbo::container::SegmentedVector<CompleteMetadata, {.segment_size = 64, .segment_reservation = 0}> entries;
  vfs::ChildStat stat;
};

struct Stated {
  ~Stated() = default;

  Stated(std::string path, std::string name, vfs::FileType type, vfs::Source source)
      : path(std::move(path)), name(std::move(name)), type(type), source(source), ok(true) {}

  Stated(std::string path, std::string name, CompleteMetadata& metadata)
      : path(std::move(path)), name(std::move(name)), ok(metadata.status.ok()), complete(metadata) {}

  Stated(const Stated&) = default;
  Stated(Stated&&) noexcept = default;
  Stated& operator=(const Stated&) = delete;

  Stated& operator=(Stated&& other) noexcept {
    if (this != &other) {
      path = std::move(other.path);
      name = std::move(other.name);
      type = other.type;
      source = other.source;
      ok = other.ok;
      complete.reset();
      if (other.complete) {
        complete.set_ref(*other.complete);
      }
    }
    return *this;
  }

  std::string path;
  // Preserve the listing's own component, including archive separator semantics.
  std::string name;
  vfs::FileType type = vfs::FileType::kUnknown;
  vfs::Source source = vfs::Source::kLocalFs;
  bool ok = false;
  mutable mbo::types::OptionalRef<CompleteMetadata> complete;

  vfs::FileType Type() const { return complete ? complete->value.type : type; }

  vfs::Source Origin() const { return complete ? complete->value.source : source; }

  std::uint64_t Device() const { return complete ? complete->value.dev : 0; }

  std::uint64_t Inode() const { return complete ? complete->value.ino : 0; }
};

struct ChildBatch {
  ChildBatch() = default;
  ~ChildBatch() = default;
  ChildBatch(const ChildBatch&) = delete;
  ChildBatch& operator=(const ChildBatch&) = delete;
  ChildBatch(ChildBatch&&) noexcept = default;
  ChildBatch& operator=(ChildBatch&&) noexcept = default;

  std::vector<Stated> entries;
  vfs::DirectoryNames names;
  std::vector<CompleteMetadata> eager;
  std::vector<std::vector<CompleteMetadata>> chunks;
  mutable LazyMetadataPool lazy;

  // Moving vector owners preserves the complete-record addresses stored by children.
  void Append(ChildBatch other) {
    entries.append_range(other.entries | std::views::as_rvalue);
    if (eager.empty()) {
      eager = std::move(other.eager);
    } else if (!other.eager.empty()) {
      chunks.push_back(std::move(other.eager));
    }
    chunks.append_range(other.chunks | std::views::as_rvalue);
  }
};

using Listing = absl::StatusOr<ChildBatch>;

// One coordinator owns each completed listing. Its callback observation stays stable
// during lazy reads. Only a change of file type can affect how traversal continues.
struct VisitMetadata {
  const Stated& stated;
  LazyMetadataPool& pool;
  const vfs::FileSystem& fs;
  std::string_view path;
  bool follow;
  vfs::MetadataFields fields;
  std::optional<vfs::Metadata> hint;
  bool loaded = false;

  static std::optional<vfs::Metadata> InitialHint(const Stated& stated) {
    if (stated.complete) {
      return std::nullopt;
    }
    return vfs::Metadata{.type = stated.Type(), .source = stated.Origin()};
  }

  const vfs::Metadata& Value() const { return hint ? *hint : stated.complete->value; }

  absl::Status Load() {
    if (loaded) {
      return absl::OkStatus();
    }
    if (!stated.complete && hint) {
      auto metadata = pool.stat ? pool.stat(stated.name, path) : fs.StatFields(path, follow, fields);
      if (metadata.ok()) {
        *hint = *metadata;
        if (hint->type == stated.type) {
          // The visit already owns this observation. No subsequent descent
          // depends on it because directories always start with eager metadata.
          loaded = true;
          return absl::OkStatus();
        }
      }
      // A race may have turned a file into a directory. Preserve the changed
      // observation through descent and cache any lookup failure as before.
      auto& cached = pool.entries.emplace_back(CompleteMetadata{.value = *hint, .status = metadata.status()});
      stated.complete.set_ref(cached);
    }
    return stated.complete->status;
  }
};

// Reuses only directory-local scratch. The caller's directory and entry survive each lookup.
class StatPath final {
 public:
  StatPath(std::string_view directory, bool names_only) : directory_(directory), names_only_(names_only) {}

  std::string_view For(const vfs::Entry& entry) {
    return names_only_ ? ForName(entry.name) : std::string_view(entry.path);
  }

  std::string_view ForName(std::string_view name) {
    if (prefix_size_ == std::string::npos) {
      scratch_.assign(directory_);
      if (!scratch_.empty() && scratch_.back() != '/') {
        scratch_.push_back('/');
      }
      prefix_size_ = scratch_.size();
    }
    scratch_.resize(prefix_size_);
    scratch_.append(name);
    return scratch_;
  }

 private:
  const std::string_view directory_;
  const bool names_only_;
  std::string scratch_;
  std::size_t prefix_size_ = std::string::npos;
};

class Walker {
  // Typed leaf jobs share the existing persistent workers. A request owns a slot until its
  // result is consumed or discarded. An abandoned slot can be recycled immediately
  // if still queued. Once claimed, it stays live until the producer finishes.
  class ReadPool {
   public:
    enum class Kind { kDirectory, kStat };

   private:
    enum class TaskState { kPending, kReady, kAbandoned };

    struct Storage;

    struct Task {
      Task(Storage& storage, std::size_t index) : storage(storage), index(index) {}

      Storage& storage;
      std::size_t index = 0;
      Kind kind = Kind::kDirectory;
      std::string directory;
      std::function<void()> stat;
      Listing listing;
      std::atomic<TaskState> state{TaskState::kPending};
    };

    struct Storage {
      explicit Storage(ReadPool& pool) : pool(pool) {}

      ReadPool& pool;
      std::deque<Task> tasks;
      std::deque<std::size_t> pending;
      // Only the coordinator takes results and submits new work. Either
      // party can recycle an abandoned request under the dispatch lock.
      std::vector<std::size_t> consumed;
      std::vector<std::size_t> abandoned;
    };

   public:
    template<Kind kKind>
    class Request {
     public:
      using Result = std::conditional_t<kKind == Kind::kDirectory, Listing, void>;
      Request() = default;

      explicit Request(Task& task) : task_(task) {}

      ~Request() { Reset(); }

      Request(const Request&) = delete;
      Request& operator=(const Request&) = delete;

      Request(Request&& other) noexcept : task_(other.task_) { other.task_.reset(); }

      Request& operator=(Request&& other) noexcept {
        if (this != &other) {
          Reset();
          if (other.task_) {
            task_.set_ref(*other.task_);
          }
          other.task_.reset();
        }
        return *this;
      }

      bool Valid() const { return task_.has_value(); }

      Result Take() {
        Task& task = *task_;
        task_.reset();
        return task.storage.pool.template Take<kKind>(task);
      }

     private:
      void Reset() {
        if (task_) {
          if constexpr (kKind == Kind::kDirectory) {
            task_->storage.pool.Abandon(*task_);
            task_.reset();
          } else {
            // Stat jobs borrow their input range and result storage. Even
            // when unwinding, join before the coordinator releases either.
            Take();
          }
        }
      }

      mbo::types::OptionalRef<Task> task_;
    };

    ReadPool(Walker& walker, std::size_t workers) : walker_(walker), max_workers_(workers) {}

    ReadPool(const ReadPool&) = delete;
    ReadPool& operator=(const ReadPool&) = delete;
    ReadPool(ReadPool&&) = delete;
    ReadPool& operator=(ReadPool&&) = delete;

    // The coordinator can keep a CPU busy emitting a steady stream of short
    // listings. Start one reader short in that case, retaining at least two.
    // The pool only grows. A previous slow read can already have filled it.
    void Start(std::size_t tasks, bool share_cpu = false) {
      const bool defer = share_cpu && max_workers_ > 2 && tasks >= max_workers_;
      const std::size_t count = defer ? max_workers_ - 1 : std::min(max_workers_, tasks);
      threads_.reserve(count);
      while (threads_.size() < count) {
        threads_.emplace_back([this] { Run(); });
      }
      deferred_reader_ = (deferred_reader_ || defer) && threads_.size() < max_workers_;
    }

    ~ReadPool() {
      {
        const absl::MutexLock lock(mutex_);
        stop_ = true;
      }
      for (auto& thread : threads_) {
        thread.join();
      }
    }

    Request<Kind::kDirectory> SubmitDirectory(std::string_view directory) {
      return Request<Kind::kDirectory>(Submit(Kind::kDirectory, directory, {}));
    }

    Request<Kind::kStat> SubmitStats(std::function<void()> stat) {
      return Request<Kind::kStat>(Submit(Kind::kStat, {}, std::move(stat)));
    }

   private:
    Task& Submit(Kind kind, std::string_view directory, std::function<void()> stat) {
      Task& task = [&] -> Task& {
        const absl::MutexLock lock(mutex_);
        if (!storage_) {
          storage_.emplace(*this);
        }
        std::size_t index = 0;
        if (!storage_->consumed.empty()) {
          index = storage_->consumed.back();
          storage_->consumed.pop_back();
        } else if (storage_->abandoned.empty()) {
          index = storage_->tasks.size();
          storage_->tasks.emplace_back(*storage_, index);
        } else {
          index = storage_->abandoned.back();
          storage_->abandoned.pop_back();
        }
        auto& selected = storage_->tasks.at(index);
        selected.kind = kind;
        selected.directory = directory;
        selected.stat = std::move(stat);
        selected.state.store(TaskState::kPending, std::memory_order_relaxed);
        if (!threads_.empty()) {
          storage_->pending.push_back(index);
        }
        return selected;
      }();
      if (threads_.empty()) {
        Execute(task);
      }
      return task;
    }

    // NOLINTNEXTLINE(readability-convert-member-functions-to-static): lock contract uses this pool's mutex.
    void RecycleAbandoned(Task& task) ABSL_EXCLUSIVE_LOCKS_REQUIRED(mutex_) {
      std::string{}.swap(task.directory);
      task.stat = {};
      task.listing = absl::UnknownError("");
      task.storage.abandoned.push_back(task.index);
    }

    // Only the coordinator observes waits and starts workers. Time a pending
    // handoff, never an individual file. Restore full concurrency for blocking
    // filesystems. A stat task can include a whole chunk of directory lookups.
    void Wait(Task& task) {
      if (!deferred_reader_) {
        task.state.wait(TaskState::kPending, std::memory_order_acquire);
        return;
      }
      const auto start = std::chrono::steady_clock::now();
      task.state.wait(TaskState::kPending, std::memory_order_acquire);
      const auto elapsed = std::chrono::steady_clock::now() - start;
      if (task.kind == Kind::kDirectory) {
        // Count sustained stalls as well as a single blocked read. A quick
        // handoff pays down the excess wait from a previous one.
        directory_stall_ = std::max(
            std::chrono::steady_clock::duration::zero(), directory_stall_ + elapsed - std::chrono::microseconds(32));
      }
      const bool blocked = task.kind == Kind::kDirectory ? directory_stall_ >= std::chrono::microseconds(128)
                                                         : elapsed >= std::chrono::milliseconds(1);
      if (blocked) {
        Start(max_workers_);
      }
    }

    template<Kind kKind>
    Request<kKind>::Result Take(Task& task) {
      // Exactly one consumer owns this lease. Ready publishes the completed payload;
      // only its consumer can take it, so an abandoned state cannot reach this wait.
      if (task.state.load(std::memory_order_acquire) == TaskState::kPending) {
        Wait(task);
      }
      // The worker published the result and will only notify from here.
      // Keep the slot private until Submit publishes it under the queue lock.
      task.directory.clear();
      task.stat = {};
      task.storage.consumed.push_back(task.index);
      if constexpr (kKind == Kind::kDirectory) {
        return std::move(task.listing);
      }
    }

    void ReleaseCompleted(Task& task) {
      struct Payload {
        std::string directory;
        Listing listing;
      };

      // Declare the moved payload before the lock so its allocations die after unlocking.
      const Payload released{
          .directory = std::move(task.directory),
          .listing = std::move(task.listing),
      };
      const absl::MutexLock lock(mutex_);
      RecycleAbandoned(task);
    }

    void Abandon(Task& task) {
      // Search only when a consumer drops its request. Remove the exact queue
      // entry under the dispatch lock before allowing its slot to be reused.
      if (task.state.load(std::memory_order_acquire) == TaskState::kPending) {
        const absl::MutexLock lock(mutex_);
        auto& pending = task.storage.pending;
        const auto pos = std::ranges::find(pending, task.index);
        if (pos != pending.end()) {
          pending.erase(pos);
          RecycleAbandoned(task);
          return;
        }
      }
      // The second participant releases an unused payload: either this consumer observes
      // Ready, or the producer observes Abandoned when publishing its result.
      if (task.state.exchange(TaskState::kAbandoned, std::memory_order_acq_rel) == TaskState::kReady) {
        ReleaseCompleted(task);
      }
    }

    void Execute(Task& task) {
      if (task.kind == Kind::kDirectory) {
        task.listing = walker_.ReadDir(task.directory);
      } else {
        task.stat();
      }
      if (task.state.exchange(TaskState::kReady, std::memory_order_acq_rel) == TaskState::kAbandoned) {
        ReleaseCompleted(task);
      } else {
        // Storage remains stable until every worker joins. A late notification after
        // recycling is harmless: wait rechecks the new generation's atomic value.
        task.state.notify_one();
      }
    }

    bool Pending() const ABSL_EXCLUSIVE_LOCKS_REQUIRED(mutex_) {
      return stop_ || (storage_ && !storage_->pending.empty());
    }

    mbo::types::OptionalRef<Task> Next() {
      const absl::MutexLock lock(mutex_, absl::Condition(this, &ReadPool::Pending));
      if (!storage_ || storage_->pending.empty()) {
        return std::nullopt;
      }
      const auto index = storage_->pending.front();
      storage_->pending.pop_front();
      return storage_->tasks.at(index);
    }

    void Run() {
      while (auto task = Next()) {
        Execute(*task);
      }
    }

    Walker& walker_;
    const std::size_t max_workers_;
    mutable absl::Mutex mutex_;
    std::optional<Storage> storage_ ABSL_GUARDED_BY(mutex_);
    bool stop_ ABSL_GUARDED_BY(mutex_) = false;
    std::vector<std::thread> threads_;
    bool deferred_reader_ = false;
    std::chrono::steady_clock::duration directory_stall_{};
  };

  using ReadRequest = ReadPool::Request<ReadPool::Kind::kDirectory>;
  using StatRequest = ReadPool::Request<ReadPool::Kind::kStat>;

 public:
  Walker(
      const vfs::FileSystem& fs,
      const WalkOptions& options,
      Visitor visit,
      WalkErrorFn on_error,
      mbo::types::OptionalRef<const ContainerMounter> mount_container)
      : fs_(fs),
        options_(options),
        visit_(visit),
        on_error_(on_error),
        mount_container_(mount_container),
        follow_children_(options.symlinks == SymlinkMode::kAll),
        name_only_listings_(
            (options.archive != ArchiveDive::kAll || !mount_container) && fs.SupportsNameOnlyListings()),
        // Full-path backends can expose observations too. Keep native name-only observations
        // disabled when mounting requires their ordinary complete-path listing instead.
        bulk_metadata_listings_(
            options.metadata == MetadataDemand::kAlways && (name_only_listings_ || !fs.SupportsNameOnlyListings())
            && fs.SupportsDirectoryMetadata(1)),
        coordinator_bulk_metadata_listings_(
            bulk_metadata_listings_ && (options.workers <= 1 || fs.SupportsDirectoryMetadata(options.workers))),
        pool_(*this, options.workers > 1 ? options.workers : std::size_t{0}) {}

  // Whether `stated` is a FILE this walk should try to open as a container. `kRoots` offers only the
  // paths named on the command line (depth 0), `kAll` offers every file met; `kNone` never asks.
  bool ShouldTryMount(const Stated& stated, int depth) const {
    if (!mount_container_.has_value() || options_.archive == ArchiveDive::kNone) {
      return false;
    }
    if (container_depth_ >= options_.archive_depth) {
      return false;  // --archive-depth: this walk is already as many containers deep as allowed
    }
    if (!stated.ok || stated.Type() != vfs::FileType::kRegular) {
      return false;
    }
    return options_.archive == ArchiveDive::kAll || depth == 0;
  }

  // Opens `container`, or answers null. A failed open is not automatically an error: InvalidArgument
  // means "not an archive", the answer for every ordinary file the walk offers, and the file is simply
  // walked as itself; any other failure IS reported, because an archive that cannot be read is a real
  // problem. Reported at most once per container: a probe that fails is never retried.
  std::shared_ptr<const vfs::FileSystem> MountContainer(const Stated& container, int depth) {
    absl::StatusOr<std::unique_ptr<const vfs::FileSystem>> mounted = (*mount_container_)(container.path, fs_, depth);
    if (mounted.ok()) {
      return *std::move(mounted);
    }
    if (!absl::IsInvalidArgument(mounted.status())) {
      on_error_(container.path, mounted.status());
    }
    return nullptr;
  }

  // Answers whether `container` can be dived, keeping no open archive afterwards. Used by the
  // mid-walk sites under `mount_before_visit`, which need the answer for a whole listing block before
  // the first dive: retaining each child's mount until then would hold a directory's worth of open
  // archives at once (a compressed single file is decompressed into memory, so that is unbounded),
  // so this trades a second open at dive time for a peak of one.
  bool ProbeMountable(const Stated& container, int depth) { return MountContainer(container, depth) != nullptr; }

  // Whether the mid-walk sites will dive `child`, answered before its own entry is emitted. Without
  // `mount_before_visit` that is just "may we try" - the open, and therefore the answer, comes later.
  bool WillDive(const Stated& child, int depth) {
    if (!ShouldTryMount(child, depth)) {
      return false;
    }
    return !options_.mount_before_visit || ProbeMountable(child, depth);
  }

  // Walks an ALREADY-OPEN container's members as children of it, at `depth` + 1.
  void DescendMounted(std::shared_ptr<const vfs::FileSystem> mounted, const Stated& container, int depth) {
    // A nested walker over the mounted filesystem: members are ordinary entries to it, so every rule
    // the outer walk enforces (max_depth, min_depth, prune, quit, post_order, sort) applies unchanged.
    // The mounter is passed on, so a container inside a container dives too - bounded by
    // --archive-depth through `container_depth_`. Under `roots` that bound never binds: a member is
    // never at depth 0, so the mode itself already says "only the archive I was pointed at".
    Walker inner(*mounted, options_, visit_, on_error_, mount_container_);
    // The inner walk's entries belong to the CONTAINER's filesystem, so they carry shared
    // ownership of it: a consumer that outlives the dive (a mount) keeps the reader alive.
    inner.fs_owner_ = std::move(mounted);
    inner.container_depth_ = container_depth_ + 1;
    inner.current_root_ = current_root_;
    inner.current_root_index_ = current_root_index_;
    inner.root_dev_ = container.Device();
    inner.DescendMembers(container.path, depth);
    if (inner.stopped_) {
      stopped_ = true;  // a -quit inside the archive stops the whole walk, as it would in a directory
    }
  }

  // Opens a container and walks its members, for the callers that visit it before descending.
  void DescendContainer(const Stated& container, int depth) {
    const std::shared_ptr<const vfs::FileSystem> mounted = MountContainer(container, depth);
    if (mounted != nullptr) {
      DescendMounted(mounted, container, depth);
    }
  }

  // Lists `container` through the mounted filesystem and walks each member at `depth` + 1. Separate
  // from Descend() because a container is NOT a directory to stat: it keeps its real-file identity, so
  // there is nothing to loop-guard here and the listing is the entry point.
  void DescendMembers(const std::string& container, int depth) {
    if (options_.max_depth >= 0 && depth >= options_.max_depth) {
      return;
    }
    Listing listing = ReadNow(container);
    if (!listing.ok()) {
      on_error_(container, listing.status());
      return;
    }
    HandleChildren(*listing, depth + 1, container);
  }

  void WalkRoots(absl::Span<const std::string> roots) {
    std::vector<std::size_t> ordered_roots(roots.size());
    std::iota(ordered_roots.begin(), ordered_roots.end(), 0);
    if (options_.sort == SortOrder::kRoots || options_.sort == SortOrder::kGlobal) {
      absl::c_stable_sort(
          ordered_roots, [&](std::size_t lhs, std::size_t rhs) { return roots.at(lhs) < roots.at(rhs); });
    }
    for (const std::size_t root_index : ordered_roots) {
      const std::string& root = roots.at(root_index);
      if (stopped_) {
        return;
      }
      // -P never follows, -H follows command-line operands (depth 0), -L all.
      const bool follow = options_.symlinks != SymlinkMode::kNever;
      CompleteMetadata metadata = StatNode(root, follow);
      const Stated stated{root, std::string(Basename(root)), metadata};
      LazyMetadataPool root_metadata;
      root_dev_ = stated.ok ? stated.Device() : 0;
      current_root_ = root;
      current_root_index_ = root_index;
      VisitSubtree(stated, root_metadata, /*depth=*/0, /*prefetched=*/{});
    }
  }

 private:
  // Preserve eager lstat/stat order and the dangling-link fallback.
  CompleteMetadata StatNode(std::string_view path, bool follow) const {
    auto metadata = fs_.StatFields(path, follow, options_.metadata_fields);
    if (!metadata.ok() && follow) {
      metadata = fs_.StatFields(path, false, options_.metadata_fields);
    }
    if (!metadata.ok()) {
      return {.status = metadata.status()};
    }
    return {.value = *metadata};
  }

  bool NeedsEagerMetadata(vfs::FileType type) const {
    return options_.metadata == MetadataDemand::kAlways || type == vfs::FileType::kUnknown
           || type == vfs::FileType::kDirectory || (follow_children_ && type == vfs::FileType::kSymlink);
  }

  ChildBatch StatOrdinaryEntries(absl::Span<vfs::Entry> entries, std::string_view directory = {}) const {
    ChildBatch children;
    children.entries.reserve(entries.size());
    const std::size_t eager_count =
        options_.metadata == MetadataDemand::kAlways
            ? entries.size()
            : static_cast<std::size_t>(std::ranges::count_if(
                  entries, [this](const vfs::Entry& entry) { return NeedsEagerMetadata(entry.type); }));
    children.eager.reserve(eager_count);
    StatPath stat_path(directory, name_only_listings_);
    for (vfs::Entry& entry : entries) {
      if (!NeedsEagerMetadata(entry.type)) {
        children.entries.emplace_back(std::move(entry.path), std::move(entry.name), entry.type, entry.source);
      } else {
        const std::string_view path = stat_path.For(entry);
        if (entry.name.empty()) {
          entry.name = Basename(path);
        }
        auto& metadata = children.eager.emplace_back(StatNode(path, follow_children_));
        if (name_only_listings_ && metadata.status.ok() && metadata.value.type == vfs::FileType::kDirectory) {
          entry.path = path;
        }
        children.entries.emplace_back(std::move(entry.path), std::move(entry.name), metadata);
      }
    }
    return children;
  }

  // Transfer the observation owner before constructing references into it. It never grows while
  // children borrow records, and vector moves preserve those addresses through sorting/frontiers.
  ChildBatch StatObservedEntries(
      absl::Span<vfs::Entry> entries,
      std::string_view directory,
      std::vector<CompleteMetadata> observations) const {
    ChildBatch children;
    children.entries.reserve(entries.size());
    children.eager = std::move(observations);
    StatPath stat_path(directory, name_only_listings_);
    for (std::size_t index = 0; index < entries.size(); ++index) {
      auto& entry = entries.at(index);
      auto& metadata = children.eager.at(index);
      if (!metadata.status.ok() || (follow_children_ && metadata.value.type == vfs::FileType::kSymlink)) {
        metadata = StatNode(stat_path.For(entry), follow_children_);
      }
      if (metadata.status.ok() && metadata.value.type == vfs::FileType::kDirectory) {
        entry.path = stat_path.For(entry);
      }
      children.entries.emplace_back(std::move(entry.path), std::move(entry.name), metadata);
    }
    return children;
  }

  ChildBatch StatEntries(
      absl::Span<vfs::Entry> entries,
      std::string_view directory,
      absl::Span<const CompleteMetadata> observations) const {
    if (observations.empty()) {
      return StatOrdinaryEntries(entries, directory);
    }
    return StatObservedEntries(entries, directory, std::vector<CompleteMetadata>(std::from_range, observations));
  }

  ChildBatch FinishEntries(vfs::DirectoryMetadata listing, std::string_view directory) const {
    if (listing.observations.empty()) {
      return StatOrdinaryEntries(absl::MakeSpan(listing.entries), directory);
    }
    return StatObservedEntries(absl::MakeSpan(listing.entries), directory, std::move(listing.observations));
  }

  absl::StatusOr<vfs::DirectoryMetadata> ReadObservedEntries(const std::string& dir) const {
    MBO_ASSIGN_OR_RETURN(auto result, fs_.ReadDirMetadata(dir, options_.metadata_fields));
    if (!result.observations.empty() && result.observations.size() != result.entries.size()) {
      return absl::InternalError("directory metadata observations do not match entries");
    }
    return result;
  }

  bool UseCompactNames() const {
    // These orders finish the whole listing before descending into its children.
    return name_only_listings_ && !options_.post_order && options_.metadata != MetadataDemand::kAlways
           && (options_.sort == SortOrder::kNone || options_.sort == SortOrder::kRoots
               || options_.sort == SortOrder::kDir);
  }

  ChildBatch FinishCompactNames(vfs::DirectoryNames names, std::string_view dir) const {
    // Keep names and required stats in encounter order, even for a sorted visit.
    ChildBatch batch;
    batch.names = std::move(names);
    StatPath path(dir, true);
    for (const auto segment : batch.names.segments()) {
      for (const auto& entry : segment) {
        if (NeedsEagerMetadata(entry.type)) {
          // Avoid a counting pass for sparse listings. Once a full stat chunk
          // accumulates, size the vector before moving more observations.
          if (batch.eager.size() == kStatChunk) {
            const auto count = std::ranges::count_if(
                batch.names, [this](const vfs::DirectoryName& name) { return NeedsEagerMetadata(name.type); });
            batch.eager.reserve(static_cast<std::size_t>(count));
          }
          batch.eager.emplace_back(StatNode(path.ForName(entry.name), follow_children_));
        }
      }
    }
    return batch;
  }

  Listing ReadDir(const std::string& dir) const {
    if (bulk_metadata_listings_) {
      MBO_ASSIGN_OR_RETURN(auto listing, ReadObservedEntries(dir));
      return FinishEntries(std::move(listing), dir);
    }
    if (UseCompactNames()) {
      MBO_ASSIGN_OR_RETURN(auto names, fs_.ReadCompactNames(dir));
      return FinishCompactNames(std::move(names), dir);
    }
    MBO_ASSIGN_OR_RETURN(auto entries, name_only_listings_ ? fs_.ReadDirNames(dir) : fs_.ReadDir(dir));
    return StatOrdinaryEntries(absl::MakeSpan(entries), dir);
  }

  // The coordinator can sort and visit a listing while the readers work on siblings.
  bool CanShareListingCpu() const {
#if defined(__linux__)
    constexpr bool kEnabled = true;
#else
    constexpr bool kEnabled = false;
#endif
    return kEnabled && options_.read_only_listing && UseCompactNames() && !fs_owner_;
  }

  static constexpr std::size_t kStatChunk = 128;

  // Only the coordinator dispatches and joins stat chunks. Directory read-ahead jobs
  // stay leaves: no worker ever waits for jobs submitted to its own pool.
  Listing ReadNow(const std::string& dir) {
    return coordinator_bulk_metadata_listings_ ? ReadObservedNow(dir) : ReadOrdinaryNow(dir);
  }

  Listing ReadOrdinaryNow(const std::string& dir) {
    if (UseCompactNames()) {
      // Only the coordinator can retain a directory during its visit. Queued
      // sibling reads close at enumeration, independent of the read-ahead window.
      if (options_.retain_directory_for_stat && options_.metadata == MetadataDemand::kOnDemand && !follow_children_
          && options_.metadata_fields == vfs::MetadataFields::kBasic) {
        MBO_ASSIGN_OR_RETURN(auto listing, fs_.ReadLazyDirectory(dir));
        ChildBatch batch = FinishCompactNames(std::move(listing.names), dir);
        batch.lazy.stat = std::move(listing.stat);
        return batch;
      }
      MBO_ASSIGN_OR_RETURN(auto names, fs_.ReadCompactNames(dir));
      if (options_.workers > 1 && names.size() >= 4 * kStatChunk && CanShareListingCpu()
          && std::ranges::all_of(names, [](const vfs::DirectoryName& name) {
               return name.type == vfs::FileType::kDirectory && name.source != vfs::Source::kArchiveMember;
             })) {
        return StatDirectoryNames(std::move(names), dir);
      }
      return FinishCompactNames(std::move(names), dir);
    }
    MBO_ASSIGN_OR_RETURN(auto entries, name_only_listings_ ? fs_.ReadDirNames(dir) : fs_.ReadDir(dir));
    if (options_.workers <= 1 || entries.size() < 4 * kStatChunk || fs_owner_
        || options_.metadata != MetadataDemand::kAlways || absl::c_any_of(entries, [](const vfs::Entry& entry) {
             return entry.source == vfs::Source::kArchiveMember;
           })) {
      return StatOrdinaryEntries(absl::MakeSpan(entries), dir);
    }
    return StatChunks(absl::MakeSpan(entries), dir, {});
  }

  Listing ReadObservedNow(const std::string& dir) {
    MBO_ASSIGN_OR_RETURN(auto listing, ReadObservedEntries(dir));
    auto& entries = listing.entries;
    const auto observations = absl::MakeConstSpan(listing.observations);
    const auto missing = observations.empty()
                             ? entries.size()
                             : static_cast<std::size_t>(std::ranges::count_if(
                                   observations, [](const auto& value) { return !value.status.ok(); }));
    if (options_.workers <= 1 || options_.metadata != MetadataDemand::kAlways || entries.size() < 4 * kStatChunk
        || missing < 4 * kStatChunk || fs_owner_
        || absl::c_any_of(
            entries, [](const vfs::Entry& entry) { return entry.source == vfs::Source::kArchiveMember; })) {
      return FinishEntries(std::move(listing), dir);
    }
    return StatChunks(absl::MakeSpan(entries), dir, observations);
  }

  static std::size_t ChunkCount(std::size_t size) {
    return (size / kStatChunk) + static_cast<std::size_t>(size % kStatChunk != 0);
  }

  // Each stat job owns a distinct range. Join in encounter order before
  // reusing that slot or leaving the scope of either callback.
  template<typename Work, typename Collect>
  void RunStatChunks(std::size_t chunks, std::size_t pending, const Work& work, const Collect& collect) {
    pool_.Start(pending, options_.metadata != MetadataDemand::kAlways);
    const auto submit = [&](std::size_t index) { return pool_.SubmitStats([&work, index] { work(index); }); };
    std::vector<StatRequest> reads;
    reads.reserve(pending);
    for (std::size_t index = 0; index < pending; ++index) {
      reads.push_back(submit(index));
    }
    for (std::size_t index = 0; index < chunks; ++index) {
      auto& read = reads.at(index % pending);
      read.Take();
      collect(index);
      if (index + pending < chunks) {
        read = submit(index + pending);
      }
    }
  }

  ChildBatch StatDirectoryNames(vfs::DirectoryNames names, std::string_view dir) {
    // All hints are directories, so the nth name needs exactly the nth
    // observation. Keep the original segments and fill disjoint slots.
    ChildBatch batch;
    batch.names = std::move(names);
    batch.eager.resize(batch.names.size());
    batch.entries.reserve(batch.names.size());
    const auto& inputs = std::as_const(batch.names);
    const auto chunks = ChunkCount(inputs.size());
    RunStatChunks(
        chunks, std::min(chunks, options_.workers),
        [&](std::size_t index) {
          const auto first = index * kStatChunk;
          const auto end = first + std::min(kStatChunk, inputs.size() - first);
          StatPath path(dir, true);
          for (auto i = first; i < end; ++i) {
            batch.eager.at(i) = StatNode(path.ForName(inputs.at(i).name), follow_children_);
          }
        },
        [](std::size_t) {});
    return batch;
  }

  ChildBatch StatChunks(
      absl::Span<vfs::Entry> entries,
      std::string_view dir,
      absl::Span<const CompleteMetadata> observations) {
    const auto chunks = ChunkCount(entries.size());
    const auto pending = std::min(chunks, options_.workers);
    ChildBatch children;
    children.entries.reserve(entries.size());
    children.chunks.reserve(chunks - 1);
    std::vector<ChildBatch> results(pending);
    RunStatChunks(
        chunks, pending,
        [&](std::size_t index) {
          const auto offset = index * kStatChunk;
          const auto chunk = entries.subspan(offset, std::min(kStatChunk, entries.size() - offset));
          results.at(index % pending) = StatEntries(
              chunk, name_only_listings_ ? dir : std::string_view{},
              observations.empty() ? observations : observations.subspan(offset, chunk.size()));
        },
        [&](std::size_t index) { children.Append(std::move(results.at(index % pending))); });
    return children;
  }

  ReadRequest SubmitRead(const std::string& dir) { return pool_.SubmitDirectory(dir); }

  // Bound speculative listings without changing the existing leaf-worker pool.
  // Each active recursion level owns at most four requests per available worker;
  // this is a request bound, not a global byte budget for arbitrary tree shapes.
  class ReadFrontier final {
   public:
    ReadFrontier(Walker& walker, absl::Span<const Stated> children, int depth)
        : walker_(walker), children_(children), depth_(depth) {
      if (walker_.options_.workers <= 1) {
        return;
      }
      const auto indices = std::views::iota(std::size_t{0}, children_.size());
      const auto directories = static_cast<std::size_t>(
          std::ranges::count_if(indices, [this](std::size_t index) { return Eligible(index); }));
      if (directories < 2) {
        return;
      }
      constexpr std::size_t kMinSiblings = 256;
      walker_.pool_.Start(
          directories,
          directories >= kMinSiblings && directories / 4 >= walker_.options_.workers && walker_.CanShareListingCpu());
      window_ = std::min(directories, 4 * std::min(directories, walker_.options_.workers));
      requests_.emplace();
    }

    ~ReadFrontier() = default;

    ReadFrontier(const ReadFrontier&) = delete;
    ReadFrontier& operator=(const ReadFrontier&) = delete;
    ReadFrontier(ReadFrontier&&) = delete;
    ReadFrontier& operator=(ReadFrontier&&) = delete;

    ReadRequest Take(std::size_t index) {
      if (!requests_) {
        return {};
      }
      auto& requests = *requests_;
      while (!requests.empty() && requests.front().index < index) {
        requests.pop_front();
      }
      next_ = std::max(next_, index);
      while (requests.size() < window_ && next_ < children_.size()) {
        if (Eligible(next_)) {
          requests.push_back({
              .index = next_,
              .read = walker_.SubmitRead(children_.at(next_).path),
          });
        }
        ++next_;
      }
      if (requests.empty() || requests.front().index != index) {
        return {};
      }
      auto read = std::move(requests.front().read);
      requests.pop_front();
      // Leave the released slot available for a deeper frontier until the next sibling.
      return read;
    }

   private:
    struct Request {
      std::size_t index;
      ReadRequest read;
    };

    bool Eligible(std::size_t index) const { return walker_.Descendable(children_.at(index), depth_); }

    Walker& walker_;
    const absl::Span<const Stated> children_;
    const int depth_;
    std::size_t next_ = 0;
    std::size_t window_ = 0;
    // Avoid even the deque's initial allocation in serial and file-only directories.
    std::optional<std::deque<Request>> requests_;
  };

  bool Descendable(const Stated& stated, int depth) const {
    const bool is_dir = stated.ok && stated.Type() == vfs::FileType::kDirectory;
    const bool within_depth = options_.max_depth < 0 || depth < options_.max_depth;
    const bool on_root_fs = !options_.single_filesystem || stated.Device() == root_dev_;
    return is_dir && within_depth && on_root_fs;
  }

  // Reports `stated` to the visitor (pre/post order handled by the caller).
  // Returns the visitor's action, or kContinue when the entry is below
  // `min_depth` (traversed but not visited) or failed to stat.
  WalkAction VisitOne(
      const Stated& stated,
      LazyMetadataPool& metadata_pool,
      int depth,
      bool dived = false,
      const std::string& scratch = {}) {
    const std::string& path = scratch.empty() ? stated.path : scratch;
    if (!stated.ok) {
      // -ignore_readdir_race: an entry that vanished after readdir (ENOENT) is a
      // race, not an error worth reporting; other stat failures still surface.
      if (!(options_.ignore_readdir_race && absl::IsNotFound(stated.complete->status))) {
        on_error_(path, stated.complete->status);
      }
      return WalkAction::kContinue;
    }
    if (depth < options_.min_depth) {
      return WalkAction::kContinue;
    }
    VisitMetadata metadata{
        .stated = stated,
        .pool = metadata_pool,
        .fs = fs_,
        .path = path,
        .follow = follow_children_,
        .fields = options_.metadata_fields,
        .hint = VisitMetadata::InitialHint(stated),
    };
    const auto load_metadata = [&] { return metadata.Load(); };
    const Visit visit{
        .path = path,
        .name = stated.name,
        .root = current_root_,
        .depth = depth,
        .metadata = metadata.Value(),
        .dived = dived,
        .fs = fs_,
        .fs_owner = fs_owner_,
        .root_index = current_root_index_,
        .load_metadata = load_metadata,
    };
    const WalkAction action = visit_(visit);
    if (action == WalkAction::kStop) {
      stopped_ = true;
    }
    return action;
  }

  static bool IsDir(const Stated& stated) { return stated.ok && stated.Type() == vfs::FileType::kDirectory; }

  // Visits `stated` and, if it is a descendable directory, descends into it.
  // Pre-order by default; post-order (`-depth`) descends first, then visits, and
  // `-prune` has no effect (matching find). `prefetched` is the directory's
  // already-submitted listing read (from the parent's batch), or empty to read now.
  void VisitSubtree(
      const Stated& stated,
      LazyMetadataPool& metadata_pool,
      int depth,
      mbo::types::OptionalRef<ReadRequest> prefetched) {
    if (stopped_) {
      return;
    }
    const bool descend = Descendable(stated, depth);
    const bool dive = ShouldTryMount(stated, depth);
    // Under `mount_before_visit` the container is opened here, so the visit can be told whether its
    // members follow; the open is kept and reused for the dive below. Otherwise the open happens at
    // the dive, which is what lets `-prune` skip it altogether.
    const std::shared_ptr<const vfs::FileSystem> mounted =
        dive && options_.mount_before_visit ? MountContainer(stated, depth) : nullptr;
    const bool dived = dive && (!options_.mount_before_visit || mounted != nullptr);
    if (options_.post_order) {
      if (descend) {
        Descend(stated, depth, prefetched);
      } else if (mounted != nullptr) {
        DescendMounted(mounted, stated, depth);
      } else if (dive && !options_.mount_before_visit) {
        DescendContainer(stated, depth);
      }
      if (!stopped_) {
        VisitOne(stated, metadata_pool, depth, options_.mount_before_visit && dived);
      }
      return;
    }
    const WalkAction action = VisitOne(stated, metadata_pool, depth, options_.mount_before_visit && dived);
    if (stopped_ || action == WalkAction::kPrune) {
      return;
    }
    if (descend) {
      Descend(stated, depth, prefetched);
    } else if (mounted != nullptr) {
      // A container is a FILE, so it never reaches Descend; -prune above still applies to it, which is
      // what makes `-name '*.tar' -prune` skip diving without skipping the file itself.
      DescendMounted(mounted, stated, depth);
    } else if (dive && !options_.mount_before_visit) {
      DescendContainer(stated, depth);
    }
  }

  // Reads `dir` (from its prefetched request, or now) and recurses its children,
  // guarding against filesystem loops (only possible when following symlinks).
  void Descend(const Stated& dir, int depth, mbo::types::OptionalRef<ReadRequest> prefetched) {
    const std::pair<std::uint64_t, std::uint64_t> id{dir.Device(), dir.Inode()};
    if (!ancestors_.insert(id).second) {
      on_error_(dir.path, absl::FailedPreconditionError("filesystem loop detected"));
      return;
    }
    Listing listing = prefetched.has_value() ? prefetched->Take() : ReadNow(dir.path);
    if (!listing.ok()) {
      // A directory that vanished before we could read it is the same readdir race.
      if (!(options_.ignore_readdir_race && absl::IsNotFound(listing.status()))) {
        on_error_(dir.path, listing.status());
      }
      ancestors_.erase(id);
      return;
    }
    HandleChildren(*listing, depth + 1, dir.path);
    ancestors_.erase(id);
  }

  // A wide directory with a single child directory has no sibling parallelism.
  // Amortize worker startup over the parent's remaining work. Delay consuming
  // the result (including errors) until the normal point of descent.
  ReadRequest ReadOnlyChild(ChildBatch& batch, int depth, std::string_view directory) {
    constexpr std::size_t kMinEntries = 512;
    if (!options_.read_only_listing || options_.workers <= 1 || fs_owner_ || batch.names.size() < kMinEntries
        || batch.eager.size() != 1) {
      return {};
    }
    const Stated candidate({}, {}, batch.eager.front());
    if (!Descendable(candidate, depth) || ancestors_.contains({candidate.Device(), candidate.Inode()})) {
      return {};
    }
    const auto child =
        std::ranges::find_if(batch.names, [this](const auto& entry) { return NeedsEagerMetadata(entry.type); });
    StatPath path(directory, true);
    pool_.Start(1);
    return pool_.SubmitDirectory(path.ForName(child->name));
  }

  struct OrderedName {
    std::reference_wrapper<vfs::DirectoryName> entry;
    std::size_t observation;
  };

  // Bind each name to its observation in encounter order, before sorting.
  static std::vector<OrderedName> SortedNames(vfs::DirectoryNames& names, const auto& index_name) {
    std::vector<OrderedName> order;
    order.reserve(names.size());
    for (const auto segment : names.segments()) {
      for (auto& entry : segment) {
        order.push_back(index_name(entry));
      }
    }
    absl::c_sort(order, [](const OrderedName& lhs, const OrderedName& rhs) {
      return lhs.entry.get().name < rhs.entry.get().name;
    });
    return order;
  }

  // Recurses a directory's children. The sort modes differ only
  // in how a subdirectory's entry is grouped relative to its subtree. A bounded
  // window overlaps sibling reads while the coordinator visits in order.
  // NOLINTNEXTLINE(readability-function-cognitive-complexity): dispatching the ordering modes is cohesive.
  void HandleChildren(ChildBatch& batch, int depth, std::string_view directory) {
    auto& children = batch.entries;
    // This buffer is local to a listing. Nested directory visits cannot invalidate it;
    // queued consumers already snapshot Visit's callback-bounded path observation.
    std::string path_scratch;
    std::size_t prefix_size = std::string::npos;
    const auto visit_child = [&](const Stated& child, bool dived = false) {
      if (!child.path.empty()) {
        return VisitOne(child, batch.lazy, depth, dived);
      }
      if (prefix_size == std::string::npos) {
        path_scratch.assign(directory);
        if (!path_scratch.empty() && path_scratch.back() != '/') {
          path_scratch.push_back('/');
        }
        prefix_size = path_scratch.size();
      }
      // XFF_ABI_POINTER: std::string::resize_and_overwrite supplies the writable buffer.
      path_scratch.resize_and_overwrite(prefix_size + child.name.size(), [&](char* buffer, std::size_t size) noexcept {
        std::ranges::copy(child.name, std::span(buffer, size).subspan(prefix_size).begin());
        return size;
      });
      return VisitOne(child, batch.lazy, depth, false, path_scratch);
    };
    if (!batch.names.empty()) {
      auto read = ReadOnlyChild(batch, depth, directory);
      // Only eager entries have an observation. Use the end index for the rest.
      const std::size_t no_observation = batch.eager.size();
      std::size_t next = 0;
      const auto index_name = [&](vfs::DirectoryName& entry) {
        return OrderedName{.entry = entry, .observation = NeedsEagerMetadata(entry.type) ? next++ : no_observation};
      };
      // Process each native segment directly. Only a per-directory sort builds
      // an index, and its references expire before we release the name segments.
      const auto visit_range = [&](const auto& names, const auto& project) {
        for (auto& item : names) {
          const OrderedName name = project(item);
          auto& entry = name.entry.get();
          Stated child = name.observation == no_observation
                             ? Stated({}, std::move(entry.name), entry.type, entry.source)
                             : Stated({}, std::move(entry.name), batch.eager.at(name.observation));
          const WalkAction action = visit_child(child);
          if (stopped_) {
            return;
          }
          if (action != WalkAction::kPrune && Descendable(child, depth)) {
            child.path = path_scratch;
            children.push_back(std::move(child));
          }
        }
      };
      if (options_.sort == SortOrder::kDir) {
        visit_range(SortedNames(batch.names, index_name), std::identity{});
      } else {
        for (const auto segment : batch.names.segments()) {
          visit_range(segment, index_name);
          if (stopped_) {
            break;
          }
        }
      }
      // Close before any descent, including a deep chain of single-child directories.
      batch.lazy.stat = nullptr;
      batch.names.release();
      if (stopped_) {
        return;
      }
      if (read.Valid() && children.size() == 1 && &*children.front().complete == &batch.eager.front()) {
        Descend(children.front(), depth, read);
      } else {
        DescendPending(children, depth);
      }
      return;
    }
    if (options_.sort != SortOrder::kNone && options_.sort != SortOrder::kRoots) {
      absl::c_sort(children, [this](const Stated& lhs, const Stated& rhs) {
        return name_only_listings_ ? lhs.name < rhs.name : lhs.path < rhs.path;
      });
    }
    // Inline DFS at each entry's position. kTree emits a subtree in its sorted
    // place; post-order (`-depth`) always uses this shape (descend then visit).
    if (options_.sort == SortOrder::kTree || options_.sort == SortOrder::kGlobal || options_.post_order) {
      ReadFrontier reads(*this, children, depth);
      for (std::size_t i = 0; i < children.size(); ++i) {
        if (stopped_) {
          return;
        }
        if (children.at(i).path.empty()) {
          visit_child(children.at(i));
          continue;
        }
        auto read = reads.Take(i);
        VisitSubtree(
            children.at(i), batch.lazy, depth,
            read.Valid() ? mbo::types::OptionalRef{read} : mbo::types::OptionalRef<ReadRequest>{});
      }
      return;
    }
    if (options_.sort == SortOrder::kSubtree) {
      // Non-directory entries first (sorted block), then each subtree contiguous.
      std::vector<bool> dived(children.size(), false);
      for (std::size_t i = 0; i < children.size(); ++i) {
        if (stopped_) {
          return;
        }
        if (!IsDir(children[i])) {
          dived[i] = WillDive(children[i], depth);
          visit_child(children[i], options_.mount_before_visit && dived[i]);
        }
      }
      ReadFrontier reads(*this, children, depth);
      for (std::size_t i = 0; i < children.size(); ++i) {
        if (stopped_) {
          return;
        }
        if (IsDir(children[i])) {
          auto read = reads.Take(i);
          VisitSubtree(
              children.at(i), batch.lazy, depth,
              read.Valid() ? mbo::types::OptionalRef{read} : mbo::types::OptionalRef<ReadRequest>{});
        } else if (dived[i]) {
          // A container groups its members like a directory, so under kSubtree it belongs in the
          // subtree block rather than the flat block its own entry was emitted in.
          DescendContainer(children[i], depth);
        }
      }
      return;
    }
    // kDir / kNone: emit the listing before descending. Once the visitor returns,
    // its borrowed name and path expire. Reuse the visited prefix for unpruned
    // directories and containers in encounter order. Metadata lives in the batch.
    std::size_t pending = 0;
    for (std::size_t i = 0; i < children.size(); ++i) {
      Stated& child = children.at(i);
      const bool dive = WillDive(child, depth);
      const WalkAction action = visit_child(child, options_.mount_before_visit && dive);
      if (stopped_) {
        return;
      }
      if (action != WalkAction::kPrune && (dive || Descendable(child, depth))) {
        if (pending != i) {
          children.at(pending) = std::move(child);
        }
        ++pending;
      }
    }
    DescendPending(absl::MakeConstSpan(children).subspan(0, pending), depth);
  }

  void DescendPending(absl::Span<const Stated> remaining, int depth) {
    ReadFrontier reads(*this, remaining, depth);
    for (std::size_t i = 0; i < remaining.size(); ++i) {
      if (stopped_) {
        return;
      }
      const Stated& child = remaining.at(i);
      if (Descendable(child, depth)) {
        auto read = reads.Take(i);
        Descend(child, depth, read.Valid() ? mbo::types::OptionalRef{read} : mbo::types::OptionalRef<ReadRequest>{});
      } else {
        DescendContainer(child, depth);
      }
    }
  }

  const vfs::FileSystem& fs_;
  const WalkOptions& options_;
  Visitor visit_;
  WalkErrorFn on_error_;
  // Empty when archive diving is off, and always empty inside a mounted container: nesting is
  // --archive-depth's business, not something to fall into by recursion.
  mbo::types::OptionalRef<const ContainerMounter> mount_container_;
  const bool follow_children_;
  const bool name_only_listings_;
  const bool bulk_metadata_listings_;
  const bool coordinator_bulk_metadata_listings_;
  bool stopped_ = false;
  std::uint64_t root_dev_ = 0;
  // How many containers this walker is already inside; 0 for the walk over the real filesystem.
  int container_depth_ = 0;
  // Shared ownership of `fs_` when this walker walks a CONTAINER; empty for the real filesystem.
  std::shared_ptr<const vfs::FileSystem> fs_owner_;
  std::string_view current_root_;
  std::size_t current_root_index_ = 0;
  std::set<std::pair<std::uint64_t, std::uint64_t>> ancestors_;
  // Join pending reads before destroying the mounted filesystem or other walker state.
  ReadPool pool_;
};

}  // namespace

absl::Status Walk(
    const vfs::FileSystem& fs,
    absl::Span<const std::string> roots,
    const WalkOptions& options,
    Visitor visit,
    WalkErrorFn on_error) {
  Walker walker(fs, options, visit, on_error, /*mount_container=*/{});
  walker.WalkRoots(roots);
  return absl::OkStatus();
}

absl::Status Walk(
    const vfs::FileSystem& fs,
    absl::Span<const std::string> roots,
    const WalkOptions& options,
    Visitor visit,
    WalkErrorFn on_error,
    ContainerMounter mount_container) {
  Walker walker(fs, options, visit, on_error, mount_container);
  walker.WalkRoots(roots);
  return absl::OkStatus();
}

}  // namespace xff::engine
