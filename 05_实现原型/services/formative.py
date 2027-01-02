"""Turn-level formative feedback. No mastery scores or persistent learner labels."""
import re
from dataclasses import dataclass, asdict

SCHEMA = (
    "observation 只分析本轮学生本人作答，逐字摘取支持判断的连续原文（最多80字）。"
    "assent 仅自报明白，attempt 只报结果或猜测，reason 给出依据（包括给出两个条件并推出结果），revision 自行改正并说明理由，"
    "transfer 在新条件下尝试应用并给出理由，stuck 仍有障碍。提问、引用、转述、要求讲解选 unknown。"
    "related 仅指紧接上一轮同一关系。check 表示理由与题设和知识是否相符，缺依据选 unknown。"
    "分开核对数值和解释。数值正确不能证实附带推论，存在无依据的断言时不得给 consistent。"
    "教师说过的内容和旧摘要均不能证明学生掌握。仅说听懂属于自述。"
)
FIELD = ('"observation":{"kind":"unknown|assent|attempt|reason|revision|transfer|stuck",'
         '"evidence":"学生原文或空串","related":false,"check":"consistent|conflict|unknown"},')

GUIDES = {
    "wait": "只用一句不超过24字的话表示愿意等待。不要给任何建议、问题、提示、讲解、总结或时间限制。",
    "clarify": "无法还原原题。只用一个简短问题请对方补充最关键的题设，不猜原题、数值和结论。",
    "probe": "直接提出问题，省去对学生自述的评论，不向学生宣读判断标准。学生尚未说明依据。只问一个简短的开放问题，邀请其用自己的话表达关键关系。不要暗示结论、检验态度或给例子。",
    "bridge": "回到学生不明白的概念，解释当前这一步所依据的关系。"
              "把原题的运算留给学生。只说这一步，至多一个短问题，讲清后停下来。",
    "release": "先独立核对本轮理由和结论。只回应有证据的一处具体关系，只有理由足够时才肯定。猜测与已知情况相符时，明确说明还缺的前提。理由充分时只核对原有依据，不附加措辞纠正和转折，若有错仅指出最先出错的一步，"
               "条件不足则指出不能判断的原因。简短回应，不提问、不追加练习、不再推导，不评价整体能力或掌握程度。",
}
_ASSENT = re.compile(r"(?:嗯+|哦+|好[的吧]?|我?(?:听?懂了|明白了|理解了|会了|知道了)|原来如此|谢谢)+")
_STUCK = re.compile(r"(?:我|嗯|但|可是|还是|仍然|依旧|仍|有点|真|完全|这一步|这里|也)*(?:不懂|没懂|没听懂|不会|不明白|想不到|不知道|说不出来|讲不出来|想不出来|不理解|没明白|卡住了|不会说)[啊呢呀了]*")
_SELF = re.compile(r"(?:让我|我(?:想|要|先|来|再|想先)?)(?:先|再)?自己(?:先|再)?(?:想|试|思考|算|写|推|做|说|找答案|找出解法)|先别(?:说|讲|提示|回答)(?!出?答案|解题|结论)|等我(?:一下|一会)|先让我(?:想|试|说)|给我点时间")
_ASK = re.compile(r"请(?:你|帮|问|给|说|解释|讲|继续|提示|判断|分析|核对)|完整|详细|帮我|直接|举例|问我|提问|提示一下|给(?:我)?.{0,5}(?:线索|提示)|怎么|如何|为什么|对吗|[?？]")
_QUOTED = re.compile(r'“[^”]*”|「[^」]*」|"[^"]*"|‘[^’]*’|《[^》]*》|\x60[^\x60]*\x60')
_SIGNALS = ("assent", "attempt", "reason", "revision", "transfer", "stuck")


@dataclass(frozen=True)
class Decision:
    signal: str = "unknown"
    move: str = "normal"
    previous: str = "none"
    reflection: str = "none"

    def public(self):
        return asdict(self)


def wants_space(text):
    raw = _QUOTED.sub("", text)
    if re.search(r"翻译|怎么说|怎么表达|什么意思|他说|她说|不想自己|别让我|不要让我|我自己想(?:好了|出来|到|的)|我自己(?:试|算|写|做|说)(?:了|完|出|的|过)", raw):
        return False
    raw = re.sub(r"(?:他|她|别人|同学|老师|家长)(?:希望|要求|想让|建议|叫|让)我[^，。！？]*", "", raw)
    if not _SELF.search(raw) or re.search(r"让我自己(?:说出|回答|找出|给出).*(?:问题|理由|结论)", raw):
        return False
    # "给一点提示让我自己做" still asks for help. A later withdrawal wins.
    request = re.sub(r"(?:不用|别|不要|无需|不必)(?:再)?(?:给我|给)?(?:提示|线索|回答|问我|讲解|说)", "", raw)
    request = re.sub(r"(?:不用|别|不要|无需|不必)(?:再)?(?:问我|提问)", "", request)
    # An embedded question describes the learner's own thinking.
    request = re.sub(r"自己(?:先|再)?(?:想想|想一想|想|思考|琢磨)(?:一下)?(?:怎么|如何|为什么)", "自己思考", request)
    return not _ASK.search(request) or bool(re.search(r"(?:算了|等等|改主意了).{0,8}" + _SELF.pattern, raw))


def _proposal(text, raw):
    if not isinstance(raw, dict):
        return "unknown", False, "unknown"
    quote, kind = raw.get("evidence"), raw.get("kind")
    if (kind not in _SIGNALS or not isinstance(quote, str) or not 1 <= len(quote.strip()) <= 80
            or quote not in _QUOTED.sub("", text) or re.search(r"老师说|同学说|他认为|她认为|照抄|原话是", text)):
        return "unknown", False, "unknown"
    if kind in ("reason", "revision", "transfer") and len(quote.strip()) < 4:
        kind = "attempt"
    return kind, raw.get("related") is True, raw.get("check")


def context_only(text):
    """A context-free expression of difficulty belongs in the current exchange."""
    return bool(_STUCK.fullmatch(re.sub(r"[，。！!,、\s.]", "", text)))


def decide(text, intent, raw, history=(), notes=(), prior_intent=""):
    """Use scoped history only. Neither summaries nor model output grant credit."""
    if wants_space(text):
        return Decision("pause", "wait")
    if intent not in ("explain", "feedback", "clarify", "pause", "support", "review"):
        return Decision()
    compact = re.sub(r"[，。！!、,\s.]", "", text)
    follow = bool(history and prior_intent in ("explain", "feedback", "review"))
    kind, related, check = _proposal(text, raw)
    if _ASSENT.fullmatch(compact) or _STUCK.fullmatch(compact):
        kind = "assent" if _ASSENT.fullmatch(compact) else "stuck"
        related = True
        check = "unknown"
    elif intent in ("pause", "support", "review"):
        return Decision()
    elif (not history and not notes and re.fullmatch(
            r"(?:上次|上回|之前|刚才)[^0-9=，。]{0,15}题(?:的答案|答案|结果)?(?:是多少|怎么算|怎么做|呢|是什么|还记得吗)[？?。]?", text)):
        return Decision(move="clarify")
    elif (intent == "feedback" and re.search(r"(?:理由成立|思路对|推理正确|这样对)吗[？?]?$", text)
          and not _ASK.search(text.rstrip("？?").removesuffix("对吗"))):
        # A learner asking only for verification should get a local check,
        # even when their usual preference is for a hint.
        return Decision(kind, "release")
    elif _ASK.search(text) or re.search(r"不用问|别问|不必问|不要问|换个话题|别提示|别说|只要|只说|只告诉我|暂时别算|各有多少|还记得|有几个|是多少|讲解|复习|安排|计划|给出|出题", text):
        return Decision()
    # A short extracted quote may contain only the result. Inspect the whole
    # utterance for the relation the student actually supplied, never for a grade.
    own = _QUOTED.sub("", text)
    if (kind in ("attempt", "unknown", "reason", "revision", "transfer")
            and not re.search(r"老师说|同学说|他认为|她认为|照抄|原话是|转述|据说|例题|假如|假设", own)
            and re.search(r"(?:因为|由于|根据|由).{4,160}?(?:所以|因此|可知|得到|推出).{2,}", own)
            and not re.search(r"因为(?:我觉得|我会|我猜|感觉|不知道|老师)", own)):
        from services.gas_exchange import rate_relation
        verified = rate_relation(own)
        if kind == "attempt" or verified is not None:
            if kind in ("attempt", "unknown"):
                kind = "reason"
                check = "conflict" if check == "conflict" else "unknown"
            if follow and re.search(r"换一|换成|改成|另一|再看", own):
                kind = "transfer"
            # A correct subtotal cannot certify the rest of the explanation.
            if verified is False:
                check = "conflict"
    if kind == "unknown":
        return Decision()
    last = history[-1].get("move", "none") if follow and related else "none"
    if last not in GUIDES and last != "normal":
        last = "none"
    if kind == "assent":
        if not follow or not related or last in ("probe", "release") or "谢谢" in text:
            return Decision(kind, "wait")
        return Decision(kind, "probe", last)
    if kind == "stuck":
        if not follow or not related:
            return Decision(kind, "normal" if intent == "support" or notes or len(compact)>12 else "clarify")
        retry = last in ("probe", "bridge")
        return Decision(kind, "bridge", last, "retry_with_example" if retry else "none")
    if follow and kind in ("reason", "transfer", "revision"):
        # Verbatim reproduction is not independent evidence.
        def compact_text(value):
            return re.sub(r"[\W_]+", "", value).casefold()
        statement = compact_text(text)
        if len(statement) >= 6 and any(statement in compact_text(item.get("content", ""))
                                       for item in history if item.get("role") == "assistant"):
            return Decision("attempt", "probe" if last != "probe" else "wait", last)
    if check == "conflict":
        return Decision(kind, "bridge", last)
    if kind == "attempt":
        return Decision(kind, "probe", last)
    reduced = last in ("bridge", "probe") and check == "consistent"
    return Decision(kind, "release", last, "reduce_support" if reduced else "none")


def issue(move, answer, earlier_requests=()):
    # A self-report invites independent explanation. Don't supply the
    # calculation before asking for it, even if it appeared in a prior turn.
    if move == "probe" and (
            re.search(r"\d\s*[/×÷=＝]|\\(?:frac|times|div)\b|所以(?:答案|结果)|已经掌握", answer)
            or (len(answer) > 85 and not re.search(r"[?？]|请你|说说|试着", answer))):
        return GUIDES[move]
    if move == "bridge" and re.search(r"净(?:吸收|变化)(?:量)?(?:是|就是|相当于|等于)[“「]?余额(?!的?变化|的?增加|的?增量)", answer):
        return "把净吸收类比为同一时段内余额的变化，不能把它直接等同于余额。"
    if move == "bridge" and earlier_requests:
        # Allow a worked example with different data, never calculate on the
        # original pair of quantities in the middle of handing back the turn.
        number = r"\d+(?:\.\d+)?"
        pairs = re.findall(f"({number})\\s*[＋+－−×÷*/-]\\s*({number})", answer)
        for request in earlier_requests:
            values = set(re.findall(number, request))
            if any(a in values and b in values for a,b in pairs):
                return "换一种方式说明一个先修关系，暂不代入原题数字或给出算式。"

    if move == "wait" and (len(answer)>24 or re.search(r"[？?：:\d=]|先看|试着|记得|注意|想想|可以先|想一想|提示是|考虑|不妨", answer)):
        return GUIDES[move]
    if move == "release" and (re.search(r"[?？]|再试|练习|你已经|完全掌握|彻底理解|请你", answer)):
        return GUIDES[move]
    if move == "bridge" and (len(re.findall("[?？]", answer))>1 or re.search(r"最终答案|答案是|解得|你已经掌握", answer)):
        return GUIDES[move]
    return ""
