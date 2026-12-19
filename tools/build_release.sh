#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
#
# Build and qualify one pair on its native release runner. PRs and tags
# pass the same profile name and the expected version without a leading v.
set -euo pipefail

profile="$1"
version="$2"
case "${profile}:$(uname -s):$(uname -m)" in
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
bazel build "${flags[@]}" //xff/cli:xff //xff/cli:xff_full
executable() {
  bazel cquery "config(//xff/cli:$1, target)" "${flags[@]}" \
    --output=starlark --starlark:expr='target.files_to_run.executable.path'
}
lean="$(executable xff)"
full="$(executable xff_full)"
tools/stage_release_artifacts.sh "${target%%-*}" "${target#*-}" "${lean}" "${full}" dist
for name in xff xff_full; do
  python3 tools/release_smoke.py "dist/${name}-${target}" --expected-version="${version}" --profile="${profile}"
done
