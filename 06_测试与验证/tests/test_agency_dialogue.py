"""Offline only. Simulate D1, the authenticated gateway and elapsed time."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import check_agency_dialogue as live
from check_learning_scenarios import STAGES


class DelayedAssessment(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        schema = Path(__file__).resolve().parents[2] / "deploy/public_trial/schema.sql"
        db.executescript(schema.read_text())
        db.execute("INSERT INTO inference_usage VALUES('qa:unrelated',9999999999,1)")
        self.query = lambda sql, args=(): db.execute(sql, args).fetchall()
        self.clock = 0
        self.block = self.mismatch = False
        self.logged_in = False
        self.marker = "private-marker"
        self.subject = "math"
        self.requests, self.events, self.private = [], [], [self.marker]
        self.log = io.StringIO()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(self.log))
        self.stack.enter_context(patch.object(live.Classroom, "call", lambda room, *a, **kw:
                                              self.call(room, *a, **kw)))
        self.stack.enter_context(patch.object(live.time, "monotonic", lambda: self.clock))
        self.stack.enter_context(patch.object(live.time, "sleep", self.wait))

    def wait(self, duration):
        self.assertFalse(self.logged_in)
        self.events.append("delay")
        self.clock += duration

    def call(self, room, method, path, data=None, expected=200):
        if path == "health":
            return dict(live=True, connected=True, preview=False, version="test",
                        backend_version="test", acceptance_quota=1)
        if path == "register":
            room.jar = [SimpleNamespace(value="mock-session")]
            self.logged_in = True
            room.notes = []
            key = "u"+uuid.uuid4().hex
            self.private.extend([room.account["verifier"], key])
            self.events.append("register")
            return dict(user_id=key)
        if path == "login":
            room.jar.append(SimpleNamespace(value="mock-session"))
            self.events.append("login")
            self.logged_in = True
            return dict(user_id=room.uid)
        if path == "logout":
            self.events.append("logout")
            self.logged_in = False
            return {}
        if expected == 403:
            self.assertFalse(self.logged_in)
            return {}
        self.assertTrue(self.logged_in)
        if method == "DELETE":
            self.events.append("delete")
            self.logged_in = False
            return {}
        if path.startswith("profile/"):
            if method == "PUT":
                room.profile = data
            return room.profile
        if path == "study":
            return dict(enabled=True, notes=list(room.notes))
        self.assertEqual(path, "teach/stream")
        self.assertIn(("X-PAEG-Quota", "acceptance"), room.http.addheaders)
        self.requests.append(data)
        self.events.append("teach")
        self.private.extend([data["attempt_token"], room.lesson])
        key = "qa:"+hashlib.sha256((room.uid+"|"+data["attempt_token"]).encode()).hexdigest()
        spent = self.query("UPDATE inference_usage SET hits=0 WHERE bucket=? AND hits=1 RETURNING hits", [key])
        self.assertEqual(len(spent), 1)
        room.notes.append(self.marker)
        n = len(room.notes)
        if self.block and n == 2:
            return "event: done\ndata: "+json.dumps(dict(
                status="failed", error="本轮回答未能通过证据复核", rejection="evidence",
                build=live.BUILD, memory_saved=True, memory_source="student_only"))
        expected_judgment = live.CASES[self.subject]["expected"][n - 1][0]
        receipt = dict(build=self.marker if self.mismatch else live.BUILD, status="completed",
            model="deepseek", total_tokens=37, inference_calls=2, teaching_stages=STAGES,
            subject_detected=self.subject, profile_used=True, memory_saved=True, memory_used=n>1,
            evidence_review=dict(status="passed", checks=1, revision="none", secret=self.marker),
            teaching_decision=dict(signal="unknown", move="normal", previous="none", reflection="none"),
            educator=dict(signal="reason", skill="check_reason", evidence="quoted", tools=["corpus"],
                          judgment=expected_judgment, debug=self.marker))
        answer = dict(content="课堂反馈 "+room.account["verifier"]+" "+room.uid+" "+room.lesson)
        return "event: presentation\ndata: "+json.dumps(answer)+"\n\nevent: done\ndata: "+json.dumps(receipt)

    def rows(self):
        log = self.log.getvalue()
        for private in self.private:
            self.assertNotIn(private, log)
        self.assertEqual([r[0] for r in self.query("SELECT bucket FROM inference_usage")], ["qa:unrelated"])
        return [json.loads(s) for s in log.splitlines() if s.startswith("{")]

    def test_all_four_distinct_accounts_wait_and_recall(self):
        for subject, case in live.CASES.items():
            self.subject = subject
            with self.subTest(subject=subject):
                self.assertFalse(live.run_subject(self.query, subject))
                self.assertEqual(self.events[-9:], ["register", "teach", "teach", "logout", "delay",
                                                 "login", "teach", "teach", "delete"])
                requests = self.requests[-4:]
                self.assertEqual([r["concept"] for r in requests], case["questions"])
                self.assertEqual(requests[0]["lesson"], requests[1]["lesson"])
                self.assertEqual(requests[2]["lesson"], requests[3]["lesson"])
                self.assertNotEqual(requests[1]["lesson"], requests[2]["lesson"])
                for d in requests:
                    self.assertEqual(d["subject"], "general")
                    self.assertFalse({"notes", "criteria", "expected", "messages", "_profile"} & d.keys())
                    for criterion in case["criteria"]:
                        self.assertNotIn(criterion, str(d))
                rows = self.rows()[-4:]
                self.assertTrue(all(r["build"] == live.BUILD and r["judgment_match"] for r in rows))
                self.assertEqual(rows[2]["delay_seconds"], 300)
                self.assertTrue(rows[2]["profile_restored"] and rows[2]["notes_restored"])
        self.assertEqual(len({d["learner_id"] for d in self.requests}), 4)
        self.assertEqual(len({d["attempt_token"] for d in self.requests}), 16)

    def test_no_shortcut_and_no_early_relogin(self):
        for delay in (0, 299, True, None):
            with self.assertRaises(RuntimeError):
                live.run_subject(self.query, "math", delay)
        self.assertFalse(self.requests)
        with patch.object(live.time, "sleep", lambda seconds: self.wait(seconds-1)):
            with self.assertRaisesRegex(RuntimeError, "延迟时间不足"):
                live.run_subject(self.query, "math")
        self.assertEqual(len(self.requests), 2)
        self.assertIn("delete", self.events)
        self.rows()

    def test_failed_draft_separate_from_note(self):
        self.block = True
        self.assertTrue(live.run_subject(self.query, self.subject))
        rows = self.rows()
        self.assertNotIn("answer", rows[1])
        self.assertEqual(rows[1]["rejection"], "evidence")
        self.assertTrue(rows[1]["memory_saved"] and rows[1]["notes_changed"])
        self.assertEqual(rows[1]["memory_source"], "student_only")
        self.assertTrue(rows[2]["notes_restored"])

    def test_stop_on_wrong_build_and_clean(self):
        self.mismatch = True
        with self.assertRaises(live.Suspended):
            live.run_subject(self.query, "math")
        self.assertEqual(len(self.requests), 1)
        self.assertIn("delete", self.events)
        self.assertNotIn("answer", self.rows()[0])

    def test_only_enumerated_educator_fields(self):
        row = dict(subject="math", turn=3, review=[])
        live._educator({"educator":{"signal":"transfer", "judgment":"reasoned",
                                    "skill":self.marker, "tools":[self.marker]}}, row)
        self.assertFalse(row["judgment_match"])
        self.assertNotIn(self.marker, str(row))
        self.assertTrue(row["review"])


class RejectedTurnAudit(unittest.TestCase):
    def test_failure_receipt_independent_of_answer(self):
        from check_evidence_dialogue import BUILD, capture_rejection
        receipt = dict(status="failed", build=BUILD, rejection="evidence",
                       memory_saved=True, memory_source="student_only", error="SECRET",
                       _student_input="PRIVATE")
        row = {}
        capture_rejection("event: done\ndata: "+json.dumps(receipt)+"\n\n",row)
        self.assertEqual(row,dict(build=BUILD, rejection="evidence", memory_saved=True,
                                  memory_source="student_only"))
