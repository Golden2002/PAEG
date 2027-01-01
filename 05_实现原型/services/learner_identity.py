"""Bind production teaching, quiz, profile and history records to a signed session."""
from uuid import uuid4
from flask import current_app, request, session


def principal():
    if not current_app.config.get("PAEG_BIND_LEARNER"):
        return None
    if not session.get("paeg_learner"):
        session["paeg_learner"] = "web_" + uuid4().hex
    return session["paeg_learner"]


def signed_in(user_id):
    session.clear()
    session["paeg_learner"] = str(user_id)


def authorize_learner():
    if not current_app.config.get("PAEG_BIND_LEARNER") or request.method == "OPTIONS":
        return
    if request.path.startswith("/uploads/"):
        name = (request.view_args or {}).get("filename", "")
        uid = principal()
        if not (name.startswith((uid + "/", "voice/" + uid + "/")) or name.startswith("avatar/avatar_" + uid + ".")):
            return {"error": "无权读取该文件。"}, 403
        return
    if not request.path.startswith(("/api/", "/agent/")):
        return
    if request.path in ("/api/login", "/api/register", "/api/logout") and request.method == "POST":
        if request.headers.get("Sec-Fetch-Site") == "cross-site" or not request.is_json:
            return {"error":"请从当前站点登录或退出。"}, 403
        return
    # Flask handlers using force=True must never be able to bypass the JSON check.
    bound = request.path.startswith(("/api/teach", "/api/chat", "/api/profile/", "/api/conversations/",
                                     "/api/meta-log/", "/api/user-library/", "/api/method", "/api/answer",
                                     "/api/knowledge", "/api/affection", "/api/solve", "/api/feedback",
                                     "/api/generate", "/api/manim/generate", "/api/ppt/generate", "/api/voice/tts"))
    if bound and request.method in ("POST","PUT","PATCH") and not request.is_json:
        return {"error":"请使用 JSON 提交。"}, 415
    if request.path.startswith(("/api/courses", "/api/strategy/", "/api/lesson_prep/")):
        return
    data = request.get_json(silent=True) if request.is_json else None
    sources = [request.view_args or {}, request.args, request.form if request.mimetype in
               ("multipart/form-data", "application/x-www-form-urlencoded") else {},
               data if isinstance(data,dict) else {}]
    claims = [str(src[k]).strip() for src in sources for k in ("learner_id", "user_id")
              if src.get(k) is not None and str(src[k]).strip()]
    if claims and any(value != principal() for value in claims):
        return {"error":"学习账户与当前会话不一致，请重新登录。"}, 403
    if request.path in ("/api/avatar", "/api/upload") and request.form.get("learner_id") != principal():
        return {"error": "上传须附带当前会话的学习账户。"}, 403
    if bound and isinstance(data,dict):
        data["learner_id"] = principal()
