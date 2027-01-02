"""Conservative Chinese proofreading for the one-to-one classroom.

The chat request and all non-prose evidence stay untouched. A local repair runs
before final validation. Never pass an already validated reply to a free rewrite.
"""
from __future__ import annotations

import re
from services import chinese_usage, chinese_expression

GUIDE = chinese_usage.USAGE + (
    "中文讲解使用准确的学科术语和完整自然的句子，明确主语、谓语、动宾搭配、代词所指和推理条件。"
    "从学生正在讨论的对象出发，直接解释关键关系。学生要求类比，或类比确实能说明这个关系时，才说明两者的对应与限度。"
    "不要臆测学生的心理、替学生编造两种困惑让他选择，或为了互动在结尾强行提问。"
    "尊重本轮指定的语言和文体。保留引文、原句、公式、单位、程序和题设原貌。"
)

# Protect whole blocks, including CJK in an equation, a program or an example.
_LITERAL = re.compile(
    r"```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`|"
    r"\$\$[\s\S]*?\$\$|\$[^$\n]+\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|"
    r"“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|«[^»]*»|\"[^\"\n]*\"|"
    r"(?m:^[ \t]*(?:>|(?:原文|原句|学生原话|译文|例句|待改句|病句)[：:]).*$)|"
    r"[A-Za-zÀ-ɏ\u0300-\u036f0-9]+(?:[-'’./][A-Za-zÀ-ɏ\u0300-\u036f0-9]+)*"
)
_EXACT = re.compile(r"原样(?:返回|抄写|输出|复述|保留)|逐字(?:引用|复述|返回|抄写)|一字不改|照抄")
_PREFIX = re.compile(
    r"^(?:好的呢|说白了|简单来说|敲黑板|划重点|重点来了|给你划个重点|"
    r"一句话总结|一句话记住|没错没错|你太棒了|你真棒|真棒|太棒了|你很棒|"
    r"太给力了|稳了|拿捏了|妥了|太赞了|冲鸭)[！!,，。:：\s]+(?=\S)"
)
_REPAIRS = (
    ("请你自己先试着想一下", "请你先独立思考"),
    ("这里我们需要注意的是", "这里需要注意的是"),
    ("我们来进行一个比较", "我们来比较"), ("进行一个判断", "作出判断"),
    ("我们来拆一下这个问题", "我们可以分步分析这个问题"),
    ("我们先来算一下", "我们先计算"), ("我们先算一下", "我们先计算"),
    ("我们来想一想", "请你思考"),
    ("我们来做一个分析", "我们来分析"), ("我们进行一个分析", "我们分析"),
    ("我们要做的就是", "我们需要"), ("我们需要去进行", "我们需要进行"),
    ("这道题的解题思路是这样的", "这道题可以按以下步骤求解"),
    ("最直觉的角度", "最直观的角度"), ("最直觉的方法", "最直观的方法"),
    ("你可以试着去", "你可以尝试"), ("你可以先算一下", "你可以先计算"),
)
_DIRECTIVE = re.compile(r"(^|[。\n！？])([ \t]*)(先算一下|先想一想|先看一下)(?=[\u4e00-\u9fff])")
_VERB = {"先算一下": "请你先计算", "先想一想": "请你先思考", "先看一下": "请你先观察"}


def proofread(text, question, *, opening=False):
    from language_refiner import fix_known_gaffes

    # No transformations when the entire task is a literal transcription.
    if _EXACT.search(question):
        return text, {"checked": True, "protected": True, "revised": False}

    def prose(span):
        if not re.search(r"[\u4e00-\u9fff]", span):
            return span
        if start == 0:
            span = _PREFIX.sub("", span)
        if opening:
            span = chinese_expression.address_learner(span, initial=start == 0)
        span = chinese_usage.correct(fix_known_gaffes(span), question)
        span = re.sub(r"我们先来看看(?=.{0,18}(?:为什么|为何|哪|怎么|怎样|如何|原因|是否))", "我们先分析", span)
        span = span.replace("我们先来看看", "我们先看")
        for original, replacement in _REPAIRS:
            span = span.replace(original, replacement)
        return _DIRECTIVE.sub(lambda match: match[1] + match[2] + _VERB[match[3]], span)

    out, start = [], 0
    for match in _LITERAL.finditer(text):
        out.extend((prose(text[start:match.start()]), match[0]))
        start = match.end()
    out.append(prose(text[start:]))
    final = "".join(out)
    return final, {"checked": True, "protected": bool(start), "revised": final != text}


def sentence_count(text):
    """Count common French and Chinese sentence endings, excluding decimal points."""
    return len(re.findall(r"[。！？!?]+|\.(?=\s|$)", text))


def french_only(question):
    if re.search(r"(?:然后|再|并|另|附|同时|接着).{0,6}中文|(?:用|以)中文(?:解释|翻译|说明)", question):
        return False
    return bool(re.search(
        r"(?:只|仅|全程|全部|一律|纯)(?:请)?(?:使?用|以|说|写)?(?:简单的?|初级的?|A[12](?:水平的?)?)?法[语文]|"
        r"法[语文].{0,15}(?:不要|不用|不加|禁止|不能有)(?:附带|使用|出现)?中文|"
        r"(?:seulement|uniquement|exclusivement) en français|en français (?:seulement|uniquement)|french only",
        question, re.I))


# Only discard labels attached to a foreign-language example. A complete
# Chinese explanation or judgment after a colon is still part of the budget.
_LABEL = re.compile(
    r"(?m)^[ \t>•*#\-]*(?:\d+[.、)]\s*)?(?:你的|您的|学生的?)?"
    r"(?:法语|英文|英语|法文|正确的?|修改后的?|改正后的?|纠正后的?|修订后的?|更正后的?){0,3}"
    r"(?:原句|原文|句子|说法|表达|译文|写法|答案|改句|改写|版本|纠正|更正|修正|修改|正确句|改正|示范|示例)"
    r"(?:是|为)?[* \t]*[：:][* \t]*(?=[“「『«'\"’\s]*[A-Za-zÀ-ɏ])")


def chinese_comment_count(text):
    """A label or a foreign quotation alone does not constitute a Chinese sentence."""
    stripped = _LABEL.sub("", text)
    parts = re.split(r"[。？！!?]|\.(?=\s|$)", stripped)
    return sum(bool(re.search(r"[\u4e00-\u9fff]", part)) for part in parts)

def expression_review(text, question, **context):
    """Return an editorial suggestion with provenance-bearing text masked."""
    if _EXACT.search(question):
        return None
    return chinese_expression.inspect(_LITERAL.sub("□", text), question, **context)


def prose_issue(text, question):
    """Regenerate conspicuous boilerplate, never invent missing sentence elements."""
    if _EXACT.search(question):
        return ""
    plain = _LITERAL.sub("□", text)
    problem = chinese_usage.issue(plain)
    if problem:
        return problem
    # Explicitly cited examples can illustrate a disputed usage. Do not
    # suppress the grammar checks above for a whole bilingual explanation.
    if re.search(r"分析语病|仿写|模仿|原句|口语化|翻译|举例说明病句", question):
        return ""
    # Distinguish diagnosing an unreported dilemma from contrasting real
    # alternatives in a problem. Quoted examples and requested choices survive.
    if (not re.search(r"二选一|给.{0,4}选项|供我选|猜猜|帮我判断.{0,8}(?:哪里|哪一步)", question)
            and re.search(r"(?:你(?:现在|目前|真正|究竟|具体|主要|最|觉得|是|的|还|到底|所){0,4}"
                          r"(?:卡在|卡住|没弄懂|困惑|不清楚|不明白|纠结|疑惑)|让你困惑)"
                          r"[^。！？?\n]{0,65}还是[^。！？?\n]{1,65}[？?]", plain)):
        return "去掉替学生设想的两种困惑。直接回应已知问题，若确实缺少条件，简短询问缺失的信息即可。"

    if re.search(r"一招秒杀|拿捏这|稳稳拿下|底层逻辑就是|彻底搞定|你已经完全掌握|"
                 r"只需记住这个万能|(?:^|[。！？])(?:先|再|最后)?[算看想套代求证推记背][！。](?:$|[^□])|"
                 r"进行一个(?:推导|理解|把握|思考)|对这个问题的解决进行", plain):
        return "请明确说明要分析的对象和具体关系。把孤立的命令、口号或不当的动宾搭配改为语意完整的教学短句。"
    return ""
