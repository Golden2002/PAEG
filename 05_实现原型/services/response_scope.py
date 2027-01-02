"""Turn-local boundaries. A negative constraint is never a request to quiz.

No model output, history, stored profile or earlier topic supplies authority
for these flags. There is deliberately no mandatory single teaching intent.
"""
from dataclasses import dataclass
import re

_QUOTED = re.compile(r'“[^”]*”|「[^」]*」|"[^"]*"|‘[^’]*’|《[^》]*》|\x60[^\x60]*\x60')
_DEFER = re.compile(r"(?:不要?|不用|无需|不必|别|请勿|先不|暂不)(?:直接|再|替我|帮我|急着|急于|先|给我|把)?"
                    r"(?:给出?|告诉我|公布|说出?|揭晓|写出?|算出?|计算|提供|透露|展示|推导出?)?(?:最终|最后|具体|正确|完整|标准|的){0,3}(?:答案|结论|结果|解答|解法|解题过程)"
                    r"|(?:暂时|先)?(?:不要|不用|别|不必|先不|暂不)(?:再|直接|替我|帮我)?(?:计算|算出?|求解|解题)(?!错|对|法)")
_COMPARE = re.compile(r"区别|差别|异同|比较|辨析|有何不同|有什么不同|分别.{0,8}(?:意思|适用)")
_VERBATIM = re.compile(r"(?:复述|重述|回忆|回顾|找回|还原|列出|提醒我|告诉我).{0,12}(?:题设|原句|原话|条件|数值|数据|单位|前提|已知量|补充|改动)"
                       r"|(?:刚才|上次|当时|前面|之前|最后).{0,10}(?:给出|补充|更正|修改|提供|改了).{0,7}(?:什么|哪些|哪一|多少)")
_UPDATE = re.compile(r"(?:更正|补充|抄错|写错|读错|看错|订正|改正|记错|重新读).{0,10}(?:题设|条件|题干|数字|数值|已知量|数据|题目|原题)|"
                     r"(?:请|只|先)?(?:记住|记录|记下|更新).{0,6}(?:更正|修正|变化|变动|改动|补充)")
_REASON = re.compile(r"因为|由于|既然|所以|因此|由此|据此|可见|推出|意味着|说明|我认为|我觉得|理由|得出|从而|[?？]")

@dataclass(frozen=True)
class Boundaries:
    defer_solution: bool
    compare: bool
    recall_facts: bool
    premise_only: bool
    self_check: bool

    def guidance(self):
        if self.self_check:
            yield "学生想自己检查或尝试。请指出判别依据或第一步，保留最后的判断、名称和计算，不演示完整过程。学生已经独立说明理由时，只核实该理由，不另出练习。"
        if self.defer_solution:
            yield "只完成学生请你做的部分。保留已经给出的条件，不提前公布待求结果。要求不公布答案并不意味着要你反问。"
        if self.recall_facts:
            yield "按原话核对学生提供或更正的条件，先回答所问的事实。不能用推算的结果、教师举例或建议替代原始记录。"
        if self.compare:
            yield "先说明学生给出的说法或做法有何区别及各自的适用条件。学生保留写作权时，无须代写、出题或强行纠错。"
        if self.premise_only:
            yield "这次只更新题设。确认最新条件，保持其他条件不变，不据此评价学生的推理。"


def withholds_condition(text):
    """Resolve the polarity of a withheld intermediate step clause by clause.

    A request to check a verdict can coexist with a request to withhold
    its justification. An embedded 'tell me' must not cancel negation.
    """
    reserved = False
    for clause in re.split(r"[,，。；;!！?？\n]", _QUOTED.sub("", text)):
        if re.search(r"不(?:要|用|必|需|许)|别|请勿|勿|暂不|先不", clause):
            if re.search(r"条件|判据|依据|规则|方法|步骤|中间量|关键|证明|推导|缺少|缺的|公式|变量|判别式", clause):
                if not re.search(r"(?:不要|别|不用)(?:只|仅)|不用保留|别隐瞒|不要省略", clause):
                    reserved = True
        elif re.search(r"只(?:需|要)?(?:提醒|提示|告诉我|指出).{0,9}(?:核对|检查|方向|思路)",clause):
            reserved = True
        elif re.search(r"(?:现在|改为|还是|直接|请|再|然后).{0,4}(?:给出|讲解|告诉我|说明|写出|解释)", clause):
            reserved = False
    return reserved


def boundaries(text):
    clean = _QUOTED.sub("", text)
    defer = False
    for clause in re.split(r"[,，。；;!！?？\n]", clean):
        if _DEFER.search(clause):
            defer = True
        elif re.search(r"(?:现在|改为|还是|直接|然后|再)(?:请|要)?(?:给出|算出|计算|公布|求出|告诉我|写出)", clause):
            defer = False
    return Boundaries(defer, bool(_COMPARE.search(clean)), bool(_VERBATIM.search(clean)),
                      bool(defer and _UPDATE.search(clean) and not _REASON.search(clean)),
                      bool(re.search(r"我(?:能|想|可以|来|打算|要)?.{0,12}自己(?:检查|验证|找|试|列式|判断|画|算|推)|该先看哪里|怎样检查这一步|如何自己", clean)
                           and not re.search("不想自己|不要让我|别让我|请直接|直接给|完整推导|我自己.{0,5}(?:过|了|完)", clean)))


# The learner may ask for a verdict without ceding the reasoning. Never
# interpret a request inside a quotation as a limit on the teacher's answer.
_VERDICT = re.compile(
    r"(?:只|仅)(?:需|要|想|用|请|先|你|帮我|给我|告诉我|说|判|判断|回答|核对|确认|看){1,6}"
    r"[^，。！？；]{0,13}(?:对不对|正确与否|正误|对错|是否正确|对还是错|能否成立|是否成立)"
    r"|(?:只|仅)(?:回答|说|判断|判定|核对|判|告诉我).{0,6}(?:对|错)[或和、](?:对|错)")
_MORE = re.compile(r"(?:再|并|也|现在|请|同时|还要|还想|然后|接着|最后)(?:你|帮我|给我|一下|把.{0,12})?(?:解释|说明|讲|算|写|分析|给出|告诉我为什么)")


def verdict_only(text, dialogue=()):
    current = _QUOTED.sub("", text)
    if re.search(r"(?:不|别|不要|不能)(?:只|仅)|为什么|如何|怎么|给出理由|展开|讲透",current):
        return False
    if _MORE.search(current):
        return False
    if _VERDICT.search(current):
        return True
    # Carry this boundary only into an immediately adjacent correction.
    if not re.search(r"看反|写反|弄反|搞反|看错|弄错|改成|改为|更正|订正", current):
        return False
    if not re.search(r"对吗|对不对|正确吗|成立吗|可以吗", current):
        return False
    for turn in reversed(dialogue):
        if turn.get("role") in ("学生发言","user"):
            return verdict_only(turn.get("text",""))
    return False


VERDICT_GUIDE = ("学生只要求判断正误。独立核实当前说法，只交付判断，保留理由、提示和计算。"
                 "若信息确实不足或有多项判断，请简要指出哪一项无法判断或分别说明正误。")


def explains_verdict(text):
    return bool(re.search(r"因为|所以|原因|理由是|应该用|分母|基准|计算|换句话|[＝=×÷]|"
                          r"[。！][^\s]|[，,](?:但|这|你|原|实际|应)|\n\s*\S", text.strip()))


def render_verdict(answer):
    """Select a complete verdict before factual review, never a conditional fragment."""
    if re.search(r"但|不过|除非|条件是|只有|不一定|如果|前提|假如|其余|前半|后半|一部分|无法|不能确定|还要看|并非|未必|要看", answer):
        return answer
    first = re.match(r"^\s*(?:\*\*)?((?:你(?:的)?(?:判断|说法|答案|结论|计算|这句话))?(?:是)?"
                     r"(?:完全)?(?:正确|错误|不正确|不成立|成立|不对|对|错)(?:的|了)?)(?:\*\*)?[。！]"
                     r"(?:\*\*)?\s*(?=\S)",answer)
    if not first:
        return answer
    tail = answer[first.end():]
    if re.search("更正|不对|错误|不成立|不正确|算错|有误|说错|应改|漏掉|再想|重新判断|[？?]",tail):
        return answer
    return first[1]+"。"


def feedback_goal(text):
    """Identify a request to judge work while preserving ownership of the reason.

    The returned instruction scopes the teacher's task, not the subject or
    the verdict. The model must still assess the submission from evidence.
    """
    from services.dialogue_strategy import self_revision
    own = _QUOTED.sub("", text)
    if not (re.search(r"判断|核对|对不对|对吗|理由|根据|成立|判一下|分析结果|正误|够不够|充分", own)
            and re.search(r"因为|依据|根据|理由|规则|条件|所以|推理|论证|证明", own)):
        return ""
    # Last explicit change of mind wins. Do not inherit this across turns.
    if re.search(r"(?:现在|还是|改为|然后|接着)(?:请|你|直接|再|给我|帮我){0,4}(?:讲解|给出|写出|解释|说明)", own):
        return ""
    hint = bool(re.search(r"只.{0,5}(?:提示|思路|检查)|给.{0,6}(?:提示|思路)", own))
    edit = self_revision(own)
    silent = bool(re.search(r"(?:不用|不必|不要|暂不|别|无需).{0,5}(?:提示|线索|提醒)|"
                            r"(?:自己|留给我).{0,4}(?:找|判断|想一想)|(?:先别|不要|别).{0,5}(?:告诉我|说出|说明|比较)", own))
    if not (edit or withholds_condition(own) or silent):
        return ""
    if re.search(r"不用自己|无需自己|不想自己|不要只|不必只", own):
        return ""
    goal = ("按本轮要求分别判断学生提出的结论是否正确、所给理由是否充分。"
            "先独立使用题目已给的全部条件核对，学生的论证不充分不代表无法判断结论。"
            "只提交一句简短、完整的中文判断，明确指出各项正误，不复述题目或给出推导、反例、候选答案、数值和决定性规则。")
    if hint or (edit and not silent):
        goal += ("可以另加一句极短的检查建议，只指出一个确实有用的观察对象或检查方式，"
                 "不说判断标准、条件或解法，不以二选一的方式给出答案。")
    return goal
