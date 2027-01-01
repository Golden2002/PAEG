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
            # 从 plan step 读取教学策略
            strategy_hint = step.get("strategy_hint") or step.get("strategy")
            bloom = step.get("bloom", "understand")
            if strategy_hint:
                # 由 presenter_hint + 步骤类型 + Bloom 层级构造教学指引
                teaching_line = (
                    f"\n## 本节教学策略（必须遵守）\n{strategy_hint}\n"
                    f"本步骤认知层级：{bloom}（如果是 question/guide 类型，请以提问引导为主，不要直接给完整答案）。"
                )
            else:
                teaching_line = f"\n## 本节认知层级：{bloom}\n"
            # §3.79 Round 10 ⭐ 意图约束注入（detour 绕出 / revisit 绕回）：LLM 必须知道
            # 学生处于哪种会话路径，才能正确回应（不把"绕出去"当主题切换、不把
            # "绕回来"当新概念重头讲）。用后即清（单轮消费）。
            try:
                _detour_note = getattr(learner, "_detour_note", "") or ""
                _revisit_note = getattr(learner, "_revisit_note", "") or ""
                if _detour_note:
                    teaching_line = teaching_line + f"\n## 会话路径（detour 绕出）\n{_detour_note}\n"
                    setattr(learner, "_detour_note", "")
                if _revisit_note:
                    teaching_line = teaching_line + f"\n## 会话路径（revisit 绕回）\n{_revisit_note}\n"
                    setattr(learner, "_revisit_note", "")
            except Exception:
                pass
            # §3.79 ⭐ 概念图谱接线（孤儿 concept_graph → 教学）：前驱/后继概念指令注入
            # （与 prereq_graph 的 KB 提取互补：本处用内置种子图谱，零依赖兜底）
            try:
                from services.concept_graph import ConceptGraph
                _cg = ConceptGraph()
                _prereqs = _cg.prerequisites(concept) or []
                _succs = _cg.successors(concept) or []
                if _prereqs or _succs:
                    _graph_line = "\n## 概念定位（知识图谱）\n"
                    if _prereqs:
                        _graph_line += (f"- 前置知识：{'、'.join(_prereqs[:4])}"
                                        "（若学生明显陌生，先用一两句补基础再进入正题）\n")
                    if _succs:
                        _graph_line += f"- 掌握后可继续学习：{'、'.join(_succs[:4])}\n"
                    teaching_line = teaching_line + _graph_line
            except Exception:
                pass
            # §3.107 ⭐ 对话历史拼接（从 previous 生成前情提要）
            _hist_for_presenter = ""
            try:
                if previous:
                    _prev_parts = []
                    for _pv in previous[-3:]:  # 最近 3 轮
                        _c = _pv.get("concept") or _pv.get("content") or "" if isinstance(_pv, dict) else str(_pv)[:60]
                        if isinstance(_pv, dict):
                            _c = _pv.get("concept") or _pv.get("subtopic") or ""
                        if _c:
                            _prev_parts.append(str(_c)[:80])
                    if _prev_parts:
                        _hist_for_presenter = "；".join(_prev_parts[:3])
            except Exception:
                _hist_for_presenter = ""
            system = shared.build_presenter_system(
                subject=subject or "default",
                tone=tone,
                learner=learner,
                kb_node=kb_node,
                strategy_line=teaching_line,
                user_model=getattr(learner, "_user_model", None),
                subtopic=step.get("subtopic", "") or "",
                constraint_flags=getattr(learner, "_constraint_flags", ()) or (),  # v0.43 ⭐ 3参数分层放开
                history=_hist_for_presenter,  # §3.107 ⭐ 对话历史全拼接
            )
            # §3.92 ⭐ 动态约束告知块（Oracle 方案）：告知 LLM 约束层清单 + 当前层状态
            # ——LLM 知悉有哪些层/每层内容/当前放开状态，自主理解用户意图后由上游 subagent 切层
            try:
                from constraint_engine import constraint_layer_scope, constraint_layer_set
                try:
                    _scope_txt = constraint_layer_scope() or ""
                except Exception:
                    _scope_txt = ""
                # 当前层：从 constraint_flags 推导（无 flags → 默认层 7 全放开）
                _flags = getattr(learner, "_constraint_flags", ()) or ()
                _cur_layer = 7  # §3.92 默认全放开（增强输出）
                if _flags:
                    try:
                        # §3.92 统一从 config 读 mask→layer（prompts._MASK_TO_LAYER 可能旧值）
                        from constraint_engine import _get_config_from_file
                        _cfg_d = _get_config_from_file() or {}
                        _mask_map = {int(k, 2): int(v) for k, v in _cfg_d.get("mask_to_layer", {}).items()}
                        _mask = 0
                        for _f in _flags:
                            _fstr = str(_f).lower()
                            if "brief" in _fstr or "concise" in _fstr:
                                _mask |= 0b001
                            elif "warm" in _fstr or "tender" in _fstr:
                                _mask |= 0b010
                            elif "direct" in _fstr or "directness" in _fstr:
                                _mask |= 0b100
                        _cur_layer = _mask_map.get(_mask, 7)
                    except Exception:
                        _cur_layer = 7
                try:
                    _cur_txt = constraint_layer_set(layer=_cur_layer, reason="当前默认")
                except Exception:
                    _cur_txt = ""
                _notice = (
                    "## ⚡ 约束系统告知（§3.92 ⭐）\n"
                    "你处于 PAEG 动态约束系统。约束层清单：\n"
                    f"{_scope_txt}\n\n"
                    f"## 当前默认约束状态（L{_cur_layer}）\n{_cur_txt}\n\n"
                    "## 你可以做什么\n"
                    "- 根据用户表达（'详细讲'/'简单讲'/'打个比方'/'讲快点'/'别太学术'等）理解其真实意图；\n"
                    "- 需要调整讲解深度/详略/比喻/温度时，由上游 Planner/Adapter 切换约束层；\n"
                    "- 放开层会自动注入对应骨架（如 L≥5 注入 D 层教学法骨架完整版）；\n"
                    "- L0 保底规则永不放开（语言规范/公式/反AI腔/安全）。\n"
                    "─────────────────────\n\n"
                )
                if _notice and system:
                    system = _notice + system
            except Exception:
                pass
            # §3.57 ⭐ 教学追问指令注入（Oracle 方案）：teach_stream 判定追问后
            # 把 action 指令存 learner._follow_instruction，此处注入 system prompt
            # §3.62 ⭐ 强化：指令放 system 最开头（最高优先级，避免被其他指令淹没——
            # 曾导致 give_example 被理解成'换方式'而非'给例子'）
            try:
                _follow_inst = getattr(learner, "_follow_instruction", "")
                if _follow_inst:
                    system = _follow_inst + "\n\n" + system
                    # 单轮消费，避免污染后续教学
                    setattr(learner, "_follow_instruction", "")
            except Exception:
                pass
            # §3.12 ⭐ 知识依赖图注入（v1.1.5）：leads_to 此前零消费——补"学前需掌握X/掌握后能学Y"路径指引
            try:
                from services.prereq_graph import inject_graph_into_system
                system = inject_graph_into_system(system, self.kb, concept=concept, subject=subject or "")
            except Exception:
                pass
            # §3.43 P0 ⭐ 学段学科 profile 注入（v1.1.5）：深度阶梯 + 收尾模板 + 考研风格
            try:
                from services.grade_subject_profiles import inject_grade_profiles
                _g = str(getattr(learner, "grade_level", "") or "high_school")
                system = inject_grade_profiles(system, subject=subject or "", grade=_g)
            except Exception:
                pass
            # §3.92 ⭐ 移除 v0.26 easy/normal/deep 类型化硬分支（用户反对类型化意图）：
            #   深度/详略/风格由动态约束层（L0-L7）控制——LLM 从约束告知块知悉各层内容，
            #   根据用户真实表达（可能远超三种）由上游 Planner/Adapter 切层，agent 不再预判。
            #   保留：用户显式表达深度需求时，轻量指引（不强制分类）。
            try:
                _expr = str(concept or "")
                if any(k in _expr for k in ("大概", "简单讲", "通俗", "别太深", "简要")):
                    system = system + (
                        "\n\n## 用户表达倾向：简洁（§3.92 动态约束）\n"
                        "用户想要简洁理解——由约束层控制（收紧 D 教学法深度），"
                        "讲核心机制 + 一句话小结即可，不必走完整骨架。"
                    )
                elif any(k in _expr for k in ("讲透", "详细", "深入", "彻底", "原理")):
                    system = system + (
                        "\n\n## 用户表达倾向：详尽（§3.92 动态约束）\n"
                        "用户想要深入理解——放开 D 教学法深度层，走完整骨架"
                        "（核心前提→基础机制→底层原理→现实权衡→边界条件→延伸引导→小结）。"
                    )
                # 其余情况：不预判，由约束层默认（L7 全放开）支撑充分讲解
            except Exception as _e:
                print(f"[PAEG][subagents.py] 深度指引异常忽略: {_e}")
            # v0.26 ⭐ 用户资料注入（P0 断链修复：教学能看到用户上传资料）
            try:
                _uc = getattr(learner, "_user_corpus", "") or ""
                if _uc:
                    system = system + (
                        "\n\n## 用户上传的资料（v0.26 自动注入，回答时优先参考）\n"
                        + str(_uc)[:600]
                    )
            except Exception as _e:
                print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                pass
                pass
            # v0.68+ ⭐ 能力自知注入（智能化 P0-1）：让 LLM 知道"我有什么能力、何时主动用"
            try:
                system = system + shared._build_capability_manifest()
            except Exception as _e:
                print(f"[PAEG][subagents.py] 能力清单注入异常: {_e}")
                pass
            # v0.68+ ⭐ G5 教学记忆注入（闭环修复）：教学路径也注入工具经验/学科补丁
            # 此前仅 general_chat_stream 注入，Presenter.run 教学时看不到沉淀的经验
            try:
                from teaching_memory import load_teaching_memory
                _tm = load_teaching_memory()
                if _tm:
                    system = system + "\n\n## 教学记忆（自动沉淀，供参考）\n" + str(_tm)[:1500]
            except Exception as _e:
                print(f"[PAEG][subagents.py] 教学记忆注入异常: {_e}")
                pass
            # v0.36.1 ⭐ 网络检索补充材料（teach_stream 知识库无匹配时自动联网，注入让 LLM 参考）
            try:
                _web_ctx = getattr(learner, "_teach_web_ctx", "") or ""
                if _web_ctx:
                    system = system + (
                        "\n\n## 网络检索补充材料（v0.36.1 自动检索，回答时参考外部信息）\n"
                        + str(_web_ctx)[:600]
                    )
            except Exception as _e:
                print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                pass
                pass
            # v0.66 ⭐ 统一资源门面块（KB+facts+用户物料+联网，教学每步注入）
            try:
                _res_block = getattr(learner, "_teach_res_block", "") or ""
                if _res_block:
                    system = system + (
                        "\n\n## 可用资源（v0.66 统一门面：讲解应基于这些事实）\n"
                        + str(_res_block)[:800]
                    )
            except Exception as _e:
                print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                pass
                pass
            # v0.24 ⭐ 把上游注入的真接到 system（让 LLM 真正按上游决策改写）
            if ind_profile:
                system = system + "\n\n## 个体化学生画像（v0.24）\n" + ind_profile
            if ind_control.get("style"):
                system = system + f"\n- 讲解方式：{ind_control['style']}"
            if ind_control.get("depth"):
                system = system + f"\n- 讲解深度：{ind_control['depth']}"
            if ind_control.get("rhythm"):
                system = system + f"\n- 节奏：{ind_control['rhythm']}"
            if ind_control.get("emotion_sensitive") == "是":
                system = system + "\n- 情绪敏感：学生在情绪较脆弱时，教学时更温和、多确认、避免施压。"
            if style_override and style_override.get("override_system_line"):
                # v0.24 ★ 关键：Adapter.switch_style 决策真正改变本次讲解
                system = system + (
                    f"\n\n## v0.24 适配决策注入（来自上一轮 Adapter 反馈，必须遵守）\n"
                    f"{style_override.get('override_system_line')}\n"
                    f"（本轮教学策略被 Adapter 调整为：{style_override.get('new_style', 'analogy')}）"
                )
            if reinforce_note:
                # v0.24 ★ 关键：Adapter.reinforce 决策真正追加补例子
                system = system + (
                    "\n\n## v0.24 适配决策注入（必须遵守）\n"
                    f"{reinforce_note}\n"
                    "请给出一个与之前不同角度的例子，让学生从例子反推概念。"
                )
            # v0.15：生成前文摘要（避免重复）——取前几步内容的核心要点
            prev_summary = ""
            if previous:
                # 取前两步内容的开头（作为"已讲过"的线索）
                prev_parts = []
                for p in previous[-2:]:
                    pc = p.get("content", "") if isinstance(p, dict) else str(p)
                    if pc:
                        # 压缩到 60 字作为要点线索
                        prev_parts.append(pc[:60].replace("\n", " "))
                if prev_parts:
                    prev_summary = "；".join(prev_parts)
            strategy_name = step.get("strategy") or ""
            user = shared.build_presenter_user(
                subject=subject or "default",
                topic=topic,
                step_type=step.get("type", "present"),
                step_id=step.get("step_id", 1),
                total_steps=len(previous) + 2 if previous else 3,
                previous_summary=prev_summary,
                strategy_name=strategy_name,
            )
            # v0.22.1 P1-1：Presenter 暴露工具给 LLM（web_search 等），让讲解可主动调用外部工具补充
            _tools = None
            try:
                from tool_registry import get_tool_defs
                _tools = get_tool_defs()
            except Exception:
                _tools = None
            # v0.36 P0 修复（teach 路径断链）：skill catalog 注入教学 system
            # — chat_stream 走 server._inject_skill_catalog 已修；teach/teach_stream 走 paeg.presenter.run 此前漏注
            # — Presenter.run 是 sync (/api/teach) 与 stream (/api/teach/stream) 共同终点，单点修复两边覆盖
            # — 在所有教学指令（LANGUAGE_STYLE/学科导航/母语迁移/个体化/适配决策）追加完毕后注入，避免覆盖既有策略
            system = shared._inject_skill_catalog(system)
            content = shared._safe_reason_chat(
                self.model, system, user, subject=subject, max_tokens=4000,
                # §3.62 ⭐ 修复 tool_calls 泄漏：教学主输出不传 tools（生成讲解场景，
                # LLM 返回 tool_calls 但 _safe_reason_chat 不执行 → JSON 泄漏）；
                # 工具调用留给 AnswerSolver 等专用 subagent（其 _do_chat 有工具循环）
                learner=learner, llm=self.model,  # v0.26 需求B：LLM 选库+关键词引导
                subagent="presenter",  # v0.51 ⭐ 深度思考（矩阵：A 路径）
            )
            if content:
                return {
                    "content": content,
                    "visual_description": "（LLM 生成，无配图）",
                    "tone_used": tone,
                    "worldview_ratio": wv_ratio,
                    "llm_generated": True,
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
