#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Unit test for tools/release_prep.sh. Builds a throwaway fixture repository in a
# temp directory (release_prep.sh operates relative to its own location, so a
# self-contained copy exercises it without touching the real tree) and checks the
# CHANGELOG guard, the version stamping, the consistency verification, the
# release-notes output, and the release workflow's compiler configurations.
# Run directly (`tools/release_prep_test.sh`) or via pre-commit; no bazel needed.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FAILED=0

fail() {
  echo "FAIL: ${*}" >&2
  FAILED=1
}

# File content as a single string (built-ins only; this is a standalone test, not
# a mboworks/bashtest, so it has no expect_* matchers - and reading files avoids
# the piped-grep SIGPIPE trap the bashtest lint guards against).
slurp() { printf '%s' "$(<"$1")"; }

# Count the lines of a file that contain a literal substring.
count_lines_with() {
  substr="$1"
  n=0
  while IFS= read -r line; do
    case "${line}" in *"${substr}"*) n=$((n + 1)) ;; esac
  done <"$2"
  echo "${n}"
}

# Build a minimal fixture repo under ${root}: the two real tools, a MODULE.bazel
# (our module + an intra-repo bazel_dep on it + a third-party dep that must stay
# untouched), the --version source, and a CHANGELOG whose top version is 1.2.3.
make_fixture() {
  root="$1"
  mkdir -p "${root}/tools" "${root}/xff/cli" "${root}/.github"
  cp "${HERE}/release_prep.sh" "${root}/tools/release_prep.sh"
  cp "${HERE}/release_notes.sh" "${root}/tools/release_notes.sh"
  cp "${HERE}/../.github/release-notes.md.template" "${root}/.github/"
  cp "${HERE}/check_module_versions.py" "${root}/tools/check_module_versions.py"
  chmod +x "${root}/tools/release_prep.sh"
  cat >"${root}/MODULE.bazel" <<'EOF'
module(
    name = "test_mod",
    version = "0.0.0",
)
bazel_dep(name = "abseil-cpp", version = "20250814.2")
bazel_dep(name = "test_mod", version = "0.0.0")
EOF
  cat >"${root}/xff/cli/main.cc" <<'EOF'
int main() { std::cout << "xff 0.0.0\n"; }
EOF
  cat >"${root}/CHANGELOG.md" <<'EOF'
# 1.2.3

Notes for one two three.

## Added

- A thing.

# 0.9.0

Older release, must not leak into 1.2.3 notes.
EOF
}

# 1. A tag that does not match the top CHANGELOG heading must fail, and must not
#    stamp anything.
test_guard_rejects_mismatched_tag() {
  root="$(mktemp -d)"
  trap 'rm -rf "${root}"' RETURN
  make_fixture "${root}"
  if out="$("${root}/tools/release_prep.sh" 9.9.9 2>&1)"; then
    fail "guard: expected non-zero exit for tag 9.9.9"
  fi
  case "${out}" in
    *"does not match the top CHANGELOG"*) ;;
    *) fail "guard: message did not mention the CHANGELOG mismatch: ${out}" ;;
  esac
  case "$(slurp "${root}/MODULE.bazel")" in
    *9.9.9*) fail "guard: MODULE.bazel was stamped despite the mismatch" ;;
  esac
}

# 2. A tag that is not (v)X.Y.Z must be rejected outright (a `v` prefix IS
#    accepted and stripped; see the happy path).
test_guard_rejects_nonversion_tag() {
  root="$(mktemp -d)"
  trap 'rm -rf "${root}"' RETURN
  make_fixture "${root}"
  if "${root}/tools/release_prep.sh" 1.2 >/dev/null 2>&1; then
    fail "guard: expected non-zero exit for non-X.Y.Z tag '1.2'"
  fi
}

# 3. The matching (v-prefixed) tag stamps every sentinel location with the BARE
#    version, leaves third-party deps alone, passes the consistency check, and
#    prints the version's CHANGELOG section.
test_happy_path_stamps_and_emits_notes() {
  root="$(mktemp -d)"
  trap 'rm -rf "${root}"' RETURN
  make_fixture "${root}"
  # Pass the real tag form (v1.2.3); release_prep strips the v and stamps 1.2.3.
  if ! notes="$("${root}/tools/release_prep.sh" v1.2.3)"; then
    fail "happy: expected zero exit for tag v1.2.3"
    return
  fi
  case "$(slurp "${root}/MODULE.bazel")" in
    *'version = "1.2.3"'*) ;;
    *) fail "happy: module version was not stamped to 1.2.3" ;;
  esac
  # The intra-repo bazel_dep on our module is stamped too (module + dep = 2 lines).
  if [ "$(count_lines_with '1.2.3' "${root}/MODULE.bazel")" -ne 2 ]; then
    fail "happy: expected module version + intra-repo bazel_dep both stamped"
  fi
  case "$(slurp "${root}/MODULE.bazel")" in
    *'version = "20250814.2"'*) ;;
    *) fail "happy: the third-party bazel_dep version was altered" ;;
  esac
  case "$(slurp "${root}/xff/cli/main.cc")" in
    *'"xff 1.2.3'*) ;;
    *) fail "happy: the --version literal was not stamped" ;;
  esac
  case "${notes}" in
    *"Notes for one two three."*) ;;
    *) fail "happy: notes missing the 1.2.3 body: ${notes}" ;;
  esac
  case "${notes}" in
    *"Older release"*) fail "happy: notes leaked the older 0.9.0 section" ;;
  esac
  case "${notes}" in
    *"https://mboworks.github.io/xff/site/tag/v1.2.3/"*) ;;
    *) fail "happy: notes missing the versioned website: ${notes}" ;;
  esac
  case "${notes}" in
    *"https://mboworks.github.io/xff/releases/1.2.3/"*) ;;
    *) fail "happy: notes missing the versioned HTML reference: ${notes}" ;;
  esac
  case "${notes}" in
    *"https://mboworks.github.io/xff/releases/1.2.3/XFF.md"*) ;;
    *) fail "happy: notes missing the versioned XFF.md link: ${notes}" ;;
  esac
  case "${notes}" in
    *"https://mboworks.github.io/xff/coverage/tag/1.2.3/"*) ;;
    *) fail "happy: notes missing the versioned coverage link: ${notes}" ;;
  esac
  case "${notes}" in
    *"XFF_VERSION=v1.2.3"*"releases/download/\${XFF_VERSION}/\${asset}"*) ;;
    *) fail "happy: notes missing the reusable versioned Linux download: ${notes}" ;;
  esac
  case "${notes}" in
    *"releases/download/\${XFF_VERSION}/xff-macos-arm64"*) ;;
    *) fail "happy: notes missing the reusable versioned macOS download: ${notes}" ;;
  esac
  # shellcheck disable=SC2016  # literal generated shell text
  case "${notes}" in
    *'XFF_PATH_TEMP="$(mktemp -d "${TMPDIR:-/tmp}/xff-install.XXXXXX")"'*'XFF_PATH_TEMP="$(mktemp -d "${TMPDIR:-/tmp}/xff-install.XXXXXX")"'*) ;;
    *) fail "happy: each platform must use a unique temporary download directory: ${notes}" ;;
  esac
  # shellcheck disable=SC2016  # literal generated shell text
  case "${notes}" in
    *'trap '\''rm -rf "${XFF_PATH_TEMP}"'\'' EXIT'*'cd "${XFF_PATH_TEMP}"'*'trap '\''rm -rf "${XFF_PATH_TEMP}"'\'' EXIT'*'cd "${XFF_PATH_TEMP}"'*) ;;
    *) fail "happy: each platform must download in and clean its temporary directory: ${notes}" ;;
  esac
  case "${notes}" in
    *"for name in xff xff_full"*"  \${asset}$"*"sha256sum -c -"*) ;;
    *) fail "happy: notes do not verify both Linux binaries: ${notes}" ;;
  esac
  case "${notes}" in
    *" xff-macos-arm64$"*"shasum -a 256 -c -"*" xff_full-macos-arm64$"*"shasum -a 256 -c -"*) ;;
    *) fail "happy: notes do not verify both macOS binaries: ${notes}" ;;
  esac
  # shellcheck disable=SC2016  # literal generated shell text
  case "${notes}" in
    *'install -m 0755 "${asset}" "${XFF_PATH_BIN}/${name}"'*) ;;
    *) fail "happy: notes missing executable installation: ${notes}" ;;
  esac
  # shellcheck disable=SC2016  # literal generated shell text
  case "${notes}" in
    *'"${XFF_PATH_BIN}/xff" --pager=never --man > "${XFF_PATH_MAN}/xff.1"'*) ;;
    *) fail "happy: notes missing generated man-page installation: ${notes}" ;;
  esac
  case "${notes}" in
    *"\\\${XFF_VERSION}"*) fail "happy: generated commands escape XFF_VERSION instead of expanding it" ;;
  esac
  # Execute the selection logic from the actual published snippet. Keep the
  # loader, CPU inventory and OS independent of this test's host.
  sed -n '/^case .*uname -sm/,/^esac$/p' <<<"${notes}" \
    | sed 's|/lib64/ld-linux-x86-64.so.2|loader|g; s|/proc/cpuinfo|cpuinfo|g' >"${root}/selector"
  cat >"${root}/check" <<'EOF'
set -eu
uname() { echo "${host}"; }
getconf() { echo "glibc ${version}"; }
loader() { echo "x86-64-${isa} (supported, searched)"; }
version="$1"
isa="$2"
host="${3:-Linux x86_64}"
source ./selector
echo "${target}"
EOF
  printf 'flags : cx16 lahf_lm popcnt pni sse4_1 sse4_2 ssse3\n' >"${root}/cpuinfo"
  if [[ "$(cd "${root}" && bash check 2.39 v3)" != linux-x86_64-v3-optimized ||
  "$(cd "${root}" && bash check 2.38 v3)" != linux-x86_64-v2-portable ||
  "$(cd "${root}" && bash check 2.39 v2)" != linux-x86_64-v2-portable ||
  "$(cd "${root}" && bash check unknown v3)" != linux-x86_64-v2-portable ]]; then
    fail "installer selected the wrong Linux profile"
  fi
  for arch in aarch64 arm64; do
    if [[ "$(cd "${root}" && bash check unknown v2 "Linux ${arch}")" != linux-arm64-portable ]]; then
      fail "installer selected the wrong ARM64 profile"
    fi
  done
  for host in "Linux armv7l" "Linux aarch64_be" "Darwin arm64"; do
    if (cd "${root}" && bash check 2.39 v3 "${host}") >/dev/null 2>&1; then
      fail "installer accepted ${host}"
    fi
  done
  printf 'flags : cx16 popcnt\n' >"${root}/cpuinfo"
  if (cd "${root}" && bash check 2.38 v2) >/dev/null 2>&1; then
    fail "installer accepted a CPU without x86-64-v2"
  fi
}

# 4. Documentation generation compiles xff code, so it must use the same Clang
#    toolchain as the release binaries and coverage job. GCC remains confined to
#    the explicitly named compatibility job in main.yml.
test_release_reference_uses_clang() {
  workflow="${HERE}/../.github/workflows/release.yml"
  if [ "$(count_lines_with 'bazel build --config=clang --config=xff_docs //xff/cli:xff_reference_gen' "${workflow}")" -ne 1 ]; then
    fail "release workflow: reference generation must build exactly once with Clang"
  fi
}

# 5. Published binaries use the named release configuration and the shared staging script. This
#    prevents the ordinary test jobs and tag workflow from quietly growing separate flag sets.
test_release_binaries_use_shared_configuration_and_staging() {
  release_workflow="${HERE}/../.github/workflows/release.yml"
  main_workflow="${HERE}/../.github/workflows/main.yml"
  builder="${HERE}/build_release.sh"
  for workflow in "${release_workflow}" "${main_workflow}"; do
    expected=1
    if [[ "${workflow}" == "${main_workflow}" ]]; then
      expected=3
    fi
    if [ "$(count_lines_with 'tools/build_release.sh' "${workflow}")" -ne "${expected}" ]; then
      fail "${workflow}: build and smoke-test using the same release script"
    fi
    if [ "$(count_lines_with '          path: dist/*' "${workflow}")" -ne "${expected}" ]; then
      fail "${workflow}: must upload binaries and debug archives"
    fi
  done
  for profile in portable optimized arm64 macos; do
    if [ "$(count_lines_with "profile: ${profile}" "${release_workflow}")" -ne 1 ]; then
      fail "missing or duplicated release profile: ${profile}"
    fi
  done
  for workflow in "${release_workflow}" "${main_workflow}"; do
    if [[ "$(count_lines_with 'ubuntu-24.04-arm' "${workflow}")" -ne 1 ]]; then
      fail "${workflow}: missing native ARM64 release build"
    fi
  done
  if [[ "$(count_lines_with 'common:linux_arm64_portable --config=clang_release --features=xff_musl' "${HERE}/../.bazelrc")" -ne 1 ||
  "$(count_lines_with 'config=linux_arm64_portable' "${builder}")" -ne 1 ||
  "$(count_lines_with 'target=linux-arm64-portable' "${builder}")" -ne 1 ]]; then
    fail "missing ARM64 musl release configuration"
  fi
  for config in linux_portable linux_optimized; do
    cpu="${config}"
    if [[ "${config}" == linux_optimized ]]; then
      cpu=linux_optimized_cpu
    fi
    isa="$(sed -n "s/^common:${cpu} .*--copt=-march=x86-64-\\(v[23]\\) .*/\\1/p" "${HERE}/../.bazelrc")"
    target="linux-x86_64-${isa}-${config#linux_}"
    for file in "${builder}" "${release_workflow}" "${HERE}/release_prep.sh"; do
      if [[ -z "${isa}" || "$(count_lines_with "${target}" "${file}")" -eq 0 ]]; then
        fail "${file}: missing target matching ${config} ISA: ${target}"
      fi
    done
    if [[ "$(count_lines_with "common:${config} --config=clang_release" "${HERE}/../.bazelrc")" -ne 1 ]]; then
      fail "${config} must use the production LTO configuration"
    fi
  done
  # shellcheck disable=SC2016  # literal release builder variables
  for required in '//xff/cli:xff //xff/cli:xff_full' 'bazel cquery' 'executable xff)' 'executable xff_full)' \
    '--fdo_instrument=' '--copt=-fprofile-update=atomic' '@llvm_toolchain_llvm//:llvm-profdata' \
    '${tools}/release_pgo.py' '--fdo_optimize=' '--linkopt=-Wl,--lto-O3' '--linkopt=-fsplit-machine-functions' \
    '.text.unlikely' '__llvm_prf_cnts' '@-ftemporal-profile' \
    '--inject_repository=xff_training=' '--//xff/cli:startup_profile=@xff_training//:profile' \
    '${tools}/stage_release_artifacts.sh' '${tools}/release_smoke.py' 'macos-arm64'; do
    if [[ "$(count_lines_with "${required}" "${builder}")" -ne 1 ]]; then
      fail "shared release builder missing ${required}"
    fi
  done
  # shellcheck disable=SC2016  # literal workflow shell variables
  for required in 'for name in xff xff_full' '${name}-${target}.tar.zst' 'sha256sum "${assets[@]}" > SHA256SUMS' \
    'macos-arm64' 'linux-arm64-portable' 'subject-path: dist/*'; do
    if [[ "$(count_lines_with "${required}" "${release_workflow}")" -ne 1 ]]; then
      fail "release workflow must include ${required}"
    fi
  done
  if [ "$(count_lines_with 'flags: "--config=clang_opt"' "${main_workflow}")" -ne 1 ]; then
    fail "main workflow: default tests must use optimized native links"
  fi
  if [ "$(count_lines_with 'bazel test //xff/cli:all --config=xff_docs' "${main_workflow}")" -ne 0 ]; then
    fail "main workflow: release validation must not add a second bazel test invocation"
  fi
}

# 6. The release config turns on one target-level switch, and only the two published ELF binaries
#    consume the optimized LLD flags. This keeps Mach-O, host tools, and unrelated test links out of
#    the ELF optimization boundary while ensuring lean and full releases cannot drift.
test_release_elf_link_optimizations_are_scoped() {
  bazelrc="${HERE}/../.bazelrc"
  root_build="${HERE}/../xff/BUILD.bazel"
  cli_build="${HERE}/../xff/cli/BUILD.bazel"
  if [ "$(count_lines_with 'common:release --//xff:xff_release_elf_link_optimizations=True' "${bazelrc}")" -ne 1 ]; then
    fail "release config: must enable the ELF linker-optimization switch exactly once"
  fi
  if [ "$(count_lines_with 'xff_release_elf_link_optimizations=' "${bazelrc}")" -ne 1 ]; then
    fail "release config: portable builds must inherit the release linker optimizations"
  fi
  if [[ "$(count_lines_with 'constraint_values = ["@platforms//os:linux"]' "${root_build}")" -ne 2 ||
  "$(count_lines_with '{"features": "xff_musl"}' "${root_build}")" -ne 1 ]]; then
    fail "release config: specialize Linux linker optimizations for the musl toolchain"
  fi
  if [[ "$(count_lines_with '"//xff:release_musl_link_optimizations": ELF_OPTIMIZATIONS,' "${cli_build}")" -ne 1 ||
  "$(count_lines_with 'ELF_OPTIMIZATIONS + ["-Wl,-z,pack-relative-relocs"]' "${cli_build}")" -ne 1 ]]; then
    fail "release config: only the glibc link should pack relative relocations"
  fi
  # shellcheck disable=SC2016  # literal Bazel location expansion
  for option in '-Wl,-O2' '-Wl,--icf=safe' 'fat_lto_link' 'preserve_text_sections' '-Wl,-z,pack-relative-relocs' \
    '-Wl,--irpgo-profile=$(location :startup_profile)' '-Wl,--bp-startup-sort=function'; do
    if [ "$(count_lines_with "${option}" "${cli_build}")" -ne 1 ]; then
      fail "release config: ${option} must be declared exactly once"
    fi
  done
  local release_features
  release_features="$(sed -n '/^RELEASE_FEATURES = select(/,/^})/p' "${cli_build}" | tr -d '[:space:]')"
  if [ "$(count_lines_with 'features = RELEASE_FEATURES' "${cli_build}")" -ne 2 ] \
    || [[ "${release_features}" != *'":linux_production":["fat_lto_link","preserve_text_sections"'* ]]; then
    fail "release config: both primary links must enable full LTO and preserve text sections"
  fi
  if [ "$(count_lines_with 'linkopts = RELEASE_ELF_LINKOPTS' "${cli_build}")" -ne 2 ]; then
    fail "release config: lean and full binaries must share the optimized ELF linkopts"
  fi
  if [ "$(count_lines_with 'additional_linker_inputs = [":startup_profile"]' "${cli_build}")" -ne 2 ]; then
    fail "release config: declare the startup profile on both CLI links"
  fi
}

# Return the complete setup-bazel refs from workflow steps, including quoted uses values.
setup_bazel_refs() {
  local line use
  local uses_pattern='^[[:space:]]*(-[[:space:]]*)?uses:[[:space:]]*([^[:space:]]+)'
  while IFS= read -r line || [[ -n "${line}" ]]; do
    if [[ "${line}" =~ ${uses_pattern} ]]; then
      use="${BASH_REMATCH[2]}"
      use="${use#\"}"
      use="${use%\"}"
      use="${use#\'}"
      use="${use%\'}"
      case "${use}" in
        bazel-contrib/setup-bazel | bazel-contrib/setup-bazel@) printf '%s\n' 'unpinned' ;;
        bazel-contrib/setup-bazel@*) printf '%s\n' "${use#*@}" ;;
      esac
    fi
  done <"$1"
}

# Main CI owns the intended release pin. Check exact equality everywhere so an upgrade needs
# only workflow edits. setup-bazelisk's unconditional legacy cache remains forbidden.
check_workflows_use_setup_bazel() {
  local workflows="$1" main_refs intended_version workflow refs ref
  if [[ ! -f "${workflows}/main.yml" ]]; then
    echo 'workflows: main.yml must declare the intended setup-bazel version' >&2
    return 1
  fi
  main_refs="$(setup_bazel_refs "${workflows}/main.yml")"
  intended_version="${main_refs%%$'\n'*}"
  if [[ ! "${intended_version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo 'workflow main.yml: setup-bazel must pin a full X.Y.Z release version' >&2
    return 1
  fi
  for workflow in "${workflows}"/*.yml "${workflows}"/*.yaml; do
    [[ -f "${workflow}" ]] || continue
    if [ "$(count_lines_with 'bazelbuild/setup-bazelisk' "${workflow}")" -ne 0 ]; then
      echo "workflow $(basename "${workflow}"): setup-bazelisk must not be used" >&2
      return 1
    fi
    refs="$(setup_bazel_refs "${workflow}")"
    [[ -n "${refs}" ]] || continue
    while IFS= read -r ref; do
      if [[ "${ref}" != "${intended_version}" ]]; then
        echo "workflow $(basename "${workflow}"): setup-bazel@${ref} must match main.yml's intended version ${intended_version}" >&2
        return 1
      fi
    done <<<"${refs}"
  done
}

test_workflows_use_setup_bazel() {
  local out
  if ! out="$(check_workflows_use_setup_bazel "${HERE}/../.github/workflows" 2>&1)"; then
    fail "${out}"
  fi
}

test_setup_bazel_version_validation() {
  local root version out
  root="$(mktemp -d)"
  trap 'rm -rf "${root}"' RETURN
  # A coordinated upgrade must pass without changing the checker. Exercise both YAML suffixes,
  # multiple occurrences, quoting, and a comment containing an unrelated action ref.
  for version in 0.19.1 0.19.2 12.34.56; do
    printf '  - uses: bazel-contrib/setup-bazel@%s\n' "${version}" "${version}" >"${root}/main.yml"
    printf '  - name: Setup Bazel\n    uses: "bazel-contrib/setup-bazel@%s" # release\n' "${version}" >"${root}/release.yml"
    printf "  - uses: 'bazel-contrib/setup-bazel@%s'\n" "${version}" >"${root}/fuzz.yaml"
    printf '# - uses: bazel-contrib/setup-bazel@unrelated\n' >>"${root}/main.yml"
    if ! out="$(check_workflows_use_setup_bazel "${root}" 2>&1)"; then
      fail "consistent setup-bazel upgrade to ${version}: ${out}"
    fi
  done
  # Prefix matches must not pass: every occurrence must equal the intended version exactly.
  for version in 12.34.5 12.34.560 main; do
    printf '  - uses: bazel-contrib/setup-bazel@%s\n' "${version}" >"${root}/release.yml"
    if out="$(check_workflows_use_setup_bazel "${root}" 2>&1)"; then
      fail "mixed setup-bazel refs: accepted ${version} alongside 12.34.56"
    else
      case "${out}" in
        *"release.yml"*"intended version 12.34.56"*) ;;
        *) fail "mixed setup-bazel diagnostic: ${out}" ;;
      esac
    fi
  done
  printf '  - uses: bazel-contrib/setup-bazel@12.34.56\n' >"${root}/release.yml"
  printf '  - uses: bazel-contrib/setup-bazel@\n' >>"${root}/release.yml"
  if check_workflows_use_setup_bazel "${root}" >/dev/null 2>&1; then
    fail 'empty setup-bazel ref outside main.yml must fail'
  fi
  printf '  - uses: bazel-contrib/setup-bazel@12.34.56\n' >"${root}/release.yml"
  printf '  - uses: bazel-contrib/setup-bazel@12.34.57\n' >"${root}/fuzz.yaml"
  if check_workflows_use_setup_bazel "${root}" >/dev/null 2>&1; then
    fail 'mixed setup-bazel refs in .yaml workflows must fail'
  fi
  printf '  - uses: bazel-contrib/setup-bazel@12.34.56\n' >"${root}/fuzz.yaml"
  printf '  - uses: bazelbuild/setup-bazelisk@v1\n' >>"${root}/release.yml"
  if check_workflows_use_setup_bazel "${root}" >/dev/null 2>&1; then
    fail 'legacy setup-bazelisk must remain forbidden'
  fi
  printf '  - uses: bazel-contrib/setup-bazel@12.34.56\n' >"${root}/release.yml"
  printf '  - uses: bazel-contrib/setup-bazel@12.34.57\n' >>"${root}/main.yml"
  if check_workflows_use_setup_bazel "${root}" >/dev/null 2>&1; then
    fail 'mixed setup-bazel refs within main.yml must fail'
  fi
  # Agreement alone is insufficient: main CI must specify a full release version.
  for version in main latest 12.34 ''; do
    printf '  - uses: bazel-contrib/setup-bazel@%s\n' "${version}" >"${root}/main.yml"
    cp "${root}/main.yml" "${root}/release.yml"
    cp "${root}/main.yml" "${root}/fuzz.yaml"
    if check_workflows_use_setup_bazel "${root}" >/dev/null 2>&1; then
      fail "invalid intended setup-bazel ref: accepted '${version}'"
    fi
  done
  printf '  - uses: actions/checkout@v7\n' >"${root}/main.yml"
  if check_workflows_use_setup_bazel "${root}" >/dev/null 2>&1; then
    fail 'missing intended setup-bazel ref must fail'
  fi
  mkdir "${root}/empty"
  if check_workflows_use_setup_bazel "${root}/empty" >/dev/null 2>&1; then
    fail 'missing main.yml must fail'
  fi
}

test_guard_rejects_mismatched_tag
test_guard_rejects_nonversion_tag
test_happy_path_stamps_and_emits_notes
test_release_reference_uses_clang
test_release_binaries_use_shared_configuration_and_staging
test_release_elf_link_optimizations_are_scoped
test_workflows_use_setup_bazel
test_setup_bazel_version_validation

if [ "${FAILED}" -ne 0 ]; then
  echo "release_prep_test: FAILED" >&2
  exit 1
fi
echo "release_prep_test: all tests passed"
