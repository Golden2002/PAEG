"""Operator-only. Two independent logged-in HTTP clients per synthetic account.

The final request is a new lesson, with no supplied transcript. Report mechanical
checks separately from expert review of each answer. No ordinary inference quota.
"""
import json
from pathlib import Path
import time
import uuid

from acceptance_budget import _budgeted
from check_learning_scenarios import Classroom, decode, require

CASES = json.loads(Path(__file__).with_name("interleaved_cases.json").read_text(encoding="utf8"))
CASES["holdout"] = json.loads(Path(__file__).with_name("interleaved_holdout.json").read_text(encoding="utf8"))
CASES.update(json.loads((Path(__file__).parent / "fixtures" / "learning_transfer.json").read_text(encoding="utf8")))
CASES.update(json.loads((Path(__file__).parent / "fixtures" / "learning_transfer_second.json").read_text(encoding="utf8")))
FIELDS = ("status", "build", "model", "subject_detected", "topic_route", "profile_used",
          "memory_saved", "cognition", "strategy_review", "prompt_layers", "memory_count", "memory_used", "teaching_decision", "scaffold",
          "learning_intent", "current_preference", "educator", "rejection", "inference_calls")


def run(query, case, build, delay=75, *, control=False):
    """With control=True ask only the final question in a new account."""
    spec = CASES[case]
    require(60 <= delay <= 600, "间隔须为 60 至 600 秒")
    questions = spec["questions"]
    require(len(questions) == 5, "测试题组必须包含五轮对话")

    if control:
        questions = questions[-1:]

    def exercise(issue):
        a, b = Classroom(), Classroom()
        login = a.call("POST", "register", a.account)
        a.uid = b.uid = login["user_id"]
        a.path = b.path = "profile/" + a.uid
        b.account = a.account

        def history(room, action="list", **args):
            return room.call("POST", "history", dict(learner_id=a.uid, action=action, **args))

        try:
            a.call("PUT", a.path, dict(grade_level="high_school", self_description=spec["profile"]))
            a.call("PUT", "study", dict(enabled=True))
            epoch = history(a)["epoch"]
            lesson, base, room = a.lesson, "", a
            tokens = [str(uuid.uuid4()) for _ in questions]
            issue(a.uid, tokens)
            failed, transcript = False, []
            for i, question in enumerate(questions):
                if i == 3:
                    b.login()
                    room = b
                    row = history(b, "read", epoch=epoch, id=lesson)["row"]
                    restored = [(turn["q"], turn["a"]) for turn in row["turns"]]
                    require(restored == transcript, "跨设备恢复的原文不一致")
                    print("restored", len(restored), "exact", flush=True)
                    base = row["version"]
                if i == 4:
                    start = time.monotonic()
                    a.logout()
                    time.sleep(delay)
                    a.login()
                    room = a
                    row = history(a, "read", epoch=epoch, id=lesson)["row"]
                    require([(v["q"], v["a"]) for v in row["turns"]] == transcript,
                            "重新登录时未恢复另一设备提交的原文")
                    lesson, base = a.lesson, ""
                    print("delay", round(time.monotonic() - start, 1), "restored 4 exact", flush=True)
                data = dict(learner_id=a.uid, lesson=lesson, subject="general", grade_level="high_school",
                            mode="teach", concept=question, interactive=False, subtopic="",
                            attempt_token=tokens[i], history=dict(base=base, epoch=epoch))
                room.http.addheaders.append(("X-PAEG-Quota", "acceptance"))
                try:
                    raw = room.call("POST", "teach/stream", data)
                finally:
                    room.http.addheaders.pop()
                events = [json.loads(bl.partition("\ndata: ")[2])
                          for bl in raw.replace("\r\n", "\n").split("\n\n") if bl.startswith("event: done\n")]
                require(len(events) == 1 and events[0].get("build") == build, "回执缺失或课堂构建不符")
                result = events[0]
                if result.get("rejection"):
                    answer = ""
                    failed = True
                else:
                    answer, _ = decode(raw)
                transcript.append((question, answer))
                base = (result.get("history") or {}).get("version", "")
                require(bool(base), "未确认本轮历史保存")
                notes = room.call("GET", "study")["notes"]
                print(json.dumps(dict(i=i+1, question=question, answer=answer,
                                      receipt={k:result[k] for k in FIELDS if k in result},
                                      notes=[n["note"] for n in notes]), ensure_ascii=False), flush=True)
                if control:
                    failed |= bool(result.get("memory_used"))
                elif i == 4:
                    failed |= not result.get("memory_used")
            return failed
        finally:
            a.cleanup()

    return _budgeted(query, (len(questions),), exercise)
