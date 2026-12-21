# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Release series available to historical CI measurements."""

from datetime import datetime

# Pin historical GNU/Linux builds to the distribution with the required runtime.
RUNNERS = {
    'linux': ('ubuntu-24.04', 'x86_64'),
    'macos': ('macos-latest', 'arm64'),
    'linux_portable': ('ubuntu-24.04', 'x86_64'),
    'linux_arm64': ('ubuntu-24.04-arm', 'aarch64'),
}
ORIGINAL = ('linux', 'macos')

# First main merges with continuous measurements for each additional series.
# Merge order can differ from PR number order. Both the GitHub inventory and
# the Git planners use UTC instants, including the introducing merge itself.
FIRST_PAIR = 'e61c6212553e47380fcd1093b68ecddb0ec284cd'
PORTABLE_START = datetime.fromisoformat('2026-12-19T14:23:30+00:00')  # #1185
ARM64_START = datetime.fromisoformat('2026-12-19T23:42:08+00:00')  # #1188
STARTS = {'linux_portable': PORTABLE_START, 'linux_arm64': ARM64_START}


def has_release_pair(date):
    return datetime.fromisoformat(date) >= PORTABLE_START


def available(platform, date):
    return platform in ORIGINAL or datetime.fromisoformat(date) >= STARTS[platform]
