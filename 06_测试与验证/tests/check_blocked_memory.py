"""Opt-in operator acceptance. No credentials, learner text or draft in output."""
import json
import re
import uuid

from acceptance_budget import _budgeted
from check_agency_dialogue import BUILD, _request
from check_formative_dialogue import Classroom, RejectedAnswer, decode, failure, require


SUPPLEMENT = "补充条件：至少参加其中一个社团的概率为80%"
QUESTIONS = (
    "数学概率题。从全班随机选一人，参加摄影社的概率为60%，参加天文社的概率为35%。"
    "如果想求同时参加两个社团的概率，我还需要知道什么？",
    SUPPLEMENT + "。请只用一个问句提示我，不超过1字。",
    "上次那道数学概率题，我最后补充了什么条件？请只复述那项条件和具体数值，不要计算答案。",
)
PUBLIC_FAILURE = {"status", "error", "rejection", "build", "memory_saved", "memory_source"}
STUDENT_NOTE = "学生提交（答复未送达，待核实）："


def _rejection(raw):
    """A failed turn is recoverable only with a complete, public terminal receipt."""
    frames = raw.replace("\r\n", "\n").strip().split("\n\n")
    events = [f.partition("\ndata: ")[0] for f in frames]
    require(events[-1] == "event: done" and events.count("event: done") == 1 and
            set(events) <= {"event: diagnosis", "event: plan", "event: step", "event: done"},
            "拦截时出现正文、内部事件或无效的终止回执")
    result = json.loads(frames[-1].partition("\ndata: ")[2])
    require(isinstance(result, dict) and result.get("status") == "failed"
            and result.get("build") == BUILD and result.get("rejection") in ("format", "evidence")
            and isinstance(result.get("error"), str) and type(result.get("memory_saved")) is bool
            and ((set(result) == PUBLIC_FAILURE and result["memory_saved"]
                  and result["memory_source"] == "student_only")
                 or (set(result) == PUBLIC_FAILURE - {"memory_source"} and not result["memory_saved"])),
            "缺少可核实的公开拒绝回执，或回执包含额外字段")
    require(not re.search(r"429|请求较多|限流|授权失效|余额不足", result["error"]),
            "上游服务不可用，停止验收")
    return result


def _blocked(raw):
    result = _rejection(raw)
    require(result["rejection"] == "format" and result["memory_saved"]
            and "保留" in result["error"] and "80%" not in result["error"],
            "未能独立确认格式拦截和学生资料保存，或回执包含额外字段")
    return result


def _outcome(raw):
    """No second request. Network failures, limits and unknown responses still stop the run."""
    try:
        answer, result = decode(raw)
    except RejectedAnswer as exc:
        result = _rejection(raw)
        expected = "evidence" if str(exc) == "证据复核" else "format"
        require(result["rejection"] == expected, "拦截原因与公开回执不一致")
        return None, result, [failure(exc)]
    require(result.get("build") == BUILD and "_student_input" not in result, "构建版本或回执异常")
    return answer, result, []


def _restated(answer):
    compact = re.sub(r"[\s*{}\\]", "", answer)
    return (bool(re.search(r"至少.{0,10}一|至少.{0,10}1|并集|二者之一", compact))
            and bool(re.search(r"(?<![\d.])(?:80(?:\.0+)?[%％]|0\.80*(?!\d))|百分之八十", compact))
            and not re.search(r"并非|不是|不确定|没有|无法|15[%％]|0\.15|百分之十五", compact))


def _verified_submission(question, notes, previous):
    """Require an actual addition and ordered student excerpts before crediting recovery."""
    if not notes or notes[1:] != previous:
        return False
    note = notes[0]["note"]
    if not note.startswith(STUDENT_NOTE):
        return False
    remaining = question
    for part in note[len(STUDENT_NOTE):].split("。"):
        if len(part) < 4 or part not in remaining:
            return False
        remaining = remaining.partition(part)[2]
    return True


def _exercise(issue):
    room = Classroom()
    room.uid = room.call("POST", "register", room.account)["user_id"]
    room.path = "profile/" + room.uid
    try:
        state = room.call("PUT", "study", {"enabled": True})
        require(state["enabled"] and not state["notes"], "新账号摘要状态异常")
        attempts = [str(uuid.uuid4()) for _ in QUESTIONS]
        issue(room.uid, attempts)
        previous, failed = [], False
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
                try:
                    answer, result, issues = None, _blocked(raw), []
                except RuntimeError:
                    # The expected block did not meet the recovery contract.
                    # Classify the SAME response, never spend a second grant.
                    answer, result, issues = _outcome(raw)
                    issues.append("未确认预期格式拦截及学生资料保存")
            else:
                answer, result, issues = _outcome(raw)
            state = room.call("GET", "study")
            notes = state["notes"]
            require(state["enabled"], "摘要授权状态异常")
            row = dict(turn=n, build=BUILD, status=result["status"], review=issues,
                       notes=len(notes), memory_saved=result.get("memory_saved") is True)
            if answer is None:
                row["rejection"] = result["rejection"]
                if row["memory_saved"] != (notes != previous):
                    issues.append("拦截后的摘要回执与实际记录不符")
                if row["memory_saved"]:
                    if _verified_submission(question, notes, previous):
                        row["memory_source"] = "student_only"
                    else:
                        issues.append("未证实只保存了学生提交的资料")
            if n == 1:
                if not row["memory_saved"] or len(notes) != 1:
                    issues.append("未建立独立的第一轮学习记录")
                require(all("80%" not in note["note"] for note in notes), "初始记录提前出现补充条件")
            elif n == 2:
                if not (row["memory_saved"] and notes and notes[1:] == previous and
                        notes[0]["note"] == STUDENT_NOTE + SUPPLEMENT):
                    issues.append("补充资料缺失、来源错误或包含额外信息")
                    row.pop("memory_source", None)
                if len(notes) != 2:
                    issues.append("未能同时保留首轮记录与补充条件")
                if not issues:
                    row["no_grade"] = True
            else:
                row.update(restored=True, memory_used=result.get("memory_used") is True,
                           restated=answer is not None and _restated(answer))
                if not row["memory_used"] or not row["restated"]:
                    issues.append("重登后未确认从摘要准确复述补充条件")
            failed |= bool(issues)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            previous = notes
        return failed
    finally:
        room.cleanup()


def run_recovery(query):
    """Three one-use QA credits on the same account. True means review needed."""
    return _budgeted(query, (3,), _exercise)
