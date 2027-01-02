"""Trusted classroom skills. Only code-reviewed plugins run, with turn-scoped inputs."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
import re
from services.educator_corpus import CARDS, VERSION, teaching_reference
from services.understanding import Finding
from services.educator_tools import dispatch


@dataclass(frozen=True)
class Skill:
    cards: tuple[str, str]
    action: str
    stop: str


SKILLS = MappingProxyType({
    "wait": Skill(("weil_attention", "jonas_power"), "接受学生暂停或独立尝试的意愿。", "只作简短回应，不提示。"),
    "listen": Skill(("husserl_other", "jonas_embodiment"), "先回应本人说出的感受，不揣测动机，也不要求对方证明自己。", "避免布置任务。"),
    "clarify": Skill(("husserl_suspension", "weil_obligation"), "确定哪一项缺失会改变结论，已有信息不必重问。", "只澄清这一处。"),
    "invite": Skill(("husserl_fulfilment", "weil_obligation"), "留意学生已经做到的步骤，邀请学生说明一个尚未表达的关系。",
                    "让学生自己决定如何表达，不泄露下一步答案。"),
    "model_step": Skill(("jonas_freedom", "husserl_lifeworld"), "根据具体障碍换一种表示，示范一项必要的先修操作。",
                         "给学生保留后续推理，不连续发问。"),
    "check_reason": Skill(("weil_restraint", "jonas_power"), "从学生原话找出其结论所依据的关系，独立核对适用范围。",
                           "理由成立时解释学生的那一步为什么有效，交代运算结果的意义后停止。不要只复述结论，也不要追加学生没有犯过的错误。"),
    "challenge": Skill(("weil_error", "husserl_suspension"), "重新检查双方判断。给出具体分歧和可检验的依据。若教师有误，明确更正。",
                       "一个反例足以推翻断言时，指出这个反例为什么成立，然后停止。除非学生要求，不要替他重写整个命题或证明。"),
    "explain": Skill(("husserl_lifeworld", "weil_roots"), "先回应所问。以学生熟悉的表示说明决定性关系，必要时注明条件。",
                     "按本轮要求决定详略，未要求时不布置习题。"),
    "plan": Skill(("jonas_limits", "weil_force"), "说明目标、现实限制和取舍，提出学生可以修改的一项安排。",
                  "让学生保留更改目标和节奏的权利。"),
    "practice": Skill(("husserl_variation", "jonas_future"), "依据任务给出合适练习或局部反馈。区分一般表达习惯与具体人物反应。",
                      "学生希望自行练习时不要替他完成其余部分。"),
})

_GUIDANCE = {
    "unobserved": "没有足够的本人作答证据。不要据此推断学习水平。",
    "self_report": "只有本人自述感受，尚未看到其依据。",
    "attempt": "只看到结果时，说明要核查的条件。不把猜测的过程写成学生实际采用的方法。",
    "uncertain": "理解状况仍不确定。只核对可见部分。",
    "conflict": "可能存在理由缺口。请独立重算，保留正确部分，只有找到确切错误时才纠错。",
    "reasoned": "已有可查的理由，仍须核实其内容，判断仅限这一步。",
    "transfer_candidate": "当前情境发生了改变。核对学生是否重新判断了适用条件，不能据此判定长期掌握。",
    "reproduction": "与教师示范重复，不能作为独立理解的证据。",
}


def select(intent, move, finding, scaffold, prefs):
    if intent == "pause" or move == "wait":
        return "wait"
    if intent == "support":
        return "listen"
    if intent == "plan":
        return "plan"
    if intent == "clarify" or move == "clarify":
        return "clarify"
    if finding.judgment == "conflict":
        return "challenge"
    if move == "release":
        return "check_reason"
    if prefs.get("interaction") == "tell":
        return "explain"
    if move == "probe" or prefs.get("interaction") == "ask":
        return "invite"
    if move == "bridge":
        return "model_step"
    if finding.judgment in ("reasoned", "transfer_candidate"):
        return "check_reason"
    if intent in ("language", "review") or scaffold == "one_change":
        return "practice"
    if scaffold == "hint":
        return "invite"
    if scaffold in ("step", "sketch"):
        return "model_step"
    return "explain"


def _materials(skill, text, finding, intent, has_notes):
    """Apply situational constraints before the default skill pairing."""
    ranked = []
    if skill not in (SKILLS["wait"], SKILLS["listen"]):
        reference = teaching_reference(text)
        if reference:
            ranked.append(reference)
        if re.search("不同意|凭什么|拒绝|不要替我|不想按", text):
            ranked.append("weil_force")
        if re.search("刚才你|你刚才|你说错|你之前说|你弄错", text):
            ranked.append("weil_error")
        if has_notes and re.search("忘掉|别记|保留|删除|不要保存", text):
            ranked.append("jonas_precaution")
        if finding.judgment == "transfer_candidate":
            ranked.extend(("jonas_future", "husserl_variation"))
        elif has_notes and re.search("上次|上回|上节|沿用|记得|更正|补充", text):
            ranked.append("husserl_sediment")
        if intent == "language":
            ranked.append("husserl_other")
    chosen = []
    for key in [*ranked, *skill.cards]:
        if all(CARDS[k]["thinker"] != CARDS[key]["thinker"] for k in chosen):
            chosen.append(key)
        if len(chosen) == 2:
            break
    return chosen


def compile_turn(trace, finding, text, prefs, has_notes):
    """Choose a skill, dispatch constrained plugins, return only trusted instructions."""
    finding = finding or Finding()
    intent = trace.get("learning_intent", "explain")
    key = select(intent, trace.get("teaching_decision", {}).get("move"),
                 finding, trace.get("scaffold"), prefs)
    if (key not in ("wait", "listen", "plan", "clarify", "invite")
            and re.search("你说错|你弄错|我不同意|你刚才.*不对", text)):
        key = "challenge"
    skill = SKILLS[key]
    cards = _materials(skill, text, finding, intent, has_notes)
    tools = ["corpus"]
    guide = [skill.action, skill.stop, _GUIDANCE[finding.judgment]]
    if finding.arithmetic:
        tools.append("arithmetic")
    if finding.checked:
        tools.append("reason_check")
    if key not in ("wait","listen","plan"):
        counter = dispatch("counterexample", text, finding.judgment).guide
        if counter:
            guide.append(counter)
            tools.append("counterexample")
    guide.append("只采用与当前需要相符的原则。本轮明确要求及学科证据优先，不展示内部分类或思想卡片。")
    for card in cards:
        row = CARDS[card]
        guide.append(row["practice"] + row["risk"])
    trace["educator"] = dict(skill=key, signal=finding.signal, judgment=finding.judgment,
                             evidence=finding.evidence, tools=tools, corpus=VERSION, cards=cards)
    return "".join(guide)


def completed(trace):
    """Receipt of actual selected sources and completed checks, never raw claims."""
    if "educator" not in trace:
        return
    tools = trace["educator"]["tools"]
    for name, ran in (("recall", bool(trace.get("note_count"))),
                      ("subject_reference", bool(trace.get("source_ids"))),
                      ("language_check", trace.get("language_control",{}).get("checked")),
                      ("evidence_review", trace.get("evidence_review",{}).get("status")=="passed")):
        if ran and name not in tools:
            tools.append(name)
