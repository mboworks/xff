# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0

"""Resolve CLI allocation before selecting a platform-specific replacement."""

load("@bazel_skylib//rules:common_settings.bzl", "BuildSettingInfo")

def _selected_allocator_impl(ctx):
    # Direct compiler options (including comma-separated combinations) and
    # rules_fuzzing can enable sanitizers without a matching toolchain feature.
    cpp = ctx.fragments.cpp
    sanitized = (
        ctx.attr.sanitized or
        ctx.attr._fuzz_sanitizer[BuildSettingInfo].value != "none" or
        any([opt.startswith("-fsanitize=") for opt in cpp.copts + cpp.conlyopts + cpp.cxxopts + cpp.linkopts])
    )
    allocator = "system" if sanitized else ctx.attr.requested[BuildSettingInfo].value
    return [config_common.FeatureFlagInfo(value = allocator)]

selected_allocator = rule(
    implementation = _selected_allocator_impl,
    attrs = {
        "requested": attr.label(mandatory = True, providers = [BuildSettingInfo]),
        "sanitized": attr.bool(mandatory = True),
        "_fuzz_sanitizer": attr.label(default = "@rules_fuzzing//fuzzing:cc_engine_sanitizer"),
    },
    fragments = ["cpp"],
)
