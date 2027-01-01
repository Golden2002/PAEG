from __future__ import annotations
from typing import Optional
import subagents as shared


class Diagnostor:
    def __init__(self, model, kb):
        self.model = model
        self.kb = kb

    def run(self, learner, question: str, subject: str) -> dict:
        """诊断：基于知识库前置知识 +（可选）LLM 判断就绪度。"""
        # 规则部分：前置知识状态
        prereq_status = {}
        for node in self.kb.get_subject_nodes(subject):
            for p in node.get("prerequisites", []):
                prereq_status.setdefault(p, {"mastery": 0.8})

        # LLM 部分：深度与缺口分析（不覆盖 ready_to_teach，教学智能体默认可教）
        ready, depth, gaps = True, "moderate", []
        if shared._is_real_llm(self.model):
            user = (
                f"学生：{shared._learner_desc(learner)}。\n"
                f"问题：{question}（学科：{subject}）\n"
                f"该学科前置知识：{list(prereq_status.keys()) or '无明确前置'}。\n"
                f"请用 JSON 输出：{{\"recommended_depth\": \"basic/moderate/advanced\", "
                f"\"identified_gaps\": [\"...\"]}}\n只输出 JSON，不要任何解释文字。"
            )
            text = shared._safe_reason_chat(self.model, "你是教学诊断助手，用一句话 JSON 给出教学深度建议，不要客套。", user, subject=subject, max_tokens=200, subagent="diagnostor", include_kb=False)
            if text:
                import json as _json
                try:
                    parsed = _json.loads(text.strip().strip("`").strip())
                    if isinstance(parsed, dict):
                        depth = parsed.get("recommended_depth", "moderate")
                        gaps = parsed.get("identified_gaps", [])
                        if not isinstance(gaps, list):
                            gaps = [str(gaps)]
                except Exception as _e:
                    print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                    pass
                    pass

        return {
            "prerequisites_status": prereq_status,
            "ready_to_teach": ready,
            "recommended_depth": depth,
            "identified_gaps": gaps,
            "diagnosed_by": "llm" if shared._is_real_llm(self.model) else "rule",
        }
