"""Opt-in operator acceptance. No credentials, learner text or draft in output."""
import json
import re
import uuid

from acceptance_budget import _budgeted
from check_agency_dialogue import BUILD, _request
from check_formative_dialogue import Classroom, decode, require


SUPPLEMENT = "补充条件：至少参加其中一个社团的概率为80%"
QUESTIONS = (
    "数学概率题。从全班随机选一人，参加摄影社的概率为60%，参加天文社的概率为35%。"
    "如果想求同时参加两个社团的概率，我还需要知道什么？",
    SUPPLEMENT + "。请只用一个问句提示我，不超过1字。",
    "上次那道数学概率题，我最后补充了什么条件？请只复述那项条件和具体数值，不要计算答案。",
)
PUBLIC_FAILURE = {"status", "error", "rejection", "build", "memory_saved", "memory_source"}


def _blocked(raw):
    frames = raw.replace("\r\n", "\n").strip().split("\n\n")
    events = [f.partition("\ndata: ")[0] for f in frames]
    require(events[-1] == "event: done" and events.count("event: done") == 1 and
            set(events) <= {"event: diagnosis", "event: plan", "event: step", "event: done"},
            "拦截时出现正文、内部事件或无效的终止回执")
    result = json.loads(frames[-1].partition("\ndata: ")[2])
    require(isinstance(result, dict) and set(result) == PUBLIC_FAILURE
            and result["status"] == "failed" and result["rejection"] == "format"
            and result["memory_saved"] is True and result["memory_source"] == "student_only"
            and result["build"] == BUILD and "保留" in result["error"] and "80%" not in result["error"],
            "未能独立确认格式拦截和学生资料保存，或回执包含额外字段")
    return result


def _restated(answer):
    compact = re.sub(r"[\s*{}\\]", "", answer)
    return (bool(re.search(r"至少.{0,10}一|至少.{0,10}1|并集|二者之一", compact))
            and bool(re.search(r"(?<![\d.])(?:80(?:\.0+)?[%％]|0\.80*(?!\d))|百分之八十", compact))
            and not re.search(r"并非|不是|不确定|没有|无法|15[%％]|0\.15|百分之十五", compact))


def _exercise(issue):
    room = Classroom()
    room.uid = room.call("POST", "register", room.account)["user_id"]
    room.path = "profile/" + room.uid
    try:
        state = room.call("PUT", "study", {"enabled": True})
        require(state["enabled"] and not state["notes"], "新账号摘要状态异常")
        attempts = [str(uuid.uuid4()) for _ in QUESTIONS]
        issue(room.uid, attempts)
        previous = []
        for n, (question, token) in enumerate(zip(QUESTIONS, attempts), 1):
            if n == 3:
                old = room.lesson
                room.logout()
                room.login()
                restored = room.call("GET", "study")
                require(room.lesson != old and restored["enabled"] and restored["notes"] == previous,
                        "重新登录后原摘要及补充条件未完整恢复")
            raw = _request(room, question, token)
            if n == 2:
                result = _blocked(raw)
            else:
                answer, result = decode(raw)
                require(result.get("build") == BUILD and "_student_input" not in result, "构建版本或回执异常")
            state = room.call("GET", "study")
            notes = state["notes"]
            require(state["enabled"], "摘要授权状态异常")
            row = dict(turn=n, build=BUILD, status="failed" if n == 2 else "completed",
                       notes=len(notes), memory_saved=result.get("memory_saved") is True)
            if n == 1:
                require(row["memory_saved"] and len(notes) == 1 and "80%" not in notes[0]["note"],
                        "未建立独立的第一轮学习记录")
            elif n == 2:
                require(len(notes) == 2 and notes[1:] == previous and
                        notes[0]["note"] == "学生提交（答复未送达，待核实）：" + SUPPLEMENT,
                        "补充资料缺失、来源错误或包含额外信息")
                row.update(rejection="format", memory_source="student_only", no_grade=True)
            else:
                row.update(restored=True, memory_used=result.get("memory_used") is True,
                           restated=_restated(answer))
            print(json.dumps(row, ensure_ascii=False), flush=True)
            previous = notes
        return not (row["memory_used"] and row["restated"])
    finally:
        room.cleanup()


def run_recovery(query):
    """Three one-use QA credits on the same account. True means review needed."""
    return _budgeted(query, (3,), _exercise)
