"""Operator recovery acceptance, using real one-time grant SQL without a network."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import check_blocked_memory as run
from check_learning_scenarios import STAGES


def event(name, **data):
    return "event: " + name + "\ndata: " + json.dumps(data) + "\n\n"


REJECTED = dict(status="failed", build=run.BUILD, error="已保留输入资料", rejection="format",
                memory_saved=True, memory_source="student_only")


class BlockedMemory(unittest.TestCase):
    def test_rejects_leaked_drafts_and_false_receipts(self):
        for bad in (dict(score=100), dict(memory_saved=False), dict(memory_source="teacher"),
                    dict(build="old"), dict(_student_input="secret"), dict(error="429 已保留")):
            with self.assertRaises(RuntimeError):
                run._blocked(event("done", **{**REJECTED, **bad}))
        with self.assertRaises(RuntimeError):
            run._blocked(event("presentation", content="draft") + event("done", **REJECTED))
        for wrong in ("同时参加两个社团的概率为80%。", "至少参加一个的概率并非80%。", "不知道。"):
            self.assertFalse(run._restated(wrong))
        self.assertFalse(run._verified_submission(run.QUESTIONS[0], [{"note":run.STUDENT_NOTE + "额外编入的文字"}], []))

    def test_budget_login_receipt_and_cleanup(self):
        rows = self.exercise()
        self.assertEqual([r["status"] for r in rows], ["completed", "failed", "completed"])
        self.assertTrue(rows[1]["no_grade"] and rows[2]["restated"])
        self.assertTrue(all(not r["review"] for r in rows))

    def test_first_rejected_then_expected_block_and_recall_remain_independent(self):
        rows = self.exercise(1, saved=True)
        self.assertEqual([r["status"] for r in rows], ["failed", "failed", "completed"])
        self.assertIn("回答未通过证据复核", rows[0]["review"])
        self.assertEqual(rows[0]["memory_source"], "student_only")
        self.assertTrue(rows[1]["no_grade"])
        self.assertTrue(rows[2]["restated"] and rows[2]["memory_used"])

    def test_missing_first_note_never_passes_by_recalling_second(self):
        rows = self.exercise(1)
        self.assertEqual([r["notes"] for r in rows], [0, 1, 1])
        self.assertTrue(rows[0]["review"] and rows[1]["review"])
        self.assertTrue(rows[2]["restated"])

    def test_different_rejection_on_deliberate_probe(self):
        rows = self.exercise(2)
        self.assertEqual(rows[1]["rejection"], "evidence")
        self.assertNotIn("no_grade", rows[1])
        self.assertTrue(rows[1]["review"])

    def test_rejected_restatement_preserves_original_failure(self):
        rows = self.exercise(3)
        self.assertEqual(rows[-1]["status"], "failed")
        self.assertTrue(rows[-1]["restored"] and rows[-1]["review"])
        self.assertFalse(rows[-1]["restated"] or rows[-1]["memory_used"])

    def exercise(self, unexpected=0, saved=False):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        db.executescript((Path(__file__).resolve().parents[2] / "deploy/public_trial/schema.sql").read_text())
        query = lambda sql, args: db.execute(sql, args).fetchall()
        lessons, deleted = [], []

        def call(room, method, path, data=None, expected=200):
            if path == "health":
                return dict(live=True, connected=True, preview=False, version="x",
                            backend_version="x", acceptance_quota=1)
            if path == "register":
                room.notes = []
                return {"user_id": "u" + "f"*32}
            if path == "login":
                return {"user_id": room.uid}
            if method == "DELETE":
                deleted.append(room.uid)
            if path == "study":
                return {"enabled": True, "notes": list(room.notes)}
            if path != "teach/stream":
                self.assertNotIn(("X-PAEG-Quota", "acceptance"), room.http.addheaders)
                return {}
            self.assertIn(("X-PAEG-Quota", "acceptance"), room.http.addheaders)
            token = "qa:" + hashlib.sha256((room.uid + "|" + data["attempt_token"]).encode()).hexdigest()
            self.assertEqual(len(query("UPDATE inference_usage SET hits=0 WHERE hits=1 AND bucket=? RETURNING hits", [token])), 1)
            lessons.append(room.lesson)
            if len(lessons) == unexpected:
                failed = dict(status="failed", build=run.BUILD, error="未能通过证据复核。private-error",
                              rejection="evidence", memory_saved=saved)
                if saved:
                    room.notes.insert(0, dict(note=run.STUDENT_NOTE + "从全班随机选一人，参加摄影社的概率为60%，参加天文社的概率为35%"))
                    failed.update(memory_source="student_only")
                return event("done", **failed)
            if len(lessons) == 2:
                room.notes.insert(0, dict(note="学生提交（答复未送达，待核实）：" + run.SUPPLEMENT))
                return event("done", **REJECTED)
            if len(lessons) == 1:
                room.notes.append(dict(note="private-note"))
            else:
                self.assertNotIn("80%", str(data))
            return (event("presentation", content="至少参加一个社团的概率为80%。private-answer") +
                    event("done", status="completed", build=run.BUILD, memory_saved=len(lessons) == 1,
                          memory_used=len(lessons) > 1, model="deepseek", total_tokens=90,
                          inference_calls=2, teaching_stages=STAGES))

        with patch.object(run.Classroom, "call", call), contextlib.redirect_stdout(io.StringIO()) as log:
            self.assertEqual(run.run_recovery(query), bool(unexpected))
        self.assertEqual(len(lessons), 3)
        self.assertEqual(lessons[0], lessons[1])
        self.assertNotEqual(lessons[1], lessons[2])
        self.assertEqual(len(deleted), 1)
        self.assertFalse(query("SELECT * FROM inference_usage", []))
        for hidden in ["private-", "80%", *lessons, *deleted]:
            self.assertNotIn(hidden, log.getvalue())
        rows = [json.loads(line) for line in log.getvalue().splitlines() if line.startswith("{")]
        self.assertEqual([r["turn"] for r in rows], [1, 2, 3])
        return rows
