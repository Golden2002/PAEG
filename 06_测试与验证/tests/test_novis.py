"""Offline educator probes. Exercise one-use grant accounting and terminal SSE validation."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import check_novis as run
from check_learning_scenarios import STAGES


def event(name, **data):
    return "event: " + name + "\ndata: " + json.dumps(data) + "\n\n"


BLOCK = dict(status="failed", build=run.BUILD, error="未能按本轮要求生成完整回答。private-error",
             rejection="format", memory_saved=False)


class NovisTests(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        schema = Path(__file__).resolve().parents[2] / "deploy/public_trial/schema.sql"
        db.executescript(schema.read_text())
        self.query = lambda sql, args=(): db.execute(sql, args).fetchall()
        self.calls, self.deleted, self.tokens, self.responses = [], [], set(), {}
        self.accounts = 0
        self.log = io.StringIO()

    def call(self, room, method, path, data=None, expected=200):
        if path == "health":
            return dict(live=True, connected=True, preview=False, version="x",
                        backend_version="x", acceptance_quota=1)
        if path == "register":
            self.accounts += 1
            return {"user_id": "u" + str(self.accounts)*32}
        if path == "login":
            return {"user_id":room.uid}
        if method == "DELETE":
            self.deleted.append(room.uid)
        if path != "teach/stream":
            self.assertNotIn(("X-PAEG-Quota","acceptance"), room.http.addheaders)
            return {}
        self.assertIn(("X-PAEG-Quota","acceptance"), room.http.addheaders)
        self.calls.append(data["concept"])
        attempt = data["attempt_token"]
        self.assertNotIn(attempt, self.tokens)
        self.tokens.add(attempt)
        key = "qa:" + hashlib.sha256((room.uid+"|"+attempt).encode()).hexdigest()
        spent = self.query("UPDATE inference_usage SET hits=0 WHERE bucket=? AND hits=1 RETURNING hits", [key])
        self.assertEqual(len(spent), 1)
        if len(self.calls) in self.responses:
            return self.responses[len(self.calls)]
        return (event("presentation", content="已收到。" + attempt) +
                event("done", status="completed", build=run.BUILD, profile_used=True,
                      scaffold=run.PROBES[self.accounts - 1][0], model="deepseek", total_tokens=90,
                      inference_calls=2, teaching_stages=STAGES,
                      educator=dict(signal="unknown", judgment="unobserved", skill="explain",
                                    evidence="none", tools=["corpus"])))

    def exercise(self):
        with patch.object(run.Classroom, "call", lambda room, *args, **kw:
                          self.call(room, *args, **kw)), contextlib.redirect_stdout(self.log):
            return run.run_educator(self.query)

    def tearDown(self):
        self.assertFalse(self.query("SELECT * FROM inference_usage", []))
        self.assertEqual(self.accounts, len(self.deleted))
        for hidden in ["private-", *self.tokens, *self.deleted]:
            self.assertNotIn(hidden, self.log.getvalue())

    def test_rejections_survive_across_profiles_without_replay(self):
        self.responses = {1: event("done", **BLOCK), 5: event("done", **{
            **BLOCK, "rejection": "evidence", "error": "未能通过证据复核"})}
        self.assertTrue(self.exercise())
        self.assertEqual(self.calls, [q for _, _, questions in run.PROBES for q in questions])
        rows = [json.loads(line) for line in self.log.getvalue().splitlines() if line.startswith("{")]
        self.assertEqual([r["turn"] for r in rows], [1, 2, 3, 4, 1, 1])
        for i in (0, 4):
            self.assertNotIn("answer", rows[i])
            self.assertEqual(rows[i]["status"], "failed")
            self.assertEqual(rows[i]["educator"], {})
            self.assertTrue(rows[i]["review"])
        self.assertEqual(rows[-1]["scaffold"], "hint")
        self.assertEqual(rows[-1]["educator"]["tools"], ["corpus"])

    def test_successful_six_turn_panel(self):
        self.assertFalse(self.exercise())
        self.assertEqual(len(self.calls), 6)

    def test_unverified_build_stops_immediately(self):
        self.responses = {1:event("done", **{**BLOCK, "build":"other"})}
        with self.assertRaises(RuntimeError):
            self.exercise()
        self.assertEqual(len(self.calls), 1)

    def test_structural_or_limit_failures_cannot_continue(self):
        for invalid in ({"error":"请求较多"}, {"rejection":"evidence"}, {"score":100},
                        {"memory_source":"student_only"}, {"memory_saved":None}):
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeError):
                run._outcome(event("done", **{**BLOCK, **invalid}))
        for prefix in (event("presentation", content="private-draft"), event("done", **BLOCK),
                       event("study_note", note="private-note")):
            with self.assertRaises(RuntimeError):
                run._outcome(prefix + event("done", **BLOCK))
