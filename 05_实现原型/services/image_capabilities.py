"""Self-hosted image intake. A diagram requires an explicit capability grant.

Use only the *primary* configured OpenAI-compatible endpoint. Neither the
normal text failover chain nor the hosted classroom provider is a fallback.
Only an authenticated JPEG transcription draft is returned to the student.
"""
from __future__ import annotations

from copy import copy
import json
import os
import re
from urllib import request as http
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request, session

from infra import runtime
from services import classroom_ocr, ocr_service
from services.turn_runtime import receipts

bp = Blueprint("self_hosted_images", __name__)
_PATHS = frozenset(("/api/image-capabilities", "/api/ocr", "/api/diagram"))
_MAX_BODY = 1280 * 1024
_LOOPBACK = frozenset(("127.0.0.1", "::1", "localhost"))


def authorize():
    """After the public gateway, before middleware that might parse a large body."""
    if request.path not in _PATHS or request.method == "OPTIONS":
        return
    # The hosted flow must have returned from the gateway already. Never
    # accept a gateway, guest or browser-provided identity as a local login.
    if os.environ.get("PAEG_GATEWAY_KEY"):
        return jsonify(error="请从教学站登录后访问。"), 403
    origin = request.headers.get("Origin")
    if (request.headers.get("Sec-Fetch-Site") == "cross-site"
            or origin and origin.rstrip("/") != request.host_url.rstrip("/")):
        return jsonify(error="请从当前教学站使用图片识别。"), 403
    uid = session.get("paeg_learner")
    if not isinstance(uid, str) or not re.fullmatch(r"u[0-9]+", uid):
        return jsonify(error="请先登录后再使用图片识别。"), 401
    store = runtime.get_user_store()
    if not store or not store.get_user(uid):
        return jsonify(error="请重新登录后再使用图片识别。"), 401
    if request.args:
        return jsonify(error="图片识别不接受查询参数。"), 400
    if request.method == "POST":
        if not request.is_json:
            return jsonify(error="请提交 JPEG 图片。"), 415
        if not request.content_length or request.content_length > _MAX_BODY:
            return jsonify(error="请提交一张大小合适的 JPEG 图片。"), 413
    elif request.content_length:
        return jsonify(error="查询图片识别能力时无需上传数据。"), 400


@bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _vision_target():
    if os.environ.get("PAEG_VISION_ENABLED") != "1":
        return None, "local"
    from llm_api import OpenAICompatModelAPI, LocalModelAPI
    try:
        from PIL import Image  # noqa: F401 - required to decode and strip metadata
        current = runtime.get_llm()
        primary = getattr(current, "_api", current)
        if type(primary) not in (OpenAICompatModelAPI, LocalModelAPI) or not primary.available():
            return None, "local"
        endpoint = urlsplit(primary._url())
        if (not endpoint.hostname or endpoint.username is not None or endpoint.query
                or endpoint.fragment or primary.provider_label.startswith("auth-")):
            return None, "local"
        if endpoint.hostname in _LOOPBACK:
            if endpoint.scheme not in ("http", "https") or not endpoint.port:
                return None, "local"
            return primary, "local"
        if endpoint.scheme != "https" or isinstance(primary, LocalModelAPI):
            return None, "local"
        provider = {"api.deepseek.com":"deepseek", "api.openai.com":"openai"}.get(endpoint.hostname, "custom")
        return primary, provider
    except Exception:
        # Failed provider discovery must neither expose a URL/key nor hide OCR.
        return None, "local"


class _NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _describe(primary, provider, raw):
    # Reuse the configured client's serialization, credentials and response
    # validation without mutating the shared text client during other requests.
    client = copy(primary)

    def send(req):
        if provider != "deepseek":
            # The standard chat-completions contract has no DeepSeek thinking field.
            payload = json.loads(req.data)
            payload.pop("thinking", None)
            req.data = json.dumps(payload).encode("utf8")
        handlers = [_NoRedirect()]
        if provider == "local":
            handlers.append(http.ProxyHandler({}))
        return http.build_opener(*handlers).open(req, timeout=min(client._timeout, 45))

    client._send = send
    token = receipts.set([])
    try:
        return client.chat(system=classroom_ocr.VISION_PROMPT, messages=classroom_ocr.image_messages(raw),
                           temperature=0, max_tokens=1800).strip()
    finally:
        receipts.reset(token)


@bp.get("/api/image-capabilities")
def capabilities():
    primary, provider = _vision_target()
    return jsonify(ocr=ocr_service.is_ocr_available(), diagram=primary is not None, provider=provider)


@bp.post("/api/ocr")
@bp.post("/api/diagram")
def transcribe():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"image"}:
        return jsonify(error="请仅提交一张 JPEG 图片。"), 400
    if request.path == "/api/ocr":
        return classroom_ocr.recognize(data, vision=False)
    primary, provider = _vision_target()
    if primary is None:
        return jsonify(error="当前模型尚未启用图示识别，可改用文字识别。"), 403
    return classroom_ocr.recognize(data, vision=True, describe=lambda raw: _describe(primary, provider, raw))
