"""Editorial and course endpoints, disabled for mutations without a reviewer."""
import hmac
import json
import os
from pathlib import Path
import sqlite3
from flask import Blueprint, jsonify, request, send_from_directory

from services.course_policy import CATALOG, Policy

bp = Blueprint("courses", __name__)
ROOT = Path(__file__).resolve().parents[1]


@bp.after_request
def protect(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@bp.route("/studio/")
@bp.route("/studio/<path:asset>")
def studio(asset="index.html"):
    return send_from_directory(ROOT / "studio_web", asset)


@bp.route("/review/")
def review_page():
    return send_from_directory(ROOT / "services", "review.html")


@bp.route("/api/courses")
def courses():
    policy = Policy()
    result = []
    for c in CATALOG.values():
        try:
            decision = policy.approved(c)
        except (OSError, sqlite3.Error):
            decision = False
        # Sample task keys are published separately in the public trial. This
        # service returns full task details only to a reviewer for the subject.
        details = c if identity(c["subject"]) else {k:v for k,v in c.items() if k != "items"}
        result.append({**details, "approved": decision, "item_count":len(c["items"])})
    return jsonify(courses=result, preview=False)


def identity(subject):
    # Only out-of-band provisioned identities. A body or query parameter cannot sign.
    key = request.headers.get("X-Course-Key", "").strip().encode()
    if len(key) < 32:
        return None
    try:
        people = json.loads(os.environ.get("PAEG_REVIEWERS", "{}"))
        matches = [name for name, user in people.items()
                   if name.strip() and isinstance(user["subjects"], list)
                   and subject in user["subjects"] and hmac.compare_digest(user["key"].encode(), key)]
        if len(matches) == 1:
            return matches[0]
    except (KeyError, ValueError, TypeError, AttributeError):
        pass
    return None


@bp.route("/api/courses/decision", methods=["POST"])
def decide():
    if not request.is_json or request.content_length is None or request.content_length > 8192:
        return jsonify(error="请提交不超过 8 KiB 的 JSON 审校记录。"), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="未能读取审校表。"), 400
    try:
        course = CATALOG[data["id"]]
        actor = identity(course["subject"])
        if not actor:
            return jsonify(error="需要本学科的教师审校权限。"), 403
        if not all(data.get(key) is True for key in ("source_checked", "questions_checked", "scope_checked")):
            return jsonify(error="请逐项核对来源、题目与学段。"), 400
        Policy().review(course["id"], data["revision"], actor, data["approved"], data["note"])
        return jsonify(ok=True, approved=data["approved"])
    except (TypeError, KeyError, ValueError):
        return jsonify(error="课程版本已更改或审校记录不完整，请重新核对。"), 409
    except (sqlite3.Error, OSError):
        return jsonify(error="未能保存决定，请核对记录后再操作。"), 503


@bp.route("/api/strategy/<subject>", methods=["POST"])
def strategy(subject):
    actor = identity(subject)
    if not actor:
        return jsonify(error="未获授权"), 403
    if request.content_length is None or request.content_length > 8192:
        return jsonify(error="记录过大"), 413
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="请求格式无效"), 400
    policy = Policy()
    try:
        action = data.get("action", "list")
        if action == "propose":
            scope = {k: data[k] for k in ("grade_level", "course_id") if k in data}
            if any(not isinstance(v, str) or not v.strip() for v in scope.values()):
                return jsonify(error="请明确适用的课程或学段。"), 400
            policy.propose(subject, data["text"], actor=actor, **scope)
        elif action != "list":
            pid = data["id"]
            if not policy.belongs_to(pid, subject):
                return jsonify(error="提议不存在或超出授权范围"), 404
            policy.decide(pid, action, actor, **{k:data[k] for k in
                          ("source","before","after","unsafe","confidence") if k in data})
        return jsonify(records=policy.records(subject))
    except (KeyError, TypeError, ValueError, AttributeError):
        return jsonify(error="请检查证据来源、评审人员、状态和评分范围。"), 409
    except (sqlite3.Error, OSError):
        return jsonify(error="无法核实策略状态。"), 503
