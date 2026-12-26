# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0
"""Exercise the offline Markdown parser with the release publisher's link rules."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import check_release_site
import release_site as site


class CheckReleaseSiteTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name)
        (self.source / "docs").mkdir()
        (self.source / "docs/guide.md").write_text("[Home](../README.md)")
        (self.source / "docs/draft.md").write_text("Unpublished")
        self.config = {"pages": {"README.md": "index.html", "docs/guide.md": "guide.html"}}

    def check(self, text):
        (self.source / "README.md").write_text(text)
        (self.source / "release-site.json").write_text(json.dumps(self.config))
        tracked = "\0".join(["README.md", "docs/guide.md", "docs/draft.md"])
        with (mock.patch.object(site, "git", side_effect=[tracked, "abcdef"]),
              mock.patch.object(site, "render", side_effect=AssertionError("online render")),
              mock.patch.object(site, "urlopen", side_effect=AssertionError("image download"))):
            check_release_site.check(self.source)

    def test_adding_the_mapping_resolves_a_link_to_a_tracked_report(self):
        text = "[Read the report](docs/draft.md#results)"
        with self.assertRaisesRegex(ValueError, "README.md: linked Markdown has no page mapping: docs/draft.md"):
            self.check(text)
        self.config["pages"]["docs/draft.md"] = "reports/results.html"
        self.check(text)

    def test_resolves_reference_html_and_repository_links(self):
        for text in (
            "[Report][ref]\n\n[ref]: /docs/draft.md?raw#section",
            '<a href="docs/%64raft.md">Report</a>',
            "[Report](https://github.com/mboworks/xff/blob/main/docs/draft.md)",
            "| Report |\n| --- |\n| [Read](docs/draft.md) |",
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "no page mapping: docs/draft.md"):
                self.check(text)

    def test_unmapped_directory_readme_and_missing_source(self):
        (self.source / "docs/README.md").write_text("Directory")
        with self.assertRaisesRegex(ValueError, "no page mapping: docs/README.md"):
            self.check("[Docs](docs/)")
        self.config["pages"]["docs/README.md"] = "docs.html"
        with self.assertRaisesRegex(ValueError, "untracked.*docs/README.md"):
            self.check("[Docs](docs/)")

    def test_ignores_code_examples_and_images_and_allows_generated_pages(self):
        self.config["generated_html"] = {"docs/draft.md": {"source": "guide.html", "destination": "api.html"}}
        self.check("""[Generated](docs/draft.md) ![Badge](https://example.org/image.png)
[External](https://example.org/draft.md) [Source](tools/release_site.py)
`[Example](missing.md)`

```md
[Example](missing.md)
```
""")


if __name__ == "__main__":
    unittest.main()
