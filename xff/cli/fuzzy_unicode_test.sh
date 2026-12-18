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
# End-to-end test of -fuzzy / -ifuzzy: the subsequence match, its case rules, and the find-style
# rejection. Runs with --exact throughout where case matters, because the xff default folds case on
# a case-folding volume (APFS / NTFS) and the result would otherwise differ per platform.

set -euo pipefail

# shellcheck disable=SC1090,SC1091,SC2154
source "${mboworks_bashtest}"

# `test_tmpdir` allocates each tree under bashtest's managed scratch root. Its random suffix keeps
# test names out of printed paths, where a name could accidentally satisfy a negative assertion.

_xff_bin() {
  local bin="${TEST_SRCDIR}/${TEST_WORKSPACE}/xff/cli/testing/xff"
  if [[ ! -x "${bin}" ]]; then
    bin="$(find "${TEST_SRCDIR}" -type f -name xff -path '*xff/cli/testing/xff' 2>/dev/null | head -1)"
  fi
  echo "${bin}"
}

test::fuzzy_unicode_matching_uses_utf8_characters_and_full_case_folding() {
  local root out
  root="$(test_tmpdir tree)"
  : >"${root}/upper-É"
  : >"${root}/lower-é"
  : >"${root}/Ã©"
  : >"${root}/Straße"
  out="$("$(_xff_bin)" --exact "${root}" -type f -ifuzzy é)"
  expect_output_contains "/upper-É" "${out}"
  expect_output_contains "/lower-é" "${out}"
  expect_output_not_contains "/Ã©" "${out}"
  out="$("$(_xff_bin)" --exact "${root}" -type f -ifuzzy STRASSE)"
  expect_output_contains "Straße" "${out}"
}

test::fuzzy_smart_case_recognizes_unicode_uppercase() {
  local root out
  root="$(test_tmpdir tree)"
  : >"${root}/upper-É"
  : >"${root}/lower-é"
  out="$("$(_xff_bin)" --exact --case=smart "${root}" -type f -fuzzy É)"
  expect_output_contains "/upper-É" "${out}"
  expect_output_not_contains "/lower-é" "${out}"
  out="$("$(_xff_bin)" --exact --case=smart "${root}" -type f -fuzzy é)"
  expect_output_contains "/upper-É" "${out}"
  expect_output_contains "/lower-é" "${out}"
}

test::auto_canonical_equivalence_and_short_accent_variants() {
  local root out
  root="$(test_tmpdir tree)"
  # U+0301 is an invisible combining acute accent, made explicit here.
  : >"${root}/cafe"$'\314\201'
  : >"${root}/e"
  out="$("$(_xff_bin)" --exact "${root}" -type f -fuzzy:auto café --format=tsv --columns=fuzzy,name)"
  expect_output_contains "100" "${out}"
  out="$("$(_xff_bin)" --exact --fuzzy "${root}" -type f -fuzzy é --format=tsv --columns=fuzzy,name)"
  expect_output_contains "75" "${out}"
  expect_output_contains "e" "${out}"
}

test_runner
