"""Same-origin, stateless teacher preview and in-memory export."""
import logging
from pathlib import Path

from flask import Blueprint, Response, jsonify, request

from services.material_draft import DraftError, draft
from services.material_export import export

bp = Blueprint("material_drafts", __name__)
LIMIT = 192 * 1024


@bp.after_request
def no_storage(resp):
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
    return resp


@bp.get("/materials/")
def studio():
    page = Path(__file__).with_name("material_editor.html").read_text(encoding="utf-8")
    return Response(page.replace('data-server="off"', 'data-server="on"', 1), mimetype="text/html")


@bp.before_request
def check():
    if request.method != "POST":
        return
    if not request.is_json:
        return jsonify(error="请求须使用 JSON。"), 415
    if request.content_length is None or request.content_length > LIMIT:
        return jsonify(error="请将草案控制在 192 KiB 以内。"), 413
    if request.headers.get("Sec-Fetch-Site") == "cross-site":
        return jsonify(error="请在当前站点打开备课页面。"), 403
    from tool_registry import is_tool_allowed_by_preset
    if not is_tool_allowed_by_preset("generate_handout"):
        return jsonify(error="当前模式禁止制作教学材料。"), 403


@bp.errorhandler(DraftError)
def invalid(error):
    return jsonify(error=str(error)), 422


def _payload():
    try:
        obj = request.get_json(silent=True)
    except RecursionError:
        obj = None
    if not isinstance(obj, dict):
        raise DraftError("请提交有效的草案对象。")
    return obj


@bp.post("/api/lesson_prep/draft")
def new_draft():
    data = _payload()
    result = draft(data.get("topic"), **{k: data[k] for k in ("subject", "grade", "duration_min", "objectives", "sources") if k in data})
    return jsonify(classroom=result)


@bp.post("/api/lesson_prep/export")
def download():
    data = _payload()
    try:
        blob, name, mime = export(data.get("classroom"), data.get("format", "bundle"))
    except DraftError:
        raise
    except Exception as exc:
        logging.getLogger("paeg").warning("课堂材料导出失败 %s", type(exc).__name__)
        return jsonify(error="无法生成该文件。草案仍在编辑器中，可先保存 JSON。"), 503
    return Response(blob, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@bp.post("/api/lesson_prep/generate")
def generate_activities():
    from infra.runtime import get_paeg
    from services.material_generation import generate, prepare
    payload = prepare(_payload())
    try:
        return jsonify(generate(get_paeg().model, payload))
    except DraftError:
        raise
    except Exception as exc:
        logging.getLogger("paeg").warning("备课模型暂不可用 %s", type(exc).__name__)
        return jsonify(error="生成未完成。原有草案已保留，请核对模型配置或稍后重试。"), 503
