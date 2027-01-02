"""Bounded blind live evaluation. Questions and grading keys are separate data."""
import hashlib
import json
import re
import time
import uuid
from pathlib import Path

from acceptance_budget import _budgeted
from check_evidence_dialogue import BUILD, _emit, capture_rejection
from check_formative_dialogue import Classroom, decode, failure, require, safe_answer


def load_case(path, digest):
    raw = Path(path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, "题集已改变")
    data = json.loads(raw)
    require(isinstance(data, list) and 2 <= len(data) <= 20, "轮数不合法")
    turns = []
    for item in data:
        require(item["mode"] in {"teach","chat","affection"} and type(item["login"]) is bool
                and isinstance(item["text"], str) and item["text"].strip(), "题目字段不合法")
        turns.append((item["mode"], item["text"], item["login"]))
    require(not turns[0][2] and any(x[2] for x in turns), "未包含跨会话测试")
    return turns


def submit(room, mode, text, token, row):
    payload = dict(learner_id=room.uid, lesson=room.lesson, mode=mode, attempt_token=token)
    header = ("X-PAEG-Quota","acceptance")
    room.http.addheaders.append(header)
    try:
        if mode == "affection":
            done = room.call("POST","affection",dict(payload,text=text))
            require(not done.get("error") and done.get("mode") == mode, "倾诉未完成")
            answer = done["presentations"][0]["content"]
        else:
            raw = room.call("POST","teach/stream",dict(payload,subject="general",
                            concept=text, interactive=False))
            capture_rejection(raw, row)
            frames = [json.loads(b.partition("\ndata: ")[2]) for b in raw.replace("\r\n","\n").strip().split("\n\n")
                      if b.startswith("event: done\ndata: ")]
            require(len(frames)==1, "结束事件数量异常")
            done = frames[0]
            if "teaching_stages" not in done and done.get("conversation") in {"introduction","capability","conversation"}:
                from check_topic_dialogue import _chat_receipt
                row["expected_conversation"] = done["conversation"]
                _chat_receipt(raw, room, token, row, [])
                answer = row.get("answer","")
            else:
                answer, done = decode(raw)
                row["verified"] = (done.get("evidence_review") or {}).get("status")=="passed"
                if not row["verified"]:
                    row["review"].append("缺少证据复核回执")
            row["calls"] = int(done["inference_calls"])
        require(done.get("build")==BUILD and isinstance(answer,str) and answer.strip(), "构建不符或正文为空")
        require(not any(k in done for k in ("_study_note","learner_id","session_id","history","prompt")),
                "回执包含私有字段")
        # Long Latin tokens remain masked. Record only a grammatical feature
        # so that inversion can be evaluated without publishing the raw token.
        if re.search(r"\b[A-Za-zÀ-ɏ]+ez-vous\b", answer, re.I):
            row["vous_inversion"] = True
        row.update(status="completed",build=BUILD,answer=safe_answer(answer,room,token),
                   chars=len(answer),used=done.get("memory_used") is True,saved=done.get("memory_saved") is True)
    finally:
        room.http.addheaders.remove(header)


def run(query, path, digest):
    turns = load_case(path,digest)

    def exercise(issue):
        room = Classroom()
        tokens = [str(uuid.uuid4()) for _ in turns]
        failed = False
        room.uid = room.call("POST","register",room.account)["user_id"]
        room.path = "profile/"+room.uid
        try:
            issue(room.uid,tokens)
            require(room.call("PUT","study",{"enabled": True})["enabled"], "未启用摘要")
            before = room.call("GET","study")
            require(not before["notes"], "摘要不为空")
            for n, ((mode,text,login), token) in enumerate(zip(turns,tokens),1):
                row = dict(turn=n, mode=mode, review=[])
                if login:
                    old = room.lesson
                    room.logout()
                    room.login()
                    restored = room.call("GET","study")
                    row["restored"] = (old != room.lesson and before == restored)
                    if not row["restored"]:
                        row["review"].append("重登后摘要状态有差异")
                start = time.monotonic()
                try:
                    submit(room,mode,text,token,row)
                except Exception as exc:
                    row["status"] = "failed"
                    row["review"].append(failure(exc))
                row["seconds"] = round(time.monotonic()-start,1)
                after = room.call("GET","study")
                row["notes"] = len(after["notes"])
                changed = after["notes"] != before["notes"]
                if not after["enabled"] or changed != row.get("saved",row.get("memory_saved",False)):
                    row["review"].append("摘要发生未确认的变化")
                if (mode=="affection" or row.get("conversation")) and (changed or row.get("used")):
                    row["review"].append("非教学对话使用了学习记录")
                _emit(row)
                failed |= bool(row["review"])
                before = after
        finally:
            room.cleanup()
        return failed

    return _budgeted(query,(len(turns),),exercise)
