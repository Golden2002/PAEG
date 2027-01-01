"""Offline checks for the reviewed corpus, independent of model responses."""
from collections import Counter
from pathlib import Path
import re
import unittest

from services.educator_corpus import CARDS, CORE, VERSION


class EducatorCorpusTests(unittest.TestCase):
    def test_core_keeps_identity_truthfulness_and_refusal(self):
        self.assertRegex(VERSION, r"^\d+\.\d+(?:\.\d+)?$")
        self.assertIn("Émile Novis", CORE)
        self.assertLessEqual(len(CORE), 450)
        for phrase in ("人工智能教师", "不冒充", "学生可以拒绝", "独立核查", "我说错时", "改正", "停下"):
            self.assertIn(phrase, CORE)

    def test_balanced_readings_with_distinct_pedagogical_choices(self):
        counts = Counter(row["thinker"] for row in CARDS.values())
        self.assertEqual(set(counts), {"weil", "husserl", "jonas"})
        self.assertGreaterEqual(min(counts.values()), 4)
        for field in ("principle", "practice", "risk"):
            self.assertEqual(len({row[field] for row in CARDS.values()}), len(CARDS))
        for thinker in counts:
            sources = {row["source"] for row in CARDS.values() if row["thinker"] == thinker}
            self.assertGreaterEqual(len(sources), 2)

    def test_selector_contract_and_prompt_budget(self):
        allowed = {
            "attention", "agency", "evidence", "bridge", "release", "transfer",
            "dialogue", "context", "care", "responsibility", "language", "memory",
        }
        used = set()
        for key, row in CARDS.items():
            with self.subTest(card=key):
                self.assertRegex(key, "^" + row["thinker"] + "_[a-z_]+$")
                self.assertIsInstance(row["tags"], tuple)
                self.assertTrue(row["tags"])
                self.assertEqual(len(set(row["tags"])), len(row["tags"]))
                self.assertTrue(set(row["tags"]) <= allowed)
                used.update(row["tags"])
                fields = [row[k] for k in ("source", "principle", "practice", "risk")]
                for value in fields:
                    self.assertTrue(value.strip())
                    self.assertNotRegex(value, r"[\r\n<>]")
                self.assertLessEqual(sum(map(len, fields)), 200)
        self.assertEqual(used, allowed)

    def test_reading_index_agrees_with_shipping_text(self):
        root = Path(__file__).resolve().parents[2]
        if not (root / "docs").is_dir() and not (root / ".git").exists():
            self.skipTest("Standalone runtime has no repository documentation")
        document = (root / "docs" / "教育者人格与双重主体性.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| `((?:weil|husserl|jonas)_\w+)` \| ([^|]+) \|", document, re.M)
        self.assertEqual(len(rows), len(CARDS))
        self.assertEqual(dict(rows), {key: row["source"] for key, row in CARDS.items()})
        self.assertIn("人格知识库 " + VERSION, document)


if __name__ == "__main__":
    unittest.main()
