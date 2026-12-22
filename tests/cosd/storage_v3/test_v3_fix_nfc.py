"""Audit S2-11: canonical JSON is NFC, so canonically equivalent text has one form and one hash."""
from __future__ import annotations

import sys
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import V3Test

from cosd.canonical_json import JsonError, canonical_json, json_hash

NFC = "\u00e9"
NFD = "e\u0301"


class CanonicalNfcTests(V3Test):
    def test_nfc_and_nfd_give_identical_text_and_hash(self):
        composed = {NFC: [NFC, {"k" + NFC: NFC}], "z": "1"}
        decomposed = {"z": "1", NFD: [NFD, {"k" + NFD: NFD}]}
        a = canonical_json(composed, name="v")
        b = canonical_json(decomposed, name="v")
        self.assertEqual(a, b)
        self.assertEqual(json_hash(a), json_hash(b))
        self.assertTrue(unicodedata.is_normalized("NFC", b))

    def test_keys_are_sorted_after_normalization(self):
        # NFD "e + accent" sorts before "f"; its NFC form U+00E9 sorts after it
        self.assertEqual(canonical_json({NFD: 1, "f": 2}, name="v"), '{"f":2,"\u00e9":1}')

    def test_two_keys_that_normalize_to_the_same_key_are_rejected(self):
        with self.assertRaises(JsonError) as cm:
            canonical_json({NFC: 1, NFD: 2}, name="v")
        self.assertEqual(cm.exception.code, "invalid_json")

    def test_stored_json_is_nfc(self):
        mission = self.make_mission(scope={NFD: NFD})
        row = self.db.query_one("SELECT scope_json FROM missions WHERE mission_id = ?", (mission["mission_id"],))
        self.assertEqual(row["scope_json"], '{"\u00e9":"\u00e9"}')


if __name__ == "__main__":
    unittest.main()
