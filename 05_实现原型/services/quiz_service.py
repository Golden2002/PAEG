# -*- coding: utf-8 -*-
"""交互式教学选择题服务（v0.67 ⭐ Oracle 设计 MVP）

用户需求：教学环节出选择题推动教学过程——LLM 出题（题干+4选项）→
前端点选 → 判断对错 → 掌握度更新 → 推进教学。

MVP：按钮触发（测试我一下）+ 交互卡片 + 掌握度反馈（EMA）。
"""
from __future__ import annotations

import json
import re
import time
import uuid
import threading
import logging
import sqlite3
from services import learning_evidence

_lock = threading.RLock()
from typing import Dict, Optional, List

# 内存题库（TTL 10 分钟，防泄漏 + 一题一答）
QUIZ_STORE: Dict[str, dict] = {}
QUIZ_TTL = 600  # 秒

# 掌握度 EMA 系数
QUIZ_MASTERY_ALPHA = 0.2

# v0.67 ⭐ 内置题库（LLM 失败时的确定性真实题——非自评题）
_BUILTIN_QUIZ = [
    {
        "concepts": ("极限", "lim"),
        "stem": "函数 f(x) 当 x 趋近 a 时的极限为 L 的含义是：",
        "options": ["f(a) = L", "当 x 无限接近 a 时，f(x) 无限接近 L",
                    "f(x) 在 a 处必须有定义", "x 必须等于 a 时才有极限"],
        "correct_idx": 1,
        "explanation": "极限描述的是 x 趋近 a 时 f(x) 的趋近行为，不要求 f(a) 有定义。",
    },
    {
        "concepts": ("导数", "微积分"),
        "stem": "函数 f 在 x=a 处的导数 f'(a) 的几何意义是：",
        "options": ["函数在 a 点的函数值", "函数图像在 a 点的切线斜率",
                    "函数在 a 点的凹凸性", "函数在 [a, b] 区间的平均变化率"],
        "correct_idx": 1,
        "explanation": "导数 f'(a) 就是曲线 y=f(x) 在点 (a, f(a)) 处切线的斜率。",
    },
    {
        "concepts": ("二次函数", "抛物线"),
        "stem": "二次函数 y = x² - 4x + 3 的顶点坐标是：",
        "options": ["(2, -1)", "(-2, 3)", "(4, 3)", "(0, 3)"],
        "correct_idx": 0,
        "explanation": "配方得 y = (x-2)² - 1，顶点为 (2, -1)。",
    },
    {
        "concepts": ("矩阵", "线性代数"),
        "stem": "矩阵乘法 A×B 能进行的前提是：",
        "options": ["A 和 B 都是方阵", "A 的列数 = B 的行数",
                    "A 的行数 = B 的列数", "A 和 B 同型"],
        "correct_idx": 1,
        "explanation": "A(m×n) 与 B(n×p) 可乘，要求 A 的列数 = B 的行数。",
    },
    {
        "concepts": ("概率", "统计"),
        "stem": "掷两枚均匀骰子，点数之和为 7 的概率是：",
        "options": ["1/6", "1/12", "1/36", "5/36"],
        "correct_idx": 0,
        "explanation": "和为 7 的组合有 6 种（1+6,2+5,3+4,4+3,5+2,6+1），总 36 种，概率 6/36=1/6。",
    },
    {
        "concepts": ("向量", "几何"),
        "stem": "两个非零向量 a、b 垂直的充要条件是：",
        "options": ["a·b = 0", "a·b > 0", "a 与 b 共线", "|a| = |b|"],
        "correct_idx": 0,
        "explanation": "垂直 ⇔ 数量积 a·b = 0（两非零向量）。",
    },
]


def _builtin_quiz_for(concept: str) -> Optional[dict]:
    """按概念关键词匹配内置题（真实知识点题）。"""
    if not concept:
        return None
    c = concept.lower()
    for q in _BUILTIN_QUIZ:
        if any(k in c for k in q["concepts"]):
            return q
    return None


def _issue(learner, subject, data, source, issuer):
    data.update(_issuer=issuer, _owner=str(learner.id), _expires=time.monotonic()+QUIZ_TTL, _answered=False,
                subject=subject, source=source, kind="self_report" if source == "self" else "objective")
    with _lock:
        while QUIZ_STORE:
            first = next(iter(QUIZ_STORE))
            if QUIZ_STORE[first]["_expires"] > time.monotonic() and len(QUIZ_STORE) < 4096:
                break
            QUIZ_STORE.pop(first)
        QUIZ_STORE[data["quiz_id"]] = data
    return {key: data[key] for key in ("quiz_id", "stem", "options", "concept", "difficulty",
                                       "retry_of", "kind", "source")}


def _get_valid(quiz_id: str) -> Optional[dict]:
    q = QUIZ_STORE.get(quiz_id)
    if not q:
        return None
    if time.monotonic() >= q.get('_expires', 0):
        QUIZ_STORE.pop(quiz_id, None)
        return None
    return q


def generate_choice(learner, subject: str, concept: str,
                    difficulty: int = 1, previous_concepts: Optional[List[str]] = None, *, issuer=None) -> dict:
    """LLM 生成一道 4 选项选择题。

    返回 {quiz_id, stem, options[4], concept, difficulty, retry_of}
    失败 → 确定性兜底题（UI 不死锁）。
    """
    grade = getattr(learner, 'grade_level', 'high_school')
    grade_cn = {'middle_school': '初中', 'high_school': '高中',
                'undergraduate': '本科', 'graduate_exam': '考研'}.get(grade, grade)
    qid = 'qz_%s_%s' % (time.strftime('%Y%m%d%H%M'), uuid.uuid4().hex)

    from services.course_policy import Policy, locate
    course = locate(subject, concept, grade)
    if course:
        try:
            if Policy().approved(course):
                db = learning_evidence.store()
                index = db.stage(str(learner.id), course) if db else 0
                if not index:
                    # Continue within this browser while a graded item is alive.
                    # Only persistent evidence may make the retest available.
                    with _lock:
                        index = int(any(q.get("_answered") and q.get("_issuer") == issuer
                                        and q.get("_owner") == str(learner.id)
                                        and q.get("evidence_topic") == course["revision"]
                                        and q["_expires"] > time.monotonic()
                                        for q in QUIZ_STORE.values()))
                item = course["items"][index]
                data = {"quiz_id":qid, "stem":item["stem"], "options":list(item["options"]),
                        "correct_idx":item["answer"], "explanation":item["why"],
                        "concept":course["title"], "difficulty":difficulty, "retry_of":None,
                        "evidence_topic":course["revision"], "course":course["id"]}
                return _issue(learner, course["subject"], data, "teacher_reviewed", issuer)
        except (sqlite3.Error, OSError):
            logging.getLogger("paeg").warning("审校状态不可用，使用常规练习流程")
    prompt = (
        f"你是{grade_cn}{subject}老师。为概念「{concept}」出一道单项选择题。\n"
        "要求：\n"
        "1. 题干清晰、考查核心理解（非记忆）\n"
        "2. 4 个选项，只有一个正确，干扰项有迷惑性\n"
        "3. 难度：" + {0: '基础', 1: '中等', 2: '进阶'}.get(difficulty, '中等') + "\n"
        "4. 只输出 JSON：{\"stem\": \"题干\", \"options\": [\"A\",\"B\",\"C\",\"D\"], "
        "\"correct_idx\": 0-3, \"explanation\": \"解析（讲清为什么）\"}\n"
        "5. 不要输出 JSON 以外任何文字"
    )
    try:
        from subagents import _safe_chat
        from infra.runtime import get_llm
        llm = get_llm()
        parsed = None
        # v0.67 ⭐ 重试 2 次（DeepSeek 偶发空响应/JSON 解析失败）
        for _attempt in range(3):
            r = _safe_chat(llm, prompt, f"概念：{concept}", max_tokens=400)
            if r:
                clean = r.strip()
                if clean.startswith('```'):
                    clean = clean.split('```')[1].lstrip('json').strip()
                try:
                    parsed = json.loads(clean)
                    break
                except Exception:
                    m = re.search(r'\{[^{}]*"stem"[^{}]*\}', clean, re.S)
                    if m:
                        try:
                            parsed = json.loads(m.group(0))
                            break
                        except Exception:
                            parsed = None
            import time as _t
            _t.sleep(1.0)
        if (isinstance(parsed, dict) and isinstance(parsed.get("options"), list)
                and len(parsed["options"]) == 4 and isinstance(parsed.get("stem"), str)
                and parsed["stem"].strip() and all(isinstance(x, str) and x.strip() for x in parsed["options"])
                and type(parsed.get("correct_idx")) is int and 0 <= parsed["correct_idx"] < 4):
            opts = [str(o)[:120] for o in parsed['options']]
            data = {
                'quiz_id': qid,
                'stem': str(parsed.get('stem', ''))[:300],
                'options': opts,
                'correct_idx': parsed['correct_idx'],
                'explanation': str(parsed.get('explanation', ''))[:300],
                'concept': concept,
                'difficulty': difficulty,
                'retry_of': None,
            }
            if len(set(o.strip() for o in opts)) == 4:
                return _issue(learner, subject, data, "model", issuer)
    except Exception as _e:
        print(f"[PAEG][quiz_service] 出题失败: {_e}")

    # v0.67 ⭐ 兜底优先内置题库（真实知识点题，非自评题）
    _bq = _builtin_quiz_for(concept)
    if _bq:
        qid2 = 'qz_%s_%s' % (time.strftime('%Y%m%d%H%M'), uuid.uuid4().hex)
        data = {
            'quiz_id': qid2,
            'stem': _bq['stem'],
            'options': list(_bq['options']),
            'correct_idx': _bq['correct_idx'],
            'explanation': _bq['explanation'],
            'concept': concept,
            'difficulty': difficulty,
            'retry_of': None,
        }
        return _issue(learner, subject, data, "builtin", issuer)

    # 自评兜底（无内置题匹配时，描述更丰富引导自定义回答）
    fb = {
        'quiz_id': qid,
        'stem': f'关于「{concept}」，请选择最符合你当前掌握程度的选项。'
                f'（本题为自评题：如果选项都不合适，可以直接在下方输入框描述你的理解，'
                f'例如"我大概知道 {concept} 的定义，但不会算题目"。）',
        'options': ['我已掌握基本概念，可以继续', '大致了解，需要例题巩固',
                    '听过但很模糊，需要重新讲解', '完全陌生，从零开始'],
        'correct_idx': 0,
        'explanation': '这是自评题——你的选择或输入会直接告诉我该从哪一步继续教学，'
                       f'我会根据你的反馈调整对「{concept}」的讲解节奏。',
        'concept': concept,
        'difficulty': difficulty,
        'retry_of': None,
    }
    return _issue(learner, subject, fb, "self", issuer)


def grade_answer(learner, quiz_id: str, selected_idx: int, confidence=None, *, issuer=None) -> dict:
    if type(selected_idx) is not int or selected_idx not in range(4):
        return {"error": "invalid_selection"}
    if confidence is not None and (type(confidence) not in (int, float) or not 0 <= confidence <= 1):
        return {"error": "invalid_confidence"}
    with _lock:
        q = _get_valid(quiz_id)
        if not q or not q["_owner"] or q["_owner"] != str(learner.id) or q["_issuer"] != issuer:
            return {"error": "quiz_expired"}
        if q.get("source") == "teacher_reviewed":
            from services.course_policy import CATALOG, Policy
            row = CATALOG.get(q["course"])
            try:
                valid = row and row["revision"] == q["evidence_topic"] and Policy().approved(row)
                if valid and not q["_answered"] and q["stem"] == row["items"][2]["stem"]:
                    db = learning_evidence.store()
                    valid = db is not None and db.stage(str(learner.id), row) == 2
            except (sqlite3.Error, OSError):
                valid = False
            if not valid:
                return {"error": "quiz_expired"}
        if q["_answered"]:
            return {"error": "already_answered"}
        q["_answered"] = True
        concept = q["concept"]
        if q["kind"] == "self_report":
            return {"kind": "self_report", "correct": None, "mastery_delta": 0, "new_mastery": None,
                    "concept": concept, "suggested_next": ("concept", "example", "review", "intro")[selected_idx],
                    "feedback_zh": ("可以先试一道应用题。", "建议结合例题巩固。", "建议换一种方式解释。",
                                    "建议从已有知识讲起。")[selected_idx]}
        correct = selected_idx == q["correct_idx"]
        delta = 0.0
        new_mastery = None
        sm = getattr(learner, "subjects_mastery", None)
        trusted = q["source"] == "teacher_reviewed"
        if trusted and isinstance(sm, dict):
            entry = sm.get(concept)
            if not isinstance(entry, dict):
                entry = {"mastery": entry} if isinstance(entry, (int, float)) else {}
            old = entry.get("mastery")
            old = old if isinstance(old, (int, float)) and 0 <= old <= 1 else 0.5
            new_mastery = round(max(0, min(1, old + QUIZ_MASTERY_ALPHA * (0.08 if correct else -0.15))), 3)
            delta = round(new_mastery - old, 3)
            prior = entry.get("count", 0)
            sm[concept] = {**entry, "mastery": new_mastery, "count": 1+(prior if type(prior) is int else 0)}
    review = None
    if trusted and re.fullmatch(r"(?:u[0-9]+|web_[a-zA-Z0-9_-]{1,100})", str(learner.id)):
        from services.srs_service import add_card
        review = add_card(str(learner.id), concept, q["subject"], quality=4 if correct else 2)
    if trusted:
        from infra.sessions import SESSIONS
        SESSIONS.pop(f"teach_pregen_{learner.id}", None)
        SESSIONS.pop(f"teach_generation_{learner.id}", None)
        if re.fullmatch(r"u[0-9]+",str(learner.id)):
            from infra.runtime import get_user_store
            store = get_user_store()
            if store is not None and store.get_user(learner.id):
                store.save_learner(learner.id, learner)
    evidence_status = "disabled"
    try:
        db = learning_evidence.store()
        if db:
            evidence_status = "recorded" if db.record(str(learner.id), q, correct, confidence) else "skipped"
    except (OSError, sqlite3.Error, ValueError):
        logging.getLogger("paeg").warning("小测证据未写入")
        evidence_status = "unavailable"
    suggested_next = "concept" if correct else "retry"
    feedback_zh = ("请试着解释其他选项为什么不成立。" if correct else
                   "请对照解析，找出你在判断时遗漏的条件，再试一道同类题。")

    if not trusted:
        feedback_zh = "练习题按参考答案判断，未经学科教师审校，不更新掌握度。"+feedback_zh
    # v0.67 ⭐ 衔接机制：判题结果写回 chat_hist → 下一次教学能引用（对话连贯）
    try:
        from infra.sessions import SESSIONS
        _uid = str(getattr(learner, "id", "") or "")
        _hist = SESSIONS.setdefault(f"chat_hist_{_uid}", [])
        _hist.append({
            "role": "assistant",
            "content": f"[小测·{concept}] {feedback_zh}",
            "quiz": {"quiz_id": quiz_id, "correct": correct,
                     "concept": concept, "selected_idx": selected_idx},
        })
        if len(_hist) > 60:
            SESSIONS[f"chat_hist_{_uid}"] = _hist[-60:]
    except Exception:
        pass

    return {
        'kind': 'objective', 'source': q['source'], 'reviewed': trusted, 'evidence_status': evidence_status,
        'review_due': (review or {}).get('due'),
        'correct': correct,
        'correct_idx': q.get('correct_idx', -1),
        'explanation': q.get('explanation', ''),
        'mastery_delta': delta,
        'new_mastery': new_mastery,
        'suggested_next': suggested_next,
        'feedback_zh': feedback_zh,
        'concept': concept,
    }
