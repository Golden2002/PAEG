"""Offline tests of the operator state machine. No production clock overrides."""
import sqlite3
import unittest

from cryptography.fernet import InvalidToken
from check_longitudinal import cipher, finish, reserve


class RealInterval(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.now = 1800000000
        db.create_function("unixepoch", 0, lambda: self.now)
        db.row_factory = sqlite3.Row
        self.q = lambda sql, args: db.execute(sql, args).fetchall()
        reserve(self.q, "math", 0, "sealed")

    def test_day_then_week(self):
        finish(self.q, "math", 0, "base")
        self.now += 86399
        with self.assertRaises(RuntimeError):
            reserve(self.q, "math", 1)
        self.now += 1
        self.assertEqual(reserve(self.q, "math", 1)["payload"], "base")
        with self.assertRaises(RuntimeError):
            reserve(self.q, "math", 1)
        finish(self.q, "math", 1, "follow")
        self.now += 6*86400-1
        with self.assertRaises(RuntimeError):
            reserve(self.q, "math", 7)
        self.now += 1
        self.assertEqual(reserve(self.q, "math", 7)["elapsed"], 604800)
        finish(self.q, "math", 7, "")
        self.assertEqual(self.q("SELECT payload FROM qa_longitudinal_49", [])[0]["payload"], "")
        for day in (0,1,7):
            with self.assertRaises(RuntimeError):
                reserve(self.q, "math", day, "forbidden")

    def test_late_day_one_does_not_allow_back_to_back_week(self):
        finish(self.q,"math",0,"base")
        self.now += 8*86400
        with self.assertRaises(RuntimeError):
            reserve(self.q,"math",7)
        reserve(self.q,"math",1)
        finish(self.q,"math",1,"follow")
        with self.assertRaises(RuntimeError):
            reserve(self.q,"math",7)
        self.now += 86400
        reserve(self.q,"math",7)

    def test_stale_snapshot_does_not_own_the_visit(self):
        finish(self.q, "math", 0, "baseline")
        self.now += 86400
        with self.assertRaises(RuntimeError):
            reserve(self.q, "math", 1, "not-the-same")
        self.assertEqual(reserve(self.q, "math", 1, "baseline")["payload"],"baseline")

    def test_subject_isolation(self):
        reserve(self.q, "physics", 0, "separate")
        with self.assertRaises(RuntimeError):
            reserve(self.q, "math", 0, "duplicate")
        trial = cipher("x"*32, "math")
        message = trial.encrypt(b"synthetic")
        self.assertEqual(trial.decrypt(message), b"synthetic")
        with self.assertRaises(InvalidToken):
            cipher("x"*32, "physics").decrypt(message)


class Blinding(unittest.TestCase):
    def test_both_permutations_hide_labels_and_receipts(self):
        from blind_pairs import pair
        rows = [dict(group=g, turn=1, question="q", answer=a, receipt={"private":"metadata"})
                for g,a in (("D1","one"),("control1","two"))]
        for i in (0,1):
            sample, key = pair(rows, 1, lambda n:i)
            self.assertEqual(set(sample), {"question","A","B"})
            self.assertEqual(sample[key], "one")
            self.assertNotIn("metadata", str(sample))
        rows[1]["question"]="other"
        with self.assertRaises(ValueError):
            pair(rows, 1)


class SyntheticCycle(unittest.TestCase):
    def test_cycle_keeps_one_login_and_two_fresh_controls(self):
        import contextlib
        import hashlib
        import io
        import json
        import uuid
        from unittest.mock import patch
        import check_longitudinal as task
        from check_learning_scenarios import STAGES

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        now = 1800000000
        db.create_function("unixepoch", 0, lambda: now)
        db.execute("CREATE TABLE inference_usage(bucket TEXT PRIMARY KEY, until_time INTEGER, hits INTEGER)")
        query = lambda sql, args: db.execute(sql, args).fetchall()
        registry, notes, visits, deleted = {}, {}, [], []
        bank = {"math":dict(profile="test",days=[["first","second"],["third","fourth"],["fifth","sixth"]])}
        def call(room, method, path, data=None, expected=200):
            if path == "health":
                return dict(live=True, connected=True, version="test", backend_version="test", acceptance_quota=1)
            if path == "register":
                uid = "u"+uuid.uuid4().hex
                registry[data["verifier"]] = uid
                notes[uid] = []
                return dict(user_id=uid)
            if path == "login":
                return dict(user_id=registry[data["verifier"]])
            if method == "DELETE":
                deleted.append(room.uid)
                return {}
            if path == "study":
                return dict(enabled=True, notes=notes[room.uid])
            if path == "history":
                return dict(epoch=1)
            if path != "teach/stream":
                return {}
            self.assertIn(("X-PAEG-Quota","acceptance"),room.http.addheaders)
            self.assertNotIn("notes",data)
            self.assertNotIn("days",data)
            key = "qa:"+hashlib.sha256((room.uid+"|"+data["attempt_token"]).encode()).hexdigest()
            self.assertEqual(len(query("UPDATE inference_usage SET hits=0 WHERE bucket=? AND hits=1 RETURNING hits",[key])),1)
            visits.append((room.uid,room.lesson,data["concept"]))
            notes[room.uid].append({"note":data["concept"]})
            receipt = dict(status="completed", model="deepseek", total_tokens=50, inference_calls=1,
                           teaching_stages=STAGES, history={"version":"abc"})
            return 'event: presentation\ndata: {"content":"ok"}\n\nevent: done\ndata: '+json.dumps(receipt)

        with patch.object(task.Classroom, "call", call), patch.object(task,"verified",side_effect=[json.dumps(bank),"rubric"]):
            for day in (0,1,7):
                now = 1800000000+day*86400
                with contextlib.redirect_stdout(io.StringIO()) as log:
                    task.run(query,"x"*32,"math",day)
                self.assertNotIn("fifth" if day<7 else "verifier",log.getvalue())
                for secret in [*registry,*registry.values()]:
                    self.assertNotIn(secret, log.getvalue())
                self.assertEqual(len(query("SELECT * FROM inference_usage",[])),0)
                row, = query("SELECT * FROM qa_longitudinal_49",[])
                self.assertEqual(row["phase"],day)
                self.assertNotIn("rubric",row["payload"])
            self.assertEqual(row["payload"],"")
            self.assertEqual(len(set(deleted)),3)
            self.assertEqual([q for _,_,q in visits],
                             ["first","second","third","fourth","third","fifth","sixth","fifth"])
            self.assertEqual(len({lesson for _,lesson,_ in visits}),5)
            self.assertEqual(sum(uid==visits[0][0] for uid,_,_ in visits),6)
