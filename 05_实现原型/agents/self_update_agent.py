from __future__ import annotations
from typing import Optional
import subagents as shared


class SelfUpdateAgent:
    """自我更新（第 8 个子代理）：读取过滤后的反思洞察 + 外部反馈，
    驱动 LLM 生成结构化更新建议。

    与 SelfEvolution（落盘写入）的关系：
    - SelfEvolution：提炼候选 → QualityGate → 写入 evolved_*/subject_patches/tool_lessons
    - SelfUpdateAgent（这里）：读 insights.json + 用户反馈 + library_paths → 生成 suggestions
      给上层 orchestrator 决定是否采纳（不直接落盘）

    设计原则（来自 memory/SELF_UPDATE_PRINCIPLES.md）：
    1. 提示词改进（prompt_update）
    2. 知识补充（knowledge_update）
    3. 工具调整（tool_adjustment）
    4. 错误模式（error_pattern）
    5. 安全护栏（safety_guard）
    6. 新增学科（subject_addition，v0.25 ⭐）：用户问未收录学科/分支时，建议把该学科加入 SUBJECT_STYLES
    7. 资料扩充（library_update，v0.25 ⭐）：用户反馈需要更多原著/语料/参考资料时，建议扩充 Library

    返回结构：{"suggestions": [...], "summary": str, "sources_used": [...], "mode": "self_update"}
    每条 suggestion 含 category/target/change/evidence/priority(P0/P1/P2)。
    """

    def __init__(self):
        pass

    def _load_principles(self) -> str:
        """读取 memory/SELF_UPDATE_PRINCIPLES.md（不存在则返回内置默认 5 原则文本）。"""
        import os
        try:
            p = os.path.join(os.path.dirname(os.path.abspath(shared.__file__)),
                             'memory', 'SELF_UPDATE_PRINCIPLES.md')
            with open(p, encoding='utf-8') as f:
                return f.read()[:5000]  # 限制长度，避免超 token
        except Exception:
            return shared._DEFAULT_PRINCIPLES

    def run(self, model, text: str, learner=None, history: list = None,
            insights: list = None, library_paths: list = None) -> dict:
        """组装原则 + 反馈 + 洞察 + 外部反馈文件 → 驱动 LLM 生成结构化更新建议。

        Args:
            model: LLM 实例（None 时走启发式兜底）
            text: 用户反馈文本
            learner: 学习者（可选，用于注入 self_description/grade_level）
            history: 多轮对话上文（list of {"role","content"}）
            insights: 已过滤的反思洞察（list of {"content","subject?","helped?"}）
            library_paths: 外部反馈文件路径列表（存在的读前 2000 字符）

        Returns:
            dict 含 suggestions/summary/sources_used/mode
            任何异常 → 走兜底结构，不抛错
        """
        try:
            principles = self._load_principles()
            insights = insights or []
            library_paths = library_paths or []
            history = history or []

            # ─── learner 上下文（外层先初始化，避免 AffectionSupportor 的 desc_line 陷阱）───
            grade_cn = ""
            desc_line = ""
            learner_ctx = ""
            if learner is not None:
                try:
                    grade_cn = getattr(learner, "grade_level", "high_school")
                    grade_cn = {"middle_school": "初中", "high_school": "高中",
                                "undergraduate": "大学本科", "graduate_exam": "考研"}.get(
                        grade_cn, grade_cn)
                    desc = getattr(learner, "self_description", "") or ""
                    desc_line = f"\n学生自我描述：{desc}" if desc else ""
                    try:
                        from context_bundle import build_learner_context
                        learner_ctx = build_learner_context(learner)
                    except Exception as _e:
                        print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                        pass
                        pass
                except Exception:
                    pass  # learner 读取失败不致命

            # ─── sources_used 实际使用的来源 ───
            sources_used = ["feedback_text"]  # 必含
            insights_block = ""
            if insights:
                insights_lines = []
                for i, ins in enumerate(insights[:10], 1):  # 最多 10 条
                    if not isinstance(ins, dict):
                        continue
                    content = ins.get("content", "") or str(ins)
                    subject = ins.get("subject", "")
                    helped = ins.get("helped", None)
                    extra = ""
                    if subject:
                        extra += f" [学科={subject}]"
                    if helped is True:
                        extra += " [有效]"
                    elif helped is False:
                        extra += " [无效]"
                    insights_lines.append(f"{i}. {content[:300]}{extra}")
                if insights_lines:
                    insights_block = "\n".join(insights_lines)
                    sources_used.append("insights")

            # ─── 读 library_paths 文件（存在的读前 2000 字符）───
            feedback_files_block = ""
            loaded_files = []
            import os as _os
            for fp in library_paths[:5]:  # 最多 5 个
                try:
                    if _os.path.isfile(fp):
                        with open(fp, encoding='utf-8') as f:
                            txt = f.read()[:2000]
                        feedback_files_block += (
                            f"\n\n--- 反馈文件: {fp} ---\n{txt}\n--- end ---\n"
                        )
                        loaded_files.append(fp)
                except Exception:
                    continue
            if loaded_files:
                sources_used.append("feedback_files")

            # ─── 组装 system prompt ───
            system = (
                "你是 Émile 的自我更新助手（SelfUpdateAgent）。你的职责是：\n"
                "基于用户的反馈文本 + 已过滤的反思洞察 + 外部反馈文件内容，"
                "生成**结构化的系统更新建议**（不要聊天、不要寒暄）。\n\n"
                f"## 上下文\n"
                f"学段：{grade_cn or '未知'}{desc_line or ''}\n"
                f"{('【对象意识】' + learner_ctx) if learner_ctx else ''}\n\n"
                f"## 自我更新 5 原则（必须遵守，所有建议必须归类到其中一个）\n{principles}\n\n"
                "## 输出格式（严格遵守）\n"
                "输出一个 JSON 数组，每个元素是一条 suggestion：\n"
                "```json\n"
                "[\n"
                "  {\n"
                "    \"category\": \"prompt_update|knowledge_update|tool_adjustment|error_pattern|safety_guard|subject_addition|library_update\",\n"
                "    \"target\": \"被改的对象（文件路径/类名/函数名）\",\n"
                "    \"change\": \"一句话说明要改什么\",\n"
                "    \"evidence\": \"本次反馈/洞察里支持这条建议的证据\",\n"
                "    \"priority\": \"P0|P1|P2\"\n"
                "  }\n"
                "]\n"
                "```\n\n"
                "## 要求\n"
                "1. **每条建议必须归类到 5 原则之一**（不要发明新 category）。\n"
                "2. **target 要具体**（'subagents.Evaluator' 而非'评估模块'）。\n"
                "3. **change 要可执行**（描述具体动作，不是空泛口号）。\n"
                "4. **evidence 要有出处**（引用本次反馈/洞察的原文或要点）。\n"
                "5. **priority 取值**：P0=必须立刻修（安全/崩溃）；P1=重要（影响主流程体验）；P2=可排期优化。\n"
                "6. 如果本次反馈不构成任何有效建议（如纯赞美/闲聊），返回空数组 []。\n"
                "7. **优先 JSON 数组**——SelfUpdateAgent 会对纯文本做启发式兜底，但 JSON 准确率更高。"
            )

            # ─── 组装 user prompt ───
            user = (
                f"## 用户反馈文本\n{text or '（无）'}\n\n"
                f"## 已过滤的反思洞察（来自 SelfEvolution + QualityGate）\n"
                f"{insights_block or '（无）'}\n\n"
                f"## 外部反馈文件内容\n"
                f"{feedback_files_block or '（无）'}\n\n"
                "请基于以上材料，按 5 原则生成结构化更新建议（JSON 数组）。"
            )

            # ─── 调 LLM（多轮 history 用 messages；否则 user）───
            if history:
                msgs = [{"role": "user", "content": h["content"]} if h.get("role") == "user"
                        else {"role": "assistant", "content": h.get("content", "")}
                        for h in history[-10:] if isinstance(h, dict)]
                msgs.append({"role": "user", "content": user})
                # v0.22.1：自我更新不检索知识库（include_kb=False）——反思基于反馈/洞察，非知识问答
                raw = shared._safe_chat_with_retrieval(
                    model, system, messages=msgs, max_tokens=1500, include_kb=False,
                )
            else:
                raw = shared._safe_chat_with_retrieval(
                    model, system, user, max_tokens=1500, include_kb=False,
                )

            # ─── 解析 LLM 回复 ───
            suggestions = []
            if raw:
                parsed = shared._parse_json_array(raw)
                if parsed:
                    for item in parsed:
                        if not isinstance(item, dict):
                            continue
                        cat = str(item.get("category", "prompt_update"))
                        if cat not in shared._CATEGORY_KEYWORDS:
                            cat = shared._classify_category(
                                (item.get("change", "") or "") + " " + (item.get("target", "") or "")
                            )
                        pri = str(item.get("priority", "P2"))
                        if pri not in ("P0", "P1", "P2"):
                            pri = "P2"
                        suggestions.append({
                            "category": cat,
                            "target": str(item.get("target", "self_update"))[:120],
                            "change": str(item.get("change", ""))[:500],
                            "evidence": str(item.get("evidence", ""))[:300],
                            "priority": pri,
                        })
                else:
                    # 启发式切分兜底
                    suggestions = shared._heuristic_split(raw)

            # model=None 时 _safe_chat 返回 None → 必须有兜底结构
            if not suggestions:
                suggestions = [{
                    "category": "prompt_update",
                    "target": "self_update",
                    "change": "（LLM 未生成建议或回复不可解析）",
                    "evidence": (text or "")[:200],
                    "priority": "P2",
                }]

            summary = (raw or "（LLM 未返回内容，已用启发式生成）")[:200]
            return {
                "suggestions": suggestions,
                "summary": summary,
                "sources_used": sources_used,
                "mode": "self_update",
            }
        except Exception as e:
            # 全程兜底：任何异常都不抛错
            return {
                "suggestions": [{
                    "category": "error",
                    "target": "self_update",
                    "change": str(e),
                    "evidence": "",
                    "priority": "P2",
                }],
                "summary": "自我更新失败",
                "sources_used": ["feedback_text"],
                "mode": "self_update",
            }
