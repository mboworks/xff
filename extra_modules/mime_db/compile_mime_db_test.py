#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
# SPDX-License-Identifier: Apache-2.0

"""Checks for the normalized build input. User files follow their own JSON rules."""

import json
import unittest

import compile_mime_db


class CompileMimeDbTest(unittest.TestCase):
    def test_order_independent(self):
        sample = {
            "text/z": {"source": "vendor", "extensions": ["z"], "compressible": False},
            "text/a": {"source": "vendor", "extensions": ["a"], "charset": "UTF-8"},
            "text/b": {"extensions": []},
        }
        self.assertEqual(
            compile_mime_db.generate(sample, "test"),
            compile_mime_db.generate(dict(reversed(sample.items())), "test"),
        )

    def test_duplicate_keys(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            json.loads('{"text/a":{},"text/a":{}}', object_pairs_hook=compile_mime_db.unique_object)

    def test_rejects_ambiguous_or_non_normalized_data(self):
        for invalid in (
            {},
            {"invalid": {}},
            {"a/": {}},
            {"a/b/c": {}},
            {"text/A": {}},
            {"text/a": None},
            {"text/a": {"new": 0}},
            {"text/a": {"charset": "x\0y"}},
            {"text/a": {"source": 2}},
            {"text/a": {"compressible": 1}},
            {"text/a": {"extensions": "abc"}},
            {"text/a": {"extensions": ["a"]}, "text/b": {"extensions": ["a"]}},
            *({"text/a": {"extensions": [ext]}} for ext in (None, "", ".x", "A", "x/y", "x\0y")),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                compile_mime_db.generate(invalid, "test")


if __name__ == "__main__":
    unittest.main()
