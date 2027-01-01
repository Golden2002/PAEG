"""Turn-local, read-only tools. Code controls dispatch, budget and type of the results."""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from types import MappingProxyType

# Match an entire standalone calculation only. No evaluation of source code,
# symbols, exponents, approximate values, intervals or measures.
_NUMBER = r"[0-9]{1,10}(?:\.[0-9]{1,6})?%?"
_SUM = re.compile(rf"({_NUMBER})((?:[+-]{_NUMBER}){{1,5}})=(-?{_NUMBER})")
_TERMS = re.compile(rf"[+-]{_NUMBER}")
_SKIP = re.compile(r"例错|错例|有误|错误|不对|不成立|近似|假设|假如|约等|约为|能否|是否|判断|改错|纠错|错误示范|[?？]")


@dataclass(frozen=True)
class Result:
    tool: str
    checks: tuple[bool, ...] = ()
    guide: str = ""


def _number(token):
    return Fraction(token.removesuffix("%")) / (100 if token.endswith("%") else 1)


def _arithmetic(text, judgment):
    # Keep all quoted material, code and math with markup out of this simple parser.
    if re.search(r"\d[\s,，]+\d", text) or re.search(r'["“”「」『』\x60<>]|~~~', text) or _SKIP.search(text):
        return Result("arithmetic")
    results = []
    for part in re.split(r"[。，,：:；;\n！!]", text)[:40]:
        value = re.sub(r"[ \t]", "", part.translate(str.maketrans("＋－−＝％", "+--=%")))
        expr = _SUM.fullmatch(value)
        if expr:
            total = _number(expr[1]) + sum(map(_number, _TERMS.findall(expr[2])))
            results.append(total == _number(expr[3]))
        if len(results) == 4:
            break
    return Result("arithmetic", tuple(results))


def _counterexample(text, judgment):
    """Dispatch a countermodel search instruction. It is not a proof receipt."""
    if judgment in ("conflict", "transfer_candidate", "uncertain") or re.search(
            r"必然|一定|总是|是不是|说明了|只能|唯一|所有|充分|必要", text):
        return Result("counterexample", guide=(
            "在回答前尝试构造满足同一题设却改变结论的情形。若存在这样的情形，只说清缺少的条件。"
            "若学生已经给出有效反例，只核对该反例。"))
    return Result("counterexample")


_PLUGINS = MappingProxyType({"arithmetic": _arithmetic, "counterexample": _counterexample})


def dispatch(name, text, judgment="unobserved"):
    """Two bounded pure computations. Untrusted text cannot select or install a tool."""
    if name not in _PLUGINS:
        raise ValueError("未知的教学工具")
    if len(text) > 8000:
        return Result(name)
    return _PLUGINS[name](text, judgment)
