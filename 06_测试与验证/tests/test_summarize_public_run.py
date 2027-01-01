import json
from unittest import TestCase

from summarize_public_run import BUILD, manifest, measure, section


class CountRun(TestCase):
    def setUp(self):
        self.end = ["已删除临时账号，原会话读取画像返回 403。", "专用额度已使用 3 清理 3 残留 0 普通站点计数 20"]
        self.events = [
            dict(turn=1, build=BUILD, status="completed"),
            dict(turn=2, build=BUILD, status="failed", no_grade=True, memory_saved=True, memory_source="student_only"),
            dict(turn=3, build=BUILD, status="failed", restored=True, memory_used=False, restated=False)
        ]

    def receipt(self):
        return section("recovery", manifest()["recovery"], [json.dumps(r) for r in self.events] + self.end)

    def test_relogin_is_not_recall(self):
        row = self.receipt()
        self.assertEqual(row["delivered"], 1)
        self.assertTrue(row["withheld"] and row["protected"] and row["restored"])
        self.assertFalse(row["used"] or row["restated"])

    def test_reject_partial_or_mixed_inputs(self):
        self.assertEqual(sum(map(len, manifest().values())), 73)
        with self.assertRaises(ValueError):
            measure({})
        self.events[-1]["build"] = "earlier"
        with self.assertRaises(ValueError):
            self.receipt()

    def test_reject_bad_receipts(self):
        self.end[-1] = self.end[-1].replace("残留 0", "残留 1")
        with self.assertRaises(ValueError):
            self.receipt()

    def test_quoted_draft_is_not_delivered(self):
        event = json.dumps(dict(turn=1, build=BUILD, question="Q", answer="A", rejection="format"))
        end = [self.end[0], "专用额度已使用 1 清理 1 残留 0 普通站点计数 20"]
        self.assertEqual(section("sample", ["Q"], [event, *end])["delivered"], 0)
        with self.assertRaises(ValueError):
            section("sample", ["changed"], [event, *end])
