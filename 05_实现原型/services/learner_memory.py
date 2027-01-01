"""Build bounded, read-only context. Raw observations are never directives."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import closing

from services import course_policy as courses, learning_evidence as scores

INSTRUCTIONS = {
    "basic": "先核对一个必要的先修概念，用具体例子搭桥，每步只引入一个新关系。",
    "derive": "在确认基础成立后给出推导的关键条件，请学生构造一个反例或解释适用范围。",
    "draw": "优先用标有单位的示意图或对照表，要求学生把关系转述为一句话。",
    "read": "用短段落辨析相近概念，留下一个需要学生自己补全的推理步骤。",
    "try": "请学生先预测一个结果，再用一个简短任务检验其理由。",
    "short": "本轮只处理一个关键判断，随后停下等候学生。",
    "contrast": "上次同版本审校题未答对，先用对照例定位遗漏条件，再撤去提示复问。不要给学生贴标签。",
    "transfer": "上次独立题答对，换一个情境核对推理。不能据一次作答宣布已掌握。",
    "due": "已进入延迟复测期，先让学生独立作答另一题，在提交之前不要给出答案或暗示。",
    "calibrate": "此前把握较高但判断有误，邀请学生找出能推翻原判断的证据，避免重复公布分数。",
}
_PREFS = {
    "depth_pref": {"基础入门":"basic","basic":"basic","深入钻研":"derive","deep":"derive"},
    "cognitive_style": {"视觉型":"draw","visual":"draw","阅读型":"read","reading":"read",
                        "动觉型":"try","kinesthetic":"try"},
    "learning_rhythm": {"短":"short","short":"short"},
}


def recent(learner, subject, concept):
    """Use the latest actual result only for this learner on the current approved revision."""
    uid = str(getattr(learner, "id", ""))
    db = scores.store()
    if not db or not db.path.exists() or not re.fullmatch(r"u[0-9]+|web_[A-Za-z0-9_-]{1,100}", uid):
        return []
    row = courses.locate(subject, concept, getattr(learner, "grade_level", ""))
    if not row or not courses.Policy().approved(row):
        return []
    now = time.time()
    with closing(sqlite3.connect(db.path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.3)) as conn:
        last = conn.execute("""SELECT correct,confidence FROM evidence
            WHERE learner=? AND topic=? AND source='teacher_reviewed' AND ts BETWEEN ? AND ?
            ORDER BY ts DESC,rowid DESC LIMIT 1""", (
            db.tag("learner", uid), db.tag("topic", row["subject"], row["revision"]),
            now - scores.MAX_DAYS * scores.DAY, now)).fetchone()
    if not last:
        return []
    if db.stage(uid, row, now) == 2:
        if re.match(r"^\s*(?:请)?(?:跳过复测|暂不复测|不做复测)(?:[，。,:：\s]|$)", str(concept)):
            db.waive(uid, row, now)
            return []
        return ["due"]
    if last[0]:
        return ["transfer"]
    return ["contrast", "calibrate"] if (last[1] or 0) >= .8 else ["contrast"]


def context_for(learner, subject, concept):
    """Only constant teaching moves can cross the system boundary."""
    answers = getattr(learner, "questionnaire_answers", None) or {}
    chosen, ids, quotes = [], [], []
    if isinstance(answers, dict):
        for k, options in _PREFS.items():
            pref = answers.get(k)
            if isinstance(pref, str) and pref in options:
                chosen.append(options[pref])
                ids.append("profile."+k)
    try:
        moves = recent(learner, subject, concept)
        if moves:
            ids.append("reviewed."+moves[0])
            chosen = moves if "due" in moves else moves + chosen
    except (OSError, sqlite3.Error, ValueError):
        pass  # Missing, stale or unavailable records must not imply weakness.
    if chosen == ["due"]:
        return {"instruction":INSTRUCTIONS["due"],"source_ids":["reviewed.due"],"evidence":""}
    desc = getattr(learner, "self_description", "")
    if isinstance(desc, str) and desc.strip():
        desc = re.sub(r"[\w.+-]+@[\w.-]+|\d{7,}", "〔已省略〕", desc)
        quotes.append({"type":"learner_note", "text":" ".join(desc.split())[:240]})
        ids.append("profile.note")
    try:
        from services.grounded_context import retrieve
        refs = retrieve(learner, subject, concept)
        for ref in refs[:2]:
            evidence_id = str(ref["id"])[:64]
            if not re.fullmatch(r"[\w.:-]+", evidence_id):
                continue
            ids.append(evidence_id)
            quotes.append({"type":"reference","id":evidence_id,"title":str(ref["title"])[:90],
                           "locator":str(ref["locator"])[:200],"excerpt":str(ref["excerpt"])[:320]})
    except (ImportError, OSError, sqlite3.Error, KeyError, ValueError, TypeError):
        pass
    return {"instruction":"\n".join(INSTRUCTIONS[k] for k in chosen),
            "source_ids":ids,"evidence":json.dumps(quotes,ensure_ascii=False) if quotes else ""}
