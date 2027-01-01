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
