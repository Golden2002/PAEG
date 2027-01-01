"""quiz.py — 交互式教学选择题蓝图（v0.67）。

§3.45 架构拆分 P1-6：自 server.py 迁出（原 L1060-1092），行为字节级不变。
依赖注入：SESSIONS（infra.sessions 同引用）、_anon_learner_id（utils）、
ensure_learner_session（services._learner_session）、quiz_service 懒加载。
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request, session
import uuid
import logging

from infra.sessions import SESSIONS
from services._learner_session import ensure_learner_session

bp = Blueprint("quiz", __name__)


def _learner(data):
    lid = str(data.get("learner_id") or "").strip()
    if not lid:
        lid = session.setdefault("quiz_learner", "web_" + uuid.uuid4().hex)
    learner = ensure_learner_session(lid, {**data, "id": lid}, SESSIONS)
    if request.path.endswith("/next"):
        from utils import _hydrate_learner
        _hydrate_learner(learner, data)
    return learner


@bp.route("/api/teach/quiz/next", methods=["POST"])
def teach_quiz_next():
    """v0.67 交互式教学选择题：出题。{learner_id, concept, subject, difficulty}"""
    data = request.get_json(force=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="invalid_input"), 400
    learner = _learner(data)
    concept = str(data.get("concept") or "").strip() or "当前知识点"
    subject = str(data.get("subject") or "")
    if str(data.get("difficulty", 1)) not in ("0", "1", "2"):
        return jsonify(error="invalid_difficulty"), 400
    difficulty = int(data.get("difficulty", 1))
    try:
        from services.quiz_service import generate_choice
        issuer = session.setdefault("quiz_issuer", uuid.uuid4().hex)
        result = generate_choice(learner, subject, concept, difficulty, issuer=issuer)
        return jsonify(result)
    except Exception as e:
        logging.getLogger("paeg").error("出题失败 %s", type(e).__name__)
        return jsonify(error="出题暂时不可用"), 500


@bp.route("/api/teach/quiz/answer", methods=["POST"])
def teach_quiz_answer():
    """v0.67 交互式教学选择题：判题 + 掌握度更新。{learner_id, quiz_id, selected_idx}"""
    data = request.get_json(force=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="invalid_input"), 400
    learner = _learner(data)
    quiz_id = str(data.get("quiz_id") or "").strip()
    selected_idx = data.get("selected_idx")
    if not quiz_id or selected_idx is None:
        return jsonify({"error": "quiz_id and selected_idx required"}), 400
    try:
        from services.quiz_service import grade_answer
        if str(selected_idx) not in ("0", "1", "2", "3"):
            return jsonify(error="invalid_selection"), 400
        result = grade_answer(learner, quiz_id, int(selected_idx), data.get("confidence"),
                              issuer=session.get("quiz_issuer", ""))
        if "error" in result:
            return jsonify(result), {"already_answered": 409, "quiz_expired": 410}.get(result["error"], 400)
        return jsonify(result)
    except Exception as e:
        logging.getLogger("paeg").error("判题失败 %s", type(e).__name__)
        return jsonify(error="判题暂时不可用"), 500
