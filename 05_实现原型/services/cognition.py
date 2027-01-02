"""Reconstruct a provisional relation-level judgment from this authorized context.

No user cache. A learner may have given a right answer for an invalid reason,
copied a proof, changed their mind, or chosen to pause. These have different
teaching consequences. They never become a trait, grade, or retention score.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from services.formative import Decision, _QUOTED
from services.response_scope import boundaries
from services.understanding import Finding, possible_reason


_GUIDES = {
    "defer": "",
    "elicit": "请学生说明判断所依据的条件，避免重复刚才给出的数值、方法或结论。",
    "vary": "不要请学生复述示范。只改变一个条件，请学生判断原来的理由是否仍然成立，留出思考时间。",
    "separate": "分别核对结论和理由。若结论恰好正确，保留它，指出理由中最先不成立的一步，说明它为什么不足以支持结论。",
    "locate": "先独立核对本轮题设及推理。只针对实际出现的首个分歧回应，不把旧错误归给本轮。",
    "reframe": "上次的提示未消除疑问。换一个具体例子说明必要的先修关系，原题留给学生。",
    "verify": "先检查学生是否已经解释了依据。已说明的部分直接核对，不要请学生重复。依据不足时只指出尚需核实的一步。",
    "supported": "核实学生在提示之外自行补充的那一步，不把教师提供的推理算作学生的独立表现。",
    "revision": "按最新条件核对订正，说明哪一个理由改变了判断。旧说法只用于比较。",
    "compare": "先核对本题依据，再说明新条件是否影响原有关系。只评价这一次应用，不复讲旧题。",
    "fade": "简要核对学生已经说明的关键关系，留出继续思考的机会，不再示范同一步骤。",
}


@dataclass(frozen=True)
class State:
    phase: str = "unobserved"
    outcome: str = "unknown"
    warrant: str = "unknown"
    origin: str = "unknown"
    anchor: str = "none"
    strategy: str = "defer"
    note_index: int = -1  # in-memory join only, never a durable identifier

    def public(self):
        return dict(phase=self.phase, outcome=self.outcome, warrant=self.warrant,
                    origin=self.origin, anchor=self.anchor, strategy=self.strategy)

    def guide(self):
        return _GUIDES[self.strategy]


def _evidence(f: Finding, history, notes, route):
    if f.judgment == "reproduction":
        return State("reproduction", origin="echo")
    if f.judgment == "self_report":
        return State("reported")
    if not f.checked or f.evidence != "quoted":
        return State("uncertain" if f.judgment == "uncertain" else "unobserved")

    anchor, index = "none", -1
    if f.signal == "transfer" and route not in ("isolated", "clarify"):
        if f.anchor == "note" and 0 <= f.note_index < len(notes):
            anchor, index = "note", f.note_index
        elif history and f.anchor in ("teacher", "learner"):
            anchor = f.anchor
    phase = "uncertain"
    if f.judgment == "conflict":
        phase = ("right_wrong_reason" if f.outcome == "correct" and f.warrant == "incorrect"
                 else "conflict")
    elif f.judgment == "attempt":
        phase = "attempt"
    elif f.judgment in ("reasoned", "transfer_candidate"):
        if f.outcome == f.warrant == "correct":
            phase = "reasoned"
            if f.signal == "revision":
                phase = "revision"
            elif f.signal == "transfer" and anchor != "none" and f.origin == "independent":
                phase = "transfer_candidate"
    return State(phase, f.outcome, f.warrant, f.origin, anchor, note_index=index)


def work_shown(text):
    """Look for a submitted relation, not just a connective or an equals sign.

    This is a reason to read first. It is never a claim of correctness.
    """
    own = _QUOTED.sub("", text)
    return bool(possible_reason(own) or re.search(r"\d\s*[+＋×÷*/−-]\s*\d+\s*[=＝]", own)
                or (len(re.findall(r"\d+(?:\.\d+)?", own)) >= 3
                    and re.search(r"我(?:用|按|重新|算|把)|应当|应按|每.{1,7}计一次|不能.{1,8}相同", own)))


def check_submission(text, intent, state):
    """Close a submitted argument without closing an explicit follow-up task."""
    if intent not in ("feedback", "explain", "language") or not state:
        return False
    own = _QUOTED.sub("", text)
    if re.search(r"为什么|如何|怎么|详细|展开|完整(?:解|讲|推导|说明)|请举|再举|练习|出题|再问|补充说明|"
                 r"讲解|帮我改|给出|推导一下|换个|翻译|扮演|帮我写|改写成.{0,5}(?:句|文字)", own):
        return False
    from services.dialogue_strategy import self_revision
    from services.response_scope import withholds_condition
    if self_revision(own) or withholds_condition(own) or re.search(r"给.{0,6}(?:提示|线索)|只问|问我", own):
        return False
    bounds = boundaries(own)
    if bounds.recall_facts or bounds.premise_only or bounds.compare or bounds.defer_solution:
        return False
    # A submitted derivation can be checked without first treating it as true.
    return state.phase in ("reasoned", "revision", "transfer_candidate") or (
        state.phase in ("attempt", "uncertain", "unobserved", "reproduction") and work_shown(own)
        and (state.phase in ("attempt", "reproduction") or re.search(r"核对|对吗|理解.{0,6}可以吗|判断.{0,6}成立吗", own)))


def adapt(text, intent, decision: Decision, finding: Finding, history=(), notes=(), route="fresh"):
    """Choose one local action. Current requests and the right to stop prevail."""
    state = _evidence(finding, history, notes, route)
    if decision.move in ("wait", "clarify") or intent in ("support", "pause", "plan", "clarify"):
        return decision, state
    bounds = boundaries(text)
    if bounds.premise_only or bounds.recall_facts or bounds.compare:
        return decision, state

    phase = state.phase
    strategy = "defer"
    if decision.move == "probe" and phase == "reported" and history:
        # The last invitation may have come from ordinary dialogue rather
        # than a tagged probe. An acknowledgement need not trigger it again.
        last = history[-1]
        if last.get("role") == "assistant" and last.get("content", "").rstrip().endswith(("?", "？")):
            return replace(decision, move="wait", reflection="none"), state
    if (phase in ("reasoned", "revision", "transfer_candidate") and decision.move in ("normal", "probe")
            and check_submission(text, intent, state)):
        decision = replace(decision, move="release")
    if phase == "right_wrong_reason":
        strategy = "separate"
    elif phase == "conflict":
        strategy = "locate"
    elif phase == "reproduction":
        # Repeated elicitation of the same supplied explanation measures recall.
        if decision.move == "probe" and history:
            if history[-1].get("move") == "probe":
                decision = replace(decision, move="bridge", reflection="retry_with_example")
                strategy = "reframe"
            else:
                strategy = "vary"
        else:
            strategy = "supported"
    elif decision.move == "probe" and phase in ("uncertain", "attempt") and (
            work_shown(text) or finding.arithmetic or decision.previous in ("probe", "bridge")):
        # An unlocated reason is not evidence that the student omitted one.
        # Avoid forcing a second explanation before reading their submission.
        decision = replace(decision, move="normal", reflection="none")
        strategy = "supported" if state.origin == "assisted" else "verify"
    elif decision.move == "probe":
        strategy = "elicit"
    elif decision.move == "bridge" and decision.reflection == "retry_with_example":
        strategy = "reframe"
    elif phase == "revision":
        strategy = "revision"
    elif state.origin == "assisted":
        strategy = "supported"
    elif phase == "transfer_candidate":
        strategy = "compare"
    elif phase == "reasoned" and state.origin == "independent" and decision.move == "release":
        strategy = "fade"
    elif phase in ("attempt", "uncertain") and finding.signal != "stuck":
        strategy = "verify"

    if decision.reflection == "reduce_support" and state.origin in ("assisted", "echo"):
        decision = replace(decision, reflection="none")
    return decision, replace(state, strategy=strategy)
