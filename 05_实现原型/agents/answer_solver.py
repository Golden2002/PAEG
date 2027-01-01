from __future__ import annotations
from typing import Optional
import subagents as shared


class AnswerSolver:
    """找答案模式（v0.19.14 ⭐ 第 6 个子代理）。

    与教学模式（Diagnostor→Planner→Presenter）的根本区别：
    - 教学：一步步引导、由浅入深、提问式（"先看一个现象""你来试试"）
    - 找答案：**直接输出完整、规范、可直接使用的答案**（如论述题范文、计算题完整解法、证明题标准答案）

    适用场景：学生明确要"答案/解答/范文/标准答案"时，走此模式。
    输出特点：完整、直接、规范，不绕弯子，不受教学"先例后抽象"约束。
    """

    def __init__(self):
        pass

    def run(self, model, question: str, subject: str = "math",
            grade_level: str = "high_school", learner=None, history: list = None) -> dict:
        """直接生成完整答案。

        v0.20.5：新增 history 参数——续问（"再求 x^3 的"）时 LLM 需要上文。
        返回：{"answer": str, "mode": "answer"}
        """
        grade_cn = {"middle_school": "初中", "high_school": "高中",
                    "undergraduate": "大学本科", "graduate_exam": "考研"}.get(
            grade_level, grade_level)
        desc = ""
        if learner is not None:
            desc = getattr(learner, "self_description", "") or ""
        desc_line = f"学生自述：{desc}\n" if desc else ""
        # v0.22.1：注入 user_model/BDI（对象意识——找答案也要知道学生水平）
        learner_ctx = ""
        if learner is not None:
            try:
                from context_bundle import build_user_model_bundle, build_learner_context
                if not getattr(learner, "_user_model", None):
                    learner._user_model = build_user_model_bundle(
                        history or [], desc)
                learner_ctx = build_learner_context(learner)
            except Exception as _e:
                print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                pass
                pass
        if learner_ctx:
            desc_line = f"学生自述：{desc}\n【对象意识】{learner_ctx}\n" if desc else f"【对象意识】{learner_ctx}\n"

        # v0.43 ⭐ 注册问卷固定提示词（answer 模式接入，用户专属教学指令）
        _qq_block = shared._build_questionnaire_block(learner)
        _qq_prefix = (f"{_qq_block}\n\n" if _qq_block else "")
        # v0.43 ⭐ P1 修复：answer 消费约束掩码（此前端点设置了但 AnswerSolver 不读）
        try:
            from prompts import _build_constraint_layers
            _cf = getattr(learner, "_constraint_flags", ()) or ()
            if _cf:
                _qq_prefix += _build_constraint_layers(_cf) + "\n\n"
        except Exception:
            pass

        # 找答案模式的 system：明确"直接给完整答案"，不受教学范式约束
        system = (
            f"{_qq_prefix}你是 Émile Novis，一位功底扎实的{grade_cn}学科老师。学生要的是**一份可以直接使用的完整答案**。\n\n"
            "## 模式：直接给出答案（不是教学引导）\n"
            "学生明确要答案，所以：\n"
            "1. **直接输出完整答案**：论述题给完整范文、计算题给完整规范解法、证明题给标准证明。\n"
            "2. 结构规范、可直接抄写/参考：开头点题，中间完整展开，结尾明确结论。\n"
            "3. 不要用教学式的引导（不用'先看一个现象''你来试试''我们慢慢来'）。\n"
            "4. 如果题目有多个解法，给出最标准的一个，并简要说明为什么。\n"
            "5. 公式用 LaTeX（$...$ / $$...$$），答案要规范。\n"
            "6. 语言准确、完整（主谓宾齐全），像一份标准答案，而不是课堂对话。\n"
            "7. 不确定的地方注明（如'按常规解法'），不编造。"
        )
        # v0.69+ P1-6：注入 skill L1 目录（与其他端点一致，LLM 可见可用技能）
        try:
            system = shared._inject_skill_catalog(system)
        except Exception:
            pass
        user = f"学生的问题：{question}\n{desc_line}请直接给出完整答案。"
        # v0.22.1：回答前强制检索知识库 + 暴露工具（web_search/verify_math）
        try:
            from tool_registry import get_tool_defs
            _tools = get_tool_defs()
        except Exception:
            _tools = None
        # v0.20.5：若有历史（续问），传真 messages
        if history:
            from context_bundle import assemble_messages
            msgs = assemble_messages(history, user)
            answer = shared._safe_reason_chat(
                model, system, messages=msgs, subject=subject,
                max_tokens=4000, tools=_tools,
                subagent="answer_solver")  # v0.51 ⭐ 深度思考（矩阵：A 路径）
        else:
            answer = shared._safe_reason_chat(
                model, system, user, subject=subject,
                max_tokens=4000, tools=_tools,
                subagent="answer_solver")  # v0.51 ⭐ 深度思考（矩阵：A 路径）
        # v0.45 ⭐ E2E 修复：LLM 可能返回工具调用 JSON（{"tool_calls":[...]}）而
        # 未执行工具 → 原始 JSON 当答案返回（answer 端点 500）。
        # 此处检测工具调用串并实际执行 solve_problem/verify_math，回传结果再生成最终答案。
        answer = shared._execute_tool_calls(model, answer, question, system, user, history)
        if not answer:
            answer = f"（找答案模式生成失败，请重试）\n问题：{question}"
        return {"answer": answer, "mode": "answer"}
