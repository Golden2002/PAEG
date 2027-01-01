"""Validated DAG execution. Only successful values are visible to later steps."""
from __future__ import annotations

import json
from dataclasses import dataclass
from graphlib import TopologicalSorter
from typing import Literal


@dataclass(frozen=True)
class Outcome:
    step_id: str
    status: Literal["success", "failed", "blocked"]
    value: object = None
    reason: str = ""


def ordered(steps):
    nodes = {}
    for step in steps:
        if not step.id.strip() or step.id in nodes:
            raise ValueError(f"空白或重复步骤 {step.id}")
        if step.type not in {"subagent", "tool", "skill", "llm", "programmatic"}:
            raise ValueError(f"未知步骤类型 {step.type}")
        if not isinstance(step.config, dict) or not isinstance(step.depends_on, list):
            raise ValueError(f"步骤配置格式错误 {step.id}")
        if not all(isinstance(d, str) for d in step.depends_on):
            raise ValueError("依赖必须是步骤名称")
        nodes[step.id] = step
    graph = {n: tuple(step.depends_on) for n, step in nodes.items()}
    for name, deps in graph.items():
        missing = set(deps).difference(nodes)
        if missing:
            raise ValueError(f"{name} 缺少依赖 {sorted(missing)}")
    return [nodes[n] for n in TopologicalSorter(graph).static_order()]


def check_value(value):
    # Legacy integrations may still encode a failure as text.
    if value is None or isinstance(value, str) and (not value.strip() or value.startswith(
        ("(空响应)", "未知工具", "[sandbox 拒绝]", "[权限拒绝]", "TOOL_TIMEOUT",
         "MCP 工具 ", "工具调用失败", "错误:", "错误：", "programmatic 步骤缺", "programmatic 执行失败", "工具执行失败"))):
        raise ValueError("未取得有效结果")
    obj = value
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            obj = json.loads(value)
        except ValueError:
            pass
    if isinstance(obj, dict) and (obj.get("error") or obj.get("ok") is False or
                                  obj.get("status") in ("failed", "error", "denied")):
        raise ValueError("提供方返回失败")


def execute(steps, run):
    values, outcomes = {}, []
    for step in ordered(steps):
        missing = [dep for dep in step.depends_on if dep not in values]
        if missing:
            outcomes.append(Outcome(step.id, "blocked", reason="、".join(missing)))
            continue
        try:
            result = run(step, dict(values))
            check_value(result)
        except Exception as exc:
            outcomes.append(Outcome(step.id, "failed", reason=type(exc).__name__))
        else:
            values[step.id] = result
            outcomes.append(Outcome(step.id, "success", result))
    return outcomes


def run_teaching_stage(agent, paeg, args, prompt, state):
    """The graph chooses the next node. The kernel owns the teaching state."""
    from paeg import LearnerProfile, SessionContext
    from services.teaching_kernel import TeachingKernel

    if "kernel" not in state:
        learner = args.get("learner")
        if not isinstance(learner, LearnerProfile):
            learner = LearnerProfile("workflow", "学习者", args.get("grade_level") or "high_school", 16)
        if agent == "planner" and state.get("workflow") in (None, "teach_materials"):
            # The standalone materials outline has no diagnosis or subsequent teaching loop.
            return paeg.planner.run(learner=learner, diagnosis={}, subject=args.get("subject") or "general",
                                    concept=prompt)
        session = SessionContext(learner=learner, concept=args.get("concept") or
                                 args.get("topic") or prompt, subject=args.get("subject") or "general")
        state["session"] = session
        state["kernel"] = TeachingKernel(
            paeg, session, history=getattr(learner, "recent_history", []),
            channel="workflow", subtopic=args.get("subtopic") or "", free_form=state.get("workflow") == "teach_concept")
    kernel = state["kernel"]
    if agent in ("diagnostor", "planner", "presenter"):
        return kernel.advance(agent, prompt=prompt)
    return kernel.advance(agent)
