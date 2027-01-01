"""Opt-in, online operator test. Run one process per subject.

run_subject(query, subject) uses the same D1 callback as acceptance_budget.
The two lessons have independent pairs of twenty-minute grants. Each subject
needs one uninterrupted process. No credentials or notes are kept on disk.
The delay is measured after logout, independent of inference and network time.
"""
import json
import time
import uuid

from acceptance_budget import _budgeted
from blind_agency_cases import CASES
from check_evidence_dialogue import SIGNALS, _emit, _receipt
from check_formative_dialogue import Classroom, Suspended, decode, failure, require, safe_answer

from check_evidence_dialogue import BUILD, _educator_receipt


def _educator(receipt, row, cases=CASES):
    if "educator" not in row:
        _educator_receipt(receipt, row)
    public = row["educator"]
    # These expectations are unavailable to the classroom. A disagreement
    # flags qualitative review, not an automatic grade of student learning.
    expected = cases[row["subject"]]["expected"][row["turn"] - 1]
    row["expected_judgment"] = list(expected)
    row["judgment_match"] = public["judgment"] in expected
    if not row["judgment_match"]:
        row["review"].append("理解判断与预期不同，请复核")


def _request(room, question, attempt):
    header = ("X-PAEG-Quota", "acceptance")
    room.http.addheaders.append(header)
    try:
        return room.call("POST", "teach/stream", dict(
            learner_id=room.uid, lesson=room.lesson, subject="general", subtopic="",
            grade_level="high_school", mode="teach", interactive=False,
            concept=question, attempt_token=attempt))
    finally:
        room.http.addheaders.remove(header)


def _record(raw, row, room, attempt, cases=CASES):
    # The ordinary decoder rejects failed replies. A blocked turn may still
    # acknowledge that the student's own question was saved independently.
    frames = raw.replace("\r\n", "\n").strip().split("\n\n")
    done = [json.loads(frame.partition("\ndata: ")[2]) for frame in frames
            if frame.startswith("event: done\ndata: ")]
    require(len(done) == 1 and isinstance(done[0], dict), "终止回执缺失")
    receipt = done[0]
    require("_study_note" not in receipt and
            not any(f.startswith("event: study_note\n") for f in frames), "流返回了内部摘要")
    if receipt.get("build") == BUILD:
        row["build"] = BUILD
    else:
        row["review"].append("构建标识不符，停止本组")
        return
    row["memory_saved"] = receipt.get("memory_saved") is True
    if receipt.get("status") == "failed":
        reason = receipt.get("rejection")
        row["rejection"] = reason if reason in ("format", "evidence") else None
        if receipt.get("memory_source") == "student_only":
            row["memory_source"] = "student_only"
        elif row["memory_saved"]:
            row["review"].append("失败后保存的记录来源不明确")
        if any(f.startswith("event: presentation\n") for f in frames):
            row["review"].append("失败轮次出现正文")
    answer, receipt = decode(raw)
    row["answer"] = safe_answer(answer, room, attempt)
    row["characters"] = len(answer)
    row["questions"] = answer.count("？") + answer.count("?")
    _receipt(receipt, row, row["review"])
    _educator(receipt, row, cases)


def _new_lesson(room, previous, profile, delay):
    old = room.lesson
    room.logout()  # clears cookies and verifies access denied for the old session
    started = time.monotonic()
    print("已退出首个课堂，开始计时。", flush=True)
    time.sleep(delay)
    elapsed = time.monotonic() - started
    require(elapsed >= delay, "延迟时间不足")
    room.login()
    require(room.lesson != old, "未切换课堂")
    state = room.call("GET", "study")
    require(state["enabled"], "重登后摘要授权异常")
    restored = dict(
        delay_seconds=round(elapsed, 3),
        profile_restored=room.call("GET", room.path).get("self_description") == profile,
        notes_restored=bool(previous and state["notes"] == previous))
    return state["notes"], restored


def _dialogue(subject, issue, delay, cases):
    room = Classroom()
    profile = cases[subject]["profile"]
    room.uid = room.call("POST", "register", room.account)["user_id"]
    room.path = "profile/" + room.uid
    flagged = False
    try:
        room.call("PUT", room.path, dict(grade_level="high_school", self_description=profile))
        require(room.call("PUT", "study", {"enabled": True})["enabled"], "未启用摘要")
        state = room.call("GET", "study")
        require(state["enabled"] and not state["notes"], "初始摘要状态错误")
        previous = state["notes"]
        for n, question in enumerate(cases[subject]["questions"], 1):
            issues = []
            row = dict(subject=subject, turn=n, lesson=1 + int(n > 2), question=question,
                       profile=profile, review=issues)
            if n == 3:
                previous, restored = _new_lesson(room, previous, profile, delay)
                row.update(restored)
                if not row["profile_restored"] or not row["notes_restored"]:
                    issues.append("重登后未完整恢复画像和已有摘要")
            if n in (1, 3):
                attempts = [str(uuid.uuid4()), str(uuid.uuid4())]
                issue(room.uid, attempts)
            attempt = attempts[(n - 1) % 2]
            start = time.monotonic()
            try:
                _record(_request(room, question, attempt), row, room, attempt, cases)
            except Exception as exc:
                issues.append(failure(exc))
            row["seconds"] = round(time.monotonic() - start, 2)
            state = room.call("GET", "study")
            row["notes"] = len(state["notes"])
            row["notes_changed"] = state["notes"] != previous
            if not state["enabled"] or row["notes_changed"] != row.get("memory_saved", False):
                issues.append("摘要回执与授权或实际状态不符")
            if n <= 2 and not row["notes_changed"]:
                issues.append("本轮条件未存入摘要")
            previous = state["notes"]
            _emit(row)
            flagged |= bool(issues)
            if row.get("build") != BUILD or not state["enabled"] or any(
                    i in ("HTTP 429", "服务限流或额度不可用") for i in issues):
                raise Suspended("本组已停止，不自动重发")
    finally:
        room.cleanup()
    return flagged


def run_subject(query, subject, delay=300, *, cases=CASES):
    """Return True for rows needing review. All responses require blind reading."""
    require(subject in cases and len(cases[subject]["questions"]) == 4, "未知学科或轮数不符")
    require(type(delay) is int and delay >= 300, "首课注销后须至少等待五分钟")
    return _budgeted(query, (2, 2), lambda issue: _dialogue(subject, issue, delay, cases))
