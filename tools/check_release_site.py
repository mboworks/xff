#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Check release-site mappings locally without GitHub credentials or image downloads."""

from pathlib import Path

import mistune

import release_site as site


class MappingCheck(site.Links):
    """Use the publisher's link resolution without fetching or writing assets."""

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "href" and value is not None:
                self.rewrite(value)


def check(source):
    source = source.resolve()
    config, _ = site.configuration(source)
    destinations = site.tracked_documents(source, config)
    sha = site.git(source, "rev-parse", "HEAD")
    markdown = mistune.create_markdown(escape=False, plugins=["table", "strikethrough", "url"])
    for document in config["pages"]:
        parser = MappingCheck(source, None, document, destinations, "mboworks/xff", sha, "0.0.0-verification")
        parser.feed(markdown((source / document).read_text()))
        parser.close()


if __name__ == "__main__":
    try:
        check(Path.cwd())
    except (OSError, ValueError) as error:
        raise SystemExit(f"release-site.json: {error}") from error
