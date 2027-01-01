"""No network or credentials. Exercise the operator's real grant statements."""
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch
import uuid

import acceptance_budget as budget
from check_formative_dialogue import inspect_turn


class AcceptanceBudget(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        schema = Path(__file__).resolve().parents[2] / "deploy/public_trial/schema.sql"
        db.executescript(schema.read_text())
        db.execute("INSERT INTO inference_usage VALUES('qa:unrelated',9999999999,1)")
        self.query = lambda sql, args=(): db.execute(sql, args).fetchall()
        self.health = dict(live=True, connected=True, preview=False, version="test",
                           backend_version="test", acceptance_quota=1)

    def test_distinct_grants_and_cleanup(self):
        def use(case, extended, issue):
            self.assertFalse(extended)
            count = 5 if case == "biology" else 2
            issue("u"+uuid.uuid4().hex, [str(uuid.uuid4()) for _ in range(count)])
            used = self.query("UPDATE inference_usage SET hits=0 WHERE bucket!='qa:unrelated' "
                              "AND until_time>unixepoch() AND until_time<=unixepoch()+1200 "
                              "AND hits=1 RETURNING hits")
            self.assertEqual(len(used), count)
            return False
        with patch.object(budget.Classroom, "call", return_value=self.health), patch.object(budget, "run", use):
            self.assertFalse(budget.run_seven(self.query))
        self.assertEqual([r[0] for r in self.query("SELECT bucket FROM inference_usage")], ["qa:unrelated"])

    def test_no_grants_on_older_site(self):
        self.health.pop("acceptance_quota")
        with patch.object(budget.Classroom, "call", return_value=self.health):
            with self.assertRaises(RuntimeError):
                budget.run_seven(self.query)
        self.assertEqual(len(self.query("SELECT * FROM inference_usage")),1)

    def test_flag_unmeasured_flux_even_when_delivery_and_action_succeeded(self):
        receipt = dict(teaching_decision=dict(signal="unknown", move="normal",
                       previous="none", reflection="none"), profile_used=True,
                       subject_detected="biology", memory_saved=True)
        state = dict(enabled=True, notes=["synthetic"])
        good = "净吸收量是总固定量扣除呼吸释放量后的差额。"
        self.assertFalse(inspect_turn("biology1",good,receipt,state,[]))
        bad = good+"呼吸释放的二氧化碳被光合作用重新固定了一部分，这部分已算在净吸收里。"
        self.assertTrue(inspect_turn("biology1",bad,receipt,state,[]))

    def test_partial_run_revokes_unspent_grants(self):
        def partial(case, extended, issue):
            issue("u"+uuid.uuid4().hex, [str(uuid.uuid4()) for _ in range(5)])
            raise RuntimeError("interrupted")
        with patch.object(budget.Classroom,"call",return_value=self.health), patch.object(budget,"run",partial):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                budget.run_seven(self.query)
        self.assertEqual([r[0] for r in self.query("SELECT bucket FROM inference_usage")], ["qa:unrelated"])

    def test_four_subjects_relogin_redaction_and_cleanup(self):
        import contextlib
        import hashlib
        import io
        import json
        import check_evidence_dialogue as dialogue
        from check_learning_scenarios import STAGES

        requests, lessons, deleted = [], [], []
        marker = "private-test-marker"
        def call(room, method, path, data=None, expected=200):
            if path == "health":
                return self.health
            if path == "register":
                room.notes = []
                return dict(user_id="u"+uuid.uuid4().hex)
            if path == "login":
                return dict(user_id=room.uid)
            if path == "logout" or expected == 403:
                return {}
            if method == "DELETE":
                deleted.append(room.uid)
                return {}
            if path.startswith("profile/"):
                if method == "PUT":
                    room.profile = data
                return room.profile
            if path == "study":
                return dict(enabled=True, notes=list(room.notes))
            self.assertEqual(path, "teach/stream")
            self.assertIn(("X-PAEG-Quota", "acceptance"), room.http.addheaders)
            requests.append(data)
            lessons.append(room.lesson)
            key = "qa:"+hashlib.sha256((room.uid+"|"+data["attempt_token"]).encode()).hexdigest()
            rows = self.query("UPDATE inference_usage SET hits=0 WHERE bucket=? AND hits=1 RETURNING hits", [key])
            self.assertEqual(len(rows), 1)
            room.notes.append(marker)
            receipt = dict(status="completed", model="deepseek", total_tokens=100, inference_calls=2,
                           teaching_stages=STAGES, subject_detected=subject, profile_used=True,
                           memory_saved=True, memory_used=len(room.notes)>1,
                           evidence_review=dict(status="passed", checks=1, revision="none", secret=marker),
                           teaching_decision=dict(signal="unknown", move="normal", previous="none",
                                                  reflection="none", secret=marker))
            answer = dict(content="本轮反馈 "+room.account["verifier"]+" "+room.uid+" "+room.lesson)
            return "event: presentation\ndata: "+json.dumps(answer)+"\n\nevent: done\ndata: "+json.dumps(receipt)

        with patch.object(budget.Classroom, "call", call):
            from transfer_holdout import CASES as unseen
            suites = [(k, c, False) for k, c in dialogue.CASES.items()] + [("math", unseen["math"], True)]
            for subject, case, held in suites:
                with self.subTest(subject=subject), contextlib.redirect_stdout(io.StringIO()) as log:
                    failed = budget.run_holdout(self.query) if held else budget.run_subject(self.query, subject)
                    self.assertFalse(failed)
                    self.assertEqual([d["concept"] for d in requests[-4:]], case["questions"])
                    self.assertEqual(lessons[-4], lessons[-3])
                    self.assertNotEqual(lessons[-3], lessons[-2])
                    self.assertEqual(lessons[-2], lessons[-1])
                    text = log.getvalue()
                    rows = [json.loads(s) for s in text.splitlines() if s.startswith("{")]
                    self.assertEqual([r["turn"] for r in rows], [1, 2, 3, 4])
                    self.assertTrue(rows[2]["notes_restored"] and rows[2]["profile_restored"])
                    for private in [marker, *lessons, *deleted, *case["criteria"]]:
                        self.assertNotIn(private, text)
                    for d in requests[-4:]:
                        self.assertEqual(d["subject"], "general")
                        self.assertFalse({"notes", "criteria", "messages", "_profile"} & d.keys())
                        for criterion in case["criteria"]:
                            self.assertNotIn(criterion, str(d))
                    self.assertEqual([r[0] for r in self.query("SELECT bucket FROM inference_usage")], ["qa:unrelated"])
        self.assertEqual(len(set(deleted)), 5)
        self.assertEqual(len({d["attempt_token"] for d in requests}), 20)

    def test_subject_interruption_revokes_only_its_own_grants(self):
        import check_evidence_dialogue as dialogue
        def partial(subject, issue):
            issue("u"+uuid.uuid4().hex, [str(uuid.uuid4()) for _ in range(4)])
            self.assertEqual(len(self.query("SELECT * FROM inference_usage")), 5)
            raise dialogue.Suspended()
        with patch.object(budget.Classroom, "call", return_value=self.health), \
                patch.object(dialogue, "run_dialogue", partial):
            with self.assertRaises(dialogue.Suspended):
                budget.run_subject(self.query, "biology")
            with self.assertRaises(RuntimeError):
                budget.run_subject(self.query, "not-a-subject")
        self.assertEqual([r[0] for r in self.query("SELECT bucket FROM inference_usage")], ["qa:unrelated"])
