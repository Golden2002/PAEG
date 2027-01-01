from __future__ import annotations
from typing import Optional
import sys
from pedagogy import PLANNER_SYSTEM_PROMPT


class Planner:
    def __init__(self, model, kb):
        self.model = model
        self.kb = kb

    def run(self, learner, diagnosis: dict, subject: str, concept: str,
            tone_info: Optional[dict] = None,
            teach_state: Optional[dict] = None,
            action: Optional[str] = None) -> dict:
        """§3.62 ⭐ LLM 动态教学规划（Oracle 方案）：
        LLM 基于完整上下文（最新输入/画像/学段/进度/分类）动态生成 plan；
        scaffold 策略降为 prompt 参考；LLM 失败/无 LLM → 回退静态规则。

        Args:
            teach_state: §3.61 结构化进度 {original_concept, completed_step_ids, history_summary}，None=新主题
            action: §3.58 分类结果（continue_step/re_explain/give_example/switch_angle/...），None=默认
        """
        from world_view import select_tone
        from pedagogy import choose_strategy, build_plan_steps, \
            PLANNER_SYSTEM_PROMPT, validate_plan

        from services.prompt_layers import context, compose
        if context().memory.due:
            prompt = compose("planner", learner=learner, subject=subject, concept=concept,
                             model=self.model, base="")
            return {"planner_mode": "delayed_check", "prompt_trace": prompt.trace,
                    "steps": [{"step_id": 1, "topic": "独立复测", "type": "guide",
                               "bloom": "apply", "duration_min": 1}]}

        if tone_info is None:
            tone_info = select_tone(subject)

        # §3.62 ⭐ 尝试 LLM 动态规划（仅当真实 LLM 可用）
        _llm_plan = None
        try:
            from subagents import _is_real_llm
            if _is_real_llm(self.model):
                _llm_plan = self._plan_dynamic(
                    learner, diagnosis, subject, concept, tone_info,
                    teach_state=teach_state, action=action,
                    system_prompt=PLANNER_SYSTEM_PROMPT)
        except Exception as _pe:
            print(f"[PAEG][Planner] 动态规划失败回退静态: {_pe}", file=sys.stderr)
            _llm_plan = None

        if getattr(learner, "_live_classroom", False):
            from services.learning_intent import choose
            ctx = context()
            intent, source = choose((_llm_plan or {}).get("learning_intent"), ctx.student or concept, subject)
            if source == "fallback" and getattr(learner, "_method_mode", False) and intent not in {"pause", "support"}:
                intent = "plan"
            ctx.intent, ctx.intent_source = intent, source
            if _llm_plan is not None:
                _llm_plan["learning_intent"] = intent
        if _llm_plan is not None:
            return _llm_plan

        # 兜底：静态规则（用户认可的"好约束"，能力保留）
        strategy = choose_strategy(learner, diagnosis, subject)
        steps = build_plan_steps(strategy, concept, tone_info["tone"])
        return {
            "steps": steps,
            "estimated_total_min": sum(s["duration_min"] for s in steps),
            "strategy": strategy["key"],
            "strategy_name": strategy["name"],
            "base_bloom": strategy["base_bloom"],
            "presenter_hint": strategy["presenter_hint"],
            "planner_mode": "static",
        }

    def _plan_dynamic(self, learner, diagnosis, subject, concept, tone_info,
                      teach_state=None, action=None, system_prompt=None) -> Optional[dict]:
        """§3.62 LLM 动态规划内部实现：打包上下文 → LLM → 校验 → 返回 plan。"""
        try:
            import json as _json
            from subagents import _safe_reason_chat
            from pedagogy import validate_plan as _validate_plan

            from services.prompt_layers import compose
            # Keep the fixed planning schema and examples. All interpolated fields belong
            # to the separate JSON user message, including model-produced diagnostics.
            prefix, _, rest = PLANNER_SYSTEM_PROMPT.partition("## 学生上下文")
            _, sep, schema = rest.partition("## 策略知识库")
            base = (prefix + sep + schema).replace("{{", "{").replace("}}", "}")
            if getattr(learner, "_live_classroom", False):
                from services.learning_intent import PLANNING_SCHEMA
                base = PLANNING_SCHEMA
            prompt = compose(
                "planner", learner=learner, subject=subject, concept=concept, model=self.model, base=base,
                task=(("grade", getattr(learner, "grade_level", ""), 40),
                      ("planning_request", concept, 350), ("action", action, 80),
                      ("progress", teach_state, 380), ("diagnosis", diagnosis, 340)))
            r = _safe_reason_chat(
                self.model, prompt.system, prompt.user, subject=subject, max_tokens=2000,
                include_kb=False, subagent="planner",
                enable_reasoning=False if getattr(self.model, "name", "") == "reasoner" else None)
            if not r:
                return None
            r = r.strip().strip("`")
            _s, _e = r.find("{"), r.rfind("}")
            if _s < 0 or _e <= _s:
                return None
            plan = _json.loads(r[_s:_e + 1])
            if not _validate_plan(plan):
                return None
            plan["planner_mode"] = "dynamic"
            plan["prompt_trace"] = prompt.trace
            return plan
        except Exception as _pe:
            print(f"[PAEG][Planner] 动态规划异常: {_pe}", file=sys.stderr)
            return None
