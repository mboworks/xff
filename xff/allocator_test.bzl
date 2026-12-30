# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0

"""Exercise sanitizer overrides on the CLI allocator and its malloc dependency."""

load("@bazel_skylib//lib:unittest.bzl", "analysistest", "asserts")

def _sanitized_allocator_impl(ctx):
    env = analysistest.begin(ctx)
    asserts.equals(env, Label("@bazel_tools//tools/cpp:malloc"), analysistest.target_under_test(env).label)
    return analysistest.end(env)

ubsan_allocator_test = analysistest.make(
    _sanitized_allocator_impl,
    config_settings = {
        "//command_line_option:features": ["ubsan"],
        str(Label("//xff:xff_allocator")): "mimalloc",
    },
)

ubsan_tcmalloc_allocator_test = analysistest.make(
    _sanitized_allocator_impl,
    config_settings = {
        "//command_line_option:features": ["ubsan"],
        str(Label("//xff:xff_allocator")): "tcmalloc",
    },
)

def _lsan_allocator_impl(ctx):
    # Check the LSan decision before resolving a C++ dependency. The Linux
    # catalogue provides leak checks via ASan, with no standalone LSan package.
    env = analysistest.begin(ctx)
    selection = analysistest.target_under_test(env)[config_common.FeatureFlagInfo]
    asserts.equals(env, "system", selection.value)
    return analysistest.end(env)

lsan_allocator_test = analysistest.make(
    _lsan_allocator_impl,
    config_settings = {
        "//command_line_option:features": ["lsan"],
        str(Label("//xff:xff_allocator")): "tcmalloc",
    },
)

direct_sanitizer_allocator_test = analysistest.make(
    _sanitized_allocator_impl,
    config_settings = {
        "//command_line_option:copt": ["-fsanitize=address,undefined"],
        str(Label("//xff:xff_allocator")): "mimalloc",
    },
)

fuzz_allocator_test = analysistest.make(
    _sanitized_allocator_impl,
    config_settings = {
        str(Label("//xff:xff_allocator")): "mimalloc",
        str(Label("@rules_fuzzing//fuzzing:cc_engine_sanitizer")): "asan",
    },
)
