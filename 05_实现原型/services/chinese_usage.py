"""Contextual Chinese usage checks for original prose, never student quotations."""
import re
from services.chinese_expression import PRINCIPLES

USAGE = PRINCIPLES + (
    "并列分句变换主语时写清所指。区分转述和推论，注意修饰范围。"
)
LISTENING = (
    "你是人工智能教师爱弥儿。学生愿意告诉你一件事。如果他还没讲完，简短回应便可，不要抢先替他概括经历。"
    "学生只希望有人倾听时，尊重他继续讲述或暂时停下的自由。主动求助时再给切实的建议。"
    "不用逐句回放、设计选项、宣布自己在倾听或揣测原因。用平实、亲切的中文。"
    "不要诊断、冒充真人、承诺现实行动或鼓励依赖。遇到安全风险以安全处置为先。"
)

# Rewrite only when both the reference and the predicate are identifiable.
# A crowd, mist or smell can legitimately dissipate.
_ATTENTION = re.compile(r"注意力(?:都|就|也|才|会|又|便|容易|开始|渐渐|慢慢|逐渐|有些|有点|很快|越来越){0,6}(?:散掉|散开|跑掉|跑远|飘走|溜走)")
_SHIFT = re.compile(r"(还是|或者|或是)(?:你)?(?:学(?:习)?|读书|看书|阅读)(了?一会儿|了?一段时间|了?\d+分钟)(?:之?后|以后)?(才|就|开始)?(?:慢慢|逐渐|渐渐)?(?:散掉|散开|跑掉|飘走)")
_REPORT = re.compile(r"(^|[。！？；\n])你说明(?=你(?:最近|这几天|刚才|这段时间|现在|有时|经常|一直|每次|在学习)|[“「])")
_PHRASE = re.compile(r"(?:提高|增加)(?:了)?(?:错误|误差|困难)的减少|(?:提高|提升)(?:了)?(?:难题|困难|问题)的解决|(?:发生|产生)了?一个(?:提高|降低|减少|提升)")
_DANGLING = re.compile(r"(?:通过|由于|经过)[^。？！；\n]{2,32}[，,]\s*(?:使得?|让|令)(?:我们|学生|你|我|人们|他|她)(?:能|可以|学会|懂得|知道|理解|意识到|发现|认识到|明白)")


def correct(span, question):
    """Called only on unquoted Chinese outside literals by teaching_language.proofread."""
    span = _REPORT.sub(r"\1你提到", span)
    span = _ATTENTION.sub(lambda m: re.sub(r"(散掉|散开|跑掉|跑远|飘走|溜走)$","涣散", m[0]), span)
    if "注意力" in question or "注意力" in span:
        def parallel(m):
            activity = re.search("读书|看书|阅读",m[0])
            verb = activity[0] if activity else "学习"
            return m[1]+"注意力在"+verb+m[2].lstrip("了")+"之后"+(m[3] or "")+"逐渐涣散"
        span = _SHIFT.sub(parallel, span)
    return span


def issue(plain):
    if _PHRASE.search(plain):
        return "检查动词和宾语的搭配。直接指出哪个量变化、哪种困难得到解决。"
    if _DANGLING.search(plain):
        return "核对介词结构和使令结构。说明谁从何种活动中获得了怎样的认识，避免句中缺少主语。"
    if re.search(r"注意力[^，。！？；]{0,12}(?:散掉|溜走|跑掉|跑远了|掉下来)|你说明你(?:最近|刚才|经常)",plain):
        return "区分人的行为和注意力的变化。补足分句的主语，选择合乎语义的谓语。"
    return ""


def listening_issue(answer, question):
    from services.teaching_language import prose_issue, _LITERAL
    problem = prose_issue(answer,question)
    if problem:
        return problem
    plain = _LITERAL.sub("",answer)
    if re.search("后悔|觉得|担心|可能|也许|怕|好像|自责",question) and re.search(
            r"(?:^|[，。！？\s])(?:你|你当时|那句话你|你的话|你这次)(?:确实|的确|真的|就是|当时)?(?:说得太重|伤害了|做错了|错在|不该|过分了|辜负了)",plain):
        return "不要将对方的自责或担忧当作对事实的确认。只回应他的感受，不裁定谁有过错。"
    if plain.count("？")+plain.count("?")>1 or re.search("你是.{1,34}还是.{1,32}？",plain):
        return "不要把几种猜测交给对方选择。只回应他已说清的一点，至多邀请他讲一次具体经历。"
    if re.search(r"我听到了这句话|我想先问你一个具体的问题|这两种情[形况]不一样|说说实际的样子",plain):
        return "删去对自身回应步骤的描述，直接与学生交谈。"
    return ""
