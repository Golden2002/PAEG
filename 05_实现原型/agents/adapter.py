from __future__ import annotations
from typing import Optional


class Adapter:
    """调整子代理（v0.24 ⭐ 决策携带可执行细节）。

    输出 decision + 可执行参数（含原因/风格建议/强化内容示例），
    供 PAEG 主循环根据 decision 真正干预下一次 Presenter 调用。
    """

    # 风格映射：switch_style 给 Presenter 一份明确的讲解风格 override
    STYLE_OPTIONS = {
        "analogy": "请用日常生活的类比讲这个概念，避免抽象公式（学生当前理解度低）。",
        "example_first": "请先给一个具体例子，让学生从例子反推概念，再讲抽象定义。",
        "socratic": "请连续提问 2-3 个引导性问题让学生自己推导出结论，不要直接给答案。",
        "visual": "请重点描述可视化（图形/流程图/类比图像），帮助学生先建立画面感。",
        "step_by_step": "请把这一步拆成 3-4 个小步，每步举一个数字例子，每步结束停顿让 ta 跟上。",
        "minimal": "把讲解精简到最核心的一句话 + 一个例子，不扩展、不补充、不举例超过 1 个。",
    }

    def __init__(self, model, kb):
        self.model = model
        self.kb = kb

    def run(self, evaluation: dict, learner, step: dict) -> dict:
        """确定性决策：根据最终 score / student_state 输出可执行调整指令。

        决策维度：
          - score < 0.55 或 learner_state.confusion 高 → switch_style
          - 0.55 <= score < 0.7  → reinforce（仍可附带小风格调整）
          - 0.7 <= score         → continue
        """
        score = evaluation.get("score", 1.0)
        ls = evaluation.get("learner_state") or {}
        confused = bool(ls.get("confusion", 0) >= 0.2)
        mastery_penalty = (ls.get("profile_summary") or {}).get("mastery")
        mastery_low = bool(isinstance(mastery_penalty, tuple) and mastery_penalty[1] < 0.4)

        style_hint = "analogy"
        if mastery_low:
            style_hint = "step_by_step"
        elif confused:
            style_hint = "example_first"

        # A supported transfer prompt is a follow-up activity, never a grade.
        transfer = (evaluation.get("reply_feedback") or {}).get("move") == "transfer"
        transfer = transfer and evaluation.get("ready_to_advance") is True
        if not transfer and (score < 0.55 or confused and mastery_low):
            return {
                "decision": "switch_style",
                "action": {
                    "type": "switch_style",
                    "details": f"换 {style_hint} 讲法：{self.STYLE_OPTIONS[style_hint]}",
                    "parameters": {
                        "difficulty_delta": -1,
                        "new_style": style_hint,
                        "override_system_line": self.STYLE_OPTIONS[style_hint],
                    },
                },
                "score": score,
                "learner_state": ls,
            }
        answered = bool(step.get("student_reply") or ls.get("student_text_len")
                        or ls.get("has_student_data") and ls.get("data_quality") != "metadata_only"
                        or ls.get("data_quality") in ("normal", "low")
                        or evaluation.get("reply_feedback"))
        if not transfer and (score < 0.7 or answered and evaluation.get("ready_to_advance") is False):
            return {
                "decision": "reinforce",
                "action": {
                    "type": "reinforce",
                    "details": f"补一个例子/换一个角度再讲：{self.STYLE_OPTIONS.get('example_first', '')}",
                    "parameters": {
                        "difficulty_delta": 0,
                        "reinforce_mode": "extra_example",
                        "override_system_line": self.STYLE_OPTIONS.get("example_first", ""),
                    },
                },
                "score": score,
                "learner_state": ls,
            }
        return {
            "decision": "continue",
            "action": {"type": "continue",
                       "details": "按计划继续，保留后续独立作答机会",
                       "parameters": {"difficulty_delta": 0}},
            "score": score,
            "learner_state": ls,
        }
