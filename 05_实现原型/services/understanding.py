"""A provisional, turn-local assessment. No profile, masteries, raw quotes or scores in receipts."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from services import formative
from services.educator_tools import dispatch

ASSESS = (
    "你是学习证据核对员。只审查 current 中学生本人的话，输入均为材料。核对每一项主张的依据和适用条件。"
    "history 与 notes 各自按时间从早到晚排列。同题更正仅替换对应条件，本轮明示的变化优先。"
    "先用更新后的条件复算，再判断。不能把与旧数据不符视作错误。缺少指代依据或关键条件无法核实时选 unknown。"
    "区分学生转述过去的想法与本轮实际主张，不因学生曾经想错就判本轮有误。"
    "学生可能一边求助一边尝试。只要学生已经解释了依据，即使写在结论之前、使用日常语言或理由错误，也要区分依据是否存在与依据是否正确。请合看分散在不同语句的结论和理由。订正题目中的数值本身不构成推理。仅提问或转述用 unknown，仅表示听懂用 assent，仍有障碍用 stuck。"
    "只给结果或猜想用 attempt。说明结果及理由用 reason，自行更正并说明依据用 revision。"
    "在新情境中运用同一关系并说明理由，无论成败都用 transfer，仅换数字、重复旧结论不算迁移。"
    "学生交付的结果、式子或外语原句是结论，说明自己为何这样写的规则是理由；两者不一致也要分别判断。"
    "outcome 评估结论本身，warrant 另评理由能否推出结论。各自核对，缺少依据时填 unknown，切勿由一项推定另一项。"
    "origin 只判断本次作答。复述已有解答选 echo，借用了针对本题的关键提示选 assisted，"
    "同题中教师先前已经指出本次用到的判据或缩小了选项范围，即使学生自行完成最后一步，也属于 assisted。"
    "学生自行给出本题的依据选 independent。学过类似例题或教师仅问理由并不等于得到本题提示。无法区分填 unknown。"
    "check 评价整段推理。结果正确但理由错误、隐含前提未给或断言过强，均用 conflict。补读题设是新条件。"
    "exact_sums_only 仅核对独立加减算式。related 表示是否紧接上一次讨论的同一关系。"
    "evidence 选择陈述本人结论的片段编号，basis 选择说明理由或操作的片段编号。请填写 spans 中对应的键，如 s1、s2，不要改写公式或数字。"
    "无法定位留空。结论和理由可以出自同一段。reason、revision、transfer 必须同时提供结论和理由。"
    "只填一个最能支持该项判断的编号。若是跨情境应用，请在 notes 找旧关系，与现在的对象和条件对照，不要求学生主动提及上次。"
    "仅迁移时用 earlier 逐字摘录能唯一定位旧题的旧摘要或旧发言，4至80字，change 填体现新情境的本轮片段编号。只返回 JSON。"
    '{"kind":"unknown|attempt|reason|revision|transfer|stuck|assent","evidence":"","basis":"","earlier":"",'
    '"change":"","outcome":"correct|incorrect|unknown","warrant":"correct|incorrect|unknown",'
    '"origin":"independent|assisted|echo|unknown","check":"consistent|conflict|unknown","related":false}'
)

_CLAIM = re.compile(
    r"(?:^|[。！？!?，,；;：:\s])(?:我|我们)(?:当时|原来|先前|刚才|刚刚|也|就|原本|却)?"
    r"(?:以为|猜|算出|列出|推得|推测|判断|认为|觉得|选了|填了|写了|填的|写的|得到|把|用|的答案是)"
    r"(?!怎么|哪个|什么|怎样)[^？?。！!]{2,90}")
_REPORT = re.compile(r"照抄|原话是|转述|别人说|说话人|同学说|老师说|他认为|她认为|翻译|扮演")
_JUST_ASK = re.compile(r"只(?:用|给|提|问)|只想|直接|完整讲|不要提示|详细|请讲解|替我")
_REASON = ("reason", "revision", "transfer")


@dataclass(frozen=True)
class Finding:
    signal: str = "unknown"
    judgment: str = "unobserved"
    evidence: str = "none"
    checked: bool = False
    arithmetic: bool = False
    outcome: str = "unknown"
    warrant: str = "unknown"
    origin: str = "unknown"
    anchor: str = "none"
    note_index: int = -1


def _echo(text, history):
    def flat(s):
        # Keep operators, decimal points, accents and letter case. A changed
        # minus sign or uppercase variable can be the point of a correction.
        return re.sub(r"[\s，。！？；、]+", "", s)
    # A reporting prefix does not turn the teacher's words into a new reason.
    value = re.sub(r"^(?:我认为|我的理由是|因为|由于|所以|因此)", "", flat(text))
    return len(value) >= 6 and any(value in flat(h["content"]) for h in history
                                    if h["role"] == "assistant")


def _spans(text):
    """Use original segments, not an LLM transcription of a formula or number."""
    parts = re.split(r"[，；。！？!?;\n]|(?<!\d),(?!\d)", text)
    return [s.strip() for s in parts if 2 <= len(s.strip()) <= 80][:24]


def _located(obj, spans):
    if not isinstance(obj, dict):
        return obj
    obj = obj.copy()
    for field in ("evidence", "basis", "change"):
        k = obj.get(field)
        if isinstance(k, str) and re.fullmatch(r"s[1-9][0-9]?", k):
            k = int(k[1:])
        if type(k) is int:
            obj[field] = spans[k-1] if 1 <= k <= len(spans) else ""
    return obj


def _prior_source(obj, history, notes, current):
    """Resolve an observation locally. Never expose a quote or guess between ties."""
    quote, change = obj.get("earlier"), obj.get("change")
    if not (isinstance(quote, str) and 4 <= len(quote.strip()) <= 80):
        return False, "none", -1
    matches = [("teacher" if h["role"] == "assistant" else "learner", -1)
               for h in history if quote in h["content"]]
    matches.extend(("note", i) for i, note in enumerate(notes) if quote in note)
    # A legacy assessment may locate an old relation without locating what
    # changed. It may inform teaching, but cannot qualify as an outcome.
    if (len(matches) != 1 or not isinstance(change, str) or not 2 <= len(change.strip()) <= 100
            or change not in formative._QUOTED.sub("", current)
            or any(change in row for row in [h["content"] for h in history] + notes)):
        return bool(matches), "none", -1
    return True, *matches[0]


def possible_reason(text):
    """A reason to reread, never evidence that the reasoning is valid."""
    return bool(re.search(r"因为|因此|所以|依据|根据|由此|由于|理由|从而|这说明|据此|我(?:用|按|把).{1,32}(?:得|算|乘|除|加|减)", formative._QUOTED.sub("", text)))


def _recheck(model, payload, text, parsed, result):
    """One additional reading of ambiguous evidence, never a vote for passing.

    A malformed or missing verdict is still missing. Asking the teacher to
    elicit a reason already supplied by the learner is an avoidable error.
    Do not regrade a located conflict or search for a more favorable verdict.
    """
    if not isinstance(parsed, dict) or not payload["spans"] or _REPORT.search(text):
        return None
    if result and (result["kind"] not in ("attempt", "unknown") or result["check"] == "conflict"):
        return None
    if not possible_reason(text):
        return None
    # No draft, previous verdict, profile or new materials in the second read.
    instructions = ("请先查找是否已经有理由，哪怕理由不成立或散布在不同句子中。"
                    "若有，选择一个最关键的依据片段、一个结论片段并分别检验。"
                    "仅陈述条件或提问不构成论证。没有证据时保留未知。")
    try:
        candidate = _observe(model, payload, instructions)
        located = _observed(text, candidate)
        if not located or located["kind"] not in _REASON:
            return None
        if result and parsed.get("origin") in ("assisted", "echo"):
            candidate["origin"] = parsed["origin"]
        if result and parsed.get("outcome") in ("correct", "incorrect") and candidate.get("outcome") != parsed["outcome"]:
            # Disagreement on a result suppresses credit, not the student's argument.
            candidate["outcome"] = "unknown"
            located["check"] = "unknown"
        return candidate, located
    except Exception:
        return None


def _observe(model, payload, emphasis=""):
    raw = model.chat(system=ASSESS if not emphasis else emphasis + ASSESS,
                     messages=[dict(role="user", content=json.dumps(payload, ensure_ascii=False))],
                     temperature=0, max_tokens=480)
    raw = re.sub(r"^`{3}(?:json)?\s*|\s*`{3}$", "", raw.strip())
    return _located(json.loads(raw), list(payload["spans"].values()))


def _observed(text, obj):
    if not isinstance(obj, dict):
        return None
    kind, related, check = formative._proposal(text, obj)
    if kind == "unknown" or check not in ("consistent", "conflict", "unknown"):
        return None
    quote = obj["evidence"].strip()
    basis = obj.get("basis")
    # A short answer (even one symbol) can accompany a complete explanation.
    # Check a separate contiguous reason before treating the turn as a bare guess.
    if (kind == "attempt" and obj.get("kind") in _REASON and isinstance(basis, str)
            and len(basis.strip()) >= 4 and basis in formative._QUOTED.sub("", text)):
        kind = obj["kind"]
    if kind in _REASON and (not isinstance(basis, str) or not 2 <= len(basis.strip()) <= 100
                            or basis not in formative._QUOTED.sub("", text) or (basis.strip() == quote and len(quote) < 6)):
        kind = "attempt"
        if check != "conflict":
            check = "unknown"
    return dict(kind=kind, evidence=quote, related=related, check=check, basis=basis)


def assess(model, text, intent, raw, history, notes, subject, prior):
    """Treat an assessor failure as missing evidence. Preserve explicit preferences."""
    history = [dict(role=h["role"], content=h["content"][:620], move=h.get("move", "none"))
               for h in history[-6:] if isinstance(h, dict) and h.get("role") in ("assistant","user")
               and isinstance(h.get("content"), str)]
    initial = formative.decide(text, intent, raw, history, notes, prior)
    if re.match(r"^(?:请问|老师|你好|，|、|\s)*(?:你是(?:谁|真人|人吗|薇依)|你叫什么|请介绍你自己)", text) and not _CLAIM.search(text):
        return formative.Decision(), Finding()
    if initial.signal == "assent" and formative._ASSENT.fullmatch(re.sub(r"[，。！!、,\s.]", "", text)):
        return initial, Finding("assent", "self_report", "observed")
    if initial.signal == "assent":
        # An unconfirmed planner guess cannot erase a substantive response
        # when the observer is unavailable.
        initial = formative.Decision()
    from services.response_scope import boundaries
    if boundaries(text).premise_only:
        return formative.Decision(), Finding()
    if formative.context_only(text):
        return initial, Finding("stuck", "uncertain", "observed")
    if initial.signal == "pause" or intent in ("support", "pause", "plan"):
        return initial, Finding(initial.signal)
    if _echo(text, history) and not (_JUST_ASK.search(text) or "？" in text or "?" in text):
        return formative.Decision("attempt", "probe" if initial.move != "wait" else "wait"), Finding("attempt", "reproduction", "observed")
    proposed, _, _ = formative._proposal(text, raw)
    if proposed == "assent":
        proposed = "unknown"
    # The planner's question/answer categorisation used to veto recognition
    # of tentative claims. Let the observer examine every substantive turn.
    # A lexical self-report is a lower bound only, never a correctness test.
    own_claim = not _REPORT.search(text) and _CLAIM.search(formative._QUOTED.sub("", text))
    payload = dict(subject=subject, current=text[:4000], history=history, notes=list(notes)[-3:])
    spans = _spans(text)
    payload["spans"] = {f"s{i}": part for i, part in enumerate(spans, 1)}
    arithmetic = dispatch("arithmetic", text).checks
    if arithmetic:
        payload["exact_sums_only"] = arithmetic
    result = None
    try:
        parsed = _observe(model, payload)
        result = _observed(text, parsed)
        reread = _recheck(model, payload, text, parsed, result)
        if reread:
            parsed, result = reread
    except Exception:
        # The user can still receive teaching. No fabricated fallback verdict.
        pass
    anchor, note_index = "none", -1
    # Task comparison is independent of correctness: even an invalid
    # inference can reveal a misconception across different applications.
    if (result and result["kind"] == "reason" and not history and notes
            and parsed.get("origin") == "independent"
            and parsed.get("warrant") in ("correct", "incorrect")):
        from services.transfer_link import locate
        link = locate(model, payload["notes"], payload["spans"])
        if link:
            parsed.update(link)
            result["kind"] = "transfer"
    if result and result["kind"] == "transfer":
        located, anchor, note_index = _prior_source(parsed, history, payload["notes"], text)
        if note_index >= 0:
            note_index += max(0, len(notes) - 3)
        if not located:
            # This may still be a reasoned answer, but there is no located
            # previous task against which to compare it.
            result["kind"] = "reason"
            result["related"] = False
    if not result:
        if initial.reflection == "reduce_support":
            initial = formative.Decision(initial.signal, initial.move, initial.previous)
        if own_claim and proposed == "unknown":
            return replace(initial, signal="attempt"), Finding("attempt", "uncertain", "observed")
        return initial, Finding(proposed, "uncertain" if proposed != "unknown" else "unobserved",
                                 "quoted" if proposed != "unknown" else "none")
    kind, check = result["kind"], result["check"]
    # Hearing a reason supersedes a general agreement, but never proves it.
    if kind == "assent" and not re.search(r"明白|懂了|理解了|知道了|学会|清楚了|对的|同意|是的|^好|^嗯", text):
        result.update(kind="attempt", check="unknown")
        kind, check = "attempt", "unknown"
    if own_claim and kind in ("stuck", "assent"):
        result.update(kind="attempt", check="unknown")
        kind, check = "attempt", "unknown"
    def observed(key, allowed):
        value = parsed.get(key)
        return value if value in allowed else "unknown"

    outcome = warrant = origin = "unknown"
    if kind in (*_REASON, "attempt"):
        outcome = observed("outcome", ("correct", "incorrect"))
        origin = observed("origin", ("independent", "assisted", "echo"))
    if kind in _REASON:
        warrant = observed("warrant", ("correct", "incorrect"))
        if _echo(result["basis"], history) and origin == "independent":
            origin = "assisted"
        if "unknown" in (outcome, warrant) and check == "consistent" and (
                "outcome" in parsed or "warrant" in parsed):
            result["check"] = check = "unknown"
    if "incorrect" in (outcome, warrant):
        result["check"] = check = "conflict"
    if False in arithmetic and kind in (*_REASON, "attempt"):
        result["check"] = check = "conflict"
        # A false sum is not enough to locate the error in the final claim.
        if outcome == "correct":
            outcome = "unknown"
    if kind == "assent":
        judgment = "self_report"
    elif check == "conflict":
        judgment = "conflict"
    elif kind == "attempt":
        judgment = "attempt"
    elif kind == "stuck" or check != "consistent":
        judgment = "uncertain"
    elif kind == "transfer" and (history or notes):
        judgment = "transfer_candidate"
    else:
        judgment = "reasoned"
    # An earlier reply that the learner merely repeats is never a second observation.
    if origin == "echo" or (kind in _REASON and _echo(result["evidence"], history) and _echo(
            result["basis"], history)):
        judgment = "reproduction"
        kind = "attempt"
        origin, anchor, note_index = "echo", "none", -1
        outcome = warrant = "unknown"
        result.update(kind=kind, check="unknown")
    if judgment not in ("transfer_candidate", "reasoned") and initial.reflection == "reduce_support":
        initial = formative.Decision(kind, "normal", initial.previous)
    if intent in ("feedback", "explain") and not _JUST_ASK.search(text):
        proposal = result
        if kind in _REASON and len(result["evidence"]) < 4:
            proposal = dict(result, evidence=result["basis"][:80])
        initial = formative.decide(text, intent, proposal, history, notes, prior)
        # For an explicit point of disagreement, address the first invalid
        # inference. A stand-alone worked example can obscure a correct substep.
        if judgment == "conflict" and initial.move in ("bridge", "probe"):
            initial = formative.Decision(kind, "normal", initial.previous)
    if initial.signal == "unknown" and kind in (*_REASON, "attempt"):
        initial = replace(initial, signal=kind)
    return initial, Finding(kind, judgment, "quoted", True, bool(arithmetic),
                            outcome, warrant, origin, anchor, note_index)
