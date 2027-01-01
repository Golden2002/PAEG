"""
PAEG (Pedagogical Agent with Evolving Growth) v0.5
真实 LLM 可接入的教学智能体主类。
"""

import json
import os  # §3.79 v1.2.14 ⭐ 守门开关 PAEG_GRADE_GATE 依赖（此前缺失导致 sync 路径守门静默失败）
from datetime import datetime
from typing import Optional
from dataclasses import dataclass, field

from knowledge_base import KnowledgeBase
from subagents import (
    Diagnostor, Planner, Presenter, Evaluator, Adapter,
    AnswerSolver, AffectionSupportor, SelfUpdateAgent, Individuality,
    ResourceLibrarian,
)
from world_view import select_tone
from self_update import SelfUpdater

# §3.42 W3 ⭐ subagent provider registry（ratchet：subagents.py 类本身不动，只加注册层）
from infra.subagent_registry import get_default_registry


@dataclass
class LearnerProfile:
    """学习者画像。"""
    id: str
    nickname: str
    grade_level: str  # high_school / undergraduate / graduate_exam
    age: int
    cognitive_style: str = "visual"  # visual/auditory/reading/kinesthetic
    subjects_mastery: dict = field(default_factory=dict)
    world_view_blend: dict = field(default_factory=lambda: {1: 0.20, 2: 0.35, 3: 0.35, 4: 0.10})
    privacy_parent_notify: bool = False
    # v0.3+ 兼容字段（考研适配）
    target_exam: Optional[str] = None
    specialty_target: Optional[str] = None
    # v0.10：用户自我描述（"我是怎样的人/目标/擅长与不擅长"），每次对话自动注入
    self_description: str = ""
    # v0.43 ⭐ 注册问卷答案（用户初始画像，固定注入所有对话模式）
    # 结构：{学段, 学习风格, 学习动机, 学习节奏, 学习时段, 希望老师性格,
    #        薄弱学科[], 擅长学科[], 学习目标} —— 每次 LLM 调用都作为固定提示词注入
    questionnaire_answers: dict = field(default_factory=dict)
    # v0.37 ⭐ 危机状态机（Oracle 方案 C）：opt_out 结构化 + 风险历史 + 现实锚点
    # 兼容旧 _crisis_opt_out(bool)：读取时优先 _crisis_state，缺失则迁移旧值
    _crisis_state: Optional[dict] = field(default=None)

    # v0.47 ⭐ 掌握度别名（Oracle 审查）：前端/调用方用 learner.masteries 恒可读，
    # 后端字段名切换（subjects_mastery）不破坏调用方。
    @property
    def masteries(self) -> dict:
        return getattr(self, "subjects_mastery", {}) or {}


@dataclass
class SessionContext:
    """一次教学会话的完整上下文。"""
    learner: LearnerProfile
    concept: str
    subject: str
    history: list = field(default_factory=list)
    plan: Optional[dict] = None
    diagnosis: Optional[dict] = None
    evaluations: list = field(default_factory=list)
    reflections: list = field(default_factory=list)
    teaching_mode: str = "normal"  # v0.26 ⭐ 入口一次识别，全程注入
    started_at: str = field(default_factory=lambda: datetime.now().isoformat())
    session_id: str = field(default_factory=lambda: "ses_" + datetime.now().strftime("%Y%m%d%H%M%S%f"))


class PAEG:
    """PAEG 主类。"""

    def __init__(self, model_api, knowledge_base: KnowledgeBase, enable_self_update=True,
                 verbose: bool = False, enable_refiner: bool = True,
                 agents_config: Optional[dict] = None, use_agents_config: bool = True):
        """PAEG 主类。

        v0.71 §3.32 ⭐ sub agent 模型配置化：
        - agents_config: 合并后配置（load_agents_config() 结果）；None 时若 use_agents_config=True 自动加载
        - use_agents_config: 是否启用 config/agents.json per-subagent 模型分配（默认 True）
        - 各 LLM subagent 按配置创建独立 LLM（provider/model 可不同）；配置缺失/失败回退 model_api
        """
        self.model = model_api
        self.kb = knowledge_base
        # v0.71 §3.32：per-subagent 模型注入（配置驱动；失败静默回退主 model_api）
        self._agents_cfg = None
        if use_agents_config:
            try:
                from config_loader import load_agents_config, create_llm_for
                self._agents_cfg = agents_config if agents_config is not None else load_agents_config()
                self._llm_for = lambda name: create_llm_for(name, self._agents_cfg, fallback=model_api)
            except Exception:
                self._llm_for = lambda name: model_api
        else:
            self._llm_for = lambda name: model_api

        # v0.24 ⭐ 持有全部 10 个 subagent（含 §3.69 lesson_prep）
        # §3.42 W3 ⭐ subagent provider registry：8 个核心 subagent 改用 registry.get()
        # 统一构造（config/agents.json enabled:false → 跳过/None），self_update_agent
        # 仍走 _get_self_update_agent() 懒加载（v0.42 P1 设计——教学路径不创建僵尸实例）。
        # ratchet：subagents.py 中 9 个类完全不动；本块只换获取方式，行为兼容旧测试。
        _registry = get_default_registry()
        # 1. 诊断
        self.diagnostor = _registry.get("diagnostor",
                                        llm=self._llm_for("diagnostor"), kb=knowledge_base)
        # 2. 计划
        self.planner = _registry.get("planner",
                                     llm=self._llm_for("planner"), kb=knowledge_base)
        # 3. 呈现
        self.presenter = _registry.get("presenter",
                                       llm=self._llm_for("presenter"), kb=knowledge_base)
        # 4. 评估（v0.24：区分 presentation_quality 与 learner_state）
        self.evaluator = _registry.get("evaluator",
                                       llm=self._llm_for("evaluator"), kb=knowledge_base)
        # 5. 调整（v0.24：决策携带可执行 override_system_line）
        self.adapter = _registry.get("adapter",
                                     llm=self._llm_for("adapter"), kb=knowledge_base)
        # 6. 答案（找答案模式）
        self.answer_solver = _registry.get("answer_solver", llm=None, kb=knowledge_base)
        # 7. 情绪支持（危机信号时走这条而非教学）
        self.affection_supportor = _registry.get("affection_supportor",
                                                 llm=None, kb=knowledge_base)
        # 8. 自我更新（基于反馈生成结构化建议）
        # v0.42 ⭐ P1 修复：改为懒初始化——此前这里直接构造 SelfUpdateAgent()，
        # 但全项目只有 /api/self-update/from-feedback 端点调用 .run()，教学/闲聊路径
        # 从不触发（僵尸实例，误导读者以为自我更新在教学时被驱动）。现改为 None +
        # _get_self_update_agent() 懒创建，语义清晰且节省构造开销。
        # §3.42 W3：self_update_agent 不进 registry（懒加载语义独特，独立保留）。
        self.self_update_agent = None
        self._self_update_agent_loaded = False
        # 9. 个体化（聚合 16 维画像 + 控制 LLM 教学）
        self.individuality = _registry.get("individuality", llm=None, kb=knowledge_base)
        # 10. 资料检索员（v0.43 ⭐ P0-C 提升：从"按请求构造"升级为全局持有）
        # ResourceLibrarian 构造无状态（仅绑定 model/kb），用户隔离靠 run(learner=...) 参数，
        # 因此全局持有完全安全——真正实现"9+1 全持有"，不再每请求 new 实例。
        self.resource_librarian = _registry.get(
            "resource_librarian",
            llm=self._llm_for("resource_librarian"),
            kb=knowledge_base,
        )
        # 10. 备课生成器（§3.69 第10个 subagent ⭐）—— 教案+讲义+讲稿+PPT+视频脚本+思维导图 8 步产出
        self.lesson_prep = _registry.get("lesson_prep",
                                         llm=self._llm_for("lesson_prep"), kb=knowledge_base)
        self.self_updater = SelfUpdater(knowledge_base) if enable_self_update else None
        # v0.12：语言优化 Agent（薇依语料矫正，去除 AI 痕迹）
        self.refiner = None
        if enable_refiner:
            try:
                from language_refiner import LanguageRefiner
                self.refiner = LanguageRefiner(model_api)
            except Exception as _e:
                print(f"[PAEG] 语言优化 Agent 初始化失败（跳过）: {_e}")
        # v0.15：自我更新模块（Reflexion 微反思 + ExpeL 周度洞察）
        self.evolver = None
        try:
            from self_evolve import SelfEvolver
            self.evolver = SelfEvolver(model_api)
        except Exception as _e:
            print(f"[PAEG] 自我更新模块初始化失败（跳过）: {_e}")
        self.verbose = verbose

        # §3.38 A2 ⭐ H-4：构造完成后发射 subagent/descriptor（每个 subagent 一个）
        try:
            for _name, _agent in [
                ("diagnostor", getattr(self, "diagnostor", None)),
                ("planner", getattr(self, "planner", None)),
                ("presenter", getattr(self, "presenter", None)),
                ("evaluator", getattr(self, "evaluator", None)),
                ("adapter", getattr(self, "adapter", None)),
                ("answer_solver", getattr(self, "answer_solver", None)),
                ("affection_supportor", getattr(self, "affection_supportor", None)),
                ("individuality", getattr(self, "individuality", None)),
                ("resource_librarian", getattr(self, "resource_librarian", None)),
            ]:
                if _agent is not None:
                    self._emit("subagent/descriptor",
                               name=_name,
                               model=getattr(getattr(self, "_llm_for", lambda n: self.model)(_name), "model", None) or "",
                               kb_ref="knowledge_base",
                               descriptor_path=f"subagents.{_name}")
        except Exception:
            pass

    def _log(self, msg: str):
        if self.verbose:
            print(msg)

    # §3.38 A2 ⭐ H-4 subagent 生命周期事件（v1.1.4，借鉴 deepseek-harness tool-workflow）
    # 事件发射统一走 observability.emit_event_typed（类型校验 + JSONL 落盘），失败静默不阻塞教学。
    @staticmethod
    def _emit(event_type: str, **payload):
        try:
            from observability import emit_event_typed
            emit_event_typed(event_type, **payload)
        except Exception:
            pass

    def _subagent_run(self, name: str, fn, run_id: str, **kwargs):
        """包一层 subagent 调用：run-start → agent-start → run → agent-end → run-end。

        §3.42 W7 ⭐（v1.1.5）：补齐 run-start/run-end——run 粒度比 agent 细，
        与 agent-start/end 用 workflow_id 配对（四事件完备）。
        """
        import time as _t
        _t0 = _t.time()
        self._emit("tool-workflow/run-start",
                   agent=name, workflow_id=run_id,
                   learner_id=str(getattr(kwargs.get("learner"), "id", "anon")),
                   subject=kwargs.get("subject", ""), ts=_t.time())
        self._emit("tool-workflow/agent-start",
                   agent=name, run_id=run_id, workflow_id=run_id,
                   learner_id=str(getattr(kwargs.get("learner"), "id", "anon")),
                   subject=kwargs.get("subject", ""), ts=_t.time())
        reason = "failed"
        try:
            _res = fn(**kwargs)
            reason = "completed"
            return _res
        finally:
            _dur = round((_t.time() - _t0) * 1000, 1)
            self._emit("tool-workflow/agent-end",
                       agent=name, run_id=run_id, workflow_id=run_id,
                       duration_ms=_dur, stop_reason=reason)
            self._emit("tool-workflow/run-end",
                       agent=name, workflow_id=run_id,
                       duration_ms=_dur, stop_reason=reason)

    def _get_self_update_agent(self):
        """v0.42 ⭐ P1 修复：懒创建 SelfUpdateAgent（替代僵尸实例）。

        首次调用时构造，幂等（_self_update_agent_loaded 守卫）。
        由 /api/self-update/from-feedback 端点驱动（server.py）。
        """
        if not self._self_update_agent_loaded:
            try:
                from subagents import SelfUpdateAgent
                self.self_update_agent = SelfUpdateAgent()
            except Exception as _e:
                print(f"[PAEG][paeg.py] SelfUpdateAgent 懒创建失败: {_e}")
                self.self_update_agent = None
            self._self_update_agent_loaded = True
        return self.self_update_agent

    from services.turn_runtime import isolated

    @isolated
    def teach(self, learner: LearnerProfile, question: str, subject: str,
              subtopic: str = "") -> dict:
        """
        完整教学流程：诊断 -> 计划 -> 呈现（多步） -> 评估 -> 调整 -> 反思 -> 自我更新。
        返回 {"session": ..., "summary": ..., "worldview_used": ..., "tone_ratio": ...}

        subtopic（v0.26）：二级学科/子主题，注入每个 plan step，Presenter 据此锚定讲解。

        v0.24 ⭐：在 teach 起点注入 Individuality（在 system 上叠加个体化指令），
        AffectionSupportor 仅在危机信号或纯情绪表达时短路到情绪支持而非教学。

        PTC-5 ⭐（§3.46.2）：主循环可替换——通过 services.teach_strategy 注册的
        策略类执行（默认 DefaultTeachStrategy 委托本方法原逻辑，行为字节级不变）。
        """
        # PTC-5 ⭐ 策略分派：注册了自定义策略则走策略，否则默认（本方法原逻辑）
        try:
            from services.teach_strategy import get_strategy
            _strategy_cls = get_strategy(getattr(learner, "_teach_strategy", None))
            if _strategy_cls.__name__ != "DefaultTeachStrategy":
                _strat = _strategy_cls(paeg=self)
                _strat_run = getattr(_strat, "run", None)
                if _strat_run is not None:
                    return _strat_run(self, learner, question, subject, subtopic=subtopic)
        except Exception as _strat_e:
            self._log(f"   (策略分派跳过: {_strat_e})")

        # v0.24 ★ AffectionSupportor 检查钩子：危机信号或纯情绪输入时
        # 走情绪支持（teacher.not_teaching），不再走诊断/计划/呈现。
        try:
            crisis, emotion_only = self._affection_gate_check(learner, question)
            if crisis or emotion_only:
                self._log(f"\n[0/6] 情绪支持钩子触发（crisis={crisis}, emotion_only={emotion_only}）")
                # v0.26 P0 修复（Oracle 审查发现）：此前 history=[] 硬编码——危机支持 LLM
                # 看不见学生前几轮倾诉，严重违反"注意力是连贯性命脉"。传 learner 最近对话。
                _aff_hist = []
                try:
                    _aff_hist = (getattr(learner, "recent_history", None) or [])[-10:]
                except Exception:
                    _aff_hist = []
                affection_reply = self.affection_supportor.run(
                    self.model, question, learner=learner, history=_aff_hist
                )
                return {
                    "session": None,
                    "summary": {
                        "concept": question, "subject": subject,
                        "learner": learner.nickname,
                        "avg_score": 0.0, "steps_completed": 0,
                        "duration_min": 0,
                        "worldview_used": "warm_caring",
                        "tone_ratio": {1: 0.20, 2: 0.35, 3: 0.35, 4: 0.10},
                        "mode": "affection_bypass",
                    },
                    "worldview_used": "warm_caring",
                    "tone_ratio": {1: 0.20, 2: 0.35, 3: 0.35, 4: 0.10},
                    "affection_reply": affection_reply,
                }
        except Exception as _e:
            self._log(f"   (情绪支持钩子跳过: {_e})")

        session = SessionContext(
            learner=learner,
            concept=question,
            subject=subject
        )

        from services.teaching_kernel import TeachingKernel
        kernel = TeachingKernel(self, session, history=getattr(learner, "recent_history", []),
                                subtopic=subtopic)
        tone_info = kernel.tone

        def _tr(kind, **fields):
            try:
                from observability import transcript_append
                transcript_append(session.session_id, kind, **fields)
            except Exception as exc:
                self._log(f"课堂记录写入失败 {type(exc).__name__}")

        _tr("user_input", text=question[:500], subject=subject)
        diagnosis = kernel.advance("diagnostor")
        _tr("diagnosis", ready_to_teach=diagnosis.get("ready_to_teach", True))
        plan = kernel.advance("planner")
        _tr("plan", steps=len(plan["steps"]), strategy=plan.get("strategy", ""))
        kernel.load_corpus()
        kernel.prepare()
        for event in kernel.lesson(plan["steps"], retry_once=True):
            value = event.value
            if event.kind == "presentation":
                step = plan["steps"][event.index]
                fields = dict(step_id=step["step_id"], step_type=step.get("type", ""),
                              topic=step["topic"][:80], content=value["content"][:300],
                              llm_generated=value.get("llm_generated", False))
                _tr("presentation", **fields)
                if value.get("grade_refined"):
                    _tr("grade_refine", grade=learner.grade_level, missing=value["grade_refined_missing"])
                try:
                    from services.presentation_quality import signal_presentation
                    signal = signal_presentation(value["content"], step_type=fields["step_type"], subject=subject)
                    _tr("quality_signal", step_id=fields["step_id"], **{key: signal[key] for key in
                        ("length_ok", "has_examples", "has_structure", "score", "chars")})
                except Exception as exc:
                    self._log(f"讲解质量信号写入失败 {type(exc).__name__}")
            elif event.kind == "evaluation":
                _tr("retry" if event.retry else "evaluation", step_id=plan["steps"][event.index]["step_id"],
                    score=value["score"], ready_to_advance=value["ready_to_advance"])

        summary = self._summarize(session)
        # 6.5 v0.13：Actor-Critic 自我认知反思（薇依对齐 + 语言 + 教学）
        try:
            self_reflection = self._self_reflect(session)
            session.reflections.append(self_reflection)
            if not all([self_reflection.get("weil_alignment"),
                        self_reflection.get("language_quality"),
                        self_reflection.get("teaching_effectiveness")]):
                self._log(f"   ⚠️ 自检发现改进点：{self_reflection.get('improvements')}")
        except Exception as _e:
            self._log(f"   (自我反思跳过: {_e})")

        # 7. 自我更新（如果启用）
        if self.self_updater:
            self.self_updater.incremental_update(session)
            self._log(f"   OK 自我更新完成")

        # 7.2 v0.22.2：提示词自进化（evolve_prompt 接入——教学失败时提炼提示词改进）
        try:
            _avg = summary["avg_score"]
            _improvements = ""
            if session.reflections:
                _improvements = str(session.reflections[-1].get("improvements") or "")
            if self.self_updater and (_avg < 0.7 or _improvements):
                from self_evolution import SelfEvolution
                if not getattr(self, "_prompt_evolver", None):
                    self._prompt_evolver = SelfEvolution(llm=self.model)
                _note = f"教学平均分 {_avg:.2f}；改进点：{_improvements[:200]}" \
                    if _improvements else f"教学平均分 {_avg:.2f}，低于 0.7"
                _ev = self._prompt_evolver.evolve_prompt(subject, _note, strategic=(float(_avg or 0.5) < 0.5))
                if _ev.get("submitted"):
                    self._log("教学建议已进入教师审核队列。")
        except Exception as _e:
            self._log(f"   (提示词自进化跳过: {_e})")

        # 7.5 v0.15：自我进化（Reflexion 微反思——EMA 下降时诊断原因）
        if self.self_updater and self.evolver:
            try:
                ema_delta = 0.0
                if session.evaluations:
                    avg = sum(e['score'] for e in session.evaluations) / len(session.evaluations)
                    ema_delta = avg - 0.7  # 相对达标线
                dialogue_summary = "；".join(
                    p.get("content", "")[:100] for p in session.history[:2]
                )
                entry = self.evolver.on_session_end(
                    student_id=learner.id,
                    dialogue_summary=dialogue_summary or question,
                    ema_delta=ema_delta,
                    subject=subject,
                )
                if entry:
                    self._log(f"   🔄 自我进化：记录反思（EMA Δ={ema_delta:.2f}）")
            except Exception as _e:
                self._log(f"   (自我进化跳过: {_e})")

        _tr("summary", avg_score=summary["avg_score"], steps_completed=summary["steps_completed"],
            duration_min=summary["duration_min"])

        # v0.42 ⭐ P0 修复：教学路径持久化个体化画像——此前 /api/teach（sync）只跑
        # Individuality.run()（写内存 _individuality_trait），从未调 persist()，
        # 注册用户的 profile.json 不会写入本轮 LLM 建模结果，前端 /api/profile 看不到。
        # 对齐 /api/chat 行为（u<digits> 才落盘，匿名自动跳过）。
        try:
            if kernel.modeler is not None:
                kernel.modeler.persist(learner, getattr(learner, "id", "") or "")
        except Exception as _pe:
            print(f"[PAEG][paeg.py] teach 个体化持久化异常忽略: {_pe}")
            pass

        return {
            "session": session,
            "summary": summary,
            "teaching_stages": kernel.events,
            "worldview_used": tone_info["tone"],
            "tone_ratio": tone_info["ratio"],
        }

    def _affection_gate_check(self, learner, question: str) -> tuple:
        """v0.24 ⭐ 情绪支持钩子：危机信号或纯情绪表达时，让 teach() 短路到情绪支持。

        返回 (crisis, emotion_only)：
          - crisis=True：触发了 SafetyChecker（如自伤/自杀信号）→ 必走情绪支持
          - emotion_only=True：问题看起来是纯情绪表达（无学科问题）→ 走情绪支持
        两者皆 False：按正常教学流程。
        """
        crisis = False
        emotion_only = False
        # 1. 危机信号（SafetyChecker）
        try:
            from safety import _default_checker
            _sr = _default_checker.check_input(question, learner)
            if getattr(_sr, "blocked", False) and "self_harm" in (
                    getattr(_sr, "categories", None) or []):
                crisis = True
        except Exception as _e:
            print(f"[PAEG][paeg.py] _affection_gate_check 异常忽略: {_e}")
            pass
            pass
        # 2. 纯情绪表达：无学科关键词 + 强情绪词命中
        if not crisis:
            try:
                q = (question or "").strip()
                if q:
                    # 学科关键词（学科名 + 学科专属词）
                    subject_kw = (
                        "怎么", "如何", "为什么", "解释", "证明", "求导", "计算", "推导",
                        "求解", "分析", "辨析", "理解", "公式", "定理", "定律",
                        "熵", "极限", "导数", "积分", "矩阵", "向量", "概率",
                        "函数", "方程", "Newton", "Einstein",
                    )
                    has_subject = any(k in q for k in subject_kw)
                    # 情绪关键词（强信号）v0.46 ⭐ 扩充：覆盖单字/双字短情绪词
                    # （用户实测"难过"两字未命中→被路由到教学——根因修复）
                    emo_kw = (
                        "好累", "撑不住", "想哭", "崩溃", "不想活了", "想死",
                        "好难过", "难过", "伤心", "悲伤", "委屈", "失落",
                        "烦死了", "焦虑", "抑郁", "孤单", "孤独", "空虚",
                        "压力", "好烦", "心情", "难受", "想放弃", "沮丧",
                        "迷茫", "绝望", "无助", "压抑", "郁闷", "心累",
                        "低落", "烦躁", "痛苦", "累了", "怕", "怕了",
                    )
                    emo_hit = sum(1 for k in emo_kw if k in q)
                    if (not has_subject) and emo_hit >= 1 and len(q) <= 60:
                        emotion_only = True
            except Exception as _e:
                print(f"[PAEG][paeg.py] _affection_gate_check 异常忽略: {_e}")
                pass
                pass
        # 3. learner 上的危机标志
        if not crisis:
            try:
                if getattr(learner, "_crisis_flag", False):
                    crisis = True
            except Exception as _e:
                print(f"[PAEG][paeg.py] _affection_gate_check 异常忽略: {_e}")
                pass
                pass
        return (crisis, emotion_only)

    def _reflect(self, session: SessionContext) -> dict:
        """每会话反思（空评估防除零）。"""
        if session.evaluations:
            avg_score = sum(e['score'] for e in session.evaluations) / len(session.evaluations)
        else:
            avg_score = 0.0
        return {
            "timestamp": datetime.now().isoformat(),
            "learner_id": session.learner.id,
            "concept": session.concept,
            "avg_score": avg_score,
            "success": avg_score >= 0.7,
            "evidence_kind": "process_estimate",
            "notes": f"本轮教学过程估计为 {avg_score:.2f}。学生能否独立解答，还需通过作答验证。"
        }

    def _self_reflect(self, session: SessionContext) -> dict:
        """v0.13：Actor-Critic 自我认知反思。

        教学完成后，自检三个方面（Critic 角色）：
        1. 薇依价值对齐：是否尊重学生、不评判、以注意力相待
        2. 语言质量：是否有 AI 味（套话/三段清单/破折号滥用）
        3. 教学有效性：是否真正引导学生思考而非灌输
        """
        check = {
            "weil_alignment": True,
            "language_quality": True,
            "teaching_effectiveness": True,
            "issues": [],
            "improvements": [],
        }

        # 语言质量检查（用 AI 味检测器）
        try:
            from ai_taste_detector import detect_ai_taste
            for p in session.history:
                content = p.get("content", "")
                if content:
                    s = detect_ai_taste(content)
                    if s.ai_likelihood >= 0.4:
                        check["language_quality"] = False
                        check["issues"].append(f"第{len(check['issues'])+1}步有 AI 味（概率{s.ai_likelihood:.2f}）")
                        check["improvements"].append("下次生成后应加强薇依式改写")
                        break
        except Exception as _e:
            print(f"[PAEG][paeg.py] _self_reflect 异常忽略: {_e}")
            pass
            pass

        # 薇依价值对齐（规则检查：是否有廉价鼓励/评判性语言）
        cheap_praise = ("你真棒", "加油", "你一定可以", "太聪明了")
        judging = ("你错了", "这都不会", "你怎么这么")
        all_content = " ".join(p.get("content", "") for p in session.history)
        for cp in cheap_praise:
            if cp in all_content:
                check["weil_alignment"] = False
                check["issues"].append(f"出现廉价鼓励 '{cp}'（薇依反对：它不是注意力的替代品）")
                check["improvements"].append("用具体的确认代替鼓励，如'你说的这个方向对'")
                break
        for jd in judging:
            if jd in all_content:
                check["weil_alignment"] = False
                check["issues"].append(f"出现评判性语言 '{jd}'（薇依：不评判学生，只看眼前的事）")
                check["improvements"].append("改为引导：'我们一起看看这一步'")
                break

        # 教学有效性（评估分数）
        if session.evaluations:
            avg = sum(e["score"] for e in session.evaluations) / len(session.evaluations)
            if avg < 0.6:
                check["teaching_effectiveness"] = False
                check["issues"].append(f"教学平均分偏低（{avg:.2f}）")
                check["improvements"].append("下次用更小的台阶、更多引导性问题")

        return {
            "timestamp": datetime.now().isoformat(),
            "learner_id": session.learner.id,
            "concept": session.concept,
            "type": "self_reflect",
            **check,
        }

    def _summarize(self, session: SessionContext) -> dict:
        """会话总结。"""
        if session.evaluations:
            avg = sum(e['score'] for e in session.evaluations) / len(session.evaluations)
        else:
            avg = 0.0
        from world_view import select_tone
        tone_info = select_tone(session.subject)
        return {
            "concept": session.concept,
            "subject": session.subject,
            "learner": session.learner.nickname,
            "avg_score": avg,
            "evidence_kind": "process_estimate",
            "steps_completed": len(session.history),
            "duration_min": len(session.history) * 2,  # 估算
            "worldview_used": tone_info["tone"],
            "tone_ratio": tone_info["ratio"],
        }


# 使用示例（离线 mock）
if __name__ == "__main__":
    from llm_api import MockModelAPI

    model = MockModelAPI("[模拟回复]")
    kb = KnowledgeBase()
    paeg = PAEG(model, kb)

    learner = LearnerProfile(
        id="001",
        nickname="小李",
        grade_level="high_school",
        age=17
    )

    result = paeg.teach(learner, "什么是熵？", "physics")
    print(f"\n总结：{result['summary']}")