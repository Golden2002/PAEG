"""Operator-only language regression. Use one synthetic account and bounded grants."""
import uuid

from acceptance_budget import _budgeted
from check_evidence_dialogue import BUILD, _educator_receipt, _emit, _teach
from check_formative_dialogue import Classroom, failure, require, safe_answer
from check_topic_dialogue import AFFECTION, _affection_turns, _chat_turns

SOCIAL = (
    ("你好", "conversation"), ("你是谁", "introduction"),
    ("你为什么叫爱弥儿？", "introduction"), ("你是怎样的老师？", "introduction"),
    ("你能做什么", "capability"), ("你有哪些功能", "capability"),
    ("你是谁啊", "introduction"),
)
TEACHING = (
    "你说的注意是什么意思？请用一件课堂中会发生的事来解释。",
    "在地图上画从家到学校的路线，我想问同桌从哪里开始画。请帮我写一句话。",
    "请把“刚才你向我问好，我回复了你”译成法语，再用中文解释两个动词的用法。",
)


def run_chinese(query):
    first = len(SOCIAL)
    second = first + len(AFFECTION)
    count = second + len(TEACHING)

    def exercise(issue):
        room = Classroom()
        tokens = [str(uuid.uuid4()) for _ in range(count)]
        header = ("X-PAEG-Quota", "acceptance")
        room.uid = room.call("POST", "register", room.account)["user_id"]
        room.path = "profile/" + room.uid
        try:
            issue(room.uid, tokens)
            require(room.call("PUT", "study", {"enabled": True})["enabled"], "未开启摘要")
            failed = _chat_turns(room, tokens[:first], header, prompts=SOCIAL, offset=0)
            failed |= _affection_turns(room, tokens[first:second], header, offset=first)
            old = room.lesson
            room.logout()
            room.login()
            require(room.lesson != old and not room.call("GET", "study")["notes"],
                    "未切换课堂或非教学对话写入了摘要")
            for i, question in enumerate(TEACHING, second):
                row = dict(turn=i+1, question=question, mode="teach", review=[])
                try:
                    answer, receipt = _teach(room, question, tokens[i], row)
                    require(receipt.get("build") == BUILD, "课堂版本不符")
                    _educator_receipt(receipt, row)
                    row.update(build=BUILD, status="completed", answer=safe_answer(answer, room, tokens[i]))
                except Exception as exc:
                    row.update(status="failed")
                    row["review"].append(failure(exc))
                _emit(row)
                failed |= bool(row["review"])
            return failed
        finally:
            room.cleanup()
    return _budgeted(query, (count,), exercise)
