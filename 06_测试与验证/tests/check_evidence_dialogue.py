"""Offline by default. Operators use acceptance_budget.run_subject(query, subject).

Only synthetic profiles and current questions go to the classroom. Reviewers
compare the redacted JSON lines with the separate criteria after collection.
"""
import json
import re
import sys
import time
import uuid

from biofrench_cases import CASES as LANG_BIO
from quantitative_cases import CASES as QUANT
from check_formative_dialogue import (Classroom, Suspended, decode, failure, require,
                                      safe_answer, MOVES, REFLECTIONS)

CASES = {**LANG_BIO, **QUANT}
REVISIONS = {"none", "missing_premise", "mechanism", "attribution", "incorrect", "overrefusal", "language"}
SIGNALS = {"unknown", "pause", "assent", "attempt", "reason", "revision", "transfer", "stuck"}


BUILD = "novis-20270102.20"
JUDGMENTS = {"unobserved", "self_report", "attempt", "uncertain", "conflict",
             "reasoned", "transfer_candidate", "reproduction"}
SKILLS = {"wait", "listen", "clarify", "invite", "model_step", "check_reason",
          "challenge", "explain", "plan", "practice"}
EVIDENCE = {"none", "quoted", "observed"}
TOOLS = {"corpus", "reason_check", "recall", "subject_reference", "counterexample",
         "language_check", "evidence_review", "arithmetic"}


def _educator_receipt(receipt, row):
    attention = receipt.get("intent_attention")
    if isinstance(attention,dict) and attention.get("applied") is True:
        fragments = attention.get("fragments")
        if type(fragments) is int and 0 <= fragments <= 3:
            row["attention_fragments"] = fragments
    raw = receipt.get("educator")
    raw = raw if isinstance(raw, dict) else {}
    public = {}
    for key, allowed in (("signal", SIGNALS), ("judgment", JUDGMENTS),
                         ("skill", SKILLS), ("evidence", EVIDENCE)):
        v = raw.get(key)
        public[key] = v if isinstance(v, str) and v in allowed else None
    tools = raw.get("tools")
    if not isinstance(tools, list) or not all(isinstance(t, str) and t in TOOLS for t in tools):
        tools = None
    public["tools"] = tools
    row["educator"] = public
    if None in public.values():
        row["review"].append("教育判断回执不完整")


def _emit(row):
    sys.stdout.write(json.dumps(row, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _receipt(receipt, row, issues):
    if receipt.get("build") == BUILD:
        row["build"] = BUILD
        _educator_receipt(receipt, row)
    elif receipt.get("build"):
        issues.append("构建版本不符")
    decision = receipt.get("teaching_decision") or {}
    review = receipt.get("evidence_review") or {}
    detected = receipt.get("subject_detected")
    row["subject_detected"] = detected if detected in {*CASES, "general", "learning", "english"} else None
    if detected != row["subject"]:
        issues.append("识别学科与预期不符")
    row["teaching_decision"] = {
        key: decision.get(key) if decision.get(key) in allowed else None
        for key, allowed in (("signal", SIGNALS), ("move", MOVES), ("previous", MOVES | {"none"}),
                             ("reflection", REFLECTIONS))}
    if None in row["teaching_decision"].values():
        issues.append("教学决策回执不完整")
    checks = review.get("checks")
    row["evidence_review"] = dict(
        status="passed" if review.get("status") == "passed" else None,
        checks=checks if type(checks) is int and checks in (1, 2, 3) else None,
        revision=review.get("revision") if review.get("revision") in REVISIONS else None)
    if None in row["evidence_review"].values():
        issues.append("缺少有效证据审查回执")
    for key in ("memory_used", "memory_saved", "profile_used", "current_preference"):
        row[key] = receipt.get(key) is True
    row.update(calls=int(receipt["inference_calls"]), tokens=int(receipt["total_tokens"]),
               stages=len(receipt["teaching_stages"]), sources=len(receipt.get("sources", [])))
    if receipt.get("warnings"):
        issues.append("教学流程降级")
    if row["turn"] in (1, 3) and not row["profile_used"] and not row["current_preference"]:
        issues.append("新课堂首轮未使用画像")
    if row["turn"] == 3 and not row["memory_used"]:
        issues.append("重登后未取用摘要")


def capture_rejection(raw, row):
    # Read only fixed fields from the terminal frame even if decode() will
    # reject the absent teacher text. Never emit drafts or private excerpts.
    frames = raw.replace("\r\n", "\n").strip().split("\n\n")
    done = [json.loads(frame.partition("\ndata: ")[2]) for frame in frames
            if frame.startswith("event: done\ndata: ")]
    if len(done) != 1 or done[0].get("status") != "failed":
        return
    receipt = done[0]
    if receipt.get("build") == BUILD:
        row["build"] = BUILD
    reason = receipt.get("rejection")
    row["rejection"] = reason if reason in ("evidence", "format") else None
    row["memory_saved"] = receipt.get("memory_saved") is True
    if receipt.get("memory_source") == "student_only":
        row["memory_source"] = "student_only"
    elif row["memory_saved"]:
        row.setdefault("review", []).append("拦截后保存的摘要来源待核对")
    if any(x.startswith(("event: presentation\n", "event: study_note\n")) for x in frames):
        row.setdefault("review", []).append("拦截后出现正文或内部事件")


def _teach(room, question, attempt, row=None):
    header = ("X-PAEG-Quota", "acceptance")
    room.http.addheaders.append(header)
    try:
        raw = room.call("POST", "teach/stream", dict(
            learner_id=room.uid, lesson=room.lesson, subject="general", subtopic="",
            grade_level="high_school", mode="teach", interactive=False,
            concept=question, attempt_token=attempt))
        if row is not None:
            capture_rejection(raw, row)
        return decode(raw)
    finally:
        room.http.addheaders.remove(header)


def run_dialogue(subject, issue, *, cases=CASES):
    profile = cases[subject]["profile"]
    questions = cases[subject]["questions"]
    attempts = [str(uuid.uuid4()) for _ in questions]
    room = Classroom()
    room.uid = room.call("POST", "register", room.account)["user_id"]
    room.path = "profile/" + room.uid
    failed = False
    try:
        room.call("PUT", room.path, dict(grade_level="high_school", self_description=profile))
        require(room.call("PUT", "study", {"enabled": True})["enabled"], "未启用摘要")
        state = room.call("GET", "study")
        require(state["enabled"] and not state["notes"], "初始摘要状态错误")
        previous = state["notes"]
        issue(room.uid, attempts)
        for n, (question, attempt) in enumerate(zip(questions, attempts), 1):
            issues = []
            row = dict(subject=subject, turn=n, lesson=1 + int(n > 2), question=question,
                       profile=profile, review=issues)
            if n == 3:
                old = room.lesson
                room.logout()
                room.login()
                require(room.lesson != old, "未切换课堂")
                state = room.call("GET", "study")
                row["profile_restored"] = room.call("GET", room.path).get("self_description") == profile
                row["notes_restored"] = bool(previous and state["enabled"] and state["notes"] == previous)
                if not row["profile_restored"] or not row["notes_restored"]:
                    issues.append("重登后未完整恢复画像和摘要")
                previous = state["notes"]
            start = time.monotonic()
            try:
                answer, receipt = _teach(room, question, attempt, row)
                row["answer"] = safe_answer(answer, room, attempt)
                row["characters"] = len(answer)
                row["questions"] = len(re.findall("[?？]", answer))
                _receipt(receipt, row, issues)
            except Exception as exc:
                issues.append(failure(exc))
            row["seconds"] = round(time.monotonic() - start, 2)
            state = room.call("GET", "study")
            row["notes"] = len(state["notes"])
            row["notes_changed"] = state["notes"] != previous
            if not state["enabled"] or row["notes_changed"] != row.get("memory_saved", False):
                issues.append("摘要授权或写入回执与实际状态不符")
            if n <= 2 and not row["notes_changed"]:
                issues.append("本轮条件未存入摘要")
            previous = state["notes"]
            _emit(row)
            failed |= bool(issues)
            if any(i in ("HTTP 429", "服务限流或额度不可用") for i in issues):
                raise Suspended
    finally:
        room.cleanup()
    return failed


if __name__ == "__main__":
    for name, case in CASES.items():
        for number, text in enumerate(case["questions"], 1):
            _emit(dict(subject=name, turn=number, question=text))
