"""Audit S2-1 (and S2-4): canonical JSON takes only string keys and has a bounded, iterative walk."""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import V3Test

from cosd.canonical_json import JsonError, canonical_json


def shared_dag(levels: int) -> dict:
    node: dict = {}
    for _ in range(levels):
        node = {"l": node, "r": node}
    return node


class CanonicalKeyAndBoundTests(V3Test):
    def rejected(self, value, code: str = "invalid_json", **kw) -> str:
        with self.assertRaises(JsonError) as cm:
            canonical_json(value, name="v", **kw)
        self.assertEqual(cm.exception.code, code)
        return str(cm.exception)

    def test_non_string_keys_are_rejected_anywhere_in_the_tree(self):
        for bad in (
            {1: "a"},
            {2: "x", 10: "y"},
            {True: "t"},
            {None: "n"},
            {1.5: "f"},
            {"a": {"b": {1: "nested"}}},
            {"a": [0, {None: 1}]},
            {"a": ({False: 1},)},
        ):
            with self.subTest(bad=repr(bad)):
                self.rejected(bad)
        self.refused(self.projects.create_project("p", metadata={1: "a"}), "invalid_json")

    def test_a_shared_reference_dag_is_rejected_quickly(self):
        dag = shared_dag(26)
        started = time.monotonic()
        self.rejected(dag, "json_too_large")
        self.assertLess(time.monotonic() - started, 0.9)

    def test_the_node_budget_applies_even_when_the_byte_limit_would_allow_it(self):
        row = [0] * 1000
        message = self.rejected([row] * 200, "json_too_large", kind=list, max_bytes=10**9)
        self.assertIn("values", message)
        self.rejected([0] * 200_000, "json_too_large", kind=list, max_bytes=10**9)

    def test_a_repeated_long_string_is_refused_before_it_is_serialized(self):
        big = "x" * 1_000_000
        started = time.monotonic()
        self.rejected([big] * 50_000, "json_too_large", kind=list)
        self.assertLess(time.monotonic() - started, 0.9)

    def test_cycles_are_rejected(self):
        loop: dict = {}
        loop["me"] = loop
        self.assertIn("contains itself", self.rejected(loop))
        ring: list = [1]
        ring.append({"back": ring})
        self.assertIn("contains itself", self.rejected(ring, kind=list))

    def test_shared_but_acyclic_references_are_still_allowed(self):
        leaf = {"a": 1}
        self.assertEqual(canonical_json({"x": leaf, "y": leaf}, name="v"), '{"x":{"a":1},"y":{"a":1}}')


if __name__ == "__main__":
    unittest.main()
