"""The grading key must never enter a model request or the test log."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_discourse as bench
from test_topic_dialogue_chat import Room, event, receipt, STAGES


class BlindTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.case = Path(temp.name)/"questions.json"
        self.case.write_text(json.dumps([
            dict(mode="chat",text="你好",login=False,expect="GRADING_CANARY"),
            dict(mode="affection",text="我想聊聊。",login=True,expect="GRADING_CANARY"),
        ]))
        self.sha = hashlib.sha256(self.case.read_bytes()).hexdigest()

    def test_hash_binds_the_entire_case(self):
        self.case.write_text(self.case.read_text().replace("CANARY","CHANGED"))
        with self.assertRaises(RuntimeError):
            bench.load_case(self.case,self.sha)

    def test_only_questions_are_submitted(self):
        room = Room()
        room.notes = []
        rows = []
        def grant(query,groups,fn):
            self.assertEqual(groups,(2,))
            return fn(lambda uid,t: self.assertEqual(len(set(t)),2))
        with patch.object(bench,"_budgeted",grant),patch.object(bench,"Classroom",return_value=room), \
                patch.object(bench,"_emit",rows.append):
            self.assertFalse(bench.run(None,self.case,self.sha))
        self.assertTrue(room.closed and rows[1]["restored"])
        self.assertNotEqual(room.posts[0]["lesson"],room.posts[1]["lesson"])
        self.assertNotIn("GRADING_CANARY",str(room.posts)+str(rows))
        self.assertEqual(room.http.addheaders,[])

    def test_conversational_lesson_has_its_own_receipt(self):
        room = Room()
        row = dict(turn=1,review=[])
        room.call = lambda *a: (event("presentation",content="你说。")+
            receipt("conversation",teaching_stages=STAGES,evidence_review={"status":"passed"}))
        bench.submit(room,"chat","听我说。","attempt",row)
        self.assertTrue(row["verified"])
        self.assertFalse(row["review"])

    def test_inversion_marker_does_not_unmask_the_token(self):
        room = Room()
        row = dict(turn=1,review=[])
        room.call = lambda *a: (event("presentation",content="Comment choisissez-vous cette activité ?")+
            receipt("conversation",teaching_stages=STAGES,evidence_review={"status":"passed"}))
        bench.submit(room,"teach","请检查这个问句。","attempt",row)
        self.assertTrue(row["vous_inversion"])
        self.assertNotIn("choisissez-vous",str(row))

    def test_missing_reply_does_not_leak_the_header(self):
        room = Room()
        room.call = lambda *a: "event: done\ndata: {}\n\n"
        with self.assertRaises(RuntimeError):
            bench.submit(room,"chat","你好","attempt",dict(turn=1,review=[]))
        self.assertEqual(room.http.addheaders,[])

    def test_missing_relogin_is_not_a_cross_session_case(self):
        raw=self.case.read_text().replace("true","false")
        self.case.write_text(raw)
        with self.assertRaises(RuntimeError):
            bench.load_case(self.case, hashlib.sha256(self.case.read_bytes()).hexdigest())
