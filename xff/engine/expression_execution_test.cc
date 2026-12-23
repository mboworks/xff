// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0

#include "xff/engine/expression_execution.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "absl/cleanup/cleanup.h"
#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/strings/str_cat.h"
#include "absl/time/time.h"
#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "mbo/testing/matchers.h"
#include "mbo/testing/status.h"
#include "xff/archive/archive_backend.h"
#include "xff/cli/config_validation.h"
#include "xff/config/config.h"
#include "xff/config/ini.h"
#include "xff/config/policy.h"
#include "xff/engine/expression_qualification.h"
#include "xff/engine/run.h"
#include "xff/engine/walk.h"
#include "xff/parser/parser.h"
#include "xff/vfs/filesystem.h"

namespace xff::engine {
namespace {

using ::mbo::testing::EqualsText;
using ::mbo::testing::IsOk;
using ::mbo::testing::StatusIs;
using ::testing::_;
using ::testing::ElementsAre;
using ::testing::Eq;
using ::testing::Gt;
using ::testing::HasSubstr;
using ::testing::IsEmpty;
using ::testing::IsTrue;
using ::testing::PrintToString;

struct ExecutionCounts {
  std::atomic<std::size_t> stats = 0;
  std::atomic<std::size_t> reads = 0;
  std::atomic<std::size_t> removes = 0;
};

// All input and failures are synthetic. Even deletion tests cannot reach host mutation APIs.
struct ExecutionFs final : vfs::FileSystem {
  std::shared_ptr<ExecutionCounts> counts = std::make_shared<ExecutionCounts>();
  std::optional<std::string> archive_separator;
  bool fail_metadata = false;
  bool fail_content = false;

  bool Directory(std::string_view path) const {
    return path == "root" || path == "left" || path == "right" || path.ends_with("/sub")
           || (archive_separator.has_value() && path == "fixture.tar");
  }

  absl::StatusOr<std::vector<vfs::Entry>> ReadDir(std::string_view path) const override {
    if (!Directory(path)) {
      return absl::NotFoundError("missing fixture directory");
    }
    std::vector<vfs::Entry> entries;
    const std::size_t count = path.ends_with("/sub") ? 4 : 128;
    entries.reserve(count + 1);
    const std::string prefix =
        absl::StrCat(path, archive_separator.has_value() && path == "fixture.tar" ? *archive_separator : "/");
    for (std::size_t index = 0; index < count; ++index) {
      const std::string name = absl::StrCat("file", index, index % 2 == 0 ? ".txt" : ".cc");
      entries.push_back({.path = absl::StrCat(prefix, name), .name = name, .type = vfs::FileType::kRegular});
    }
    if (!path.ends_with("/sub")) {
      entries.push_back({.path = absl::StrCat(prefix, "sub"), .name = "sub", .type = vfs::FileType::kDirectory});
    }
    return entries;
  }

  absl::StatusOr<vfs::Metadata> Stat(std::string_view path, bool) const override {
    ++counts->stats;
    if (!Directory(path) && fail_metadata) {
      return absl::PermissionDeniedError("fixture stat failure");
    }
    return vfs::Metadata{
        .type = Directory(path) ? vfs::FileType::kDirectory : vfs::FileType::kRegular,
        .size = 7,
        .mode = 0644,
        .ino = path.ends_with("/sub") ? 2U : 1U,
    };
  }

  absl::StatusOr<std::string> ReadContent(std::string_view path) const override {
    ++counts->reads;
    if (fail_content) {
      return absl::PermissionDeniedError("fixture content failure");
    }
    return path.ends_with(".txt") ? "needle\n" : "absent\n";
  }

  absl::Status Remove(std::string_view) const override {
    ++counts->removes;
    return absl::PermissionDeniedError("fixture mutation denied");
  }

  bool Access(std::string_view, vfs::AccessMode) const override { return true; }

  absl::StatusOr<std::string> ReadLink(std::string_view) const override { return absl::NotFoundError("not a link"); }

  absl::StatusOr<std::string> FsType(std::string_view) const override { return "memory"; }

  absl::StatusOr<bool> IsCaseSensitive(std::string_view) const override { return true; }
};

struct Observation {
  RunResult result;
  std::string output;
  std::vector<std::string> errors;
  std::size_t stats = 0;
  std::size_t reads = 0;
  std::size_t removes = 0;
};

struct ExpressionExecutionTest : ::testing::TestWithParam<ExpressionExecutor> {
  static Observation Observe(
      const parser::Command& command,
      ExpressionExecutor executor,
      bool failure = false,
      bool archive_members = false) {
    ExecutionFs fs;
    fs.fail_metadata = failure;
    fs.fail_content = failure;
    const absl::Cleanup reset_archive = [] { archive::RegisterContainerOpener({}); };
    if (archive_members) {
      // Mounted entries share counters but own their filesystem. No host archive is opened.
      archive::RegisterContainerOpener(
          [counts = fs.counts](
              std::string_view container, std::optional<std::string_view>,
              archive::MemberPathOptions options) -> absl::StatusOr<std::unique_ptr<vfs::FileSystem>> {
            if (container != "fixture.tar") {
              return absl::InvalidArgumentError("not a fixture archive");
            }
            auto members = std::make_unique<ExecutionFs>();
            members->counts = counts;
            members->archive_separator = options.separator;
            return members;
          });
    }
    Observation observed;
    observed.result = RunFind(
        command, fs, [&](std::string_view text) { observed.output.append(text); },
        [&](std::string_view path, absl::Status status) {
          observed.errors.push_back(absl::StrCat(path, ": ", status.ToString()));
        },
        std::nullopt, 0, QualifiedExpressionFactory(executor));
    std::ranges::sort(observed.errors);
    observed.stats = fs.counts->stats.load();
    observed.reads = fs.counts->reads.load();
    observed.removes = fs.counts->removes.load();
    return observed;
  }

  static void ExpectEquivalent(const Observation& actual, const Observation& expected) {
    EXPECT_THAT(actual.result.errors, Eq(expected.result.errors));
    EXPECT_THAT(actual.result.any_match, Eq(expected.result.any_match));
    EXPECT_THAT(actual.output, EqualsText(expected.output));
    EXPECT_THAT(actual.errors, Eq(expected.errors));
    EXPECT_THAT(actual.stats, Eq(expected.stats));
    EXPECT_THAT(actual.reads, Eq(expected.reads));
    EXPECT_THAT(actual.removes, Eq(expected.removes));
  }

  static void Check(const std::vector<std::string>& arguments, bool failure = false, bool expect_error = false) {
    SCOPED_TRACE(PrintToString(arguments));
    std::vector<std::string> args{"--exact", "--color=never", "--sort=dir", "--jobs=1"};
    args.insert(args.end(), arguments.begin(), arguments.end());
    ASSERT_OK_AND_ASSIGN(auto command, parser::Parse(args));
    parser::BindMatchers(
        command, parser::GrammarFromGlobals(command.globals),
        parser::ResolveCaseMode(command.globals, registry::Style::kXff));
    const auto expected = Observe(command, ExpressionExecutor::kTree, failure);
    const auto actual = Observe(command, GetParam(), failure);
    if (expect_error) {
      EXPECT_THAT(expected.result.errors, Gt(0));
    } else {
      EXPECT_THAT(expected.result.errors, Eq(0)) << PrintToString(expected.errors);
    }
    ExpectEquivalent(actual, expected);
  }
};

struct ProductionExpressionTest : ::testing::Test {};

TEST_F(ProductionExpressionTest, CoordinatorAndWorkerKeepCapturesIndependentAfterMovingOwners) {
  ASSERT_OK_AND_ASSIGN(auto command, parser::Parse({"root", "-regex", "root/([^.]+)[.]txt"}));
  parser::BindMatchers(command, parser::GrammarFromGlobals(command.globals), parser::CaseMode::kSensitive);
  ASSERT_OK_AND_ASSIGN(auto execution, PrepareExpressionExecution(*command.expression));
  auto coordinator = execution.MakeWorker(ExpressionWorkerRole::kCoordinator);
  auto concurrent = execution.MakeWorker(ExpressionWorkerRole::kConcurrent);
  const auto moved_execution = std::move(execution);
  const std::array workers{std::move(coordinator), std::move(concurrent)};
  EXPECT_THAT(moved_execution.Preparation().matcher_slots, Eq(1));
  EXPECT_THAT(moved_execution.Preparation().owned_bytes, Gt(0));
  const ExecutionFs fs;
  const auto discard = [](std::string_view) {};
  for (const std::string_view stem : {"first", "second", "first"}) {
    const std::string path = absl::StrCat("root/", stem, ".txt");
    const Visit visit{.path = path, .metadata = {.type = vfs::FileType::kRegular}, .fs = fs};
    for (const auto& worker : workers) {
      Control control;
      std::vector<std::string> captures;
      EvalContext context{
          .visit = visit,
          .emit = discard,
          .fs = fs,
          .now = absl::UnixEpoch(),
          .tz = absl::UTCTimeZone(),
          .control = control,
          .captures = captures,
      };
      EXPECT_THAT(worker.Evaluate(context).matched, IsTrue());
      EXPECT_THAT(captures, ElementsAre(path, stem));
    }
  }
}

TEST_P(ExpressionExecutionTest, PathListingsPreserveSelectionAndRecordBoundaries) {
  const std::vector<std::vector<std::string>> cases{
      {"root", "-print0"},
      {"--sort=none", "--hidden", "--gitignore=off", "root", "-type", "f", "-name", "*.txt", "-print0"},
      {"--hidden", "--gitignore=off", "root", "-name", "file*.cc", "-print"},
      // File type discovery can reject individual files without pruning a directory.
      {"--hidden", "--gitignore=off", "--file-type=cpp", "root", "-type", "f", "-print0"},
      {"--hidden", "--gitignore=off", "--file-type=cpp", "root", "-name", "*.txt", "-print0"},
      {"--hidden", "--gitignore=off", "--exclude=*.txt", "root", "-type", "f", "-print"},
      {"root", "-type", "f", "-print0"},
      {"root", "-type", "d,f", "-name", "*.txt", "-print"},
      {"root", "-iname", "*.TXT", "-path", "root/sub/*", "-print0"},
      {"root", "-name", "file[123].cc", "-ipath", "ROOT/*", "-print"},
      {"root", "-name", "absent", "-print0"},
      {"root", "-type", "f", "-o", "-name", "sub", "-print"},
      {"root", "-print", "-type", "f", "-print0"},
      {"root", "-type", "f", "-size", "+2c", "-print0"},
      {"--implicit-print=yes", "root", "-type", "f", "-print0"},
  };
  for (const auto& args : cases) {
    Check(args);
  }
}

TEST_P(ExpressionExecutionTest, SelectionOutputSummariesAndComparisonPreserveTheWholeRun) {
  const std::vector<std::vector<std::string>> cases{
      {"root"},
      {"root", "-type", "f", "-name", "*.txt"},
      {"root", "-type", "f", "-size", "+2c", "-perm", "0644", "-printf", "%p\\n"},
      {"--summary=ext", "root", "-type", "f"},
      {"--compare=summary", "--summary=ext", "left", "right", "-type", "f"},
      {"root", "-first", "3", "-print"},
      {"root", "-type", "f", "-mime", "TEXT/*", "-first", "3", "-print"},
      {"root", "-fuzzy", "file", "-top", "3", "-print"},
      {
          "root",
          "-type",
          "f",
          "-fuzzy",
          "file",
          "-printf",
          "prefix\\n",
          "-top",
          "3",
          "-printf",
          "middle\\n",
          "-top",
          "1",
          "-print",
      },
      {"root", "-name", "sub", "-prune", "-o", "-type", "f", "-print"},
      {"root", "-type", "f", "-print", "-quit"},
      {"root", "-false", "-a", "-printf", "unreachable"},
      {"root", "-false", "-a", "-prune"},
      {"root", "-true", "-o", "-delete"},
  };
  for (const auto& arguments : cases) {
    SCOPED_TRACE(PrintToString(arguments));
    Check(arguments);
  }
}

TEST_P(ExpressionExecutionTest, BooleanOperatorsPreserveTruthAndReachedOutput) {
  constexpr auto kOperators = std::to_array<std::string_view>({"-a", "-o", "-nand", "-nor", "-xor", "-xnor", ","});
  for (const auto op : kOperators) {
    for (const std::string_view left : {"-true", "-false"}) {
      for (const std::string_view right : {"-true", "-false"}) {
        Check({
            "root",
            "(",
            "(",
            std::string(left),
            "-printf",
            "left\\n",
            ")",
            std::string(op),
            "(",
            std::string(right),
            "-printf",
            "right\\n",
            ")",
            ")",
            "-print0",
        });
      }
    }
  }
}

TEST_P(ExpressionExecutionTest, BooleanOperatorsNeverHideOrNegateMetadataFailure) {
  constexpr auto kOperators = std::to_array<std::string_view>({"-a", "-o", "-nand", "-nor", "-xor", "-xnor", ","});
  for (const auto op : kOperators) {
    Check({"root", "-type", "f", "(", "-size", "+1c", std::string(op), "-printf", "unreachable\\n", ")"}, true, true);
    const std::string left = op == "-o" || op == "-nor" ? "-false" : "-true";
    Check(
        {"root", "-type", "f", "(", left, std::string(op), "-size", "+1c", ")", ",", "-printf", "later\\n"}, true,
        true);
  }
}

TEST_P(ExpressionExecutionTest, GrepBirthTimeGuardLoadsMetadataOnlyWhenReached) {
  for (const bool reached : {false, true}) {
    SCOPED_TRACE(reached);
    std::vector<std::string> args{"root"};
    if (!reached) {
      args.insert(args.end(), {"-false", "-a"});
    }
    args.insert(args.end(), {"-grep:{btime:epoch}", "needle"});
    ASSERT_OK_AND_ASSIGN(auto command, parser::Parse(args));
    parser::BindMatchers(command, parser::GrammarFromGlobals(command.globals), parser::CaseMode::kSensitive);
    ASSERT_OK_AND_ASSIGN(const auto execution, PrepareQualifiedExpression(*command.expression, GetParam()));
    const auto worker = execution.MakeWorker(ExpressionWorkerRole::kCoordinator);
    const ExecutionFs fs;
    std::size_t metadata_loads = 0;
    const auto load_metadata = [&] {
      ++metadata_loads;
      return absl::PermissionDeniedError("blocked birth metadata");
    };
    const Visit visit{
        .path = "root/file0.txt",
        .metadata = {.type = vfs::FileType::kRegular},
        .fs = fs,
        .load_metadata = load_metadata,
    };
    Control control;
    std::string output;
    const auto emit = [&](std::string_view text) { output.append(text); };
    EvalContext context{
        .visit = visit,
        .emit = emit,
        .fs = fs,
        .now = absl::UnixEpoch(),
        .tz = absl::UTCTimeZone(),
        .control = control,
    };
    const auto result = worker.Evaluate(context);
    EXPECT_THAT(result.unknown, Eq(reached));
    EXPECT_THAT(metadata_loads, Eq(reached ? 1 : 0));
    EXPECT_THAT(fs.counts->reads.load(), Eq(0));
    EXPECT_THAT(output, IsEmpty());
    if (reached) {
      EXPECT_THAT(control.metadata_error, StatusIs(absl::StatusCode::kPermissionDenied, HasSubstr("blocked birth")));
    } else {
      EXPECT_THAT(control.metadata_error, IsOk());
    }
  }
}

TEST_P(ExpressionExecutionTest, PreparedTemplatesKeepResolvedDefaultsAndConditionalFailures) {
  const std::vector<std::vector<std::string>> cases{
      {"root", "-type", "f", "-cmp", "{path}"},
      {"root", "-type", "f", "-cmp", "peer/{relpath:s/txt/cc/}"},
      {"root", "-type", "f", "-similar", "{path}"},
      {
          "root",
          "-type",
          "f",
          "-rxc",
          "(needle|absent)",
          "-similar:3:0%",
          "peer/reference.txt",
          "-print",
      },
      {
          "root",
          "-type",
          "f",
          "-similar:3:0%",
          "peer/reference.txt",
          "-rxc",
          "(needle|absent)",
          "-print",
      },
      {"root", "-type", "f", "-diff", "{path}"},
      {"root", "-type", "f", "-diff:none", "/dev/null"},
      {"--hash-algorithm=sha1", "--hash-encoding=base64", "root", "-type", "f", "-hasheq", "{hash}"},
      {"--define=PEER=peer", "root", "-type", "f", "-cmp", "{def.PEER}/{name}"},
      {"root", "-false", "-a", "-hasheq", "{hash}"},
  };
  for (const auto& arguments : cases) {
    Check(arguments);
    ASSERT_OK_AND_ASSIGN(auto command, parser::Parse(arguments));
    parser::BindMatchers(command, regex::Grammar::kRe2, parser::CaseMode::kSensitive);
    const auto expected = Observe(command, ExpressionExecutor::kTree, true);
    ExpectEquivalent(Observe(command, GetParam(), true), expected);
  }
}

TEST_P(ExpressionExecutionTest, SerialAndPooledRegexFilteringUseTheSameOrderedOutput) {
  for (const std::string_view jobs : {"--jobs=1", "--jobs=4"}) {
    for (const std::string_view primary : {"-content", "-rxc"}) {
      Check({std::string(jobs), "root", "-type", "f", std::string(primary), "needle", "-print"});
      Check({std::string(jobs), "-M", "root", "-type", "f", std::string(primary), "needle"});
    }
    Check({std::string(jobs), "root", "-name", "*.txt", "--rg", "needle", "--xff"});
    Check({std::string(jobs), "root", "-type", "f", "-rxc", "needle", "--summary=ext"});
  }
}

TEST_P(ExpressionExecutionTest, ConditionalFailuresAndBlockedEffectsRemainObservable) {
  Check({"root", "-false", "-size", "+1c"}, true);
  Check({"root", "-type", "f", "!", "-size", "+1c", ",", "-printf", "later"}, true, true);
  Check({"root", "-type", "f", "!", "-content", "needle", ",", "-printf", "later"}, true, true);
  Check({"root", "-false", "-size", "garbage"}, false, true);
  Check({"--block-file-deletion", "root", "-delete"}, false, true);
  // File-only blocks remain entry-dependent: a skipped delete observes no blocked file.
  Check({"--block-file-deletion", "root", "-false", "-a", "-delete"});
  Check({"--safe", "root", "-false", "-a", "-delete"}, false, true);
  Check({"--dry-run", "root", "-name", "file0.txt", "-delete"});
  Check({"root", "-name", "file0.txt", "-delete"}, false, true);
}

TEST_P(ExpressionExecutionTest, LayeredIniCompositionUsesFinalOptionsAndPreservesMandatoryBlocks) {
  const auto system = cli::ValidateConfigFile(
      config::ParseIni(R"ini(
--block-file-deletion --case=sensitive --block-size=4 --regextype=EXACT --timezone=UTC
[filters]
--config=kind
-name '*.TXT'
[kind]
-type f
)ini"),
      {"filters"}, "system.ini", config::Source::kSystem);
  const auto user =
      cli::ValidateConfigFile(config::ParseIni("[filters]\n-size 1\n"), {"filters"}, "user.ini", config::Source::kUser);
  const auto explicit_file = cli::ValidateConfigFile(
      config::ParseIni("[filters]\n-perm 0644\n"), {"filters"}, "task.rc", config::Source::kXffrc);
  ASSERT_THAT(system.status, IsOk());
  ASSERT_THAT(user.status, IsOk());
  ASSERT_THAT(explicit_file.status, IsOk());
  const config::ConfigInputs inputs{
      .system = system.config,
      .user = user.config,
      .xffrc = {{.path = "task.rc", .config = explicit_file.config}},
  };
  const std::vector<std::vector<std::string>> expressions{
      {"-regex", "root/(sub/)?file[0-9]+[.]txt"},
      {"--rg", "NEEDLE", "--xff"},
      {"--no-safe", "-delete"},
  };
  for (const auto& expression : expressions) {
    SCOPED_TRACE(PrintToString(expression));
    std::vector<std::string> arguments{
        "--exact",          "--color=never",      "--sort=dir",     "--jobs=1",        "--xffrc=task.rc",
        "--config=filters", "--case=insensitive", "--block-size=8", "--regextype=RE2", "root",
    };
    arguments.insert(arguments.end(), expression.begin(), expression.end());
    ASSERT_OK_AND_ASSIGN(auto original, parser::Parse(arguments));
    const auto gated = config::GateConfig(inputs, false, original.globals, "xff");
    EXPECT_THAT(gated.drops, IsEmpty());
    const auto resolved = config::ResolveConfigInOrder(gated.config, original.globals, "xff");
    ASSERT_OK_AND_ASSIGN(auto command, cli::ApplyResolvedConfig(std::move(original), resolved));
    parser::BindMatchers(
        command, parser::GrammarFromGlobals(command.globals),
        parser::ResolveCaseMode(command.globals, registry::Style::kXff));
    const auto expected = Observe(command, ExpressionExecutor::kTree);
    const auto actual = Observe(command, GetParam());
    ExpectEquivalent(actual, expected);
    if (expression.back() == "-delete") {
      EXPECT_THAT(expected.result.errors, Gt(0));
      EXPECT_THAT(expected.removes, Eq(0));
    } else {
      EXPECT_THAT(expected.result.errors, Eq(0)) << PrintToString(expected.errors);
      EXPECT_THAT(expected.output, HasSubstr("root/file0.txt"));
    }
  }
}

TEST_P(ExpressionExecutionTest, MountedArchiveMembersPreserveOutputReadsAndDeferredReplay) {
  const std::vector<std::vector<std::string>> expressions{
      {"-type", "f", "-name", "*.txt", "-rxc", "needle", "-print"},
      {"-type", "f", "-name", "*.txt", "-fuzzy", "file", "-top", "3", "-print"},
      {"-name", "sub", "-prune", "-o", "-type", "f", "-name", "*.txt", "-print"},
      {"-type", "f", "-name", "*.txt", "-print", "-quit"},
  };
  for (const std::string_view jobs : {"--jobs=1", "--jobs=3"}) {
    for (const auto& expression : expressions) {
      SCOPED_TRACE(PrintToString(expression));
      SCOPED_TRACE(jobs);
      std::vector<std::string> arguments{
          "--exact",         "--color=never",          "--sort=dir",  std::string(jobs),
          "--archive=roots", "--archive-separator=!/", "fixture.tar",
      };
      arguments.insert(arguments.end(), expression.begin(), expression.end());
      ASSERT_OK_AND_ASSIGN(auto command, parser::Parse(arguments));
      parser::BindMatchers(command, parser::GrammarFromGlobals(command.globals), parser::CaseMode::kSensitive);
      const auto expected = Observe(command, ExpressionExecutor::kTree, false, true);
      const auto actual = Observe(command, GetParam(), false, true);
      EXPECT_THAT(expected.result.errors, Eq(0)) << PrintToString(expected.errors);
      EXPECT_THAT(expected.output, HasSubstr("fixture.tar!/file"));
      EXPECT_THAT(expected.reads, Gt(0));
      ExpectEquivalent(actual, expected);
    }
  }
}

TEST_P(ExpressionExecutionTest, MovingPlanAndWorkerPreservesBorrowedStorage) {
  ASSERT_OK_AND_ASSIGN(const auto command, parser::Parse({"root", "-type", "f"}));
  ASSERT_OK_AND_ASSIGN(auto execution, PrepareQualifiedExpression(*command.expression, GetParam()));
  auto worker = execution.MakeWorker();
  const auto moved_execution = std::move(execution);
  const auto moved_worker = std::move(worker);
  EXPECT_THAT(
      moved_execution.UsesIndexedMatchers(),
      Eq(GetParam() != ExpressionExecutor::kTree && GetParam() != ExpressionExecutor::kBound));
  const ExecutionFs fs;
  const Visit visit{.path = "root/file.txt", .metadata = {.type = vfs::FileType::kRegular}, .fs = fs};
  Control control;
  const auto discard = [](std::string_view) {};
  EvalContext context{
      .visit = visit,
      .emit = discard,
      .fs = fs,
      .now = absl::UnixEpoch(),
      .tz = absl::UTCTimeZone(),
      .control = control,
  };
  EXPECT_THAT(moved_worker.Evaluate(context).matched, IsTrue());
}

TEST_P(ExpressionExecutionTest, InvalidPreparationFailsBeforeAnyTraversal) {
  ASSERT_OK_AND_ASSIGN(const auto command, parser::Parse({"root", "-true"}));
  EXPECT_THAT(
      PrepareQualifiedExpression(*command.expression, static_cast<ExpressionExecutor>(-1)),
      StatusIs(absl::StatusCode::kInvalidArgument, HasSubstr("executor")));
  const auto result = Observe(command, static_cast<ExpressionExecutor>(-1));
  EXPECT_THAT(result.result.errors, Eq(2));
  EXPECT_THAT(result.stats, Eq(0));
  if (GetParam() != ExpressionExecutor::kTree) {
    const parser::Expr invalid{.kind = parser::Expr::Kind::kAnd};
    EXPECT_THAT(PrepareQualifiedExpression(invalid, GetParam()), StatusIs(absl::StatusCode::kInvalidArgument, _));
  }
}

INSTANTIATE_TEST_SUITE_P(
    Executor,
    ExpressionExecutionTest,
    ::testing::Values(
        ExpressionExecutor::kTree,
        ExpressionExecutor::kProduction,
        ExpressionExecutor::kBound,
        ExpressionExecutor::kPrepared,
        ExpressionExecutor::kPreparedEager,
        ExpressionExecutor::kProgramSwitch,
        ExpressionExecutor::kProgramFunctions,
        ExpressionExecutor::kProgramOptimized),
    [](const ::testing::TestParamInfo<ExpressionExecutor>& info) {
      switch (info.param) {
        case ExpressionExecutor::kTree: return "Tree";
        case ExpressionExecutor::kProduction: return "Production";
        case ExpressionExecutor::kBound: return "Bound";
        case ExpressionExecutor::kPrepared: return "Prepared";
        case ExpressionExecutor::kPreparedEager: return "PreparedEager";
        case ExpressionExecutor::kProgramSwitch: return "ProgramSwitch";
        case ExpressionExecutor::kProgramFunctions: return "ProgramFunctions";
        case ExpressionExecutor::kProgramOptimized: return "ProgramOptimized";
      }
      return "Invalid";
    });

}  // namespace
}  // namespace xff::engine
