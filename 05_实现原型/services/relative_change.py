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
        direction = "增加" if end > start else "减少"
        return f"从{start}到{end}，以{start}为基数，{direction}了{abs(end-start)*100/start}%"
    # If there is a single explicit direction, give the draft and reviewer
    # the corresponding operation, never a competing number of opposite sign.
    up = bool(re.search(r"增长|上升|增加|增幅|提高|多|长|高|涨", scope.current))
    down = bool(re.search(r"下降|减少|降幅|降低|少|短|低|跌", scope.current))
    pair = sorted((a,b), reverse=down)
    both = bool(re.search(r"对调|互换|方向|前后|分别|对比|两次|为什么", scope.current))
    if not both:
        change = re.search(r"(?:改成|换成|改为|应为)[“‘「 ]?(多|少|短|长|增加|减少|高|低)",scope.current)
        if change:
            up = change[1] in {"多","长","增加","高"}
            down = not up
            pair = sorted((a,b), reverse=down)
        if up != down:
            return ("独立复算。仅当题中确实比较同种量且方向相符时适用。" + delta(*pair)
                    + "。反向比较的基数不同。请对照学生本轮主张的方向和百分数，不能沿用原判断。")
    return ("内部算术核对，只有量纲相同且确实比较这两个量时才适用。"
            + delta(a,b) + "，" + delta(b,a)
            + "。分数表示精确值。依学生最新陈述选择方向，分别核对改动后的说法和数值。"
            "这些运算不能证明学生采用了什么方法。学生只要正误判断时，保留计算过程和结果。")
