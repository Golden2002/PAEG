"""Turn attention. Interpret the request without imposing a taxonomy on the model.

An optional selection can only point into the current request. It confers no
authority to write memory, choose a tool, assert a fact, or suppress an answer.
A projection is provided solely for existing per-service interfaces.
"""
from __future__ import annotations

from dataclasses import dataclass
import re




GUIDE = (
    "在作答前，先辨认学生此刻希望解决什么。结合原话、已完成的尝试和本轮更正，留意同时提出的几个需要，"
    "以及学生希望自己完成的部分。分清明确要求和你的推测。学生可以改变主意，也可以暂不确定。"
    "先回应有把握的部分。只有不同理解确实会改变回答时，才向学生核实。"
    "用回答本身体现理解，不展示分析过程，不给学生归类。"
)
_SCHEMA = (
    "如有必要，可在顶层的 request_focus 数组中逐字摘录本轮学生原话的关键片段，最多三处，"
    "每处不超过八十字。没有合适的片段就省略该字段。无需提供意图类别、理由或思考过程。"
)
# These are optional teaching resources. None defines an exclusive mode.
_AIDS = {
    "plan": "时间有限时先区分准备用时与活动时长。含义不明时说明采用的假设，不能擅自把可用的准备时间当成发言时长。沿用未变的目标、任务和时段，核对各项用时与休息日。区分学生已经约定的标准与新建议。只问学习方法时不代排日程。",
    "language": "区分练习所用的语言和解释所用的语言，保留原话的语气、重音和人称。留给学生自己组织下一句的机会。",
    "feedback": "先核对学生实际写出的判断和理由。已经说明的关系无需学生再说一遍。若有分歧，指出最早缺少依据的一步。",
    "review": "若学生想独立自测，先让学生尝试，按其要求决定何时给出提示和答案。",
}
_RECALL = re.compile(r"(?:记得|上次|上回|之前|原来|当时|刚才).{0,28}(?:多少|什么|几个|哪|怎么说|记得|原句|来着)|还记得")
_NEED = re.compile(r"为什么|为何|帮我|请|核对|怎么|怎样|能不能|想知道|解释|算出|有什么|哪里")
_LISTEN_ONLY = re.compile(r"只想.{0,6}(?:说说|说一说|倾诉|聊聊|有人听)|只要你听|先听我说")
_NO_PLAN = re.compile(r"(?:不|别|不用|不要|不想|无需|暂停).{0,7}(?:规划|计划|排课|安排|时间表)")
_RESUME = re.compile(r"^(?:复习|我想|我要|主要|就|学|准备|目标|内容)|(?:只有|每天|每晚|分钟|周[一二三四五六日天])")


def _anchors(raw, text):
    if not isinstance(raw, list):
        return ()
    valid = set()
    for item in raw[:3]:
        if isinstance(item, str) and 2 <= len(item.strip()) <= 80 and item.strip() in text:
            valid.add(item.strip())
    return tuple(sorted(valid, key=lambda item: (text.index(item), -len(item))))


@dataclass(frozen=True)
class Attention:
    fragments: tuple[str, ...]
    resources: tuple[str, ...]
    recall: bool
    explicit_stop: bool

    def guidance(self):
        if self.explicit_stop:
            return ""
        return "".join(_AIDS[k] for k in self.resources)

    def receipt(self):
        # No quotes, personal details or derived labels in telemetry.
        return {"applied": True, "fragments": len(self.fragments), "resources": len(self.resources)}


def attend(text, subject="", *, raw=None, prior="", method=False):
    from services import learning_intent as legacy
    clean = legacy._QUOTED.sub("", text)
    explicit_stop = bool(_LISTEN_ONLY.search(clean) or re.search(legacy.SCENARIOS["pause"].fallback, clean))
    aids = []
    if not explicit_stop:
        for key in _AIDS:
            if re.search(legacy.SCENARIOS[key].fallback, clean, re.I):
                aids.append(key)
        if subject in {"french", "english", "german", "japanese", "spanish", "italian"}:
            aids.append("language")
        if _NO_PLAN.search(clean) or legacy._NEGATED_PLAN.search(clean):
            aids = [a for a in aids if a != "plan"]
        elif method or (prior in ("plan", "clarify") and (
                    legacy.slot_correction(clean) or _RESUME.search(clean) and not _NEED.search(clean))):
            aids.append("plan")
        if "plan" in aids and not re.search(r"自测|考考|出.{0,3}道题", clean):
            aids = [a for a in aids if a != "review"]
    return Attention(_anchors(raw, text), tuple(dict.fromkeys(aids)), bool(_RECALL.search(clean)), explicit_stop)


def project(attention, text, subject, candidate, *, method=False, prior=""):
    """Backward-compatible service hint. Neither the learner nor the LLM must choose."""
    from services import learning_intent as legacy
    key, source = legacy.choose(candidate, text, subject, method=method, prior_intent=prior)
    if attention.explicit_stop:
        stop = "support" if _LISTEN_ONLY.search(legacy._QUOTED.sub("", text)) else "pause"
        return (stop, source if key == stop else "scene_rule")
    if source != "fallback":  # Older integrations may still supply a trusted service hint.
        return key, source
    # Fall back to general dialogue. A quoted request, a profile or a reference
    # to an old plan cannot on its own silence the current question.
    if key == "support" and not _NEED.search(text):
        return key, "attention"
    if key == "clarify" and not attention.recall:
        return key, "attention"
    if "plan" in attention.resources and (len(attention.resources) == 1 or
            re.search(r"安排|时间表|时段|改期|制定|制订|分钟|排课|规划", text)):
        return "plan", "attention"
    return (attention.resources[0] if len(attention.resources) == 1 else "explain"), "attention"
