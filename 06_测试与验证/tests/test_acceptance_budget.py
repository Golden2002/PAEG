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
