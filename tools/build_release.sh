#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
#
# Build and qualify one pair on its native release runner. PRs and tags
# pass the same profile name and the expected version without a leading v.
set -euo pipefail

profile="$1"
version="$2"
evidence="${3:-}"
tools="$(cd "$(dirname "$0")" && pwd)"
dist=dist
if [[ -n "${evidence}" ]]; then
  dist="${evidence}/dist"
fi
case "${profile}:$(uname -s):$(uname -m)" in
  legacy:Linux:x86_64)
    # First parent of the release profile migration only.
    [[ -n "${evidence}" ]] || exit 2
    config=clang_release
    target=linux-x86_64
    ;;
  arm64:Linux:aarch64 | arm64:Linux:arm64)
    config=linux_arm64_portable
    target=linux-arm64-portable
    ;;
  portable:Linux:x86_64)
    config=linux_portable
    target=linux-x86_64-v2-portable
    ;;
  optimized:Linux:x86_64)
    config=linux_optimized
    target=linux-x86_64-v3-optimized
    ;;
  macos:Darwin:arm64)
    config=clang_release
    target=macos-arm64
    ;;
  *)
    echo "Unsupported release profile or host: ${profile} on $(uname -sm)" >&2
    exit 2
    ;;
esac

flags=("--config=${config}" --config=xff_full)
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  flags+=(--disk_cache="${HOME}/.cache/bazel-disk" --repository_cache="${HOME}/.cache/bazel-repo")
fi
targets=(//xff/cli:xff //xff/cli:xff_full)
executable() {
  local label="$1"
  shift
  if [[ "${label}" != @* ]]; then
    label="//xff/cli:${label}"
  fi
  bazel cquery "config(${label}, target)" "${flags[@]}" "$@" \
    --output=starlark --starlark:expr='target.files_to_run.executable.path'
}
actions='mnemonic("CppLink", //xff/cli:xff_full)'
if [[ "${profile}" == optimized ]]; then
  # Keep both passes on the production full LTO path. Tests and ordinary
  # builds never need a profile, and only these two tools train together.
  scratch="$(mktemp -d "${TMPDIR:-/tmp}/xff-pgo.XXXXXXXX")"
  trap 'rm -rf -- "${scratch}"' EXIT
  # Apply the same LLD backend and section layout to training and profile use.
  flags+=("--linkopt=-Wl,--lto-O3" --linkopt=-fsplit-machine-functions)
  instrument=("--fdo_instrument=${scratch}" --copt=-fprofile-update=atomic
    '--per_file_copt=.+[.](C|cc|cpp|cxx|c)$@-ftemporal-profile')
  merger=@llvm_toolchain_llvm//:llvm-profdata
  bazel build "${flags[@]}" "${instrument[@]}" "${targets[@]}" "${merger}"
  train_lean="$(executable xff "${instrument[@]}")"
  train_full="$(executable xff_full "${instrument[@]}")"
  for binary in "${train_lean}" "${train_full}"; do
    # Profile-based hot and split sections are checked after profile use.
    sections="$(readelf -SW "${binary}")"
    grep -Fq ' .text.unlikely ' <<<"${sections}"
    grep -Fq '__llvm_prf_cnts' <<<"${sections}"
  done
  python3 "${tools}/release_pgo.py" \
    --lean="${train_lean}" \
    --full="${train_full}" \
    --profdata="$(executable "${merger}" "${instrument[@]}")" \
    --output="${scratch}/training.profdata"
  # Pass the same indexed profile to LLD as a declared, sandboxed input.
  # The injected repository is scoped to this build and removed on exit.
  touch "${scratch}/REPO.bazel"
  printf '%s\n' 'package(default_visibility = ["//visibility:private"])' \
    'filegroup(name = "profile", srcs = ["training.profdata"], visibility = ["@@//xff/cli:__pkg__"])' >"${scratch}/BUILD.bazel"
  flags+=("--fdo_optimize=${scratch}/training.profdata"
    "--inject_repository=xff_training=${scratch}"
    --//xff/cli:startup_profile=@xff_training//:profile)
  if [[ -n "${evidence}" ]]; then
    mkdir -p "${evidence}"
    cp "${scratch}/training.json" "${evidence}/training.json"
    actions='mnemonic("CppLink|CppCompile", //xff/cli:xff_full + //xff/engine:walk_cc)'
  fi
fi
build=(bazel build "${flags[@]}" "${targets[@]}")
"${build[@]}"
lean="$(executable xff)"
full="$(executable xff_full)"
"${tools}/stage_release_artifacts.sh" "${target%%-*}" "${target#*-}" "${lean}" "${full}" "${dist}"
smoke=(--expected-version="${version}")
if [[ "${profile}" != legacy ]]; then
  smoke+=(--profile="${profile}")
fi
for name in xff xff_full; do
  python3 "${tools}/release_smoke.py" "${dist}/${name}-${target}" "${smoke[@]}"
done
if [[ -n "${evidence}" ]]; then
  bazel aquery "${actions}" "${flags[@]}" --output=jsonproto >"${evidence}/link-actions.json"
  printf '%s\n' "${target}" "${full}" "${build[@]}" >"${evidence}/build.args"
fi
