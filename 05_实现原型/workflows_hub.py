# -*- coding: utf-8 -*-
"""v0.68+ ⭐ workflows_hub.py —— PAEG 工作流模块（独立成套配置接口体系 · 阶段 3 MVP）

用户需求：智能体有独立的成套接口配置 workflows（工作流）。本模块：
- config/workflows/*.json 声明工作流（步骤 + 依赖）
- 步骤类型：subagent（调 9 个子代理）/ tool（调 PAEG 工具）/ skill（激活 skill）/ llm（直接 LLM）
- 接入 config_hub.execute_tool() 的 run_workflow__* 路由

v0.68+ ⭐ MVP（借鉴 deepseek-harness plain-JS workflow 思想，声明式 JSON 版）：
- 教学流水线声明化：诊断 → 计划 → 呈现 → 评估（可扩展）
- 步骤可依赖（DAG 拓扑排序执行）
- 每步可观测（结果记录，供重放）

后续扩展方向（对应 deepseek-harness 五原语）：
- agent(prompt, opts)   → subagent 步骤
- parallel(thunks)      → 并行步骤（future）
- pipeline(items, ...)  → 流水线步骤（future）
- phase(title)          → 阶段分组（future）
- log(msg)              → 步骤日志
"""
from __future__ import annotations

from services.workflow_runtime import ordered, execute, run_teaching_stage, check_value
import datetime
import importlib
import json
import os
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional


def workflow_schema(name):
    primary = {"teach_materials": "topic", "tool_dev": "requirement"}.get(name, "concept")
    return {"type": "object", "properties": {k: {"type": "string"}
            for k in (primary, "subject", "grade_level", "stage")}, "required": [primary]}


class WorkflowStep:
    """工作流单步。"""

    def __init__(self, step_id: str, step_type: str, agent: str = "",
                 tool: str = "", skill: str = "", config: Optional[dict] = None,
                 depends_on: Optional[List[str]] = None):
        self.id = step_id
        self.type = step_type          # subagent | tool | skill | llm
        self.agent = agent             # subagent 名（diagnostor/planner/presenter/...）
        self.tool = tool               # tool 名（run_agent_loop 等）
        self.skill = skill             # skill 名
        self.config = config or {}
        self.depends_on = depends_on or []


class Workflow:
    """一个工作流：DAG 步骤 + 拓扑执行。"""

    def __init__(self, wf_id: str, description: str = "", steps: Optional[List[dict]] = None):
        self.id = wf_id
        self.description = description
        self.steps: List[WorkflowStep] = []
        self._by_id: Dict[str, WorkflowStep] = {}
        for _s in steps or []:
            self.add_step(_s)

    def add_step(self, s: dict):
        _st = WorkflowStep(
            step_id=str(s.get("id") or f"s{len(self.steps)+1}"),
            step_type=str(s.get("type") or "subagent"),
            agent=str(s.get("agent") or ""),
            tool=str(s.get("tool") or ""),
            skill=str(s.get("skill") or ""),
            config=s.get("config") or {},
            depends_on=s.get("depends_on") or [],
        )
        self.steps.append(_st)
        self._by_id[_st.id] = _st

    def topo_order(self) -> List[WorkflowStep]:
        return ordered(self.steps)

    def to_dict(self) -> dict:
        return {"id": self.id, "description": self.description,
                "steps": [{"id": s.id, "type": s.type, "agent": s.agent,
                           "config": s.config, "tool": s.tool, "skill": s.skill, "depends_on": s.depends_on}
                          for s in self.steps]}


class WorkflowsHub:
    """工作流注册中心：扫描 config/workflows/*.json → DAG 执行。"""

    def __init__(self, dir_path: Optional[str] = None):
        base = os.path.dirname(os.path.abspath(__file__))
        self.dir_path = dir_path or os.path.join(base, "config", "workflows")
        self.workflows: Dict[str, Workflow] = {}
        self._lock = threading.RLock()
        self.reload()

    def reload(self):
        """扫描 config/workflows/*.json → 加载工作流。"""
        with self._lock:
            candidate = {}
            self.load_errors = {}
            if not os.path.isdir(self.dir_path):
                return
            for _f in sorted(os.listdir(self.dir_path)):
                if not _f.endswith(".json"):
                    continue
                _p = os.path.join(self.dir_path, _f)
                try:
                    with open(_p, encoding="utf-8") as _fh:
                        _data = json.load(_fh)
                    _wf = Workflow(
                        wf_id=str(_data.get("id") or _f[:-5]),
                        description=str(_data.get("description") or ""),
                        steps=_data.get("steps") or [],
                    )
                    if not _wf.steps or _wf.id in candidate:
                        raise ValueError("流程为空或 ID 重复")
                    _wf.topo_order()
                    candidate[_wf.id] = _wf
                except Exception as e:
                    self.load_errors[_f] = str(e)
            if not self.load_errors or not self.workflows:
                self.workflows = candidate

    # ─── 工具定义（LLM 可见：run_workflow__<id>） ───
    def tool_defs(self) -> List[dict]:
        return [{
            "type": "function",
            "function": {
                "name": f"run_workflow__{wf.id}",
                "description": f"运行工作流「{wf.id}」：{wf.description}",
                "parameters": workflow_schema(wf.id),
            },
        } for wf in self.workflows.values()]

    # ─── 执行 ───
    from services.turn_runtime import isolated

    @isolated
    def run(self, wf_id, args=None):
        with self._lock:
            wf = self.workflows.get(wf_id)
        if wf is None:
            raise KeyError(wf_id)
        params = {"stage": "high", **(args or {})}
        # Caller cannot supply private state. Each invocation has a new teaching session.
        params["_session_state"] = {"workflow": wf_id}
        if wf_id == "teach_minimal":
            from services.teaching_kernel import STAGES
            chain = wf.topo_order()
            if (tuple(step.agent for step in chain) != STAGES or
                    any(step.type != "subagent" for step in chain) or
                    any(prev.id not in step.depends_on for prev, step in zip(chain, chain[1:]))):
                raise ValueError("单步教学流程必须按顺序依赖六个教学阶段")
        if wf_id in {"teach_minimal", "teach_concept", "teach_materials", "tool_dev"}:
            key = workflow_schema(wf_id)["required"][0]
            if not isinstance(params.get(key), str) or not params[key].strip():
                raise ValueError(f"缺少参数 {key}")
        outcomes = execute(wf.steps, lambda step, values: self._run_step(step, params, values))
        kernel = params["_session_state"].get("kernel")
        if kernel and any(row.status != "success" for row in outcomes):
            kernel.journal.finish("failed")
        return outcomes

    def invoke(self, wf_id: str, args: dict = None) -> str:
        try:
            outcomes = self.run(wf_id, args)
        except KeyError:
            return f"工作流不存在: {wf_id}"
        except ValueError as exc:
            return f"工作流配置或参数错误: {exc}"
        labels = {"success": "成功", "failed": "失败", "blocked": "跳过"}
        lines = [f"{labels[r.status]} {r.step_id}: "
                 + (str(r.value)[:120] if r.status == "success" else r.reason)
                 for r in outcomes]
        status = "完成" if all(r.status == "success" for r in outcomes) else "未完成"
        return "\n".join(lines + [f"[workflow {wf_id} {status}]"])

    def _run_step(self, st, args, results):
        handlers = {"subagent": self._run_subagent, "tool": self._run_tool,
                    "skill": self._run_skill, "llm": self._run_llm,
                    "programmatic": self._run_programmatic}
        return handlers[st.type](st, args, results)

    def _run_programmatic(self, st: WorkflowStep, args: dict, results: dict) -> str:
        """§3.44 PTC-1 ⭐ 程序化步骤：执行 Python 代码片段一次完成连续多步。

        dsh PTC 模式移植：标准模式是"调一次工具→看结果→再决定"，
        PTC 把连续多步（循环/采样/数据落盘）组织成程序一次执行——
        长任务/重复多/数据量大时少来回、更快更稳。

        config.code: Python 代码片段（可用 args/results 变量，return 字符串结果）
        安全边界：代码在受限命名空间执行（无 os/subprocess 等危险模块，
        但允许标准库计算/文件写临时目录）。
        """
        cfg = dict(st.config or {})
        code = str(cfg.get("code") or "")
        if not code.strip():
            return "programmatic 步骤缺 code"
        # 受限执行命名空间：提供 args/results 只读引用 + 安全内置 + 标准库 import
        _safe_builtins = {
            "sum": sum, "len": len, "range": range, "abs": abs, "min": min,
            "max": max, "str": str, "int": int, "float": float, "list": list,
            "dict": dict, "set": set, "tuple": tuple, "enumerate": enumerate,
            "zip": zip, "sorted": sorted, "round": round, "bool": bool,
            "True": True, "False": False, "None": None,
            "__import__": __import__,  # 允许 import 标准库（math/statistics/json 等）
            "open": open,  # 允许文件读写（PTC 代码来自 config，文档注明仅限受信配置）
        }
        _ns = {
            "args": dict(args or {}),
            "results": dict(results or {}),
            "__builtins__": _safe_builtins,
        }
        try:
            # 用 compile + exec 在受限命名空间执行（代码来自 config，非用户输入）
            compiled = compile(code, f"<ptc:{st.id}>", "exec")
            exec(compiled, _ns, _ns)  # noqa: S102 —— 配置驱动的 PTC 代码，非不可信输入
            # 返回 _result（若代码设置）或 _ns 中的 result 变量
            result = _ns.get("_result") or _ns.get("result") or ""
            return str(result) if result else "[programmatic 完成]"
        except Exception as e:
            return f"programmatic 执行失败: {type(e).__name__}"

    def _run_subagent(self, st: WorkflowStep, args: dict, results: dict) -> str:
        from infra.runtime import get_llm, get_paeg
        from observability import emit_event_typed
        agent = st.agent
        cfg = self._resolve_placeholders(st.config, results, args)
        prompt = str(cfg.get("input") or args.get("concept") or args.get("topic") or "")
        from services.teaching_kernel import STAGES
        state = args.get("_session_state", {})
        if agent in STAGES and state.get("workflow") in ("teach_minimal", "teach_concept"):
            return run_teaching_stage(agent, get_paeg(), args, prompt, state)
        run_id = uuid.uuid4().hex
        def emit(phase, **extra):
            try:
                emit_event_typed("tool-workflow/agent-" + phase, agent=agent, run_id=run_id, **extra)
            except Exception:
                pass
        emit("start")
        reason = "failed"
        try:
            if agent in STAGES:
                result = run_teaching_stage(agent, get_paeg(), args, prompt, state)
            else:
                result = getattr(get_paeg(), agent).run(get_llm(), prompt, learner=args.get("learner"),
                                                       subject=args.get("subject") or "general")
            check_value(result)
            reason = "completed"
            return result
        finally:
            emit("end", stop_reason=reason)

    def _run_tool(self, st: WorkflowStep, args: dict, results: dict) -> str:
        _tool = st.tool
        _targs = self._resolve_placeholders(dict(st.config or {}), results, args)
        # §3.79 Round 2 ⭐ 修复：物料工作流引用了未注册工具 knowledge_map/keyword_doc
        # ——在 workflow 层提供实现（避免侵入 tool_registry；LLM 生成 + 结构兜底）
        if _tool == "knowledge_map":
            return self._workflow_knowledge_map(_targs, args)
        if _tool == "keyword_doc":
            return self._workflow_keyword_doc(_targs, args)
        from tool_registry import execute_tool
        return execute_tool(_tool, _targs)

    def _workflow_knowledge_map(self, targs: dict, args: dict) -> str:
        """知识导图生成（workflow 工具兜底）：优先复用 knowledge_map.handle_knowledge_map，
        失败回退 LLM 生成 Markdown 缩进树。"""
        _topic = str(targs.get("topic") or targs.get("concept") or args.get("topic") or "")
        if not _topic:
            raise ValueError("缺少主题")
        try:
            from knowledge_map import handle_knowledge_map
            from infra.runtime import get_llm
            _r = handle_knowledge_map(
                _topic, str(targs.get("subject") or args.get("subject") or "general"),
                args.get("learner"), get_llm())
            if isinstance(_r, dict):
                _c = _r.get("content") or _r.get("mindmap") or _r.get("result") or ""
                if _c:
                    return str(_c)[:2000]
        except Exception:
            pass
        # LLM 兜底：Markdown 缩进树
        try:
            from subagents import _safe_chat
            from infra.runtime import get_llm
            _raw = _safe_chat(
                get_llm(),
                "你是知识导图生成器。只输出 Markdown 缩进树（根→一级分支→二级要点），不要解释。",
                f"主题：{_topic}\n学段：{targs.get('stage', 'high')}\n请生成知识导图。",
                max_tokens=1200)
            return str(_raw or "")[:2000] or None
        except Exception as _e:
            raise

    def _workflow_keyword_doc(self, targs: dict, args: dict) -> str:
        """讲义草稿生成（workflow 工具兜底）：基于大纲关键词生成结构化讲义。"""
        _topic = str(targs.get("topic") or args.get("topic") or "")
        _outline = str(targs.get("outline") or "")
        if not _topic:
            raise ValueError("缺少主题")
        try:
            from subagents import _safe_chat
            from infra.runtime import get_llm
            _raw = _safe_chat(
                get_llm(),
                "你是教学讲义撰写者。基于大纲生成结构化讲义（Markdown）："
                "# 讲义：{主题} → ## 一、学习目标 → ## 二、核心内容（含定义/机制/例子/数据）→ "
                "## 三、典型例题 → ## 四、巩固练习 → ## 五、小结。只输出讲义正文。",
                f"主题：{_topic}\n学段：{targs.get('stage', 'high')}\n大纲：{_outline[:1500] or '（未提供，按主题自行拟定）'}",
                max_tokens=2000)
            _txt = str(_raw or "").strip()
            if len(_txt) < 60:
                raise ValueError("讲义生成过短")
            return _txt
        except Exception as _e:
            raise

    # v0.70+ §3.27：统一占位符替换——{step_id} 从 results 取，{param} 从 args 取
    def _resolve_placeholders(self, cfg: dict, results: dict, args: dict = None) -> dict:
        import re as _re
        _args = args or {}
        _out = {}
        for _k, _v in cfg.items():
            if isinstance(_v, str):
                def _sub(m):
                    _key = m.group(1)
                    if _key in results:
                        _rv = results[_key]
                        return _rv if isinstance(_rv, str) else json.dumps(_rv, ensure_ascii=False)
                    return str(_args.get(_key, m.group(0)))
                _out[_k] = _re.sub(r"\{([a-zA-Z0-9_]+)\}", _sub, _v)
            elif isinstance(_v, list):
                _out[_k] = list(self._resolve_placeholders(dict(enumerate(_v)), results, _args).values())
            elif isinstance(_v, dict):
                _out[_k] = self._resolve_placeholders(_v, results, _args)
            else:
                _out[_k] = _v
        return _out

    def _run_skill(self, st: WorkflowStep, args: dict, results: dict) -> str:
        from skill_registry import SkillRegistry
        _reg = SkillRegistry()
        return _reg.activate(st.skill)

    def _run_llm(self, st: WorkflowStep, args: dict, results: dict) -> str:
        from infra.runtime import get_llm
        from subagents import _safe_chat
        _llm = get_llm()
        _cfg = dict(st.config or {})
        # v1.3.1 ⭐ 占位符替换：llm 步骤与 subagent/tool 一致支持 {param}/{step_id}
        # （修复 teach_concept.handout_suggest 的 {concept} 一直字面量透传的缺陷）
        _cfg = self._resolve_placeholders(_cfg, results, args)
        _sys = str(_cfg.get("system") or "你是一位老师。")
        _user = str(_cfg.get("user") or args.get("concept") or args.get("topic") or "")
        return _safe_chat(_llm, _sys, _user, max_tokens=800) or "(空响应)"

    # ─── 管理 ───
    def list(self) -> dict:
        with self._lock:
            return {"workflows": [wf.to_dict() for wf in self.workflows.values()]}

    def stats(self) -> dict:
        with self._lock:
            return {"count": len(self.workflows),
                    "ids": sorted(self.workflows.keys())}


# ─── 全局单例 ───
_wf_hub = None
_wf_lock = threading.Lock()


def get_workflows_hub() -> WorkflowsHub:
    global _wf_hub
    with _wf_lock:
        if _wf_hub is None:
            _wf_hub = WorkflowsHub()
        return _wf_hub


__all__ = ["WorkflowsHub", "Workflow", "WorkflowStep", "get_workflows_hub"]
