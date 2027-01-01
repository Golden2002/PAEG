from __future__ import annotations
from typing import Optional
from services.turn_runtime import current
import subagents as shared


class Presenter:
    def __init__(self, model, kb):
        self.model = model
        self.kb = kb
        # v0.24 ⭐ 适配决策注入槽——PAEG 可在调用 run() 前设置、consume 一次性应用。
        # 仅用于让上一轮 Adapter.switch_style/reinforce 真正影响本次讲解。
        from contextvars import ContextVar
        self._local_slots = ContextVar("presenter_slots", default=None)

    def _slots(self):
        turn = current.get()
        if turn is not None:
            return turn.pending.setdefault(self, {})
        if self._local_slots.get() is None:
            self._local_slots.set({})
        return self._local_slots.get()

    @property
    def _pending_style_override(self):
        return self._slots().get("style")

    @property
    def _pending_reinforce_note(self):
        return self._slots().get("note")

    def set_pending_overrides(self, style_override: dict = None,
                              reinforce_note: str = None,
                              individuality_control: dict = None,
                              individuality_profile_prompt: str = None):
        """PAEG 调用：在 Presenter.run() 之前把上游决策推进槽里。"""
        slots = self._slots()
        for key, value in (("style", style_override), ("note", reinforce_note),
                           ("control", individuality_control), ("profile", individuality_profile_prompt)):
            if value is not None:
                slots[key] = value

    def run(self, step: dict, learner, previous: list,
            tone_info: Optional[dict] = None, concept: Optional[str] = None,
            subject: Optional[str] = None) -> dict:
        """呈现：真实 LLM 生成讲解；无 LLM 时回退规则模板。

        返回字段：content / visual_description / tone_used / worldview_ratio /
                  llm_generated / kb_node_id
        """
        tone = step.get("worldview", "balanced")
        if tone_info is None:
            from world_view import select_tone
            tone_info = select_tone(subject or "default")
        topic = step.get("topic", concept or "该主题")
        wv_ratio = tone_info.get("ratio", {1: 0.20, 2: 0.35, 3: 0.35, 4: 0.10})

        # v0.24 ⭐ 消费上游注入（一次性，仅供本次讲解）。
        # 这些来自 PAEG 在 run() 前调 set_pending_overrides(...) 推入。
        slots = self._slots()
        style_override = slots.pop("style", None)
        reinforce_note = slots.pop("note", None)
        ind_control = slots.get("control") or {}
        ind_profile = slots.get("profile") or ""

        from services.prompt_layers import context, compose
        if context().memory.due:
            prompt = compose("presenter", learner=learner, subject=subject, concept=concept,
                             model=self.model, base="")
            return {"content": "到了独立复测的时间。请进入测验，先独立作答，提交后再看讲解。也可以输入“跳过复测，继续讲解”并写明课题。本次复测将记为缺测。",
                    "step_type": "delayed_check", "prompt_trace": prompt.trace,
                    "llm_generated": False, "tone_used": tone, "worldview_ratio": wv_ratio}

        # 知识库上下文（v0.15：用缓存 resolve_node，避免重复检索）
        kb_node = None
        if concept:
            try:
                kb_node = self.kb.resolve_node(concept, subject)
            except Exception:
                kb_node = (self.kb.get_subject(concept) or self.kb.get_humanity(concept)
                           or self.kb.get_skill(concept))
        if kb_node is None and subject:
            kb_node = self.kb.get_skill_by_name(subject)

        # 真实 LLM 生成（v0.8.1：使用学科专属提示词中心，去掉数字噪音；v0.9 注入教学策略）
        if shared._is_real_llm(self.model):
            from types import SimpleNamespace
            from prompts import normalize_subject, _GRADE_GUIDE
            from services.grade_subject_profiles import inject_grade_profiles
            # The old template accepts raw learner content. Pass only local enum values
            # here, never a learner, retrieved text, model output or previous answer.
            grade = str(getattr(learner, "grade_level", "high_school"))
            grade = grade if grade in _GRADE_GUIDE else "high_school"
            normalized = normalize_subject(subject or "default")
            flags = getattr(learner, "_constraint_flags", ()) or ()
            flags = tuple(k for k in ("A", "B", "C") if k in flags)
            tone = tone if tone in ("balanced", "contemplative", "pragmatic",
                                     "warm_caring", "rigorous_cold") else "balanced"
            template = shared.build_presenter_system(
                subject=normalized, tone=tone, learner=SimpleNamespace(grade_level=grade),
                constraint_flags=flags)
            base = inject_grade_profiles(
                "围绕本步认知层级教学。提问或引导步骤应留出独立作答空间。",
                subject=normalized, grade=grade) + "\n" + template
            live = getattr(learner, "_live_classroom", False)
            from services.learning_intent import SCENARIOS
            scene = SCENARIOS.get(context().intent)
            guided = live or bool(scene and scene.single_step)
            if guided:
                from services import tutorial_response
                base = tutorial_response.instructions(grade)
            sources = []
            if isinstance(kb_node, dict):
                for key in ("intuition", "definition", "formal_definition", "core_question"):
                    sources.append(("kb_" + key, kb_node.get(key), 240))
            # 概念定位（知识图谱）与学习资料在同一证据域，禁止提升为系统指令。
            try:
                from services.concept_graph import ConceptGraph
                graph = ConceptGraph()
                sources.append(("prerequisites", graph.prerequisites(concept), 140))
                sources.append(("successors", graph.successors(concept), 140))
                from services.prereq_graph import inject_graph_into_system
                sources.append(("learning_path", inject_graph_into_system(
                    "", self.kb, concept=concept, subject=subject or ""), 220))
            except Exception:
                pass
            task = (("step_topic", topic, 320), ("step_type", step.get("type"), 40),
                    ("subtopic", step.get("subtopic"), 180), ("bloom", step.get("bloom"), 35),
                    ("strategy", step.get("strategy_hint") or step.get("strategy"), 150),
                    ("individual_control", ind_control, 180),
                    ("detour", getattr(learner, "_detour_note", ""), 120),
                    ("revisit", getattr(learner, "_revisit_note", ""), 120))
            prompt = compose(
                "presenter", learner=learner, subject=subject, concept=concept, model=self.model,
                task=() if live else task, sources=sources, profile=ind_profile, base=base, style=style_override,
                reinforce=bool(reinforce_note), previous=previous)
            for attr in ("_follow_instruction", "_detour_note", "_revisit_note"):
                if getattr(learner, attr, ""):
                    setattr(learner, attr, "")
            # Legacy local providers may return a guided activity rather than a
            # literal question. Strict response constraints apply to the public
            # classroom and to registered scenarios with a specific validator.
            if live or (scene and scene.check):
                content = tutorial_response.respond(self.model, prompt, context().student or concept)
            else:
                content = shared._safe_reason_chat(
                    self.model, prompt.system, prompt.user, subject=subject, max_tokens=4000,
                    include_kb=False, subagent="presenter",
                    enable_reasoning=False if getattr(self.model, "name", "") == "reasoner" else None)
                if content and guided:
                    from services.teaching_language import proofread
                    content, prompt.trace["language_control"] = proofread(content, context().student or concept)
            if content:
                return {
                    "content": content,
                    "visual_description": "（LLM 生成，无配图）",
                    "tone_used": tone,
                    "worldview_ratio": wv_ratio,
                    "llm_generated": True,
                    "prompt_trace": prompt.trace,
                    "kb_node_id": kb_node.get("id") if kb_node else None,
                }

        # 规则回退模板（v0.24 ⭐ 适配决策也应用在规则回退里 —— 让端到端测试可观测风格变化）
        # §3.59 ⭐ 无 key 可观测：回退时前置"未连接大模型"提示（用户能区分"配置问题"vs"系统故障"）
        if kb_node:
            base = (kb_node.get("intuition") or kb_node.get("definition") or "关于该主题的讲解")
        else:
            base = f"关于 '{topic}' 的讲解"
        base = "（注：当前未连接大模型，以下为基础讲解）\n\n" + base
        # v0.24：在规则回退里也体现风格切换/强化决策（可观测）
        appendix = ""
        style_label = tone
        if style_override and style_override.get("new_style"):
            style_label = f"{tone}+adapted({style_override['new_style']})"
            appendix = f"\n\n[v0.24 适配决策：switch_style→{style_override['new_style']}] {style_override.get('override_system_line','')}"
        elif reinforce_note:
            appendix = f"\n\n[v0.24 适配决策：reinforce 追加补例子] {reinforce_note[:120]}"
        if appendix:
            base = base + appendix
        return {
            "content": f"[{style_label}] {base}",
            "visual_description": "（v0.1 无图像）",
            "tone_used": style_label,
            "worldview_ratio": wv_ratio,
            "llm_generated": False,
            "kb_node_id": kb_node.get("id") if kb_node else None,
            # v0.24：把注入额外交付到返回里，供上层审计 / 端到端测试断言
            "_injected": {
                "style_override": style_override,
                "reinforce_note": reinforce_note,
                "individuality_control": ind_control,
                "had_individuality_profile": bool(ind_profile),
            },
        }
