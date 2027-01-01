"""Offline acceptance of the 12 classroom turns followed by six ordinary conversations and three listening turns."""
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

import check_topic_dialogue as live
from check_learning_scenarios import STAGES


def event(name, **payload):
    return "event: " + name + "\ndata: " + json.dumps(payload) + "\n\n"


def receipt(kind="introduction", **updates):
    data = dict(status="completed", build=live.BUILD, model="deepseek", conversation=kind,
                total_tokens=34, inference_calls=1, intent_attention=dict(applied=True,fragments=0))
    data.update(updates)
    return event("done", **data)


class Room:
    uid = "synthetic-uid"
    account = {"identifier":"synthetic-identifier"}

    def __init__(self):
        self.http = SimpleNamespace(addheaders=[])
        self.jar = []
        self.lesson = "synthetic-first"
        self.posts, self.notes = [], [{"note":"private-study-note"}]
        self.closed = self.changed = False
        self.reject = 0

    def logout(self):
        self.lesson = ""

    def login(self):
        self.lesson = "synthetic-second"

    def cleanup(self):
        self.closed = True

    def call(self, method, path, data=None):
        if path == "register":
            return {"user_id":self.uid}
        if path == "study":
            return {"enabled":True, "notes":list(self.notes) if self.posts else []}
        if path.startswith("profile/"):
            return {}
        if path in ("diagram", "ocr"):
            return {"text":"17和9","engine":"RapidOCR"}
        assert ("X-PAEG-Quota","acceptance") in self.http.addheaders and path in ("teach/stream", "affection")
        self.posts.append(data)
        if path == "affection":
            assert set(data) == {"learner_id", "lesson", "text", "mode", "attempt_token"}
            return dict(mode="affection", build=live.BUILD, presentations=[dict(content="我在听。")])
        if data["mode"] == "chat":
            n = sum(x["mode"] == "chat" for x in self.posts)
            if self.changed and n == 3:
                self.notes = [{"note":"changed-private-note"}]
            if self.reject == n:
                return receipt(status="failed", rejection="format", error="do-not-log")
            return (event("presentation", content="我是爱弥儿，人工智能教师。"+str(n)) +
                    receipt(live.CHAT[n-1][1]))
        return (event("presentation", content="153，6，5，11，deux croissants") +
                receipt(teaching_stages=STAGES, memory_used=len(self.posts)==8,
                        image_used=len(self.posts)==1, topic_route="clarify" if len(self.posts)==7 else "follow",
                        educator=dict(signal="unknown",judgment="unobserved",skill="explain",
                                      evidence="none", tools=["corpus"])))


class TopicChatTests(unittest.TestCase):
    def exercise(self, reject=0, changed=False):
        rows, tokens = [], []
        room = Room()
        room.reject, room.changed = reject, changed

        def budget(query, batches, exercise):
            self.assertEqual(batches, (22,))
            return exercise(lambda uid, t: tokens.extend(t))

        with patch.object(live,"Classroom",return_value=room), patch.object(live,"_image",return_value="image"), \
                patch.object(live,"_budgeted",budget), patch.object(live,"_emit",rows.append):
            failed = live.run_topics(None)
        self.assertTrue(room.closed)
        self.assertFalse(room.http.addheaders)
        self.assertEqual(len(rows), 21)
        self.assertEqual([p["mode"] for p in room.posts], ["teach"]*12+["chat"]*6+["affection"]*3)
        self.assertEqual([p["concept"] for p in room.posts[12:18]],
                         ["你是谁","你能做什么","你有哪些功能","你是谁","你是谁啊","你是谁"])
        self.assertEqual([p["attempt_token"] for p in room.posts], tokens[:-1])
        self.assertEqual(len(set(tokens)), 22)
        self.assertTrue(all(p["lesson"] == room.lesson for p in room.posts[12:]))
        self.assertTrue(all("educator" in row for row in rows[:12]))
        self.assertTrue(all("educator" not in row for row in rows[12:]))
        self.assertNotRegex(json.dumps(rows),r"private-note|synthetic-|do-not-log")
        return failed, rows

    def test_single_account_distinct_grants(self):
        failed, rows = self.exercise()
        self.assertFalse(failed, rows)
        for row in rows[12:18]:
            self.assertEqual(row["total_tokens"], 34)
            self.assertEqual(row["attention_fragments"], 0)

    def test_rejection_and_mutated_notes_fail_without_replay(self):
        failed, rows = self.exercise(1,True)
        self.assertTrue(failed)
        self.assertNotIn("answer", rows[12])
        self.assertEqual(rows[12]["status"], "failed")
        self.assertIn("闲聊改变了摘要或授权", rows[14]["review"])

    def test_listening_flags_impersonation_language_repetition_and_extra_questions(self):
        rows = []
        room = Room()
        room.posts.append({"mode":"teach"})
        calls = []
        def call(method, path, data=None):
            if path != "affection":
                return Room.call(room, method, path, data)
            calls.append(data)
            n = len(calls)
            response = dict(mode="affection", build=live.BUILD)
            answer = ("你说明你很快就散掉。什么时候？在哪里？", "private-response", "那你后来怎么想？")[n-1]
            if n == 2:
                response["learner"] = {"id":room.uid}
            if n == 3:
                room.notes = [{"note":"changed-private-note"}]
            return dict(response,presentations=[{"content":answer}])
        with patch.object(live,"_emit",rows.append), patch.object(room,"call",side_effect=call):
            failed = live._affection_turns(room, ["token-one","token-two","token-three"],
                                            ("X-PAEG-Quota","acceptance"))
        self.assertTrue(failed)
        self.assertEqual([c["text"] for c in calls], list(live.AFFECTION))
        self.assertEqual([row["turn"] for row in rows], [19, 20, 21])
        self.assertEqual(len(rows[0]["review"]), 2)
        self.assertNotIn("answer",rows[1])
        self.assertNotIn("private-response",json.dumps(rows))
        self.assertIn("学生已要求停止追问",rows[2]["review"])
        self.assertIn("倾诉改变了学习摘要或授权",rows[2]["review"])
        self.assertFalse(room.http.addheaders)

    def test_duplicates_missing_usage_or_unexpected_events(self):
        answer = event("presentation",content="相同的回答。")
        def parse(raw, seen=None):
            row = dict(expected_conversation="introduction", turn=13, review=[])
            live._chat_receipt(raw, Room(), "private-token", row, seen if seen is not None else [])
            return row

        seen = []
        parse(answer + receipt(), seen)
        self.assertTrue(parse(event("presentation",content="相 同 的 回 答！")+receipt(),seen)["review"])
        for bad in (receipt(total_tokens=0),receipt(inference_calls=True),receipt(model="fake"),
                    receipt(intent_attention=dict(applied=True, fragments=1)),receipt(memory_saved=True),
                    receipt(teaching_stages=[]),receipt("capability"),receipt(_study_note="hidden")):
            self.assertTrue(parse(answer + bad)["review"])
        for bad in (answer+receipt()+receipt(), answer+receipt(build="old"), answer,
                    event("diagnosis")+answer+receipt(), event("study_note")+answer+receipt()):
            with self.assertRaises(RuntimeError):
                parse(bad)
