"""Output constraints for one-to-one dialogue. Never publish an invalid draft."""
import re
from services.learner_memory import turn_preferences


class FormatError(ValueError):
    """A second complete reply also failed the requested output check."""

_LIMIT = re.compile(r"(?:不超过|控制在|最多|限于?|少于|至多|不多于|用)\s*([1-9]\d{0,3})\s*(?:个)?字|([1-9]\d{0,3})\s*字(?:之?内|以内)")
_HINT = re.compile(r"[。！!：:\n=＝]|[0-9]\s*/\s*[0-9]|\\(?:frac|dfrac)|答案是|结果是|所以|因此|解得|算出是|正确答案")
_NOT_PLAIN = re.compile(r"(?m)^\s*\||\|.+\||```|!\[|→.*→")

def limit(question):
    matches = list(_LIMIT.finditer(question))
    return min(4000, int(next(filter(None,matches[-1].groups())))) if matches else None


def instructions(grade):
    return (
        f"正在与学段为 {grade} 的学生一对一交流。学生本轮的目标和作答限制优先于备课提纲、历史偏好与示例。"
        "优先回应学生自己提出的判断。学生修正时，辨明哪里改对了、还应核查什么，不能把旧错误当成现在的观点。"
        "用学习者熟悉的情境提供恰好够用的帮助。先铺垫必要的先修概念，再让学生主动表达。"
        "只教当前一步，确实要求完整推导时给出全过程。不要固定追加定义、易错点、知识结构、练习或口号。"
        "若需回顾，使用同一问题的历史与摘要。核对原题时必须逐项追溯已知量，缺条件要明确说出缺什么，"
        "不得替学生假设数值、编造旧题或顺着学生报出的答案倒推条件。新设例题须明确标注。"
        "区分初值、变化量、结果，核对大小方向。若不确定原数字，仅做定性说明。量纲相同不代表建模合理，要区分运算与物理假设。不要混淆充分、必要与等价。数学推断不得用未经验证的类比补充结论。概率推断逐项核对先验和似然，区分单次证据与联合证据的作用。独立复算数值和单位再评价学生，区分已知量、学生的猜想和实际结论。不要把摘要当作证明。"
        "仅用自然、准确的中文作答。除非学生要求，仅在合适时留一个问题。禁止工具调用。"
    )


def respond(model, prompt, question):
    prefs = turn_preferences(question)
    ask = prefs.get('interaction') == 'ask'
    plain = prefs.get('format') == 'plain'
    max_chars = limit(question)
    count = re.search(r"(?<![0-9十])([一二三四五六1-6])句",question)
    sentences = ("一二三四五六".find(count[1])+1 or int(count[1])) if count else None
    # In a multi-part request, a one-sentence limit may apply to one part only.
    partial = count and re.search(r"另(?:外)?(?:请)?用|再(?:请)?用",question[:count.start()])
    first_part = count and re.search(r"然后|随后|接着|再(?:请|说|讲|解释|推导|给出|分析|回答|回到|讨论)|第二(?:部分|问)",question[count.end():])
    if first_part:
        partial = True
    stem = re.search(r"(?:只|仅)(?:发|给|要|出|提供|写|返回).{0,4}(?:题干|题目|迁移题|变式题|练习题)",question)
    if stem:
        ask = False
    no_exam = re.search(r"(?:先不|别|不要|不用|请勿)(?:再)?(?:出|给|留|布置)(?:新|练习|变式)?题",question)
    rules = []
    if sentences and not partial:
        rules.append(f"只写{sentences}句完整的话，每句用句号结束，不加标题或收尾。")
    if question.count("？")+question.count("?")>=2 or re.search(r"分别|调换顺序|并给出|逐项|依次|各问",question):
        rules.append("逐项清点本轮要求并逐一回答，先给各问结论再推导，不遗漏改变条件、调换顺序或独立性等追问。禁止用不相关的拓展代替本轮所问。")
    if first_part:
        rules.append(f"按顺序完整作答。仅开头的确认限{sentences}句。然后另起一段，依次回答其余各问，给出必要推导，不能只回答第一问。")
    elif partial:
        rules.append(f"分别回答两个要求，后一个要求用{sentences}句话完成，不展开演算。")
    if no_exam:
        rules.append("本轮仅澄清当前判断，不布置新题或变式。")
    if stem:
        rules.append("只发一道新题的题干，不提供提示、解答、作答要求之外的旁白或鼓励。")
    if ask:
        rules.append("只返回一个直接针对学生本次指定目标的启发式问句，已纠正的旧误区不能喧宾夺主，以问号结束，不超过120字。不要前言、答案、结论、算式、分数、示例、标题或第二个问题。")
    if max_chars:
        rules.append(f"正文连标点和公式最多{max_chars}个字符。直接回答，删除非必要内容和排版。")
    if plain:
        rules.append("只用文字，不画图表。")
    if not stem and prefs.get('interaction') == 'tell':
        rules.append("本轮不向学生提问。")
    system = prompt.system + '\n' + '\n'.join(rules)
    # A student requesting a probe should not have to defeat a full-lesson prompt.
    # Omit demonstrations and any numeric solution from retry instructions.
    if ask:
        system += ("\n最终输出只能是一句自然的中文问话。用文字代替具体数值或符号，"
                   "聚焦题设中的对象、比较关系或下一步理由。不要重复等式，不要替对方计算。")
    for attempt in range(2):
        from llm_api import ModelOutputError
        try:
            msg = model.chat(system=system, messages=[{'role':'user','content':prompt.user}],
                         temperature=.25 if not attempt else .05, max_tokens=400 if ask else 3500)
        except ModelOutputError:
            if attempt:
                raise
            system += "\n精简表述，保证各问都有完整的结论。"
            continue
        answer = msg.strip()
        errors = []
        if not answer or answer.startswith('{"tool_calls"'):
            errors.append("需要直接回答。")
        if ask and (len(answer)>120 or _HINT.search(answer)
                    or not re.fullmatch(r"[^?？]+[?？]", answer)):
            errors.append("只问一个短问题，不含答案、等式、复述或旁白。")
        if first_part and len(re.findall(r"[。？！]+",answer)) <= sentences:
            errors.append("刚才仅完成第一问，请继续回答后续问题。")
        if max_chars and len(answer)>max_chars:
            errors.append(f"上一稿过长。请压缩到{max(1, max_chars*3//4)}字以内，直接给出核心判断。")
        if plain and _NOT_PLAIN.search(answer):
            errors.append("移除所有图和表格。")
        if not stem and prefs.get('interaction')=='tell' and re.search(r"[?？]\s*$",answer):
            errors.append("请以完整陈述句结束，不得反问或布置问题。")
        if sentences and not partial and len(re.findall(r"[。？！]+",answer)) != sentences:
            errors.append(f"严格遵守{sentences}句话的限制。")
        if answer.count("$") % 2 or answer.count(r"\[") != answer.count(r"\]") or answer.count(r"\(") != answer.count(r"\)"):
            errors.append("公式必须闭合，检查后重写。")
        if re.search(r"(?:^|[一-龥，。；：])\[\d{1,3}\](?!\()", answer):
            errors.append("删除引文序号。")
        if not errors:
            if rules:
                prompt.trace['layers'].append('response_check')
            return answer
        system += '\n' + ''.join(errors)
        if ask:
            system += ("请重新构思一个不同的问题，完全不用数字、公式、冒号或特殊标记，"
                       "只在句尾用一个问号。不要问学生是否明白。")
    raise FormatError("未生成符合课堂要求的回答")
