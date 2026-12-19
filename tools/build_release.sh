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
build=(bazel build "${flags[@]}" //xff/cli:xff //xff/cli:xff_full)
"${build[@]}"
executable() {
  bazel cquery "config(//xff/cli:$1, target)" "${flags[@]}" \
    --output=starlark --starlark:expr='target.files_to_run.executable.path'
}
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
  bazel aquery 'mnemonic("CppLink", //xff/cli:xff_full)' "${flags[@]}" --output=jsonproto >"${evidence}/link-actions.json"
  printf '%s\n' "${target}" "${full}" "${build[@]}" >"${evidence}/build.args"
fi
