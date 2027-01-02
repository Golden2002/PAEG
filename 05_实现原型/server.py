"""
PAEG Flask 后端服务（v0.73 权威版本；v0.38 起多用户扩展+SQLite）

实现 API 契约（详见 07_参考与勘误/01_API契约.md）：
- POST /api/teach - 同步教学
- POST /api/teach/stream - 流式教学 (SSE)
- GET /api/profile/<learner_id>
- GET /api/meta-log/<learner_id>
- POST /api/batch
- GET /api/knowledge/<concept_id>
- GET /api/health

启动：
    cd 14_教育者Agent项目/05_实现原型/
    python server.py
"""
from __future__ import annotations

# §3.113 ⭐ 插件路径引导：主项目 = 已安装插件（加载主项目目录内插件副本）
# 插件是独立仓库（主项目 .gitignore 排除），运行时通过 sys.path 引用其 src
import os as _os
import sys as _sys
_PROJ_ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))  # paeg_project/
for _plugin in ("paeg-lang-style-plugin", "paeg-teaching-materials", "paeg-vocabulary-plugin"):
    _src = _os.path.join(_PROJ_ROOT, _plugin, "src")
    if _os.path.isdir(_src) and _src not in _sys.path:
        _sys.path.insert(0, _src)
        print(f"[PAEG] 插件已加载: {_plugin}（{_src}）")

import json
import uuid
import os
import sys
import re
import time  # §3.46.2 Phase 3 ⭐ 修复：teach_stream hooks 用 time.time()，此前模块级缺失致 NameError 被吞
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

# 让 server.py 能找到同目录的模块
sys.path.insert(0, str(Path(__file__).parent))

# v0.43 ⭐ P0-2 接入 logging（异常可观测：从"静默吞掉"升级为"带 stack trace 的日志"）
import logging
logger = logging.getLogger("paeg")
if not logger.handlers:  # 避免重复添加 handler（模块重载时）
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter(
        "[PAEG][%(asctime)s][%(levelname)s] %(message)s"))
    logger.addHandler(_h)
    logger.setLevel(logging.INFO)

from flask import Flask, Response, jsonify, request, send_from_directory, send_file
from flask_cors import CORS

# v0.27 ⭐ P0-1 模块化门控：让 paeg_modules.json 真正控制路由可达性
from module_registry import is_enabled, require_module

# v0.40 P1-1 ⭐ server.py Phase1 拆分: 从 config.py 读取常量与环境变量
from config import (
    SECRET_KEY, SECRET_KEY_IS_DEV_DEFAULT,
    LLM_PROVIDER, LLM_MODEL,
    GUI_DIR, FALLBACK_DOWNLOAD_DIR,
    APP_HOST, APP_PORT, MCP_PORT,
    CORS_ORIGINS, PAEG_ENV,
)

# v0.40 P1-1 ⭐ server.py Phase1 拆分: 从 utils.py 导入无全局依赖的纯函数
from utils import (
    _safe_resolve_user_library_file,
    _build_learner_ctx_str,
    _anon_learner_id,
    _hydrate_learner,
)

# v0.42 ⭐ 重构：把 13 处 LearnerProfile 获取/创建内联实现统一到 services 包。
# 见 services/_learner_session.py docstring 中列出的 13 处原位置。
# §3.45 ⭐ _is_registered 自 server.py 迁入 services/_learner_session.py（懒加载 getter，
# 与 server 模块级 USER_STORE/CONV_STORE 同引用）——server.py 改从 services import。
from services._learner_session import _is_registered, ensure_learner_session
# §3.46.2 Phase 2 ⭐ 会话辅助函数迁至 services/session_helpers.py（modes 蓝图共用，re-export 保符号）
from services.session_helpers import _append_chat_hist, _set_constraint_flags
# §3.46.2 Phase 3 ⭐ LLM trait 规范化符号迁至 services/session_helpers.py（chat/teach_stream 共用，re-export）
from services.session_helpers import _norm_trait_scalar, _TRAIT_LS_CN, _TRAIT_EMO_CN
# §3.46.2 Phase 3 ⭐ 用户文件操作统一入口迁至 services/file_operation.py（chat 蓝图共用，re-export 保符号）
from services.file_operation import _try_file_operation
# v0.43 ⭐ Wave 3 拆分：业务处理函数迁出 server.py。
# polish/steering/routing 各自负责一段领域逻辑，所有依赖在函数体内懒加载。
from services.lang_gate import lang_gate_content as _polish_text  # v0.70+ §3.28 统一入口 L0+L2
from services.steering import _steer_subject, _steer_unknown_response
from services.routing import _mode_auto_correct
from infra.runtime import (
    get_agent_engine,
    get_conv_store,
    get_evolver,
    get_file_generator,
    get_kb,
    get_library,
    get_llm,
    get_mcp_client,
    get_paeg,
    get_periodic_updater,
    get_skill_registry,
    get_user_store,
)
from infra.sessions import SESSIONS

# §3.45 ⭐ 架构导向拆分（Oracle 方案 bg_ec3dd6fe）：低风险域迁入 blueprints/，
# server.py 只保留组合根职责（装配/中间件/runtime 注入/蓝图注册/启动）。
# 依赖注入：蓝图经 infra.runtime 懒加载单例取依赖（与 server 模块级全局同引用）。
from blueprints.admin import bp as _admin_bp
from blueprints.conversations import bp as _conversations_bp
from blueprints.quiz import bp as _quiz_bp
from blueprints.threads import bp as _threads_bp
from blueprints.uploads import bp as _uploads_bp
from blueprints.voice import bp as _voice_bp
# §3.46.2 Phase 2 ⭐（W9）：proactive/resources/modes/self_update 4 域迁入 blueprints/
from blueprints.modes import bp as _modes_bp
from blueprints.proactive import bp as _proactive_bp
from blueprints.resources import bp as _resources_bp
from blueprints.self_update import bp as _self_update_bp
# §3.46.2 Phase 3 ⭐（W10）：chat（同步+流式）/ teaching（同步）迁入 blueprints/
from blueprints.chat import bp as _chat_bp
from blueprints.teaching import bp as _teaching_bp

# v0.46 ⭐ P0-6：登录限流状态（IP+账号双维度失败计数，15 分钟窗口）
import threading as _lt_mod
_LOGIN_LOCK = _lt_mod.Lock()
_LOGIN_FAILS: dict = {}

# ─────────────────────────────────────
# Flask 应用初始化
# ─────────────────────────────────────

RELEASE_VERSION = "1.5.2"


def create_app(config: Optional[dict] = None):
    """v1.2.2 ⭐ Q2 App Factory（Oracle I1 渐进落地：行为不变，ratchet 铁律）。

    组合根职责收口：创建 Flask → CORS 白名单 → ProxyFix（HTTPS 反代）→
    生产 Cookie 策略 → 蓝图注册。模块级 ``app = create_app()`` 保持既有入口
    （``from server import app`` / gunicorn ``server:app``）不变。

    Args:
        config: 可选 {PAEG_ENV: str} 覆盖（测试可注入配置，Oracle I1 验收点）。
    """
    _app = Flask(__name__, static_folder=None)
    _app.secret_key = SECRET_KEY
    if config:
        _app.config.update(config)
    from services.learner_identity import authorize_learner
    _app.config.setdefault("PAEG_BIND_LEARNER", _app.config.get("PAEG_ENV", PAEG_ENV) == "production")
    from services.live_classroom import gateway
    _app.before_request(gateway)
    from services.image_capabilities import authorize as authorize_image, bp as self_hosted_images
    _app.before_request(authorize_image)
    _app.register_blueprint(self_hosted_images)
    _app.before_request(authorize_learner)
    from services.turn_runtime import install
    install(_app, SESSIONS, lambda path: _slo_mode(path))
    # v0.51 ⭐ P0-1（Oracle）：CORS 白名单——开发默认 *，生产用 PAEG_CORS_ORIGINS 显式收敛
    CORS(_app, resources={r"/api/*": {"origins": CORS_ORIGINS}})
    # v0.51 ⭐ P1-1（Oracle）：HTTPS 反代支持——信任 X-Forwarded-Proto（Nginx/Caddy/cloudflared 前置）
    try:
        from werkzeug.middleware.proxy_fix import ProxyFix
        _app.wsgi_app = ProxyFix(_app.wsgi_app, x_proto=1, x_host=1)
    except Exception as _e:
        print(f"[PAEG][server.py] ProxyFix 不可用（生产环境 HTTPS 反代受影响）: {_e}")
    # 生产安全 Cookie：PAEG_ENV=production 时 cookie 仅 HTTPS 传输（config 可注入覆盖）
    _env = (config or {}).get("PAEG_ENV") or PAEG_ENV
    if _env == "production":
        _app.config["SESSION_COOKIE_SECURE"] = True
        _app.config["SESSION_COOKIE_HTTPONLY"] = True
    # §3.45 ⭐ 蓝图注册（组合根职责：app 装配 → 注册蓝图 → 启动）
    # 6 个低风险域已迁至 blueprints/（voice/threads/admin/conversations/uploads/quiz），
    # 行为字节级不变；依赖经 infra.runtime 懒加载单例注入（与 server 模块级全局同引用）。
    _app.register_blueprint(_voice_bp)
    _app.register_blueprint(_threads_bp)
    _app.register_blueprint(_admin_bp)
    _app.register_blueprint(_conversations_bp)
    _app.register_blueprint(_uploads_bp)
    _app.register_blueprint(_quiz_bp)
    # §3.46.2 Phase 2 ⭐（W9）：4 域蓝图注册
    _app.register_blueprint(_proactive_bp)
    _app.register_blueprint(_resources_bp)
    _app.register_blueprint(_modes_bp)
    _app.register_blueprint(_self_update_bp)
    # §3.46.2 Phase 3 ⭐（W10）：chat/teaching 蓝图注册
    _app.register_blueprint(_chat_bp)
    _app.register_blueprint(_teaching_bp)
    from services.material_api import bp as materials
    from services.course_api import bp as courses
    _app.register_blueprint(materials)
    _app.register_blueprint(courses)
    return _app


# 模块级实例（既有入口兼容：from server import app / gunicorn server:app）
app = create_app()


# §3.79 D1 ⭐ SLO 分模式指标接线（before/after request；SSE 计至结束或断开）
_SLO_MODE_BY_PATH = (
    ("/api/teach/stream", "teach"), ("/api/teach", "teach"),
    ("/api/chat/stream", "chat"), ("/api/chat", "chat"),
    ("/api/lesson_prep", "lesson_prep"),
    ("/api/knowledge", "knowledge"), ("/api/affection", "affection"),
    ("/api/method", "method"), ("/api/resources", "resources"),
)


def _slo_mode(path: str) -> str:
    for _p, _m in _SLO_MODE_BY_PATH:
        if path.startswith(_p):
            return _m
    return "other"


from services.turn_runtime import teaching_events

# ═══════════════════════════════════════════════════════════
# v0.51 ⭐ P0-3（Oracle）：全局滑动窗口限流
# ═══════════════════════════════════════════════════════════
_LIMIT_GENERAL = (120, 60)   # 每 IP 120 req/min 通用
_LIMIT_LLM = (30, 60)        # 每 IP 30 req/min 走 LLM 的端点（防资源耗尽）
_LIMIT_BUCKETS: dict = {}    # {ip: [(ts, kind), ...]}
_LIMIT_LOCK = __import__("threading").Lock()


def _rate_limit_allow(req) -> bool:
    """滑动窗口限流：通用端点 120/min，LLM 端点 30/min。返回 True 放行。"""
    import time as _rt
    _ip = req.remote_addr or "unknown"
    _path = req.path or ""
    _is_llm = any(p in _path for p in ("/api/teach", "/api/chat", "/api/answer",
                                       "/api/method", "/api/knowledge", "/api/affection",
                                       "/api/resources", "/api/generate", "/api/diagram", "/api/ocr"))
    _now = _rt.time()
    _win, _cap = (_LIMIT_LLM if _is_llm else _LIMIT_GENERAL)
    with _LIMIT_LOCK:
        _bucket = [t for t in _LIMIT_BUCKETS.get(_ip, []) if _now - t < _win]
        if len(_bucket) >= _cap:
            _LIMIT_BUCKETS[_ip] = _bucket
            return False
        _bucket.append(_now)
        _LIMIT_BUCKETS[_ip] = _bucket
        return True

# P0-2 安全基线: SECRET_KEY 已从 config.py 读取(SECRET_KEY_IS_DEV_DEFAULT 用于启动警告)
# 注: SECRET_KEY / LLM_PROVIDER / LLM_MODEL 均由 config.py 统一管理, 这里仅做副作用输出与 Flask secret_key 赋值
if SECRET_KEY_IS_DEV_DEFAULT:
    print("[PAEG Server][SECURITY] PAEG_SECRET_KEY 未设置，使用开发默认值（生产环境必须设置！）")
app.secret_key = SECRET_KEY

# v0.43 ⭐ P0-2 可观测性：request_id 中间件（追踪单请求全链路日志，异常排查必备）
@app.before_request
def _assign_request_id():
    """每个请求生成 request_id（响应头返回 + g 存储，日志可关联）。"""
    from flask import g
    g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    # v0.51 ⭐ P0-2（Oracle）：SESSIONS 惰性 TTL 清理（防内存无限增长）
    try:
        from infra.sessions import session_cleanup
        session_cleanup()
    except Exception as _e:
        print(f"[PAEG][server.py] 静默异常 {type(_e).__name__}: {_e}")
        pass
    # v0.51 ⭐ P0-3（Oracle）：全局滑动窗口限流（防 LLM 资源耗尽）
    if not _rate_limit_allow(request):
        return jsonify({"error": "请求过于频繁，请稍后再试"}), 429


@app.after_request
def _attach_request_id(resp):
    from flask import g
    _rid = getattr(g, "request_id", None)
    if _rid:
        resp.headers["X-Request-ID"] = _rid
    return resp

# 运行时依赖由 infra.runtime 统一托管；保留兼容别名，避免既有调用点改动。
llm = get_llm()
kb = get_kb()
_lib = get_library()
paeg = get_paeg()
SKILL_REGISTRY = get_skill_registry()
MCP_CLIENT, HEALTH_MCP_STATS = get_mcp_client()
AGENT_ENGINE = get_agent_engine()
EVOLVER = get_evolver()
fgen = get_file_generator()
DOWNLOAD_DIR = fgen.download_dir if fgen is not None else FALLBACK_DOWNLOAD_DIR
USER_STORE = get_user_store()
CONV_STORE = get_conv_store()

# ─────────────────────────────────────
# v0.41.4 ⭐ 元认知日志值域规范化（LLM 输出 → 中文可读）
# ─────────────────────────────────────
# 教训：LLM 建模直接输出英文枚举（visual/neutral 等）或越界长句，
# 原样写入 user_modeling → 前端显示"风 visual / 情 neutral"等奇怪词。
# 统一在写入端规范化：枚举→中文映射，长句截断（≤16 字）。
# §3.46.2 Phase 3 ⭐ _TRAIT_LS_CN/_TRAIT_EMO_CN/_norm_trait_scalar 已迁至
# services/session_helpers.py（顶部 re-export，行为字节级不变）

def _inject_skill_catalog(system: str) -> str:
    """v0.24 修复 1：把 SkillRegistry 的 L1 技能目录注入 system prompt。

    - SKILL_REGISTRY 未初始化（None）或扫描结果为空 → 原样返回（容错）
    - 已有 system 含相同 catalog_prompt 标记时跳过重复注入
    - v0.69+ P1-3：统一走 SkillRegistry.inject_catalog（与 subagents 共享实现）
    """
    if not system:
        return system
    if SKILL_REGISTRY is None:
        return system
    try:
        return SKILL_REGISTRY.inject_catalog(system)
    except Exception as _e:
        logger.warning("skill catalog 注入失败: %s", _e)
        return system

from services.teaching_stream import _build_remediation, generate_events, TeachingServices

# §3.46.2 Phase 2 ⭐ _append_chat_hist / _set_constraint_flags 已迁至 services/session_helpers.py
# （顶部 re-export，行为字节级不变）


# §3.46.2 Phase 3 ⭐ _try_file_operation 已迁至 services/file_operation.py（顶部 re-export，行为字节级不变）

@app.route("/")
def index():
    """提供 GUI 主页。

    v0.21.7：加 Cache-Control: no-cache——历史会话/新功能依赖最新前端，
    浏览器缓存旧 index.html 会导致"功能没生效"（用户看不到历史会话的常见原因）。
    """
    resp = send_from_directory(str(GUI_DIR), "index.html")
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp

@app.route("/<path:filename>")
def static_files(filename):
    """提供静态资源（v0.21：weather.html 受模块开关控制，可独立下架）。"""
    if filename == "weather.html":
        try:
            from module_registry import is_enabled
            if not is_enabled("weather"):
                return "气象模块已下架（在 paeg_modules.json 中启用）", 403
        except Exception as _e:
            print(f"[PAEG][server.py] static_files 异常忽略: {_e}")
            pass
    resp = send_from_directory(str(GUI_DIR), filename)
    # v0.21.7：静态资源也 no-cache（前端功能更新频繁，避免旧 JS 缓存）
    resp.headers["Cache-Control"] = "no-cache"
    return resp

@app.route("/api/modules", methods=["GET"])
def modules_status():
    # v0.38 内部 API（模块状态查询，供运维面板）
    """查询功能模块启用状态（v0.21 ⭐ 模块化元技能）。"""
    try:
        from module_registry import module_status
        return jsonify({"modules": module_status()})
    except Exception as e:
        return jsonify({"modules": {}, "error": str(e)})

# ─────────────────────────────────────
# v0.21.1：Thread/Turn/Item 三层会话（借鉴 OpenAI Codex App Server）
# ─────────────────────────────────────

# §3.45 ⭐ threads 4 路由已迁至 blueprints/threads.py（行为字节级不变）

# ─────────────────────────────────────
# API 端点
# ─────────────────────────────────────

# ─────────────────────────────────────
# v0.19.26：Agent Steering — 学科自动识别层
# ─────────────────────────────────────
# v0.43 ⭐ _mode_auto_correct 已迁出至 services/routing.py。
# `from services.routing import _mode_auto_correct` 见 L61。

@app.route("/api/intent/infer", methods=["POST"])
def intent_infer():
    """v0.66 ⭐ 需求7：短指令模糊检测——前端弹选择题细化。

    请求：{text, grade?, subject?}
    响应：{ambiguous: bool, topic, subject, grade, depth, options: [...]}
    模糊时 options 提供可选主题/学科，前端弹选择题。
    """
    data = request.get_json(force=True) or {}
    text = (data.get("text") or "").strip()
    grade = data.get("grade") or ""
    subject = data.get("subject") or ""
    if not text:
        return jsonify({"ambiguous": True, "topic": "", "options": [],
                        "error": "empty input"}), 200
    try:
        from services.intent_inference import infer_context
        ctx = infer_context(text, explicit_grade=grade, explicit_subject=subject)
        options = []
        if ctx.get("ambiguous"):
            # 提供常见主题+学科组合让用户选
            options = [
                {"label": "数学：极限入门", "topic": "极限", "subject": "数学"},
                {"label": "数学：行列式与线性代数", "topic": "行列式", "subject": "数学"},
                {"label": "物理：牛顿运动定律", "topic": "牛顿运动定律", "subject": "物理"},
                {"label": "语文：文言文实词", "topic": "文言文实词", "subject": "语文"},
                {"label": "英语：现在完成时", "topic": "现在完成时", "subject": "英语"},
            ]
        return jsonify({
            "ambiguous": bool(ctx.get("ambiguous")),
            "topic": ctx.get("topic", ""),
            "subject": ctx.get("subject", ""),
            "grade": ctx.get("grade", ""),
            "depth": ctx.get("depth", ""),
            "options": options,
            "assumptions": ctx.get("assumptions", []),
        })
    except Exception as e:
        return jsonify({"ambiguous": False, "error": str(e)[:100]}), 200


# §3.46.2 Phase 2 ⭐ proactive_greet 已迁至 blueprints/proactive.py（行为字节级不变）


@app.route("/api/health", methods=["GET"])
def health():
    """健康检查（v0.24 修复 3 ⭐）：增加 mcp_connected / skill_count / agent_engine 字段。"""
    # MCP：尝试懒连接（npx 不可用时静默容错，不影响响应）
    mcp_stats = dict(HEALTH_MCP_STATS)
    try:
        if MCP_CLIENT is not None and mcp_stats.get("connected", 0) == 0 \
                and mcp_stats.get("last_error", "").startswith("连接异常"):
            # 异常态时再尝试一次（启动期失败后用户可能安装了 npx）
            try:
                n = MCP_CLIENT.connect_all()
                mcp_stats["connected"] = n
                mcp_stats["tools"] = len(MCP_CLIENT._tools)
                mcp_stats["last_error"] = MCP_CLIENT._last_error
            except Exception as _e:
                print(f"[PAEG][server.py] health 异常忽略: {_e}")
                pass
    except Exception as _e:
        print(f"[PAEG][server.py] health 异常忽略: {_e}")
        pass
    mcp_status = "ok" if mcp_stats.get("connected", 0) > 0 else (
        "degraded" if mcp_stats.get("configured", 0) > 0 else "not_configured")

    # Skill Registry
    skill_count = 0
    if SKILL_REGISTRY is not None:
        try:
            skill_count = SKILL_REGISTRY.stats().get("count", 0) or 0
        except Exception as _e:
            print(f"[PAEG][server.py] health 异常忽略: {_e}")
            pass

    # AgentEngine
    agent_engine_ok = AGENT_ENGINE is not None

    # v0.43 ⭐ P0-2 可观测性：llm 可达 + db 可写检查（生产 k8s/反代 liveness 依据）
    llm_ok = "unknown"
    db_ok = "unknown"
    try:
        _llm = getattr(llm, "chat", None)
        llm_ok = "ok" if callable(_llm) else "degraded"
    except Exception as _e:
        llm_ok = f"error:{_e}"
    try:
        db_ok = "ok" if USER_STORE is not None else "degraded"
    except Exception as _e:
        db_ok = f"error:{_e}"

    from services.learner_identity import principal
    from services.model_credential import sealed
    return jsonify({
        "sealed_credential": sealed(),
        "learner_session": principal(),
        "status": "ok",
        "version": RELEASE_VERSION,
        "classroom": bool(os.getenv("PAEG_GATEWAY_KEY")),
        "configured": bool(os.getenv("DEEPSEEK_API_KEY")) and getattr(llm, "name", "mock") != "mock",
        "llm_provider": LLM_PROVIDER,
        "llm_model": LLM_MODEL,
        "llm_ok": llm_ok,
        "db_ok": db_ok,
        "kb_stats": kb.stats(),
        "mcp": mcp_stats,
        "mcp_status": mcp_status,
        "mcp_connected": f"{mcp_stats.get('connected', 0)}/{mcp_stats.get('configured', 0)}",
        "skill_count": skill_count,
        "skill_registry_ready": SKILL_REGISTRY is not None,
        "agent_engine_ready": agent_engine_ok,
        "timestamp": datetime.now().isoformat(),
    })


# §3.113 ⭐ /api/mcp/tools —— MCP 能力发现接口（生态接口规范第 1 条：tools/list 等价）
@app.route("/api/mcp/tools", methods=["GET"])
def mcp_tools():
    """返回外部 MCP 工具清单（Function Calling 格式），供前端工具能力面板展示。"""
    try:
        if MCP_CLIENT is None:
            return jsonify({"ok": True, "tools": [], "note": "MCP 未初始化"})
        defs = MCP_CLIENT.list_tool_defs()
        tools = [d.get("function", {}) for d in defs]
        return jsonify({
            "ok": True,
            "count": len(tools),
            "tools": tools,
            "stats": MCP_CLIENT.stats() if hasattr(MCP_CLIENT, "stats") else {},
        })
    except Exception as _e:
        return jsonify({"ok": False, "error": str(_e)[:300]}), 500


# §3.78 ⭐ /api/metrics —— SLO 四指标基础端点（总需求 D1/B3 落地第一步）
_METRICS_START_TS = time.time()


@app.route("/api/metrics", methods=["GET"])
def metrics():
    """指标端点（v0.74+ §3.78）：观测性聚合——供 SLO 看板/运维消费。

    返回：
      - uptime_seconds / version / timestamp
      - metrics: observability.all_metric_stats()（工具耗时/会话 token 等内存指标）
      - events_count: events.jsonl 行数（可观测审计事件总量）
      - note: P95 延迟/错误率/token 成本分模式埋点深化为下轮（总需求 D1）
    """
    try:
        from observability import all_metric_stats, _EVENTS_FILE
        _m = all_metric_stats()
    except Exception:
        _m = {}
    _ev_count = 0
    try:
        from observability import _EVENTS_FILE as _evf
        if os.path.isfile(_evf):
            with open(_evf, 'r', encoding='utf-8', errors='ignore') as _fh:
                _ev_count = sum(1 for _ in _fh)
    except Exception:
        _ev_count = 0
    # §3.79 D1 ⭐ SLO 分模式摘要（P95/错误率/token）
    _slo = {}
    try:
        from services.slo_metrics import slo_summary
        _slo = slo_summary()
    except Exception:
        _slo = {}
    from services.stage_journal import summary as execution_summary
    # §3.82 B3 ⭐ OTel 导出（trace 全链路 + 失败分类）
    _otel = {}
    try:
        from services.otel_export import export_telemetry, failure_classification
        _otel = {
            "traces": export_telemetry().get("traces", 0),
            "event_types": export_telemetry().get("event_types", {}),
            "failure": failure_classification(),
        }
    except Exception:
        _otel = {}
    return jsonify({
        "status": "ok",
        "version": RELEASE_VERSION,
        "uptime_seconds": round(time.time() - _METRICS_START_TS, 1),
        "metrics": _m,
        "events_count": _ev_count,
        "slo": _slo,
        "teaching_execution": execution_summary(),
        "otel": _otel,
        "note": "教学执行指标仅统计有记录的阶段和模型用量，未完成的执行单独列出。",
        "timestamp": datetime.now().isoformat(),
    })


# §3.79 ⭐ /api/metrics/effects —— 效果指标（总需求 E1 TOP-1：设计指标测量管道）
@app.route("/api/metrics/effects", methods=["GET"])
def metrics_effects():
    """效果指标四件套（坚持率/保留率/元认知准确率/自我更新采纳率）。

    数据源：transcripts/users_data/evolve_data/memory 只读聚合；
    代理口径与无数据项诚实标注（None 不编造达标）；月报导出走
    services/effect_metrics.export_monthly_report()。
    """
    try:
        _wd = int(request.args.get("window_days") or 30)
    except Exception:
        _wd = 30
    try:
        from services.effect_metrics import compute_effect_metrics
        return jsonify(compute_effect_metrics(_wd))
    except Exception as _e:
        return jsonify({"error": f"效果指标计算失败: {_e}"}), 500


# §3.79 ⭐ /api/preset —— 考试模式 Permission Preset（总需求 C1 TOP-2 落地）
@app.route("/api/preset/list", methods=["GET"])
def preset_list():
    """教学预设列表（含权限档解析）。"""
    try:
        from services.teaching_presets import list_teaching_presets, resolve_preset
        _names = list_teaching_presets()
        _items = []
        for _n in _names:
            try:
                _items.append(resolve_preset(_n))
            except Exception:
                continue
        return jsonify({"presets": _items, "count": len(_items)})
    except Exception as _e:
        return jsonify({"error": f"预设列表失败: {_e}", "presets": []}), 500


@app.route("/api/preset/apply", methods=["POST"])
def preset_apply():
    """一键应用教学预设（v1.2.1 §3.79 ⭐）：考试模式=禁写工具。

    请求：{preset: "exam"|"standard"|"minimal"|"code-mode"|"weil-classical"|自定义, learner_id?}
    行为：
      1. 校验预设存在（未知 → 400）
      2. 按会话记录 SESSIONS[permission_preset_<learner_id>]（会话级，可查询/审计）
      3. 无学习者编号时使用浏览器会话，保留进程默认权限
      4. 记录 permission/preset 事件（可回放审计，dsh log-only 语义）
    响应：{ok, preset, permission_preset, allow_write, allow_web, teaching_mode, persona}
    """
    data = request.get_json(force=True)
    _preset = str(data.get("preset") or "").strip()
    _learner_id = str(data.get("learner_id") or "").strip() or None
    try:
        from services.teaching_presets import TEACHING_PRESETS, get_teaching_preset, resolve_preset
        if not _preset or _preset not in TEACHING_PRESETS:
            return jsonify({"error": f"未知预设: {_preset or '(空)'}"}), 400
        _cfg = get_teaching_preset(_preset)
        _perm = str(_cfg.get("permission_preset") or "standard")
        # 会话级记录（SESSIONS 键规范：permission_preset_<learner_id>）
        if _learner_id:
            SESSIONS[f"permission_preset_{_learner_id}"] = _perm
        else:
            from flask import session
            session["paeg_preset"] = _perm
        # permission/preset 事件（可回放审计）
        try:
            from observability import emit_event_typed
            emit_event_typed("permission/preset", data={
                "preset": _preset, "permission": _perm,
                "learner_id": _learner_id or "", "from": "preset/apply",
            })
        except Exception as _ee:
            print(f"[PAEG][server.py] preset_apply 审计事件异常忽略: {_ee}")
            pass
        _res = resolve_preset(_preset)
        return jsonify({
            "ok": True,
            "preset": _preset,
            "permission_preset": _perm,
            "allow_write": _res.get("allow_write", True),
            "allow_web": _res.get("allow_web", True),
            "teaching_mode": _res.get("teaching_mode", "normal"),
            "persona": _res.get("persona", "weil"),
            "desc": _cfg.get("desc", ""),
        })
    except Exception as _e:
        return jsonify({"error": f"预设应用失败: {_e}"}), 500


# §3.79 C5 ⭐ 家长/教师视图：查看孩子/学生每日使用与聊天记录（教育合规硬门槛 P0-9）
@app.route("/api/parent/conversations/<child_uid>", methods=["GET"])
def parent_conversations(child_uid):
    """家长/教师视角：孩子会话列表 + 每日使用摘要。

    响应：
      - usage: usage_guard.usage_summary（每日会话次数/上限）
      - conversations: 会话列表（含 id/title/mode/message_count/created）
      - messages?: 可选 ?full=1 时返回每个会话的消息摘要（时间/角色/内容前 120 字）
    说明：家长视图为教育合规最低要求（可见性）；PII 字段级脱敏为下轮 D 域深化。
    """
    _out = {"child_uid": child_uid}
    # 每日使用摘要
    try:
        from services.usage_guard import usage_summary
        _out["usage"] = usage_summary(SESSIONS, str(child_uid))
    except Exception:
        _out["usage"] = {"error": "usage 不可用"}
    # 会话列表
    try:
        _cs = get_conv_store()
        _convs = []
        if _cs is not None:
            _convs = _cs.list_conversations(str(child_uid)) or []
        _out["conversations"] = _convs
        if request.args.get("full") == "1":
            _msgs = []
            for _c in _convs[:10]:
                _cid = _c.get("id") if isinstance(_c, dict) else str(_c)
                try:
                    _conv = _cs.get_conversation(str(child_uid), _cid)
                    _items = (_conv or {}).get("messages") or []
                    _msgs.append({
                        "conv_id": _cid,
                        "messages": [
                            {"role": m.get("role"), "content": str(m.get("content") or "")[:120],
                             "ts": m.get("ts")}
                            for m in _items[-20:]
                        ],
                    })
                except Exception:
                    continue
            _out["message_preview"] = _msgs
        # §3.79 C5 ⭐ PII 字段级脱敏（家长/教师视图合规：手机号/邮箱/身份证/长数字）
        try:
            from services.privacy import mask_pii
            if isinstance(_out.get("conversations"), list):
                for _c in _out["conversations"]:
                    if isinstance(_c, dict) and _c.get("title"):
                        _c["title"] = mask_pii(str(_c["title"]))
            for _pv in (_out.get("message_preview") or []):
                for _m in _pv.get("messages") or []:
                    if _m.get("content"):
                        _m["content"] = mask_pii(str(_m["content"]))
        except Exception as _se:
            print(f"[PAEG][server.py] parent_conversations 异常忽略: {_se}")
            pass
        return jsonify(_out)
    except Exception as _e:
        return jsonify({"child_uid": child_uid, "error": str(_e)}), 500


# §3.82 C5 ⭐ 家长学情看板：学情统计 + 近 7 日趋势 + 干预建议（教育合规友好）
@app.route("/api/parent/dashboard/<child_uid>", methods=["GET"])
def parent_dashboard(child_uid):
    """家长/教师学情看板（§3.82 C5 深化）。

    聚合：会话数 / 学科分布 / 近 7 日趋势 / 掌握度 / 反思数 + 干预建议。
    PII 脱敏沿用 parent_conversations 的 mask_pii（标题字段）。
    """
    try:
        from services.parent_dashboard import build_dashboard
        # 会话存储
        _cs = None
        try:
            _cs = get_conv_store()
        except Exception:
            _cs = None
        # 画像（掌握度）
        _profile = None
        try:
            from services.profile_bundle import load_profile_summary
            _profile = load_profile_summary(str(child_uid)) or {}
        except Exception:
            try:
                _profile = STUDENT_TRAITS.get(str(child_uid)) or {}
            except Exception:
                _profile = None
        # 反思（可空）
        _ref = None
        try:
            from reflection_store import list_reflections
            _ref = list_reflections(str(child_uid)) or []
        except Exception:
            _ref = None
        _out = build_dashboard(str(child_uid), conv_store=_cs,
                               profile=_profile, reflections=_ref)
        # PII 脱敏（标题/学科名）
        try:
            from services.privacy import mask_pii
            _subj = dict(_out.get("subject_distribution") or {})
            _out["subject_distribution"] = {
                mask_pii(str(k)) if len(str(k)) > 4 else k: v for k, v in _subj.items()
            }
        except Exception as _pd_e2:
            print(f"[PAEG][server.py] parent_dashboard 脱敏忽略: {_pd_e2}")
        return jsonify(_out)
    except Exception as _pd_e:
        return jsonify({"child_uid": child_uid, "error": str(_pd_e)}), 500


# §3.79 ⭐ 间隔重复复习计划（孤儿 srs_sm2 接线：教学评估达标入队 → 到期复习）
@app.route("/api/srs/status", methods=["GET"])
def srs_status():
    """复习计划状态：到期卡 + 全部卡数（student 复习入口数据源）。"""
    _uid = request.args.get("learner_id") or _anon_learner_id(request.args)
    try:
        from services.srs_service import all_cards, due_cards
        return jsonify({
            "learner_id": _uid,
            "due": due_cards(str(_uid)),
            "due_count": len(due_cards(str(_uid))),
            "total": len(all_cards(str(_uid))),
        })
    except Exception as _e:
        return jsonify({"error": f"SRS 状态失败: {_e}"}), 500


@app.route("/api/srs/review", methods=["POST"])
def srs_review():
    """学生复习反馈（SM-2 更新）。

    请求：{learner_id, concept, quality(0-5)}
    """
    data = request.get_json(force=True)
    _uid = str(data.get("learner_id") or _anon_learner_id(data))
    _concept = str(data.get("concept") or "").strip()
    try:
        _quality = int(data.get("quality") or 5)
    except Exception:
        _quality = 5
    if not _concept:
        return jsonify({"error": "concept 必填"}), 400
    try:
        from services.srs_service import review_card
        _card = review_card(_uid, _concept, _quality)
        if _card is None:
            return jsonify({"error": f"卡不存在: {_concept}"}), 404
        return jsonify({"ok": True, "card": _card})
    except Exception as _e:
        return jsonify({"error": f"SRS 复习失败: {_e}"}), 500

@app.route("/api/subject-tree", methods=["GET"])
def subject_tree():
    """学科-学段-二级学科 层级树（v0.26 ⭐ 前端三级级联下拉数据源）。

    单一数据源：前端下拉从本端点拉取，与后端 SUBJECT_GRADES/SUBFIELD_TREE 保持一致，
    避免前端硬编码与后端不同步（如漏掉新学科）。
    返回：
      {"grades": [...], "subjects": {key: {label, min_grade, grades, subfields}}}
    """
    try:
        from prompts import (SUBJECT_GRADES, SUBJECT_MIN_GRADE, SUBFIELD_TREE,
                             SUBJECT_STYLES, normalize_subject)
        grade_order = ["middle_school", "high_school", "undergraduate", "graduate_exam", "all_grades"]
        grade_cn = {"middle_school": "初中", "high_school": "高中",
                    "undergraduate": "大学本科", "graduate_exam": "考研",
                    "all_grades": "通识素养"}
        grade_label = {"middle_school": "初中", "high_school": "高中",
                       "undergraduate": "本科", "graduate_exam": "考研",
                       "all_grades": "通识素养"}
        subjects = {}
        for key in SUBJECT_GRADES:
            style = SUBJECT_STYLES.get(key) or SUBJECT_STYLES.get("default", {})
            label = style.get("label", key)
            # 二级学科：SUBFIELD_TREE[key][grade] = [{name, tip}]
            subfields = {}
            tree = SUBFIELD_TREE.get(key) or {}
            for g in grade_order:
                items = tree.get(g) or []
                if items:
                    subfields[g] = [{"name": it.get("name", ""), "tip": it.get("tip", "")}
                                    for it in items]
            subjects[key] = {
                "label": label,
                "min_grade": SUBJECT_MIN_GRADE.get(key, "high_school"),
                "grades": SUBJECT_GRADES.get(key, []),
                "subfields": subfields,
            }
        return jsonify({
            "grades": [{"value": g, "label": grade_label.get(g, g)} for g in grade_order],
            "grade_cn": grade_cn,
            "subjects": subjects,
        })
    except Exception as _e:
        return jsonify({"error": f"subject-tree 构建失败: {_e}"}), 500

# §3.46.2 Phase 3 ⭐ teach 同步 已迁至 blueprints/（行为字节级不变）

@app.route("/api/teach/stream", methods=["POST"])
@require_module("teach")
def teach_stream():
    """流式教学接口（SSE）。

    与 /api/teach 相同请求，但响应是 Server-Sent Events 流。
    §3.79 v1.2.7 ⭐ 修复（找茬 E2E 发现）：原函数是生成器函数，`data = request.get_json`
    在流式迭代时才惰性执行——此时请求上下文已弹出 → "Working outside of request context" 500。
    现改为：外层普通函数在请求上下文内读 data + `stream_with_context` 包裹内层生成器
    （Flask 官方 streaming 方案，流式期间请求上下文全程保持）。
    """
    from flask import stream_with_context, g
    if getattr(g,"live_class",False):
        from services.live_classroom import respond
        return respond()
    from services.teaching_kernel import request_error
    data = request.get_json(force=True, silent=True)
    error = request_error(data)
    if error:
        return jsonify(error=error), 400
    token = (request.headers.get("X-Attempt-Token") or str(data.get("attempt_token") or "")).strip()
    if len(token) > 256:
        return jsonify({"error": "提交标识过长"}), 400
    # duplicate_attempt is emitted by the iterator before any model work.
    learner = _anon_learner_id(data, request)
    data = dict(data, learner_id=learner)
    from services.teaching_stream import valid_checkpoint
    if not valid_checkpoint(data):
        return jsonify(error="此课堂检查点已失效，请回到当前教学步骤。"), 409
    return Response(
        stream_with_context(teaching_events(_teach_stream_gen, data, learner, token)),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _teach_stream_gen(data, _rollout_id=""):
    services = TeachingServices(paeg, llm, kb, CONV_STORE, USER_STORE, EVOLVER, PERIODIC_UPDATER)
    yield from generate_events(data, _rollout_id, services)


@app.route("/api/profile/<learner_id>", methods=["GET"])
def profile(learner_id):
    """获取学习者画像。"""
    # v0.26 ⭐ 修复：注册用户（u 前缀）从 USER_STORE 加载真实持久化画像
    # （此前 SESSIONS 为空时新建"学习者"默认画像 → 刷新后登录名消失）
    if str(learner_id).startswith('u') and USER_STORE is not None:
        try:
            _uinfo = USER_STORE.get_user(learner_id) or {}
            if _uinfo:
                learner_dict = USER_STORE.load_learner(learner_id) or {}
                # v0.26 修复：learner.nickname 可能是早期持久化的默认"学习者"占位，
                # 此时回退用户根 nickname（真实注册昵称），确保登录后显示用户名
                _learner_nick = learner_dict.get("nickname") or ""
                _root_nick = _uinfo.get("nickname") or ""
                if _learner_nick and _learner_nick != "学习者":
                    _nickname = _learner_nick
                elif _root_nick:
                    _nickname = _root_nick
                else:
                    _nickname = "学习者"
                import os as _avo3
                _av_dir3 = _avo3.path.join(_avo3.path.dirname(_avo3.path.abspath(__file__)), 'uploads', 'avatar')
                _av_url3 = None
                for _av_ext3 in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                    if _avo3.path.exists(_avo3.path.join(_av_dir3, f"avatar_{learner_id}{_av_ext3}")):
                        _av_url3 = f"/uploads/avatar/avatar_{learner_id}{_av_ext3}"
                        break
                # v0.42 ⭐ 重构提取至 services/_learner_session.py（等价原 L1993 内联 — 持久画像）
                # 把已解析的 _nickname 注入 learner_dict 当作 helper 的 src 字段源。
                learner_dict["nickname"] = _nickname
                learner = ensure_learner_session(
                    learner_id, {}, SESSIONS,
                    from_persistent_dict=learner_dict,
                    with_target_exam=True,
                    with_subjects_mastery=True,
                )
                return jsonify({
                    "id": learner.id,
                    "nickname": learner.nickname,
                    "avatar_url": _av_url3,
                    "grade_level": learner.grade_level,
                    "age": learner.age,
                    "cognitive_style": learner.cognitive_style,
                    "target_exam": learner.target_exam,
                    "specialty_target": learner.specialty_target,
                    "subjects_mastery": learner.subjects_mastery,
                    "world_view_blend": learner.world_view_blend,
                    "self_description": learner.self_description,
                    "questionnaire_answers": getattr(learner, "questionnaire_answers", {}) or {},
                })
        except Exception as _e:
            print(f"[Server] profile 加载持久画像失败: {_e}")

    # v0.22.2：按需创建（匿名 web_xxx 首次访问无 SESSIONS 条目——原 404 导致前端画像消失）
    learner = SESSIONS.get(f"learner_{learner_id}")
    if not learner:
        # v0.42 ⭐ 重构提取至 services/_learner_session.py（等价原 L2019 内联 — 完全硬编码默认）
        # 注：此分支等价 default_nickname="学习者" + 空 data，所有字段直接走 src.get(...) 默认
        learner = ensure_learner_session(learner_id, {}, SESSIONS, default_nickname="学习者")

    import os as _avo2
    _av_dir2 = _avo2.path.join(_avo2.path.dirname(_avo2.path.abspath(__file__)), 'uploads', 'avatar')
    _av_url2 = None
    for _av_ext2 in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        if _avo2.path.exists(_avo2.path.join(_av_dir2, f"avatar_{learner_id}{_av_ext2}")):
            _av_url2 = f"/uploads/avatar/avatar_{learner_id}{_av_ext2}"
            break
    return jsonify({
        "id": learner.id,
        "nickname": learner.nickname,
        "avatar_url": _av_url2,
        "grade_level": learner.grade_level,
        "age": learner.age,
        "cognitive_style": learner.cognitive_style,
        "target_exam": learner.target_exam,
        "specialty_target": learner.specialty_target,
        "subjects_mastery": learner.subjects_mastery,
        "world_view_blend": learner.world_view_blend,
        "self_description": learner.self_description,
        # v0.43 ⭐ 注册问卷答案（前端判断是否已填 / 展示已填内容）
        "questionnaire_answers": getattr(learner, "questionnaire_answers", None) or {},
    })

@app.route("/api/profile/<learner_id>/questionnaire", methods=["POST", "PUT"])
def profile_questionnaire(learner_id):
    """v0.43 ⭐ 保存注册问卷答案（注册后弹出问卷 + 事后可修改）。

    入参：{answers: {field: value}} —— 问卷答案映射到 questionnaire_answers 字典，
    作为用户专属固定提示词注入所有对话模式 + 进入 Individuality 建模。
    """
    if USER_STORE is None:
        return jsonify({"ok": False, "error": "用户系统不可用"}), 500
    data = request.get_json(force=True) or {}
    answers = data.get("answers") or {}
    if not isinstance(answers, dict):
        return jsonify({"ok": False, "error": "answers 必须为对象"}), 400
    # 只接受问卷已知字段，防止任意字段污染
    _allowed = {"grade_level", "cognitive_style", "motivation", "depth_pref",
                "learning_rhythm", "time_preference", "personality_pref",
                "weak_subjects", "strong_subjects", "study_goal", "extra_pref"}
    _clean = {k: v for k, v in answers.items() if k in _allowed}
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", learner_id):
        return jsonify(ok=False, error="账号格式无效。"), 400
    for k, v in _clean.items():
        if k in ("weak_subjects", "strong_subjects"):
            valid = isinstance(v, list) and len(v) <= 20 and all(isinstance(x,str) and len(x)<=40 for x in v)
        else:
            valid = isinstance(v, str) and len(v) <= (500 if k=="extra_pref" else 80)
        if not valid:
            return jsonify(ok=False, error="请核对问卷选项。"), 400
    try:
        learner = ensure_learner_session(
            learner_id, {}, SESSIONS, default_nickname="学习者")
        learner.questionnaire_answers = _clean
        grades = {"初中":"middle_school", "高中":"high_school", "大学本科":"undergraduate",
                  "考研":"graduate_exam", "通识素养":"all_grades"}
        if _clean.get("grade_level") in grades:
            learner.grade_level = grades[_clean["grade_level"]]
        SESSIONS.pop(f"teach_pregen_{learner_id}", None)
        SESSIONS.pop(f"teach_generation_{learner_id}", None)
        if str(learner_id).startswith('u') and USER_STORE is not None:
            USER_STORE.save_learner(learner_id, learner)
        else:
            # v0.43 ⭐ P0 修复：web_ 匿名用户问卷落盘（此前只存内存，刷新即丢）——
            # 匿名用户也持久化到 users_data/<uid>/profile.json（独立 JSON，不依赖 USER_STORE）
            try:
                import os as _qos
                _base = _qos.path.dirname(_qos.path.abspath(__file__))
                _udir = _qos.path.join(_base, 'users_data', str(learner_id))
                _qos.makedirs(_udir, exist_ok=True)
                _pp = _qos.path.join(_udir, 'profile.json')
                _existing = {}
                if _qos.path.exists(_pp):
                    try:
                        import json as _qjson
                        with open(_pp, encoding='utf-8') as _pf:
                            _existing = _qjson.load(_pf)
                    except Exception:
                        _existing = {}
                _existing['questionnaire_answers'] = _clean
                import json as _qjson2
                with open(_pp, 'w', encoding='utf-8') as _pf2:
                    _qjson2.dump(_existing, _pf2, ensure_ascii=False, indent=1)
            except Exception as _qe:
                print(f"[PAEG] 匿名问卷落盘失败: {_qe}")
        return jsonify({"ok": True, "saved": list(_clean.keys())})
    except Exception as e:
        print(f"[PAEG][server.py] profile_questionnaire 异常: {e}")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/profile/<learner_id>", methods=["PUT"])
def profile_update(learner_id):
    """更新学习者画像（v0.10：支持 self_description 等字段）。"""
    data = request.get_json(force=True)
    if not isinstance(data, dict) or any(not isinstance(data[k],str) or len(data[k])>limit for k, limit in
            (("self_description",800), ("nickname",60), ("grade_level",50)) if k in data):
        return jsonify(ok=False,error="请核对个人资料的长度和格式。"), 400
    SESSIONS.pop(f"teach_pregen_{learner_id}", None)
    SESSIONS.pop(f"teach_generation_{learner_id}", None)
    # v0.22.2：按需创建（修复"告诉老师你是谁"保存失败——匿名用户首次保存 404）
    # v0.42 ⭐ 重构提取至 services/_learner_session.py（等价原 L2052 内联 — 默认昵称"学习者"）
    learner = ensure_learner_session(learner_id, data, SESSIONS, default_nickname="学习者")

    editable = {
        "nickname": "nickname",
        "grade_level": "grade_level",
        "cognitive_style": "cognitive_style",
        "target_exam": "target_exam",
        "specialty_target": "specialty_target",
        "self_description": "self_description",
        # v0.36 ⭐ 补：subjects_mastery 允许 PUT 持久化（此前只在 SESSIONS 内存，
        # 教学管线自动维护但前端主动改时无法落盘）——与 UserStore.save_learner 对齐
        **({} if app.config.get("PAEG_BIND_LEARNER") else {"subjects_mastery":"subjects_mastery"}),
    }
    for key, attr in editable.items():
        if key in data and data[key] is not None:
            setattr(learner, attr, data[key])

    # v0.27 ⭐ 修复：画像编辑（自我描述/年级等）必须持久化到 UserStore——
    # 此前只更新 SESSIONS 内存，注册用户刷新/重启后丢失（除非先 teach 触发 save_learner）。
    try:
        if USER_STORE is not None and str(learner_id).startswith('u') \
                and learner_id[1:].isdigit():
            USER_STORE.save_learner(learner_id, learner)
    except Exception as _pe:
        return jsonify(ok=False,error="画像未能持久保存，请稍后重试。"), 503

    return jsonify({
        "ok": True,
        "learner": {
            "id": learner.id,
            "nickname": learner.nickname,
            "grade_level": learner.grade_level,
            "self_description": learner.self_description,
        },
    })

@app.route("/api/meta-log/<learner_id>", methods=["GET"])
def meta_log(learner_id):
    """获取元认知日志。"""
    limit = int(request.args.get("limit", 10))
    # v0.38 ⭐ SQLite 优先：带索引查询替代全量内存过滤（多用户时快得多）
    try:
        _rs = getattr(paeg.self_updater, "_ref_store", None)
        if _rs is not None:
            logs = _rs.query(learner_id, limit=limit)
            return jsonify({"logs": logs, "total": _rs.count(learner_id)})
    except Exception as _e:
        print(f"[PAEG][server.py] meta_log 异常忽略: {_e}")
        pass
    learner_logs = [h for h in paeg.self_updater.history if h.get("learner_id") == learner_id]
    return jsonify({
        "logs": learner_logs[-limit:],
        "total": len(learner_logs),
    })

@app.route("/api/batch", methods=["POST"])
def batch():
    # v0.38 内部 API（周期批处理，由调度器触发）
    """批处理（每周）。"""
    result = paeg.self_updater.batch_update()
    return jsonify(result)

@app.route("/api/knowledge/<concept_id>", methods=["GET"])
@require_module("knowledge")
def knowledge(concept_id):
    """获取知识库节点。"""
    node = kb.get_subject(concept_id) or kb.get_humanity(concept_id)
    if not node:
        return jsonify({"error": "concept not found"}), 404
    return jsonify(node)

@app.route("/api/knowledge/search", methods=["GET"])
@require_module("knowledge")
def knowledge_search():
    """搜索知识库。"""
    query = request.args.get("q", "")
    subject = request.args.get("subject")
    results = kb.search_subjects(query, subject=subject)
    return jsonify({"results": results[:20]})

# ---------------------------------------------------------------------------
# v0.36 ⭐ P0-04：查资料聚合端点（解锁前端 resource-btn UI）
# 聚合 ResourceLibrarian：知识库(KB) + Library 个人资料库(lib) + 互联网检索(web)
# 返回 {"sources":[{title,url,snippet,type}], scope, keywords, ppt_outline}
# - type 取值: kb | md | pdf | docx | web（前端 rc-badge 按 type 着色）
# - 网络检索失败 → 内部 try/except 降级（不抛 500）
# - 前端 resource-btn + renderResourceCards 期望的契约
# ---------------------------------------------------------------------------
# v0.36 清理：此处的 /api/resources 简化版（resources()）被下方 resource_lookup()
# （L2338，v0.26 完整版，含 for_ppt PPT 联动）同路径覆盖——Flask 后者生效，
# 前者 70 行为死代码，已删除。保留 resource_lookup() 为唯一实现。

@app.route("/api/skills", methods=["GET"])
def skills_list():
    """v0.24 修复 2：列出全部技能节点（统一以 SkillRegistry 为准，向下兼容 kb.skills）。

    v0.24 之前：仅返回 kb.skills（硬编码 6 个），前端看不到 SkillRegistry 真正的 10 个技能。
    v0.24 之后：优先返回 SkillRegistry（含 name/description/source=skills_dir），
              SkillRegistry 扫描为空时回退 kb.skills，保持向下兼容。
    """
    skills = []
    source = "knowledge_base.skills"  # 默认兜底
    if SKILL_REGISTRY is not None:
        try:
            stats = SKILL_REGISTRY.stats() or {}
            sr_skills = stats.get("skills") or []
        except Exception:
            sr_skills = []
        if sr_skills:
            for name in sr_skills:
                sk = SKILL_REGISTRY.skills.get(name)
                if not sk:
                    continue
                skills.append({
                    "id": name,
                    "category": "skill_registry",
                    "name": name,
                    "definition": sk.description,
                    "steps_count": 0,  # SkillRegistry 暴露的"技能元数据"，不含 steps
                    "source": "skills_dir",
                })
            source = "skill_registry"
        else:
            # 回退到 kb.skills（保持旧前端兼容）
            for sid, node in kb.skills.items():
                skills.append({
                    "id": sid,
                    "category": node.get("category", "other"),
                    "name": node.get("name", sid),
                    "definition": node.get("definition", ""),
                    "steps_count": len(node.get("steps", [])),
                    "source": "knowledge_base.skills",
                })
            source = "knowledge_base.skills"
    else:
        # 无 SkillRegistry 时仍兜底 kb.skills
        for sid, node in kb.skills.items():
            skills.append({
                "id": sid,
                "category": node.get("category", "other"),
                "name": node.get("name", sid),
                "definition": node.get("definition", ""),
                "steps_count": len(node.get("steps", [])),
                "source": "knowledge_base.skills",
            })
    return jsonify({"skills": skills, "total": len(skills), "source": source})

# §3.45 ⭐ admin 2 路由已迁至 blueprints/admin.py（行为字节级不变）


@app.route("/api/feedback", methods=["POST"])
def submit_feedback():
    """v0.69+ SEL-8：用户反馈收集（点赞/👎）——写入 memory/feedback_log.jsonl 供自我更新消费。

    请求：{"learner_id", "rating": "good|bad|neutral", "message"?  , "context"?}
    """
    try:
        _data = request.get_json(force=True) or {}
        _lid = str(_data.get("learner_id") or "anon")
        _rating = str(_data.get("rating") or "")
        if _rating not in ("good", "bad", "neutral"):
            return jsonify({"ok": False, "error": "rating 需为 good/bad/neutral"}), 400
        _msg = str(_data.get("message") or "")[:500]
        _ctx = str(_data.get("context") or "")[:200]
        _mem = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory")
        os.makedirs(_mem, exist_ok=True)
        _log_path = os.path.join(_mem, "feedback_log.jsonl")
        with open(_log_path, "a", encoding="utf-8") as _f:
            _f.write(json.dumps({
                "ts": datetime.now().isoformat(),
                "learner_id": _lid, "rating": _rating,
                "message": _msg, "context": _ctx,
            }, ensure_ascii=False) + "\n")
        # 画像侧轻量累计（不扩展 dataclass——反馈先沉淀日志，自我更新按需消费）
        try:
            _lr = SESSIONS.get(f"learner_{_lid}")
            if _lr is not None and hasattr(_lr, "self_description"):
                _stats = getattr(_lr, "_feedback_stats", None)
                if _stats is None:
                    _stats = {"good": 0, "bad": 0, "neutral": 0}
                    _lr._feedback_stats = _stats  # type: ignore[attr-defined]
                _stats[_rating] = _stats.get(_rating, 0) + 1
        except Exception:
            logger.warning(f"[server] submit_feedback 静默异常已记录 (L2666)")
            pass
        return jsonify({"ok": True, "recorded": True, "rating": _rating})
    except Exception as _fb_e:
        return jsonify({"ok": False, "error": str(_fb_e)}), 500


# v0.74+ ⭐ lesson_prep 质量自评反馈（聚合评分的人工复核 / 用户反馈）
# 数据来源：前端"重新评分"按钮 / 人工审计员 / 用户对 quality_report 的反馈
# 用途：写入 memory/lesson_prep_feedback.jsonl，供后续 LLM 微调 / 规则补丁消费
@app.route("/api/lesson_prep/feedback", methods=["POST"])
def submit_lesson_prep_feedback():
    """v0.74+ ⭐ 备课质量反馈（针对 quality_report 的人工评分）。

    请求：{"run_id": str, "scores": {dim: 0-5}, "notes"?: str}
      - run_id：lesson_prep 运行的唯一 ID（必填，非空字符串）
      - scores：维度→0-5 整数评分（lesson_plan/handout/video_script/ppt_outline/hard_checks）
      - notes：可选文本备注（≤1000 字）

    响应：{"ok": True, "saved": True}（成功）/ {"ok": False, "error": "..."}（失败，400/500）
    """
    try:
        _data = request.get_json(force=True) or {}
        _run_id = str(_data.get("run_id") or "").strip()
        if not _run_id:
            return jsonify({"ok": False, "error": "run_id 必填且非空"}), 400

        _scores = _data.get("scores")
        if not isinstance(_scores, dict) or not _scores:
            return jsonify({"ok": False, "error": "scores 必填且为非空 dict"}), 400

        # 校验 scores：键为已知维度名，值为 0-5 的数字
        _ALLOWED_DIMS = {
            "lesson_plan", "handout", "video_script", "ppt_outline", "hard_checks",
        }
        _norm_scores: dict = {}
        for _k, _v in _scores.items():
            if _k not in _ALLOWED_DIMS:
                return jsonify({"ok": False, "error": f"未知维度 {_k!r}（允许：{sorted(_ALLOWED_DIMS)}）"}), 400
            try:
                _iv = int(_v)
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": f"维度 {_k} 评分需为整数（0-5），收到 {_v!r}"}), 400
            if _iv < 0 or _iv > 5:
                return jsonify({"ok": False, "error": f"维度 {_k} 评分 {_iv} 超出范围（0-5）"}), 400
            _norm_scores[_k] = _iv

        _notes = str(_data.get("notes") or "")[:1000]

        # 写入 memory/lesson_prep_feedback.jsonl（追加模式，目录按需创建）
        _mem = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory")
        os.makedirs(_mem, exist_ok=True)
        _log_path = os.path.join(_mem, "lesson_prep_feedback.jsonl")
        with open(_log_path, "a", encoding="utf-8") as _f:
            _f.write(json.dumps({
                "ts": datetime.now().isoformat(),
                "run_id": _run_id,
                "scores": _norm_scores,
                "notes": _notes,
            }, ensure_ascii=False) + "\n")

        return jsonify({"ok": True, "saved": True, "run_id": _run_id})
    except Exception as _lpfb_e:
        return jsonify({"ok": False, "error": str(_lpfb_e)}), 500


@app.route("/api/lesson_prep/feedback/summary", methods=["GET"])
def lesson_prep_feedback_summary():
    """§3.81 P1-② ⭐ 备课反馈聚合面板（质量盲区③：反馈 jsonl 消费闭环）。

    聚合 memory/lesson_prep_feedback.jsonl（人工评分）+ evolve_data/material_judge.jsonl（LLM 评审）
    → 维度均分 / 低分主题 / 关键词 / 趋势 + LLM 评审聚合。

    响应：{ok, feedback: {...}, material_judge: {...}}
    """
    try:
        from services.feedback_aggregator import aggregate_feedback, feedback_to_prompt_patch
        from services.material_judge import aggregate_judges
        _fb = aggregate_feedback()
        _mj = aggregate_judges()
        _patches = feedback_to_prompt_patch()
        return jsonify({
            "ok": True,
            "feedback": _fb,
            "material_judge": _mj,
            "patches": _patches,
        })
    except Exception as _fbs_e:
        return jsonify({"ok": False, "error": f"反馈聚合失败: {_fbs_e}"}), 500


# §3.45 ⭐ uploads 2 路由（upload/avatar）已迁至 blueprints/uploads.py（行为字节级不变）

# §3.45 ⭐ voice 2 路由（tts/stt）已迁至 blueprints/voice.py（行为字节级不变）

# §3.80 ⭐ 授课视频 outline 自动生成（前端 v0.66+ 契约：不传 outline 由后端生成）
def _safe_chat_for_outline(llm, system, user, max_tokens=800):
    """轻量封装：LLM 生成教学大纲（异常静默降级 None）。"""
    try:
        from subagents import _safe_chat
        return _safe_chat(llm, system, user, max_tokens=max_tokens)
    except Exception:
        return None


def _auto_build_video_outline(topic: str, llm=None) -> str:
    """outline 缺失时自动生成教学大纲（"## 章节 + - 要点" 格式，对齐 _parse_outline）。

    优先 LLM 生成（结构化教学大纲）；LLM 缺失/失败 → 结构化占位大纲（不阻塞视频流程）。
    与 video_service._parse_outline 契约一致：## 章节标题 + - 要点。
    """
    _t = (topic or "").strip() or "授课内容"
    if llm is not None:
        _sys = (
            "你是教学大纲生成器。为给定主题生成授课视频的教学大纲。"
            "严格使用以下格式：\n"
            "## 章节标题1\n- 要点1\n- 要点2\n"
            "## 章节标题2\n- 要点1\n\n"
            "要求：3-5 个章节，每章 2-4 个要点；内容准确、由浅入深；只输出大纲，不要其他文字。"
        )
        _usr = f"主题：{_t}"
        try:
            _out = _safe_chat_for_outline(llm, _sys, _usr)
            if _out and "## " in _out:
                return _out.strip()
        except Exception as _vo_e:
            print(f"[PAEG][server.py] _auto_build_video_outline 异常忽略(降级占位大纲): {_vo_e}")
            pass
    # 降级：结构化占位大纲（3 章，保证视频流程不中断）
    return (
        f"## {_t}引入\n- 从生活实例引入 {_t}\n- 明确本节学习目标\n"
        f"## {_t}核心概念\n- 定义与关键术语\n- 核心原理讲解\n- 典型示例\n"
        f"## {_t}总结\n- 要点回顾\n- 常见误区提醒\n- 课后思考"
    )


@app.route("/api/teach/video", methods=["POST"])
@require_module("voice")
def teach_video():
    """v0.45 ⭐ 授课视频生成：PPT 大纲 → 教学视频（画面 + 语音讲解）。

    请求：{topic, outline, learner_id} —— outline 为 "## 章节 + - 要点" 结构
    （可与 /api/resources 的 ppt_outline 或 LLM 生成的大纲直接复用）。
    §3.80 ⭐ outline 可选：缺失时后端自动生成教学大纲（前端 v0.66+ 契约）。
    响应：{ok, url, slides, duration} —— url 可下载播放 mp4。
    """
    data = request.get_json(force=True) or {}
    topic = (data.get("topic") or "").strip() or "授课内容"
    outline = (data.get("outline") or "").strip()
    learner_id = data.get("learner_id") or "anon"
    if not outline:
        # §3.80 ⭐ 前端 v0.66+ 契约：不传 outline → 后端自动生成（LLM 教学大纲 → 降级占位）
        try:
            from infra.runtime import get_llm
            _vllm = get_llm()
        except Exception:
            _vllm = None
        outline = _auto_build_video_outline(topic, _vllm)
    try:
        from video_service import generate_teaching_video
        result = generate_teaching_video(topic, outline, learner_id)
        if result.get("ok"):
            return jsonify(result)
        return jsonify({"ok": False, "error": result.get("error") or "视频生成失败"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": f"授课视频生成异常: {e}"}), 500


@app.route("/api/manim/generate", methods=["POST"])
def manim_generate():
    """v6.1 数学动画生成：LLM/模板生成 Manim 代码 -> 隔离渲染 -> 数学动画视频。
    §3.94 ⭐ 请求：{topic, subject, learner_id, grade, intuition, objectives,
    prerequisites, style, duration_target_sec, user_requirements}。
    响应：{ok, url, error, job_id, artifacts{script/code/video/manifest}}。
    """
    data = request.get_json(force=True) or {}
    topic = (data.get("topic") or "").strip()
    subject = data.get("subject") or "math"
    learner_id = data.get("learner_id") or _anon_learner_id(data)
    if not topic:
        return jsonify({"ok": False, "error": "topic is required"}), 400
    try:
        from manim_service import generate_manim_video
        result = generate_manim_video(
            topic, subject, learner_id,
            llm=paeg.model if hasattr(paeg, "model") else None,
            grade=data.get("grade") or "high_school",
            intuition=data.get("intuition") or "",
            objectives=data.get("objectives") or "",
            prerequisites=data.get("prerequisites") or "",
            style=data.get("style") or "3blue1brown",
            duration_target_sec=int(data.get("duration_target_sec") or 120),
            job_id=data.get("job_id") or "",
            user_requirements=data.get("user_requirements") or data.get("details") or "")
        if result.get("ok"):
            return jsonify(result)
        # 流水线失败但含部分产物（脚本/代码）→ 仍返回供下载
        if result.get("artifacts"):
            return jsonify(result)
        return jsonify({"ok": False, "error": result.get("error") or "数学动画生成失败"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": f"数学动画生成异常: {e}"}), 500


@app.route("/api/manim/jobs/<job_id>/<artifact>", methods=["GET"])
def manim_job_artifact(job_id: str, artifact: str):
    """§3.94 ⭐ 阶段产物下载/预览：script.json / scene.py / manifest.json。

    白名单 job_id + artifact，禁止暴露任意本地路径（安全约束）。
    """
    import re as _re_job
    if not _re_job.fullmatch(r"[A-Za-z0-9_-]+", job_id):
        return jsonify({"ok": False, "error": "invalid job_id"}), 400
    allowed = {"script.json", "scene.py", "manifest.json"}
    if artifact not in allowed:
        return jsonify({"ok": False, "error": "invalid artifact"}), 400
    try:
        _base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        _pipeline_dir = os.path.join(_base, "05_实现原型", "evolve_data", "manim_pipeline")
        # §3.101 ⭐ 两个 job 目录：pipeline 多阶段（evolve_data/manim_pipeline/jobs）
        # 和 单段渲染（downloads/manim/jobs）——依次搜索
        _candidates = [
            os.path.join(_pipeline_dir, "jobs", job_id),
            os.path.join(_base, "05_实现原型", "downloads", "manim", "jobs", job_id),
            os.path.join(_base, "downloads", "manim", "jobs", job_id),  # §3.101 项目根 downloads
        ]
        _fp = ""
        for _cd in _candidates:
            _f = os.path.join(_cd, artifact)
            if os.path.isfile(_f):
                _fp = _f
                _job_dir = _cd
                break
        if not _fp:
            return jsonify({"ok": False, "error": "artifact not found"}), 404
        # 安全：realpath 校验在 job_dir 内
        _real = os.path.realpath(_fp)
        _real_dir = os.path.realpath(_job_dir)
        if not _real.startswith(_real_dir):
            return jsonify({"ok": False, "error": "path traversal"}), 403
        _view = request.args.get("view") == "1"
        if artifact.endswith(".json") and _view:
            return jsonify(json.load(open(_fp, encoding="utf-8")))
        _mime = {"script.json": "application/json",
                 "scene.py": "text/x-python",
                 "manifest.json": "application/json"}.get(artifact, "application/octet-stream")
        return send_file(_fp, mimetype=_mime, as_attachment=True,
                         download_name=f"{job_id}_{artifact}")
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    """提供上传文件的访问。"""
    base = app.config.get("UPLOAD_ROOT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
    return send_from_directory(base, filename)

def get_user_library(learner_id: str) -> str:
    """v0.21.4：读取用户专属资料库内容（v0.41.8 迁至 services/library.py）。"""
    from services.library import get_user_library as _gul
    return _gul(learner_id)

@app.route("/api/user-library/<learner_id>", methods=["GET"])
@require_module("knowledge")
def user_library_info(learner_id):
    """列出用户上传的资料（v0.21.4：含规范 + 兼容旧路径的完整文件信息）。"""
    try:
        from lib import library_store
        items = library_store.list_user_file_info(learner_id)
    except Exception as e:
        return jsonify({"files": [], "total": 0, "error": str(e)})
    return jsonify({
        "files": [it["name"] for it in items],          # 向后兼容：纯名字列表
        "items": items,                                  # 新增：完整信息
        "total": len(items),
        "canonical_root": str(library_store.resolve_library_root(learner_id)).replace("\\", "/"),
        "legacy_paths": [str(p).replace("\\", "/") for p in library_store.legacy_paths(learner_id)],
    })

@app.route("/api/knowledge/library", methods=["GET"])
@require_module("knowledge")
def library_info():
    """Library 知识库扩展信息（v0.11）。"""
    if _lib is None:
        return jsonify({"available": False, "reason": "Library not loaded"})
    return jsonify({
        "available": True,
        "stats": _lib.stats(),
        "sources": _lib.list_sources()[:50],
    })

# ─────────────────────────────────────
# v0.26 ⭐ 资源生产/下载闭环：本地资料下载入口
# ─────────────────────────────────────

# 图片类扩展（直接返回原文件）
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
# 文本类扩展（提取文本后 JSON 返回）
_TEXT_EXTS = {".md", ".txt", ".csv", ".json"}

@app.route("/api/library-file", methods=["GET"])
@require_module("knowledge")
def library_file_download():
    """v0.26 ⭐ 下载/查看用户资料库中的某个文件。

    URL: GET /api/library-file?learner_id=<uid>&file=<​filename>

    行为：
      - 文本类（md/txt/csv/json）→ JSON 返回 {"ok": true, "filename", "content", "type"}
      - 图片类（png/jpg/...）→ send_file 原文件下载
      - pdf/docx → 提取文本后 JSON 返回
      - 路径穿越 / 目录不存在 / 文件不存在 → JSON 错误

    安全：realpath 校验 + 拒绝路径分隔符 + 拒绝非当前用户目录。
    """
    learner_id = (request.args.get("learner_id") or "").strip()
    filename = (request.args.get("file") or "").strip()
    if not learner_id or not filename:
        return jsonify({"ok": False, "error": "learner_id 与 file 均为必填"}), 400

    # 防止 uid 自身含路径元素（拒绝请求而非 500）
    if "/" in learner_id or "\\" in learner_id or ".." in learner_id:
        return jsonify({"ok": False, "error": "learner_id 非法"}), 400
    if "/" in filename or "\\" in filename or ".." in filename:
        return jsonify({"ok": False, "error": "file 非法（含路径分隔符）"}), 400

    fp = _safe_resolve_user_library_file(learner_id, filename)
    if fp is None:
        return jsonify({
            "ok": False,
            "error": f"文件不存在或无权限访问: {filename}",
        }), 404

    ext = fp.suffix.lower()
    # 图片类 → 直接返回原文件
    if ext in _IMAGE_EXTS:
        try:
            return send_from_directory(str(fp.parent), fp.name, as_attachment=False)
        except Exception as e:
            return jsonify({"ok": False, "error": f"图片读取失败: {e}"}), 500

    # 文本类 / 文档类 → 提取文本后 JSON 返回
    try:
        from lib import library_store
        content = library_store.read_user_file_text(fp, limit_chars=20000)
    except Exception as e:
        return jsonify({"ok": False, "error": f"内容提取失败: {e}"}), 500

    type_label = ext.lstrip(".") or "text"
    if ext in (".md", ".txt"):
        type_label = "md" if ext == ".md" else "txt"
    elif ext == ".pdf":
        type_label = "pdf"
    elif ext == ".docx":
        type_label = "docx"
    elif ext == ".csv":
        type_label = "csv"
    elif ext == ".json":
        type_label = "json"

    return jsonify({
        "ok": True,
        "filename": fp.name,
        "type": type_label,
        "size": fp.stat().st_size,
        "content": content,
    })

@app.route("/api/quote", methods=["GET"])
def daily_quote():
    """每日一句（v0.17）：薇依/约纳斯/胡塞尔/维特根斯坦/斯宾诺莎/怀特海。"""
    try:
        from quotes import quote_of_the_day
        return jsonify(quote_of_the_day())
    except Exception as e:
        return jsonify({"text": "教育不在于往头脑里装东西，而在于点亮对真理的渴望。",
                        "author": "西蒙娜·薇依", "source": "", "error": str(e)})

# §3.46.2 Phase 2 ⭐ resource_lookup + _generate_ppt_from_outline 已迁至 blueprints/resources.py（行为字节级不变）

@app.route("/api/ppt/generate", methods=["POST"])
@require_module("file_gen")
def ppt_generate_api():
    """v0.52 ⭐ PPT 生成接口（agent 可调用，支持风格模板）。

    请求：{topic, outline, style?, learner_id?}
      - style: 'paeg_standard'（深蓝金，默认）/'presentation_zen'/'dark_premium'
      - outline: '## 标题 + - 要点' 结构
    响应：{ok, path, url, slides, error} —— url 可下载 .pptx
    """
    data = request.get_json(force=True) or {}
    topic = (data.get("topic") or "").strip() or "演示文稿"
    outline = (data.get("outline") or "").strip()
    style = (data.get("style") or "paeg_standard").strip()
    learner_id = data.get("learner_id") or "anon"
    if not outline:
        return jsonify({"ok": False, "error": "outline is required"}), 400
    try:
        import pptx_mcp_server
        result = pptx_mcp_server.generate_ppt(
            topic, outline, sources="", uid=str(learner_id), style=style)
        if result.get("ok"):
            from pathlib import Path as _P
            import urllib.parse as _up
            _fname = _P(result.get("path") or "").name
            result["url"] = f"/api/download/ppt/{_up.quote(_fname)}"
            return jsonify(result)
        return jsonify(result), 500
    except Exception as e:
        return jsonify({"ok": False, "error": f"PPT 生成异常: {e}"}), 500

@app.route("/api/generate", methods=["POST"])
@require_module("file_gen")
def generate_file():
    """生成文件内容（v0.12：练习题/文章/讲义）。

    请求：{"type": "quiz|article", "subject": "math", "topic": "二次函数",
           "n_questions": 5, "length": "medium", "learner_id": "xxx"}
    响应：{"filename": "...", "content": "...", "type": "..."}
    """
    if fgen is None:
        return jsonify({"error": "文件生成器不可用"}), 500

    data = request.get_json(force=True)
    gtype = data.get("type", "quiz")
    subject = data.get("subject", "default")
    topic = data.get("topic", "学习内容")
    learner_id = data.get("learner_id") or _anon_learner_id(data)
    # v0.42 ⭐ 重构提取至 services/_learner_session.py（等价原 L2711 内联 — 省略 cognitive_style kwarg，
    # 由 LearnerProfile 默认 'visual' 兜底；helper 显式传同样默认值 → 行为等价）
    learner = ensure_learner_session(learner_id, data, SESSIONS)
    _hydrate_learner(learner, data)  # v0.32 ⭐ 每次请求同步学段（修复缓存陈旧）

    try:
        if gtype == "article":
            content, filename = fgen.generate_article(
                learner, subject, topic, length=data.get("length", "medium"))
        else:
            content, filename = fgen.generate_quiz(
                learner, subject, topic, n_questions=int(data.get("n_questions", 5)))
        fgen.save(content, filename)
        return jsonify({
            "ok": True, "filename": filename, "type": gtype,
            "content": content[:500],  # 预览
            "download_url": f"/api/download/{urllib.parse.quote(filename)}",
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/download/<path:filename>", methods=["GET"])
@require_module("file_gen")
def download_file(filename):
    """下载生成的文件（v0.12）。

    §3.83 ⭐ 修复：Manim 视频输出到项目根 downloads/manim（manim_service._PROJ=项目根），
    而 DOWNLOAD_DIR=05_实现原型/downloads——此前 manim 下载 404。此处按前缀路由到正确目录。
    """
    from flask import send_from_directory
    _safe_filename = str(filename or "").replace("\\", "/").lstrip("/")
    if _safe_filename.startswith("manim/"):
        # Manim 视频在项目根 downloads/manim/（manim_service._PROJ=项目根）
        _root_downloads = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "downloads")
        return send_from_directory(_root_downloads, _safe_filename, as_attachment=True)
    return send_from_directory(DOWNLOAD_DIR, _safe_filename, as_attachment=True)


@app.route("/api/download/vocab/<path:filename>", methods=["GET"])
def download_vocab(filename):
    """§3.116 ⭐ 词汇表产物下载（HTML/PDF/附件）。

    产物在 paeg-vocabulary-plugin/output/ 目录（插件独立仓库，位于 paeg_project/ 下）。
    前端 vocab_done 卡片中的打开/下载链接指向本路由。
    """
    from flask import send_from_directory
    _safe = str(filename or "").replace("\\", "/").lstrip("/")
    if not _safe or ".." in _safe:
        return jsonify({"error": "非法文件名"}), 400
    _plugin_output = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "paeg-vocabulary-plugin", "output")
    if not os.path.isdir(_plugin_output):
        return jsonify({"error": "词汇表输出目录不存在"}), 404
    return send_from_directory(_plugin_output, _safe, as_attachment=True)

# ─── v0.14：用户注册/登录 ───

@app.route("/api/logout", methods=["POST"])
def end_login():
    from flask import session
    from services.learner_identity import principal
    session.clear()
    return jsonify(ok=True, learner_session=principal())


@app.route("/api/register", methods=["POST"])
def register():
    """注册（邮箱或手机号 + 密码）。"""
    if USER_STORE is None:
        return jsonify({"ok": False, "error": "用户系统不可用"}), 500
    data = request.get_json(force=True)
    identifier = (data.get("identifier") or "").strip()
    password = data.get("password") or ""
    nickname = data.get("nickname") or ""
    result = USER_STORE.register(identifier, password, nickname)
    if result.get("ok"):
        from services.learner_identity import signed_in
        signed_in(result["user_id"])
    code = 200 if result.get("ok") else 400
    return jsonify(result), code

@app.route("/api/login", methods=["POST"])
def login():
    """登录（邮箱或手机号 + 密码）。"""
    if USER_STORE is None:
        return jsonify({"ok": False, "error": "用户系统不可用"}), 500
    # v0.46 ⭐ P0-6：登录限流（对照发布标准 C 表安全维度——防暴力枚举邮箱）
    data = request.get_json(force=True)
    identifier = (data.get("identifier") or "").strip()
    password = data.get("password") or ""
    _ip = request.remote_addr or "unknown"
    _lk = f"login_fail_{_ip}"
    _lk_user = f"login_fail_{_ip}|{identifier[:40]}"
    from time import time as _now
    with _LOGIN_LOCK:
        _rec = [t for t in _LOGIN_FAILS.get(_lk, []) if _now() - t < 900]
        _LOGIN_FAILS[_lk] = _rec
        if len(_rec) >= 10:
            return jsonify({"ok": False, "error": "尝试过于频繁，请 15 分钟后再试"}), 429
        _rec_u = [t for t in _LOGIN_FAILS.get(_lk_user, []) if _now() - t < 900]
        if len(_rec_u) >= 10:
            return jsonify({"ok": False, "error": "该账号尝试过于频繁，请 15 分钟后再试"}), 429
    result = USER_STORE.login(identifier, password)
    if result.get("ok"):
        from services.learner_identity import signed_in
        signed_in(result["user_id"])
        with _LOGIN_LOCK:
            _LOGIN_FAILS.pop(_lk, None)
            _LOGIN_FAILS.pop(_lk_user, None)
        # 加载该用户的持久化画像到 SESSIONS
        learner_dict = USER_STORE.load_learner(result["user_id"])
        if learner_dict:
            try:
                ensure_learner_session(result["user_id"], {}, SESSIONS,
                                       from_persistent_dict=learner_dict,
                                       with_target_exam=True, with_subjects_mastery=True)
            except Exception as _e:
                print(f"[Server] 加载用户画像失败: {_e}")
        result["nickname"] = USER_STORE.get_user(result["user_id"]).get("nickname", "学生")
    else:
        # 失败：记录（IP + 账号双维度）
        with _LOGIN_LOCK:
            _LOGIN_FAILS.setdefault(_lk, []).append(_now())
            _LOGIN_FAILS.setdefault(_lk_user, []).append(_now())
    code = 200 if result.get("ok") else 401
    return jsonify(result), code

# §3.46.2 Phase 3 ⭐ chat_stream 已迁至 blueprints/（行为字节级不变）

# §3.46.2 Phase 3 ⭐ chat 同步 已迁至 blueprints/（行为字节级不变）

@app.route("/api/save-document", methods=["POST"])
def save_document_api():
    """把回答/内容保存为文档（Markdown + HTML 双格式）。

    请求：{"title": "标题", "content": "内容", "subject": "数学"}
    响应：{"md_path", "html_path", "md_url", "html_url", "filename"}
    """
    data = request.get_json(force=True)
    title = (data.get("title") or "PAEG 文档").strip()
    content = (data.get("content") or "").strip()
    if not content:
        return jsonify({"error": "content is required"}), 400
    subject = data.get("subject", "通用")
    try:
        if fgen is None:
            return jsonify({"error": "文件生成器未初始化"}), 500
        md_path, html_path = fgen.save_answer(content, title, subject)
        from urllib.parse import quote
        md_name = os.path.basename(md_path)
        html_name = os.path.basename(html_path)
        return jsonify({
            "ok": True,
            "filename": md_name,
            "md_url": "/api/download/" + quote(md_name),
            "html_url": "/api/download/" + quote(html_name),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ─────────────────────────────────────
# v0.18：做题模块 API
# ─────────────────────────────────────

@app.route("/api/answer", methods=["POST"])
@require_module("answer")
def answer_api():
    """找答案模式（v0.19.14 ⭐）：直接输出完整答案，不受教学范式约束。

    请求：{"question": "论述题/计算题/证明题", "subject", "grade_level", "learner_id"}
    响应：{"answer": "完整答案", "mode": "answer"}
    """
    data = request.get_json(force=True)
    # v0.41.9 ⭐ 修复：字段兼容 question/text/concept（此前仅 question——
    # 外部 Agent 用 text 调会 400；前端用 question 正常）
    question = (data.get("question") or data.get("text") or data.get("concept") or "").strip()
    if not question:
        return jsonify({"error": "question is required"}), 400
    subject = data.get("subject", "math")
    grade_level = data.get("grade_level", "high_school")
    learner = None
    learner_id = data.get("learner_id", "")
    if learner_id:
        learner = SESSIONS.get(f"learner_{learner_id}")
        _hydrate_learner(learner, data)  # v0.32 ⭐ 每次请求同步学段（修复缓存陈旧）
        # v0.43 ⭐ P0 修复：answer 端点设置约束掩码（与其他模式对齐）
        _set_constraint_flags(learner, data.get("question", ""), "answer")
    try:
        from subagents import AnswerSolver
        solver = AnswerSolver()
        # v0.20.5：续问时传历史（answer 也要记住上文）
        _hist = SESSIONS.get(f"chat_hist_{learner_id}", []) if learner_id else []
        result = solver.run(llm, question, subject=subject,
                            grade_level=grade_level, learner=learner, history=_hist)
        # 保存到对话历史
        # v0.32 ⭐ 匿名对话落盘：放宽为 _is_registered（允许 web_ 前缀）
        if _is_registered(learner_id):
            try:
                cid = SESSIONS.get(f"conv_answer_{learner_id}")
                cid = CONV_STORE.add_message(learner_id, "answer", f"找答案：{question[:30]}",
                                             "user", question, conv_id=cid)
                cid = CONV_STORE.add_message(learner_id, "answer", f"找答案：{question[:30]}",
                                             "assistant", result.get("answer") or "", conv_id=cid)
                SESSIONS[f"conv_answer_{learner_id}"] = cid
            except Exception as _e:
                print(f"[PAEG][server.py] answer_api 异常忽略: {_e}")
                pass
        # v0.21.8：answer 也写入 chat_hist（统一 helper——"那 x³ 呢"必须记得上文在讲积分）
        _append_chat_hist(learner_id, question, result.get("answer") or "")
        # v0.42.3 ⭐ P1 修复：answer 语言规范收口——此前 AnswerSolver 直接 return，
        # 未过 L1/L2/L3 语言质量层（只有 teach/affection 过 polish）。
        try:
            _ans = result.get("answer") or ""
            if _ans:
                result["answer"] = _polish_text(_ans, context=f"answer:{question[:30]}")
        except Exception as _ape:
            print(f"[PAEG] answer 语言规范收口跳过: {_ape}")
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/solve", methods=["POST"])
@require_module("answer")
def solve_problem_api():
    """标准答案生成（v0.18）：论述/计算/证明题 → benchmark 级答案。

    请求：{"problem": "题目", "subject": "math", "grade_level": "high_school",
           "learner_id": "u1", "nickname": "x"}
    响应：{"type", "answer", "verified", "confidence", "verification_note"}
    """
    data = request.get_json(force=True)
    problem = (data.get("problem") or "").strip()
    if not problem:
        return jsonify({"error": "problem is required"}), 400
    subject = data.get("subject", "math")
    grade_level = data.get("grade_level", "high_school")
    try:
        from problem_solver import solve_problem
        result = solve_problem(llm, problem, subject=subject, grade_level=grade_level)
        # 保存到对话历史（若已登录）
        learner_id = data.get("learner_id", "")
        # v0.32 ⭐ 匿名对话落盘：放宽为 _is_registered（允许 web_ 前缀）
        if _is_registered(learner_id):
            try:
                cid = SESSIONS.get(f"conv_solve_{learner_id}")
                cid = CONV_STORE.add_message(learner_id, "solve", f"做题：{problem[:30]}",
                                             "user", problem, conv_id=cid)
                cid = CONV_STORE.add_message(learner_id, "solve", f"做题：{problem[:30]}",
                                             "assistant", result.get("answer") or "", conv_id=cid)
                SESSIONS[f"conv_solve_{learner_id}"] = cid
            except Exception as _e:
                print(f"[Server] 做题记录保存失败: {_e}")
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ─────────────────────────────────────
# v0.18：对话历史持久化 API
# ─────────────────────────────────────
# §3.45 ⭐ _is_registered 已迁至 services/_learner_session.py（顶部 import），
# conversations 5 路由已迁至 blueprints/conversations.py（行为字节级不变）。

def _handle_recommend_query(learner, question, subject, llm_arg):
    """v0.35：推荐类问题（v0.41.8 迁至 services/handlers/recommend.py）。

    联网检索真实推荐 + 组织回答。返回纯 dict（不 jsonify），调用方自行序列化。
    """
    from services.handlers.recommend import _handle_recommend_query as _hrq
    return _hrq(learner, question, subject, llm_arg)

def _handle_knowledge_query(learner, subject):
    """v0.19.15：知识库查询（v0.41.8 迁至 services/handlers/knowledge.py）。

    汇总 Library 已收录的知识 + 提示上传。返回纯 dict（不 jsonify）。
    """
    from services.handlers.knowledge import _handle_knowledge_query as _hkq
    return _hkq(learner, subject)

def _handle_method_advice(learner, concept, subject, deadline=""):
    """v0.19.7：学习方法咨询（v0.41.8 迁至 services/handlers/method.py）。

    "如何学习X/怎么复习"走学习指导而非教学/出题——结合学段/学科/用户画像，
    给出针对性的学习方法建议（像一位有经验的老师在谈怎么学这门课）。
    v0.68 ⭐ 新增 deadline 透传（学习计划周期计算）。
    """
    from services.handlers.method import _handle_method_advice as _hma
    return _hma(learner, concept, subject, deadline=deadline)

# ─────────────────────────────────────
# v0.19.25：独立对话类型端点——学习方法 / 知识库
# 前端通过 mode 参数选择：method（学科学习方法）/ knowledge（知识库）
# ─────────────────────────────────────

# ─────────────────────────────────────
# §3.46.2 Phase 2 ⭐ modes 3 路由（method/knowledge/affection）已迁至 blueprints/modes.py（行为字节级不变）
# ─────────────────────────────────────

def _handle_problem_request(learner, concept, subject):
    """v0.19：出题请求处理（v0.41.8 迁至 services/handlers/problem.py）。

    结合学段/学科/画像生成经典题目。
    """
    from services.handlers.problem import _handle_problem_request as _hpr
    return _hpr(learner, concept, subject)

def _handle_keyword_doc(user_text, reply, learner, data):
    """v0.19.5：关键词触发文档生成（v0.42 迁至 services/handlers/keyword_doc.py）。

    用户输入特定词时，把当前主题/回复整理成对应格式的文档：
    - "讲义" → 授课式讲义（标题/引言/正文/例题/小结）
    - "要点" → 知识要点清单（大纲式）
    - "例题" → 配套例题 + 详解
    - "笔记" → 学生笔记版（简化 + 留白）

    返回 {"type", "filename", "md_url"} 或 None（未触发）。
    """
    from services.handlers.keyword_doc import handle_keyword_doc as _hkd
    return _hkd(user_text, reply, learner, data)

# ─────────────────────────────────────
# v0.19.21：周期自我更新调度器
# ─────────────────────────────────────
PERIODIC_UPDATER = get_periodic_updater()

def init_periodic_updater() -> None:
    """v0.42 ⭐ P0 修复：显式启动周期自我更新调度器。

    - 此前 .start() 只在 __main__ 块执行，gunicorn/WSGI 导入模式下调度器永不启动。
    - 修复：抽成可调用函数，__main__ 启动时调用；gunicorn 部署可在 app 工厂/入口
      显式调用本函数（import server 时不启动，避免 import 期线程副作用）。
    """
    try:
        PERIODIC_UPDATER.start()
        print("[PAEG] 周期自我更新调度器已启动")
    except Exception as _pe:
        print(f"[PAEG] 周期自我更新调度器启动失败（不影响主服务）: {_pe}")

# ─────────────────────────────────────
# §3.46.2 Phase 2 ⭐ self-update 3 路由已迁至 blueprints/self_update.py（行为字节级不变）
# ─────────────────────────────────────

# ─────────────────────────────────────
# 入口
# ─────────────────────────────────────

if __name__ == "__main__":
    port = APP_PORT
    print(f"\n[PAEG Server] 启动在 http://localhost:{port}")
    print(f"[PAEG Server] GUI 在 http://localhost:{port}/")
    print(f"[PAEG Server] 健康检查 http://localhost:{port}/api/health")
    # v0.19：P0-3 MCP 工具网关（后台线程）
    try:
        from mcp_gateway import start_mcp_server
        start_mcp_server(port=MCP_PORT)
    except Exception as _e:
        print(f"[PAEG Server] MCP 网关启动失败（不影响主服务）: {_e}")
    # v0.19.21：周期自我更新调度器（后台守护线程）
    # v0.42 ⭐ P0 修复：改调 init_periodic_updater()（统一入口，含幂等守卫）
    init_periodic_updater()
    # §3.112 ⭐ 教学物料插件挂载（Phase 1：仅挂载不切换；PAEG_USE_MATERIAL_PLUGIN=0 可关闭）
    try:
        from services.material_bridge import install_material_plugin, bridge_status
        _plugin_ok = install_material_plugin()
        _bs = bridge_status()
        print(f"[PAEG Server] 教学物料插件: active={_plugin_ok} version={_bs['version']} "
              f"use_plugin={_bs['use_plugin']}")
    except Exception as _pe:
        print(f"[PAEG Server] 教学物料插件挂载失败（不影响主服务，走旧物料路径）: {_pe}")
    app.run(host=APP_HOST, port=port, debug=False, threaded=True)
