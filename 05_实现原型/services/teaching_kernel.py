"""Per-turn teaching state machine, shared by HTTP, SSE and declared workflows."""
from __future__ import annotations

from contextvars import ContextVar
from copy import copy, deepcopy
from dataclasses import dataclass
from inspect import signature
import logging
import math
import os
import time
from typing import Iterator, Literal

from world_view import select_tone
from services import learner_memory, prompt_layers, stage_journal
from services.learning_intent import SCENARIOS


log = logging.getLogger("paeg")
Stage = Literal["diagnostor", "planner", "presenter", "evaluator", "adapter", "reflection"]
STAGES = ("diagnostor", "planner", "presenter", "evaluator", "adapter", "reflection")
# Never write teacher guidance into shared learners, raw student turns or cached steps.
active_student_input: ContextVar[str] = ContextVar("paeg_student_input", default="")
active_guidance: ContextVar[str] = ContextVar("paeg_teacher_guidance", default="")


def request_error(data) -> str:
    """Validate transport fields before creating learners, streams, or model calls."""
    if not isinstance(data, dict):
        return "教学请求必须是 JSON 对象。"
    data.setdefault("subject", "general")  # Legacy callers may omit the subject.
    if any(not isinstance(data.get(key), str) or not data[key].strip() for key in ("subject", "concept")):
        return "请提供有效的教学问题和学科。"
    for key in ("subtopic", "grade_level", "checkpoint_id", "learner_id"):
        if data.get(key) is not None and not isinstance(data[key], str):
            return f"{key} 必须是字符串。"
    for key in ("interactive", "strict_checkpoint"):
        if key in data and type(data[key]) is not bool:
            return f"{key} 必须是布尔值。"
    return ""


class StageError(ValueError):
    """A provider violated the teaching protocol; never expose its raw output."""


@dataclass(frozen=True)
class TeachingEvent:
    kind: str
    value: dict
    index: int
    retry: bool = False


@dataclass(frozen=True)
class Checkpoint:
    """In-memory state only. No provider, learner object or teacher prompt."""
    session_id: str
    diagnosis: dict
    plan: dict
    history: list
    evaluations: list
    reflections: list
    teaching_mode: str
    events: list
    deltas: list
    step: dict


def _validate(stage, value):
    if not isinstance(value, dict) or not value or value.get("error") or value.get("ok") is False:
        raise StageError(f"{stage} 未产生有效结果")
    if value.get("status") in ("error", "failed", "denied"):
        raise StageError(f"{stage} 执行失败")
    if stage == "planner":
        steps = value.get("steps")
        if not isinstance(steps, list) or not steps or not all(
            isinstance(s, dict) and isinstance(s.get("topic"), str) and s["topic"].strip() for s in steps
        ):
            raise StageError("教学计划缺少有效的步骤")
        if any(type(s.get("step_id", 1)) not in (int, str) for s in steps):
            raise StageError("教学步骤标识无效")
    if stage == "presenter":
        if not isinstance(value.get("content"), str) or not value["content"].strip():
            raise StageError("讲解为空")
    if stage in ("evaluator", "reflection"):
        score = value.get("score" if stage == "evaluator" else "avg_score")
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
            raise StageError("教学过程分数无效")
    if stage == "evaluator" and type(value.get("ready_to_advance")) is not bool:
        raise StageError("缺少是否继续的判断")
    if stage == "adapter" and value.get("decision") not in ("switch_style", "reinforce", "continue"):
        raise StageError("未知的调整动作")
    if stage == "adapter":
        action = value.get("action", {})
        if not isinstance(action, dict) or not isinstance(action.get("parameters", {}), dict):
            raise StageError("调整参数无效")
        delta = action.get("parameters", {}).get("difficulty_delta", 0)
        if type(delta) is not int:
            raise StageError("难度调整必须为整数")
    return value


def _invoke(fn, kwargs, positional):
    """Resolve a legacy call signature *before* invoking a potentially costly model."""
    try:
        sig = signature(fn)
    except (ValueError, TypeError):
        return fn(**kwargs)
    try:
        sig.bind(**kwargs)
    except TypeError:
        # Some older planning providers accept no tone, state or action keywords.
        compact = {k: v for k, v in kwargs.items()
                   if k in sig.parameters or k not in ("tone_info", "teach_state", "action")}
        try:
            sig.bind(**compact)
        except TypeError:
            pass
        else:
            return fn(**compact)
        args = [kwargs[name] for name in positional]
        sig.bind(*args)
        return fn(*args)
    return fn(**kwargs)


class TeachingKernel:
    """One session, one ordered chain. A closed or failed chain cannot be replayed."""

    def __init__(self, paeg, session, *, history=(), subtopic="", free_form=False,
                 student_input=None, teaching_topic=None, channel="sync"):
        self.paeg = paeg
        self.journal = stage_journal.Journal(channel)
        self.intent = ""
        self.intent_source = ""
        self.attention = None
        self.session = session
        self.learner = session.learner
        self.student_input = student_input or session.concept
        self.ignore_history = learner_memory.ignore_history(self.student_input)
        self.requests = learner_memory.turn_preferences(self.student_input)
        self.private_context = bool(self.ignore_history or self.requests or learner_memory.study_notes(self.learner))
        self.topic = self.student_input if self.ignore_history else teaching_topic or session.concept
        self.tone = select_tone(session.subject)
        self.history = [] if self.ignore_history else list(history or [])[-20:]
        self.subtopic = subtopic
        self.free_form = free_form  # teach_concept is deliberately a pair of unplanned examples
        self.phase = "new"
        self.events = []
        self.warnings = []
        self.step = None
        self.style = None
        self.note = None
        self.individuality = None
        # Individuality stores the last model inference on the instance. Isolate it.
        self.modeler = copy(getattr(paeg, "individuality", None))
        if self.modeler is not None:
            for attr in ("_llm_modeled", "_existing_modeled"):
                if hasattr(self.modeler, attr):
                    setattr(self.modeler, attr, {})
        self.guide = ""
        self.memory = prompt_layers.Memory()
        self.prompt_context = None
        self.deltas = []

    def _optional(self, label, fn, default=None):
        try:
            return fn()
        except Exception as exc:
            self.warnings.append(label)
            log.warning("教学辅助处理未完成 %s %s", label, type(exc).__name__)
            return default

    def _allowed(self):
        if self.phase == "diagnostor" and self.free_form:
            return ("planner", "presenter")
        if self.phase == "presenter" and self.free_form:
            return ("presenter", "evaluator")
        return {
            "new": ("diagnostor",),
            "diagnostor": ("planner",),
            "planner": ("presenter",),
            "presenter": ("evaluator",),
            "evaluator": ("adapter",),
            "adapter": ("presenter", "reflection"),
        }.get(self.phase, ())

    def advance(self, stage: Stage, **options) -> dict:
        """Validate first, then commit. Every adapter uses this transition boundary."""
        if stage not in self._allowed():
            raise StageError(f"教学阶段顺序错误 {self.phase} → {stage}")
        started = time.monotonic()
        run_id = f"{self.session.session_id}-{len(self.events)+1}-{stage}"
        def run(**_metadata):
            token = prompt_layers.active_context.set(self._context if stage in ("planner", "presenter") else None)
            try:
                value = getattr(self, "_" + stage)(**options)
                return _validate(stage, value)
            finally:
                prompt_layers.active_context.reset(token)
        try:
            # Reuse the existing four-event lifecycle for all real PAEG instances.
            wrapper = getattr(self.paeg, "_subagent_run", None)
            value = (wrapper(stage, run, run_id, subject=self.session.subject)
                     if wrapper else run())
            self._commit(stage, value)
        except Exception:
            self.phase = "failed"
            self._record({"stage": stage, "status": "failed"}, started)
            raise
        self.phase = stage
        event = {"stage": stage, "status": "success"}
        if stage in ("planner", "presenter") and self.prompt_context and self.prompt_context.last_trace:
            event["prompt_trace"] = self.prompt_context.last_trace
            self.prompt_context.last_trace = None
        self._record(event, started)
        return value

    def _record(self, event, started):
        if self.intent and event["stage"] in ("planner", "presenter"):
            event["learning_intent"] = self.intent
        self.events.append(event)
        self.journal.record(event, (time.monotonic() - started) * 1000)

    def _select_intent(self, supplied=None, fragments=None):
        from services.intent_attention import attend, project
        options = dict(method=getattr(self.learner, "_method_mode", False),
                       prior=getattr(self.learner, "_prior_intent", "") if self.history else "")
        self.attention = attend(self.student_input, self.session.subject, raw=fragments, **options)
        self.intent, self.intent_source = project(self.attention, self.student_input, self.session.subject,
                                                 supplied, **options)
        if self.prompt_context:
            self.prompt_context.attention = self.attention
            self.prompt_context.intent = self.intent
            self.prompt_context.intent_source = self.intent_source

    def pause(self):
        if self.phase != "presenter":
            raise StageError("只能在呈现后等待作答")
        self.phase = "waiting_for_answer"
        s = self.session
        return deepcopy(Checkpoint(
            s.session_id, s.diagnosis, s.plan, s.history, s.evaluations, s.reflections,
            s.teaching_mode, self.events, self.deltas, self.step))

    def resume(self, saved: Checkpoint, reply: str):
        """Resume immediately before evaluation. Never count a click as an answer."""
        if self.phase != "new" or not isinstance(saved, Checkpoint):
            raise StageError("无法恢复教学检查点")
        state = deepcopy(saved)
        s = self.session
        s.session_id, s.diagnosis, s.plan = state.session_id, state.diagnosis, state.plan
        s.history, s.evaluations, s.reflections = state.history, state.evaluations, state.reflections
        self.events, self.deltas = state.events, state.deltas
        self.learner._teaching_mode = s.teaching_mode = state.teaching_mode
        self._select_intent((state.plan or {}).get("learning_intent"))
        self.step = dict(state.step, student_reply=reply.strip())
        self.phase = "presenter"

    def load_corpus(self):
        """HTTP-only enrichment. A workflow cannot read a caller-supplied user ID."""
        uid = getattr(self.learner, "id", "")
        def read():
            from lib.library_store import read_user_corpus
            return read_user_corpus(str(uid), max_files=3, per_file=300)
        self.learner._user_corpus = (self._optional("corpus", read, "") if uid else "") or ""

    def _commit(self, stage, value):
        session = self.session
        if stage == "diagnostor":
            session.diagnosis = value
        elif stage == "planner":
            session.plan = value
        elif stage == "presenter":
            session.history.append(value)
            self.style = self.note = None
        elif stage == "evaluator":
            session.evaluations.append(value)
        elif stage == "adapter":
            if value["decision"] != "continue" or not session.evaluations[-1]["ready_to_advance"]:
                self._apply_adjustment(value)
        elif stage == "reflection":
            session.reflections.append(value)

    def _diagnostor(self, prompt=None):
        s = self.session
        from subagents import _detect_teaching_mode
        s.teaching_mode = self._optional("teaching_mode", lambda: _detect_teaching_mode(
            s.concept, self.paeg.model), "normal")
        self.learner._teaching_mode = s.teaching_mode
        from context_bundle import inject_user_model
        if not self.ignore_history:
            self._optional("user_model", lambda: inject_user_model(
                self.learner, self.history, getattr(self.learner, "self_description", "")))
        return _invoke(self.paeg.diagnostor.run, dict(learner=self.learner,
                       question=prompt or s.concept, subject=s.subject), ("learner", "question", "subject"))

    def _planner(self, prompt=None, *, resume=None, teach_state=None, action=None):
        s = self.session
        if resume is not None:
            plan = resume
        else:
            params = dict(learner=self.learner, diagnosis=s.diagnosis, subject=s.subject,
                          concept=prompt or s.concept, tone_info=self.tone)
            if teach_state is not None or action is not None:
                params.update(teach_state=teach_state, action=action)
            plan = _invoke(self.paeg.planner.run, params, ("learner","diagnosis","subject","concept","tone_info"))
        _validate("planner", plan)
        # A modern planner may mark zero, one or several exact fragments.
        # Retain a legacy hint only for old callers without this field.
        supplied = None if "request_focus" in plan else plan.get("learning_intent")
        self._select_intent(supplied, plan.pop("request_focus", None))
        if getattr(self.learner, "_live_classroom", False):
            from services.understanding import assess
            from services.classroom_ocr import current_image
            # The text planner cannot decide that a fact is missing from an
            # attachment it never received. Let the visual teacher inspect it.
            if current_image.get() and self.intent == "clarify":
                self._select_intent("explain")
            from services.evidence_review import focus_for
            self.learner._review_focus = focus_for(self.student_input, plan.pop("evidence_focus", None))
            decision, finding = assess(
                self.paeg.model, self.student_input, self.intent, plan.pop("observation", None),
                () if self.ignore_history else self.history,
                () if self.ignore_history else learner_memory.study_notes(self.learner), s.subject,
                "" if self.ignore_history else getattr(self.learner, "_prior_intent", ""))
            from services import cognition, outcome_policy
            route = getattr(self.learner, "_topic_route", "fresh")
            notes = () if self.ignore_history else learner_memory.study_notes(self.learner)
            decision, state = cognition.adapt(
                self.student_input, self.intent, decision, finding,
                () if self.ignore_history else self.history, notes, route)
            metadata = getattr(self.learner, "_note_meta", ())
            # Deny credit on missing, filtered or misaligned evidence. A new
            # lesson must have its own authenticated identifier.
            aligned = (notes and list(notes) == getattr(self.learner, "_study_notes", None)
                       and isinstance(metadata, (list, tuple)) and len(metadata) == len(notes))
            self.learner._cognition = state
            self.learner._outcome_review = outcome_policy.review(
                state, metadata if aligned and not current_image.get() else (),
                lesson=getattr(self.learner, "_study_lesson", ""), route=route,
                now=getattr(self.learner, "_study_now", 0))
            if current_image.get() and decision.move == "clarify":
                from services.formative import Decision
                decision = Decision()
            # A request for an old fact can accompany a new attempt. Keep
            # the evidence but do not replace either request with a probe.
            if (self.attention.recall or len(self.attention.resources) > 1) and decision.move in (
                    "probe", "bridge", "release"):
                from services.formative import Decision
                decision = Decision(decision.signal, "normal", decision.previous)
            self.learner._finding = finding
            self.learner._decision = decision
            if decision.move != "normal":
                self.intent = {"wait":"pause", "clarify":"clarify"}.get(decision.move, "feedback")
                self.intent_source = "scene_rule"
                if self.prompt_context:
                    self.prompt_context.intent = self.intent
                    self.prompt_context.intent_source = self.intent_source
        steps = [dict(step) for step in plan["steps"]]
        if not self.free_form and not resume and SCENARIOS[self.intent].single_step:
            steps = steps[:1]
        for i, step in enumerate(steps, 1):
            step.setdefault("step_id", i)
            if self.subtopic and not step.get("is_remediation"):
                step["subtopic"] = self.subtopic
        return {**plan, "steps": steps, "learning_intent":self.intent, "intent_source":self.intent_source}

    def prepare(self):
        """Personalization is computed once per turn. Deployment policy is read per turn."""
        if self.individuality is not None:
            return self.individuality
        s = self.session
        def model():
            return self.modeler.run(
                model=self.paeg.model, learner=self.learner,
                history=self.history + [{"role": "user", "content": self.student_input}], subject=s.subject)
        self.individuality = {} if self.ignore_history else self._optional("individuality", model, {}) or {}
        def guidance():
            from services.course_policy import guidance
            return guidance(s.subject, self.topic, getattr(self.learner, "grade_level", "high_school"))
        self.guide = self._optional("guidance", guidance, "") or ""
        self.memory = self._optional("learner_memory", lambda: prompt_layers.memory_for(
            self.learner, s.subject, self.topic), prompt_layers.Memory())
        return self.individuality

    def _context(self):
        """Lazily resolve once for the real provider. Update feedback after each step."""
        if self.prompt_context is None:
            ind = self.prepare()
            self.prompt_context = prompt_layers.Context(
                student=self.student_input, topic=self.topic, guide=self.guide, memory=self.memory,
                profile=ind.get("profile_prompt", ""), history=tuple(self.history),
                intent=self.intent, intent_source=self.intent_source, attention=self.attention)
        if self.session.evaluations:
            self.prompt_context.feedback = self.session.evaluations[-1].get("reply_feedback")
        return self.prompt_context

    def _presenter(self, prompt=None, *, step=None, previous=None, cached=None, retry=False):
        if not self.intent:  # Free-form workflows can intentionally omit planning.
            self._select_intent()
        s = self.session
        ind = self.prepare()
        concept = prompt or s.concept
        if step is None:
            if s.plan and len(s.history) < len(s.plan["steps"]):
                step = s.plan["steps"][len(s.history)]
            elif self.free_form:
                step = {"topic": concept, "step_id": len(s.history) + 1, "type": "present"}
            else:
                raise StageError("教学步骤超出计划")
        self.step = step
        control = ind.get("control") or {}
        trace = (cached or {}).get("prompt_trace") or {}
        if cached and not (SCENARIOS[self.intent].single_step
                           or self.guide or self.style or self.note or retry or self.private_context
                           or "study_notes" in trace.get("sources", ())
                           or "current_request" in trace.get("layers", ())
                           or self.memory.personalized
                           or self.memory.evidence and cached.get("prompt_trace")
                           or self.session.evaluations and self.session.evaluations[-1].get("reply_feedback")):
            result = dict(cached)
        else:
            if hasattr(self.paeg.presenter, "set_pending_overrides"):
                self.paeg.presenter.set_pending_overrides(
                    style_override=self.style, reinforce_note=self.note,
                    individuality_control=control or None, individuality_profile_prompt=ind.get("profile_prompt", ""))
            token = active_guidance.set(self.guide)
            utterance = active_student_input.set(self.student_input)
            try:
                values = dict(step=step, learner=self.learner,
                              previous=list(s.history if previous is None else previous),
                              tone_info=self.tone, concept=concept, subject=s.subject)
                result = _invoke(self.paeg.presenter.run, values, tuple(values))
            finally:
                active_student_input.reset(utterance)
                active_guidance.reset(token)
        presentation = dict(_validate("presenter", result))
        presentation.setdefault("step_id", step.get("step_id", len(s.history)+1))
        presentation["_injections"] = {
            "individuality_control": bool(control), "style_override": bool(self.style),
            "reinforce_note": bool(self.note),
            "teacher_guidance": bool(self.guide), "verify_gate_retry": retry,
        }
        self._quality(presentation, concept)
        return presentation

    def _quality(self, presentation, concept):
        """学段特征输出守门，对正常讲解、补讲、预生成命中及工作流采用相同规则。"""
        subject = self.session.subject
        generated = presentation.get("llm_generated")
        refiner = getattr(self.paeg, "refiner", None)
        # Do not turn a single diagnostic question into a worked solution through
        # automatic additions after generation. The language gate still runs.
        compact = (getattr(self.learner, "_live_classroom", False)
                   or bool(self.intent and SCENARIOS[self.intent].single_step)
                   or self.requests.get("interaction") == "ask" or self.requests.get("length") == "short"
                   or not self.ignore_history and "length" not in self.requests
                   and learner_memory.INSTRUCTIONS["short"] in self.memory.instruction)
        if generated and refiner and not compact:
            refined = self._optional("refiner", lambda: refiner.refine(
                presentation["content"], context=f"教学：{subject} - {concept}"))
            if isinstance(refined, str) and refined.strip() and refined != presentation["content"]:
                presentation.update(content=refined, refined=True)
        if generated and not compact and os.environ.get("PAEG_GRADE_GATE", "1") != "0":
            from services.grade_quality_gate import (
                check_grade_features, refine_for_grade, check_content_depth, refine_content_depth)
            grade = getattr(self.learner, "grade_level", None) or "high_school"
            def grade_check():
                missing = check_grade_features(presentation["content"], grade)["missing"]
                if missing:
                    extra = refine_for_grade(self.paeg.model, presentation["content"],
                                             grade, missing, subject=subject, concept=concept)
                    if extra:
                        presentation["content"] += extra
                        presentation.update(grade_refined=True, grade_refined_missing=missing)
            self._optional("grade", grade_check)
            def depth_check():
                check = check_content_depth(presentation["content"], grade)
                if not check["passed"] and check["missing"]:
                    extra = refine_content_depth(self.paeg.model, presentation["content"],
                                                 check["missing"], subject=subject, concept=concept)
                    if extra:
                        presentation["content"] += extra
                        presentation.update(depth_refined=True, depth_refined_missing=check["missing"])
            if grade in ("high_school", "undergraduate", "graduate_exam"):
                self._optional("depth", depth_check)
        # The classroom already proofread the generated reply before checking
        # language, protected quotations, sentence limits and balanced formulas.
        # A free-form rewrite here would bypass those checks.
        control = (presentation.get("prompt_trace") or {}).get("language_control") or {}
        if control.get("checked") and (getattr(self.learner, "_live_classroom", False)
                                       or self.intent and SCENARIOS[self.intent].single_step):
            return
        from services.lang_gate import lang_gate_content
        polished = self._optional("language", lambda: lang_gate_content(
            presentation["content"], context=f"teach:{concept[:30]}", apply_l2=False))
        if isinstance(polished, str) and polished.strip():
            presentation["content"] = polished

    def _evaluator(self):
        step = dict(self.step, subject=self.session.subject, lesson_topic=self.topic)
        params = dict(step=step, learner=self.learner, presentation=self.session.history[-1])
        result = _validate("evaluator", _invoke(self.paeg.evaluator.run, params, tuple(params)))
        # This route observes teaching behavior. Only independently graded tasks measure learning.
        return {**result, "evidence_kind": "process_estimate"}

    def _adapter(self):
        params = dict(evaluation=self.session.evaluations[-1], learner=self.learner, step=self.step)
        return _invoke(self.paeg.adapter.run, params, tuple(params))

    def _apply_adjustment(self, adjustment):
        decision = adjustment["decision"]
        action = adjustment.get("action") or {}
        params = action.get("parameters") or {}
        delta = int(params.get("difficulty_delta") or 0)
        self.deltas.append(delta)
        self.session.reflections.append({
            "type": "adaptation", "step_id": self.step.get("step_id"), "decision": decision,
            "details": action.get("details", ""), "difficulty_delta": delta,
        })
        if decision == "switch_style":
            self.style = {"new_style": params.get("new_style", "analogy"),
                          "override_system_line": params.get("override_system_line", ""),
                          "difficulty_delta": delta}
        elif decision == "reinforce":
            self.note = f"请换一个例子或角度解释「{self.step.get('topic', '')}」，让学生自己说出关键关系。"

    def _reflection(self):
        if self.deltas and self.session.diagnosis is not None:
            self.session.diagnosis.update(difficulty_adjustments=list(self.deltas),
                                          difficulty_final_delta=sum(self.deltas))
        result = self.paeg._reflect(self.session)
        return {**result, "evidence_kind": "process_estimate"}

    def feedback(self, index=0, retry=False):
        evaluation = self.advance("evaluator")
        yield TeachingEvent("evaluation", evaluation, index, retry)
        adjustment = self.advance("adapter")
        if not evaluation["ready_to_advance"] or adjustment["decision"] != "continue":
            yield TeachingEvent("adjustment", adjustment, index, retry)
        return adjustment

    def lesson(self, steps, *, prior=(), retry_once=False, cached=()) -> Iterator[TeachingEvent]:
        """Yield a preview before generation. Stopping here never calls later stages."""
        for index, step in enumerate(steps):
            cached_value = cached[index] if cached and index < len(cached) else None
            for attempt in range(2 if retry_once else 1):
                retry = attempt == 1
                yield TeachingEvent("step", step, index, retry)
                result = self.advance("presenter", step=step, previous=[*prior, *self.session.history],
                                      cached=cached_value, retry=retry)
                yield TeachingEvent("presentation", result, index, retry)
                if self.phase == "waiting_for_answer" or result.get("step_type") == "delayed_check":
                    return
                adjustment = yield from self.feedback(index, retry)
                if (SCENARIOS[self.intent].single_step
                        or adjustment["decision"] not in ("switch_style", "reinforce")):
                    break
        yield TeachingEvent("reflection", self.advance("reflection"), len(steps))
