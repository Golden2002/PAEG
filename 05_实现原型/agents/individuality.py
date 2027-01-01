from __future__ import annotations
from typing import Optional
import subagents as shared


class Individuality:
    """个体化（第 9 个 subagent）：连通上游用户建模信息 → 下游对 LLM 的控制。

    上游输入（建模）：
      - 对话历史（history）：extract_user_facts 提取个人事实
      - 用户自我陈述（learner.self_description）
      - 16 维正交画像（StudentTrait.from_learner，含母语）
    下游输出（对 LLM 的控制）：
      - 回复语言（native_language——英语/法语用户用母语学习）
      - 教学风格（认知通道 cognitive_style 适配）
      - 讲解深度（学段 + 知识掌握度）
      - 节奏适配（学习节奏/时段偏好）
      - 情绪敏感度（情感状态——教学时避免触发焦虑）
    核心：个别地对待每一个学生，尊重个体特征，因材施教。

    v0.23.0 ⭐ 持久化闭环：
    - run() 现在读取 ``learner._individuality_trait`` 已有画像（若有），让
      LLM 增量建模——只输出"新增或变化"的信息，避免每轮覆盖旧画像。
    - 新增 ``apply_modeled_to_learner(learner)``：把建模结果写回 learner
      动态属性，供下次 run() 读取（增量继承）。
    - 新增 ``persist(learner, user_id)``：把 self._llm_modeled 合并进
      learner 持久化画像，再调 ``user_store.save_learner`` 落盘。
    """

    def __init__(self):
        # v0.23.0：实例属性兜底（防止无 run() 调用时 AttributeError）
        self._llm_modeled = {}
        self._existing_modeled = {}

    def run(self, model=None, learner=None, history: list = None,
            subject: str = "general") -> dict:
        """聚合上游建模信息 + 指挥 LLM 补充建模，产出下游 LLM 控制指令。

        v0.23.0 增量建模（升级自 v0.22.3）：
        - 上游：规则提取 16 维画像 + 个人事实；若提供 model，则指挥 LLM 从
          对话历史 + 自我陈述中**增量**提取结构化建模信息——结合已有
          ``learner._individuality_trait`` 已有画像，只输出"新增或变化"，
          避免覆盖旧画像。
        - 下游：产出 profile_prompt + control（语言/风格/深度/节奏/情绪敏感），
          供调用方注入对话 system prompt 指挥 LLM 个性化输出。

        返回：{"profile_prompt": str, "trait": dict, "native_language": str,
               "control": {"language", "style", "depth", "rhythm", "emotion_sensitive"},
               "facts": list, "llm_modeled": bool,
               "existing_modeled": dict（增量前画像，供调试/审计）}
        """
        # v0.23.0：实例属性兜底
        if not hasattr(self, "_llm_modeled") or self._llm_modeled is None:
            self._llm_modeled = {}
        if not hasattr(self, "_existing_modeled") or self._existing_modeled is None:
            self._existing_modeled = {}

        # v0.23.0：读取 learner 上已有的建模结果（增量基础）
        existing = {}
        if learner is not None:
            existing = dict(getattr(learner, "_individuality_trait", {}) or {})
        self._existing_modeled = dict(existing)  # 留底（供 audit/debug）

        llm_modeled = False
        # v0.22.3→v0.23.0：上游 LLM 建模——指挥 LLM 增量提取
        if model is not None:
            try:
                _hist_src = ""
                if history:
                    _hist_src = "\n".join(
                        f"{'学生' if h.get('role')=='user' else '老师'}: {str(h.get('content',''))[:200]}"
                        for h in history[-8:])
                _desc = getattr(learner, "self_description", "") if learner else ""
                if _hist_src or _desc:
                    # v0.23.0：增量指令——只有当已有画像时才告诉 LLM "已有画像"
                    _existing_str = ""
                    _incremental_mode = bool(existing)
                    if existing:
                        # 已有内容简明展示，避免 LLM 把已有信息当新增报
                        _parts = []
                        for k in ("learning_style", "emotional_tendency", "motivation"):
                            if existing.get(k):
                                _parts.append(f"{k}={existing[k]}")
                        for k in ("knowledge_strengths", "knowledge_gaps", "interests"):
                            v = existing.get(k) or []
                            if v:
                                _parts.append(f"{k}={','.join(v[:5])}")
                        if _parts:
                            _existing_str = "\n（学生已有画像：{0} ——请勿重复，只输出本轮新增或变化的信息；无新增则输出空 JSON {{}}）".format(
                                "; ".join(_parts))
                    # v0.35 ⭐ 画像上下文：把掌握度/认知风格/学段/年龄作为 LLM 建模输入（Oracle 方案 B 治本）
                    # —— 之前 LLM 只看到 history + self_description，信息不足时只输出 interests，
                    #    其它 5 类全空；现在把 learner 的系统记录也喂给 LLM，让它能基于事实推断擅长/薄弱/风格。
                    _profile_ctx = ""
                    try:
                        if learner is not None:
                            _sm = getattr(learner, "subjects_mastery", {}) or {}
                            _strong = [s for s, v in _sm.items()
                                       if isinstance(v, dict) and v.get("mastery", 0) >= 0.7]
                            _weak = [s for s, v in _sm.items()
                                     if isinstance(v, dict) and v.get("mastery", 0) < 0.5]
                            _style = getattr(learner, "cognitive_style", "")
                            _g = getattr(learner, "grade_level", "")
                            _ag = getattr(learner, "age", "")
                            _profile_ctx = (
                                f"\n【学生画像】（系统记录，非本轮对话）：\n"
                                f"- 学段：{_g}；年龄：{_ag}\n"
                                f"- 认知风格：{_style or '未知'}\n"
                                f"- 掌握较好的学科：{('、'.join(_strong[:5])) if _strong else '暂无'}\n"
                                f"- 相对薄弱的学科：{('、'.join(_weak[:5])) if _weak else '暂无'}\n"
                            )
                    except Exception:
                        _profile_ctx = ""
                    # v0.43 ⭐ 问卷是建模的权威信息来源：把注册问卷答案喂给 LLM 建模，
                    # 让它基于用户自述的薄弱/擅长/动机/目标做提取，而非仅靠对话推断。
                    try:
                        if learner is not None:
                            _qa = getattr(learner, "questionnaire_answers", None) or {}
                            if _qa:
                                _qa_lines = [f"- {k}：{v}" for k, v in _qa.items()
                                             if v not in (None, "", [], {})]
                                if _qa_lines:
                                    _profile_ctx += (
                                        "\n【用户注册问卷】（用户自述的权威初始画像，"
                                        "建模时必须优先采用，勿与对话推断冲突）：\n"
                                        + "\n".join(_qa_lines) + "\n"
                                    )
                    except Exception:
                        pass
                    _sys = (
                        "你是个体化建模助手。从学生的对话历史、自我陈述与【学生画像】中，"
                        "提取 6 类结构化信息："
                        "1) learning_style（学习方式偏好） 2) knowledge_strengths（已掌握） "
                        "3) knowledge_gaps（薄弱点） 4) emotional_tendency（情绪倾向） "
                        "5) motivation（学习动机） 6) interests（兴趣）\n"
                        "结合【学生画像】中系统记录的掌握度/风格信息推断擅长与薄弱，"
                        "不要只依赖对话历史。\n"
                        + (
                            "结合学生已有画像，只输出本轮新增或变化的信息——"
                            "没有变化就输出空 JSON {}，不要重复已有内容。\n"
                            if _incremental_mode else
                            "请根据本轮对话/自我陈述/学生画像输出完整提取（首次建模）。\n"
                        )
                        + '输出 JSON 格式（必须包含全部 6 类字段，无法判断的字段输出 null 或 []，不要省略）：'
                        + '{"learning_style":"...","knowledge_strengths":[...],'
                        + '"knowledge_gaps":[...],"emotional_tendency":"...",'
                        + '"motivation":"...","interests":[...]}'
                    )
                    _usr = (
                        f"对话历史：\n{_hist_src}\n自我陈述：{_desc}"
                        f"{_profile_ctx}"
                        f"{_existing_str}"
                    )
                    _llm_out = shared._safe_chat(model, _sys, _usr, max_tokens=400)
                    if _llm_out:
                        import json as _json
                        import re as _re
                        _m = _re.search(r"\{.*\}", _llm_out, _re.S)
                        if _m:
                            try:
                                _delta = _json.loads(_m.group(0))
                            except Exception:
                                _delta = None
                            if isinstance(_delta, dict):
                                # v0.23.0：合并增量——已有键若 _delta 给出新值则覆盖；
                                # list 类键做并集（避免重复）；标量键（learning_style
                                # / emotional_tendency / motivation）若 _delta 为空则
                                # 不覆盖已有。
                                merged = dict(existing)  # copy
                                for k, v in _delta.items():
                                    if k in ("knowledge_strengths", "knowledge_gaps",
                                             "interests"):
                                        if isinstance(v, list):
                                            base = list(merged.get(k, []) or [])
                                            for item in v:
                                                if isinstance(item, str):
                                                    key = item.strip().lower()
                                                    if key and key not in {
                                                        str(x).strip().lower() for x in base
                                                        if isinstance(x, str)
                                                    }:
                                                        base.append(item.strip())
                                            merged[k] = base
                                        # v 为 None / 非 list：忽略
                                    elif k in ("learning_style", "emotional_tendency",
                                               "motivation"):
                                        if isinstance(v, str) and v.strip() and \
                                                v.strip().lower() not in ("unknown", ""):
                                            merged[k] = v.strip()
                                # 清理空字符串键
                                merged = {k: v for k, v in merged.items() if v}
                                self._llm_modeled = merged
                                llm_modeled = True
                                # v0.23.0：把建模结果写回 learner（动态属性，
                                # 不破坏 LearnerProfile dataclass）
                                if learner is not None:
                                    try:
                                        object.__setattr__(
                                            learner, "_individuality_trait", merged)
                                    except Exception:
                                        try:
                                            learner.__dict__["_individuality_trait"] = merged
                                        except Exception as _e:
                                            print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                                            pass
                                            pass
            except Exception as _e:
                print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                pass
                pass
        # 规则聚合（原有逻辑）
        trait = {}
        profile_prompt = ""
        native_language = "zh"
        facts = []
        try:
            # 1. 上游：16 维画像（含母语）
            from student_trait import StudentTrait
            if learner is not None:
                t = StudentTrait.from_learner(
                    learner,
                    user_model=getattr(learner, "_user_model", None),
                )
                # v0.23.0：把增量建模结果写入 trait（覆盖默认 unknown 项）
                _modeled_now = getattr(self, "_llm_modeled", {}) or {}
                if _modeled_now:
                    t.update_from_dialogue(_modeled_now)
                # v0.23.0：把已有 facts 写入 trait（personal_facts）
                try:
                    if facts:
                        t.update_from_facts(facts)
                except Exception as _e:
                    print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                    pass
                    pass
                native_language = getattr(t, "native_language", None) or "zh"
                # v0.22.3：直接从 learner 兜底读母语（即使 StudentTrait 未设）
                if native_language == "zh" and learner is not None:
                    _nl2 = getattr(learner, "native_language", None)
                    if _nl2 and _nl2 != "zh":
                        native_language = _nl2 if isinstance(_nl2, str) else "zh"
                trait = t.to_dict() if hasattr(t, "to_dict") else {}
                profile_prompt = t.to_prompt(levels=[1, 2])
                # v0.23.0：把 t 也存到 learner（供下次 run 读取）
                try:
                    object.__setattr__(learner, "_individuality_trait_obj", t)
                except Exception:
                    try:
                        learner.__dict__["_individuality_trait_obj"] = t
                    except Exception as _e:
                        print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                        pass
                        pass
            # 2. 上游：对话历史 → 个人事实
            try:
                from context_bundle import extract_user_facts
                facts = extract_user_facts(history or [])
            except Exception as _e:
                print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                pass
                pass
            if facts:
                facts_str = "\n".join(f"- {f}" for f in facts[:8])
                profile_prompt = profile_prompt + f"\n- 个人事实（记忆锚点）：\n{facts_str}"
            # 3. v0.22.3：LLM 建模结果并入 profile_prompt
            if llm_modeled and hasattr(self, "_llm_modeled"):
                _md = self._llm_modeled
                _add = []
                if _md.get("learning_style"):
                    _add.append(f"- 学习方式（LLM 建模）：{_md['learning_style']}")
                if _md.get("knowledge_gaps"):
                    _add.append(f"- 薄弱点（LLM 建模）：{', '.join(_md['knowledge_gaps'][:3])}")
                if _md.get("emotional_tendency"):
                    _add.append(f"- 情绪倾向（LLM 建模）：{_md['emotional_tendency']}")
                if _md.get("interests"):
                    _add.append(f"- 兴趣（LLM 建模）：{', '.join(_md['interests'][:3])}")
                if _add:
                    profile_prompt = profile_prompt + "\n" + "\n".join(_add)
        except Exception as _e:
            print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
            pass
            pass

        # v0.35 ⭐ 兜底：LLM 信息不足时用画像填充空字段（Oracle 方案 C——不覆盖 LLM 有效判断）
        # —— StudentTrait.to_dict() 输出的是 16 维（cognitive_style / mastery / ...），
        #   但下游 meta-log（server.py:1463-1468）读 trait["learning_style"] /
        #   trait["knowledge_strengths"] / trait["knowledge_gaps"] / trait["interests"] /
        #   trait["emotional_tendency"] / trait["motivation"]；这些键默认不存在。
        # —— 策略：先从 LLM 建模结果（self._llm_modeled）注入；缺则从 learner 画像兜底。
        # —— 不覆盖 LLM 已输出的非空值。
        try:
            _fb_modeled = getattr(self, "_llm_modeled", {}) or {}
            if not isinstance(_fb_modeled, dict):
                _fb_modeled = {}
            if not isinstance(trait, dict):
                trait = {}
            for _k in ("learning_style", "emotional_tendency", "motivation"):
                if not trait.get(_k) and _fb_modeled.get(_k):
                    _v = _fb_modeled[_k]
                    if isinstance(_v, str) and _v.strip():
                        trait[_k] = _v.strip()
            for _k in ("knowledge_strengths", "knowledge_gaps", "interests"):
                _fb_v = _fb_modeled.get(_k)
                if (not trait.get(_k)) and isinstance(_fb_v, list) and _fb_v:
                    _clean = [str(x).strip() for x in _fb_v if isinstance(x, str) and x.strip()]
                    if _clean:
                        trait[_k] = _clean
            # 画像兜底（仅当上述注入仍为空时；不覆盖 LLM 有效判断）
            if learner is not None:
                _sm = getattr(learner, "subjects_mastery", {}) or {}
                _strong_ss = [s for s, v in _sm.items()
                              if isinstance(v, dict) and v.get("mastery", 0) >= 0.7]
                _weak_ss = [s for s, v in _sm.items()
                            if isinstance(v, dict) and v.get("mastery", 0) < 0.5]
                if not trait.get("knowledge_strengths") and _strong_ss:
                    trait["knowledge_strengths"] = [f"{s}掌握较好" for s in _strong_ss[:3]]
                if not trait.get("knowledge_gaps") and _weak_ss:
                    trait["knowledge_gaps"] = [f"{s}需要加强" for s in _weak_ss[:3]]
                if not trait.get("learning_style"):
                    _cs = getattr(learner, "cognitive_style", "")
                    if _cs and _cs != "unknown":
                        trait["learning_style"] = _cs
        except Exception as _e:
            print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
            pass
            pass

        # 4. 下游：对 LLM 的控制指令
        control = {
            "language": native_language,
            "style": self._derive_style(trait),
            "depth": self._derive_depth(trait, subject),
            "rhythm": self._derive_rhythm(trait),
            "emotion_sensitive": self._derive_emotion(trait),
        }
        return {
            "profile_prompt": profile_prompt,
            "trait": trait,
            "native_language": native_language,
            "control": control,
            "facts": facts,
            "llm_modeled": llm_modeled,
            "existing_modeled": self._existing_modeled,
            "mode": "individuality",
        }

    def apply_modeled_to_learner(self, learner) -> bool:
        """v0.23.0 ⭐ 把建模结果写回 learner 动态属性。

        把 ``self._llm_modeled`` 合并进 learner 的：
        - ``learner._individuality_trait``（dict，供下次 run() 增量继承）
        - ``learner._individuality_trait_obj``（StudentTrait 实例，供调试）

        同时把 knowledge_gaps / knowledge_strengths / interests 也同步到
        ``learner.subjects_mastery`` / ``learner.interests``（若这些字段存在），
        让下游（如 context_bundle / expert_guard）也能读到。

        learner 为 None 时返回 False；写回失败返回 False；成功 True。
        """
        if learner is None:
            return False
        if not hasattr(self, "_llm_modeled") or not self._llm_modeled:
            return False
        try:
            modeled = dict(self._llm_modeled)
            # 1) dict 形式——供下次 run() 增量
            try:
                object.__setattr__(learner, "_individuality_trait", modeled)
            except Exception:
                learner.__dict__["_individuality_trait"] = modeled
            # 2) StudentTrait 实例——供 to_prompt
            try:
                from student_trait import StudentTrait
                t = StudentTrait.from_learner(learner)
                t.update_from_dialogue(modeled)
                try:
                    object.__setattr__(learner, "_individuality_trait_obj", t)
                except Exception:
                    learner.__dict__["_individuality_trait_obj"] = t
                # 3) 同步到 LearnerProfile 原生字段（如有）
                # subjects_mastery：knowledge_strengths → evidence_pos；
                # knowledge_gaps → evidence_neg
                if hasattr(learner, "subjects_mastery") and isinstance(
                        getattr(learner, "subjects_mastery", None), dict):
                    sm = dict(learner.subjects_mastery or {})
                    for subj in modeled.get("knowledge_strengths") or []:
                        if not isinstance(subj, str) or not subj.strip():
                            continue
                        m = sm.setdefault(subj, {
                            "level": 0.7, "evidence_pos": [],
                            "evidence_neg": [], "recency": "",
                        })
                        ep = m.get("evidence_pos") or []
                        if "individuality_LLM" not in ep:
                            ep.append("individuality_LLM")
                        m["evidence_pos"] = ep
                    for subj in modeled.get("knowledge_gaps") or []:
                        if not isinstance(subj, str) or not subj.strip():
                            continue
                        m = sm.setdefault(subj, {
                            "level": 0.3, "evidence_pos": [],
                            "evidence_neg": [], "recency": "",
                        })
                        en = m.get("evidence_neg") or []
                        if "individuality_LLM" not in en:
                            en.append("individuality_LLM")
                        m["evidence_neg"] = en
                        m["level"] = min(m.get("level", 0.5), 0.3)
                    learner.subjects_mastery = sm
                # interests：写入 learner.interests（若有；动态属性）
                if modeled.get("interests"):
                    try:
                        cur = list(getattr(learner, "interests", []) or [])
                        seen = {str(x).strip().lower() for x in cur if x}
                        for it in modeled["interests"]:
                            if isinstance(it, str):
                                k = it.strip().lower()
                                if k and k not in seen:
                                    cur.append(it.strip())
                                    seen.add(k)
                        try:
                            object.__setattr__(learner, "interests", cur)
                        except Exception:
                            learner.__dict__["interests"] = cur
                    except Exception as _e:
                        print(f"[PAEG][subagents.py] apply_modeled_to_learner 异常忽略: {_e}")
                        pass
                        pass
            except Exception as _e:
                print(f"[PAEG][subagents.py] apply_modeled_to_learner 异常忽略: {_e}")
                pass
                pass
            return True
        except Exception:
            return False

    def persist(self, learner, user_id: str = "") -> bool:
        """v0.23.0 � 把建模结果持久化到 learner + 落盘。

        流程：
        1. ``apply_modeled_to_learner(learner)``——把 self._llm_modeled 写回 learner
        2. 若 ``user_id`` 形如 ``u<digit>...``（注册用户），调
           ``user_store.save_learner(user_id, learner)`` 落盘到 users.json +
           users_data/<uid>/profile.json。
        3. 匿名 ``web_xxx`` 用户：仅写 learner 内存，不落盘（每次刷新会丢，
           但保持 web 用户画像轻量——避免污染 users.json 持久层）。

        返回 True 表示成功持久化；False 表示匿名用户或失败。
        """
        if learner is None:
            return False
        # 1) 写回 learner 动态属性
        self.apply_modeled_to_learner(learner)
        # 2) 仅注册用户（u 前缀 + 数字后缀）落盘
        if not user_id or not (
                isinstance(user_id, str) and user_id.startswith("u")
                and user_id[1:].isdigit()):
            return False
        try:
            from user_store import UserStore
            store = UserStore()
            # v0.23.0 ⭐ 直接覆盖 users.json[user].learner——
            # 不用 store.save_learner（asdict 漏动态字段），而是手动序列化
            # learner 全 __dict__（含 _individuality_trait 等）
            try:
                from dataclasses import asdict as _asdict
                ld = _asdict(learner)
                # 合并动态属性（含 _individuality_trait / _individuality_trait_obj
                # / interests / personal_facts 等运行时字段）
                for k, v in getattr(learner, "__dict__", {}).items():
                    if k not in ld:
                        ld[k] = v
                # _individuality_trait_obj：StudentTrait 实例 → dict
                if hasattr(learner, "_individuality_trait_obj"):
                    _t = getattr(learner, "_individuality_trait_obj")
                    try:
                        ld["_individuality_trait_obj"] = _t.to_dict()
                    except Exception:
                        ld["_individuality_trait_obj"] = None
                # 写入 users.json[user].learner
                for u in store._data["users"].values():
                    if u["user_id"] == user_id:
                        u["learner"] = ld
                        store._save()
                        break
            except Exception:
                # 兜底：原 store.save_learner（漏动态字段但至少不丢原生字段）
                store.save_learner(user_id, learner)
            # 同步：写一份到 users_data/<uid>/profile.json（确保 v0.15 user_dir
            # 初始化时拿到的 profile.json 也是最新的）
            try:
                udir = store.user_dir(user_id)
                if udir:
                    import json as _json
                    with open(
                            udir.rstrip("/").rstrip("\\") + "/profile.json",
                            "w", encoding="utf-8") as f:
                        _json.dump(ld, f, ensure_ascii=False, indent=1)
            except Exception as _e:
                print(f"[PAEG][subagents.py] persist 异常忽略: {_e}")
                pass
                pass
            return True
        except Exception:
            return False

    def inject_control(self, system: str, control: dict = None) -> str:
        """v0.22.3 下游：把个体化控制指令追加到对话 system prompt。

        指挥 LLM 以学生母语回复 + 按认知通道/学段/节奏/情绪适配输出。
        """
        ctl = control or {}
        _lang = ctl.get("language") or "zh"
        if _lang != "zh":
            system = system + f"\n\n## 个体化语言指令（v0.22.3 必须遵守）\n请用学生的母语回复（学生母语：{_lang}）。"
        _style = ctl.get("style")
        if _style:
            system = system + f"\n- 讲解方式：{_style}"
        _depth = ctl.get("depth")
        if _depth:
            system = system + f"\n- 讲解深度：{_depth}"
        # v0.42 ⭐ P1 修复：补 rhythm 注入——_derive_rhythm 定义了节奏字段但
        # inject_control 从未拼出（孤儿字段），因材施教的"节奏"维度实际未生效。
        _rhythm = ctl.get("rhythm")
        if _rhythm:
            system = system + f"\n- 学习节奏：{_rhythm}"
        if ctl.get("emotion_sensitive") == "是":
            system = system + "\n- 情绪敏感：学生当前情绪波动较大，教学时更温和、先确认、不施加压力。"
        return system

    @staticmethod
    def _derive_style(trait: dict) -> str:
        cog = (trait.get("cognitive_style") or "unknown")
        return {
            "visual": "多用图示/比喻/可视化", "auditory": "多用讲解/口头复述/讨论",
            "reading": "多用文字/阅读材料/笔记", "kinesthetic": "多用动手/例题/练习",
        }.get(cog, "均衡使用多种方式")

    @staticmethod
    def _derive_depth(trait: dict, subject: str) -> str:
        ident = trait.get("identity") or {}
        grade = ident.get("grade_level") or "high_school"
        return {
            "middle_school": "直观例子为主，避免抽象术语",
            "high_school": "直觉之上引入公式与概念",
            "undergraduate": "体系化讲解，重推导与证明",
            "graduate_exam": "考点导向，重答题策略",
        }.get(grade, "平衡直观与严谨")

    @staticmethod
    def _derive_rhythm(trait: dict) -> str:
        rhythm = trait.get("learning_rhythm") or "unknown"
        return {"short": "每段讲短一些，多停顿确认", "medium": "保持常规节奏",
                "long": "可以深入展开，分块推进"}.get(rhythm, "按需调节节奏")

    @staticmethod
    def _derive_emotion(trait: dict) -> str:
        emo = trait.get("emotion") or "neutral"
        return "是" if emo in ("anxious", "withdrawn") else "否"
