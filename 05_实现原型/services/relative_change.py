"""Exact, conditional checks for a comparison, independent of teacher drafts."""
from fractions import Fraction
import re

_COMPARISON = re.compile(r"百分(?:之|比|数)|[％%]|增幅|降幅|增减率|增长率|变化率|涨幅|跌幅")
_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_CONTINUE = re.compile(r"刚才|原来|两种|上次|两个方向|反过来|对调|互换|倒过来|这(?:里|个|两)|刚刚|前后|更正")
_SKIP = re.compile(r"[-−负/÷]|[0-9],[0-9]|[0-9][eE]|百分之|百分点|[0-9]\s*[:：]\s*[0-9]")


def _pair(text):
    if _SKIP.search(text):
        return ()
    values = []
    for m in _NUMBER.finditer(text):
        if len(m[0]) > 12:
            return ()
        if text[m.end():].lstrip().startswith(("%", "％", "年")):
            continue
        if m[0] not in values:
            values.append(m[0])
    return values


def checks(scope):
    """Never infer units, chronology or truth from the order of two numbers."""
    if not scope or not _COMPARISON.search(scope.current):
        return ""
    values = _pair(scope.current)
    if len(values) < 2 and _CONTINUE.search(scope.current) and not _SKIP.search(scope.current):
        for turn in reversed(scope.dialogue):
            if turn.get("role") in ("学生发言", "user"):
                # Only an adjacent, student-provided pair. Never merge turns.
                values = _pair(turn.get("text",""))
                break
    if len(values) != 2:
        return ""
    a,b = map(Fraction, values)
    if a <= 0 or b <= 0 or a == b:
        return ""

    def delta(start, end):
        return f"从{start}到{end}的相对变化率为{(end-start)*100/start}%"
    return ("内部算术核对，只有量纲相同且确实比较这两个量时才适用。"
            + delta(a,b) + "，" + delta(b,a)
            + "。分数表示精确值，负号表示减少。依学生最新陈述选择方向，分别核对改动后的说法和数值。"
            "这些运算不能证明学生采用了什么方法。学生只要正误判断时，保留计算过程和结果。")
