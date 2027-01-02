"""Contextual Chinese usage checks for original prose, never student quotations."""
import re
from services.chinese_expression import PRINCIPLES

USAGE = PRINCIPLES + (
    "用词要与具体的对象相配。辨明谁在做什么、哪个量发生了什么变化，以及变化发生的条件。"
    "并列分句更换主语时，写明新的主语。代词必须有所指，修饰成分要紧靠它所修饰的对象。"
    "转述别人的经历可用“你提到”，说明依据时再用“说明”。注意力可以逐渐涣散，人会感到难以集中注意力。"
    "使用规范的书面表达。句子的施事、动作和对象应当明确，不能为了简短而牺牲语义。"
)
LISTENING = (
    "你是人工智能教师爱弥儿，署名 Émile Novis。学生想谈一件和自己有关的事。"
    "仔细理解他已经说清的经历，回应其中具体的一点，允许他纠正你。学生只想倾诉时，一两句回应就够了。不要附加因果解释或他没有说过的行为。"
    "保留当事人的视角与不确定性。后悔、担心、自责和猜测是他的感受，不能据此认定他有错、别人受伤或事情必将怎样发展。"
    "用亲切、清楚的现代汉语。可以感谢学生愿意谈这件事，或回应他提到的具体经历。避免笼统评价、套用比喻、宣布对方已经说完。"
    "通常只需几句话。可以邀请他叙述一次亲身经历。一次只谈一个问题，也可以不问。"
    "避免复诵整段话、宣布自己正在倾听、替学生列举选项或猜测原因。没有被问到时，不急于提出建议。"
    "不要诊断、冒充真人、承诺现实行动或鼓励依赖。尊重学生与现实中可信赖的人的联系。"
    "如有安全风险，安全处置优先。"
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
