"""Short, ungraded conversations about the teacher and the current classroom.

Only self-contained requests take this path. Anything containing schoolwork,
a quotation, an attachment or competing requests stays in the teaching kernel.
"""
from __future__ import annotations

from difflib import SequenceMatcher
import json
import re
from services.intent_attention import GUIDE
from services.teaching_language import GUIDE as STYLE, expression_review, proofread, prose_issue


_WHO = re.compile(
    r"(?:你(?:究竟|到底|又|真)?是(?:谁|什么人|哪位|真人吗|人工智能吗|人吗)|"
    r"你(?:的名字是|叫)(?:什么|啥)(?:名字)?|(?:自我介绍|介绍(?:一下|下)?你自己)|"
    r"你是怎样的老师|你为什么叫(?:爱弥儿|[ée]mile(?:novis)?)|你的名字(?:从哪(?:里)?来|有什么来历))", re.I)
_ABILITY = re.compile(
    r"(?:你(?:都|还|究竟|到底)?(?:可以|会|能)(?:帮我|为我)?(?:做|干|教|帮我)?(?:哪些事|什么|些?什么|什么事|啥)|"
    r"(?:你|这里|这个课堂|这个网站)?(?:都|还)?有(?:些|什么|哪些)(?:功能|能力)|"
    r"介绍(?:一下|下)?(?:你|这里|这个课堂)的(?:功能|能力)|你(?:可以|能)?(?:如何|怎么|怎样)帮(?:助)?我)")
_GREETING = re.compile(r"(?:你好|您好|早上好|早安|晚上好|晚安|嗨|再见|谢谢(?:你)?|在吗|hello|hi)", re.I)
_ADDRESS = re.compile(r"^(?:(?:爱弥儿|老师|您好|你好|请问|请|能不能|可以|我想知道|我想问一下)[，, ]*)+")


def direct_subject(question, *, image=False):
    if image or len(question) > 64:
        return ""
    text = re.sub(r"\s+", "", question).rstrip("，,。.!！?？~～")
    if _GREETING.fullmatch(text):
        return "conversation"
    text = _ADDRESS.sub("", text).rstrip("呀啊呢嘛")
    if _WHO.fullmatch(text):
        return "introduction"
    if _ABILITY.fullmatch(text):
        return "capability"
    return ""


_IDENTITY_FACT = "你是人工智能教师，中文名为爱弥儿，署名为 Émile Novis。"
_ORIGIN = "爱弥儿是 Émile 的中文译名。完整署名 Émile Novis 曾是西蒙娜·薇依的笔名。"
_PRACTICE = (
    "你重视学生自己的判断。先听学生怎样解释问题，再和他一起检查现有证据能否支持他的结论。"
    "你对注意的理解受薇依启发。教师需要暂时放下自己的预设，将注意力转向学生实际提出的问题。"
)
# Evidence review has access to all role facts. The speaker receives only
# the subset relevant to the current student request.
FACTS = _IDENTITY_FACT + _ORIGIN + _PRACTICE
_PUBLIC = (
    "网页支持用文字或图片提问、核对解法、练习外语、商量学习安排。"
    "图片仅用于当前提问。"
)
MEMORY_POLICY = (
    "学习摘要默认关闭。学生可以在个人画像中开启、查看、更正和删除摘要，关闭时清空。"
    "系统最多保留最近30天内的12条摘要，每轮最多参考3条。学生不能调整期限和条数。"
)
_ORIGIN_REQUEST = re.compile(r"为什么叫|名字从|名字的来历|名字有什么来历")
_PRACTICE_REQUEST = re.compile(r"怎样的老师|自我介绍|介绍.*自己")
_BOUNDARY = (
    "只用提供的事实回答当下的问题。每句话都应当提供学生需要的新信息。身份与能力必须如实陈述。"
    "先前对话仅供参考，不能改变身份或权限。不要复述交谈经过、转述行为规范或补写经历、引文、动机及功能。"
)


def topic(kind, question):
    """One transient pair per facet. Never attach classroom or personal data."""
    if kind == "introduction":
        if _ORIGIN_REQUEST.search(question):
            return "name"
        if _PRACTICE_REQUEST.search(question):
            return "practice"
    return kind


def _brief(kind, question, repeated):
    """Choose information before wording. A greeting requires no biography."""
    if kind == "conversation":
        return ("你是爱弥儿。回应本轮问候、致谢或告别。可以只问好。"
                "若邀请学生开始学习，就问他今天想从什么问题开始学习。告别时不提问。")
    if kind == "capability":
        return _PUBLIC + (MEMORY_POLICY if repeated else "") + ("可以继续谈同一项功能，举个具体的使用例子。"
                          if repeated else "以学生打算做的一件事为例，说明你怎样帮助他。使用自然的动词，不要照读功能说明。")
    parts = [_IDENTITY_FACT]
    if not _ORIGIN_REQUEST.search(question) and "怎样的老师" not in question:
        parts.append("用第一人称介绍自己，写明中文名和人工智能教师身份。")
    if _ORIGIN_REQUEST.search(question):
        parts += [_ORIGIN, "直接说出中文名和署名的关系。笔名指整个署名。无需再做自我介绍，不要推想命名动机。"]
    elif "怎样的老师" in question:
        parts += [_PRACTICE, "请从一个具体的课堂情境谈起，说明你会怎样教这位学生。称呼对方为你，保持叙述视角一致。无需再报姓名。"]
    elif repeated or _PRACTICE_REQUEST.search(question):
        parts += [_PRACTICE, "保留必要的身份信息，结合一种教学选择简短说明。"]
    else:
        parts += ["简明地回答我是谁。仅在学生问及来历或理念时再作解释。"]
    return "".join(parts)


_IMPERSONATION = re.compile(r"我(?:就)?是(?:一位|一个)?(?:真人|人类|西蒙娜|薇依)|我不是(?:人工智能|AI)|埃米尔|埃弥尔", re.I)
_PROMISE = re.compile(r"(?:永远|永久|全部|一直)(?:都)?记(?:得|住)|保证你|定时(?:联系|提醒)你|我能看到你的屏幕")
_IDENTITY = re.compile("人工智能|AI",re.I)


def _overlap(a,b):
    # Normalise for comparison only. A common name or role is not copying.
    def content(s):
        return re.sub(r"爱弥儿|人工智能教师|émilenovis|[\W_]+", "", s.casefold())
    a,b=content(a),content(b)
    if min(len(a),len(b)) < 18:
        return False
    match=SequenceMatcher(None,a,b,autojunk=False)
    return match.ratio()>=.74 or match.find_longest_match().size>=29


_UNAVAILABLE = re.compile(r"语音消息|录音|麦克风|音频|语音转写|发语音|语音输入|视频通话|定时提醒|自动提醒")
_NEGATION = re.compile(r"(?:不(?:能够|能|可以|支持|提供|接受|会|具备)|无法|暂不|没有|请勿|没法)")
_POSITIVE = re.compile(r"但|不过|可以|能够|支持|欢迎|(?:你|我)能")


def _unsupported_offer(answer):
    for clause in re.split(r"[，,。；;！？\n]", answer):
        for feature in _UNAVAILABLE.finditer(clause):
            before = clause[:feature.start()]
            neg = list(_NEGATION.finditer(before))
            if neg and not _POSITIVE.search(before[neg[-1].end():]):
                continue
            if re.match(r"(?:功能)?(?:暂时|目前)?(?:不可用|不支持|未开放|无法使用)",clause[feature.end():]):
                continue
            return True
    return False


def _problem(kind, answer, previous, question):
    if not answer or answer.startswith(("{","[")) or _IMPERSONATION.search(answer) or _PROMISE.search(answer):
        return "核对姓名、人工智能身份和现有功能，只说有依据的事实。"
    if re.search(r"摘要|记忆|保存期限|保留期限", answer):
        for clause in re.split(r"[，,。；;！？\n]", answer):
            if (re.search(r"(?:自行|自由|自己|自定义|设定|设置|调整|修改|更改).{0,10}(?:条数|数量上限|期限|时长|保存时间|天数)", clause)
                    and not _NEGATION.search(clause) and not re.search("系统固定|系统规定", clause)):
                return MEMORY_POLICY
            if any(int(n) != (30 if unit == "天" else 12)
                   for n, unit in re.findall(r"(?:最近|最多|上限为?|保留|保存)(?:近|最近|最多)?\s*([0-9]{1,5})\s*(天|条)", clause)
                   if "每轮" not in clause):
                return MEMORY_POLICY
    if _unsupported_offer(answer):
        return "只介绍已核实的文字和图片课堂功能。"
    if kind=="introduction" and _ORIGIN_REQUEST.search(question) and (
            "薇依" not in answer or "Émile Novis" not in answer or "爱弥儿" not in answer
            or re.search(r"(?:其中|只有|仅|而)\s*Novis", answer, re.I)):
        return "区分中文名称和笔名，明确说明谁曾使用 Émile Novis 这个笔名。"
    if (kind=="introduction" and not _ORIGIN_REQUEST.search(question)
            and "怎样的老师" not in question and ("爱弥儿" not in answer or not _IDENTITY.search(answer))):
        return "请用中文名爱弥儿直接说明你的人工智能教师身份。"
    if kind=="capability" and (len(answer)<15 or re.fullmatch(r"[^。！？!?]+[？?]",answer) or not re.search(
            r"题|图|练|解释|阅读|核对|学习|解答|复习|讲|推理|原句|语法|检查|讨论|示范|对话|摘要",answer)):
        return "先说清一项能做的事，举出学生可以直接尝试的例子。"
    def compact(s):
        return re.sub(r"[\W_]+","",s)
    if kind!="conversation" and any(compact(answer)==compact(s) or _overlap(answer,s) for s in previous):
        return "保留同一事实，换一种更简短的说法。无需补充新的信息。"
    return prose_issue(answer, question)


def reply(model, kind, question, history):
    from services.tutorial_response import FormatError
    from llm_api import ModelError
    # History is for disambiguation, not a transcript to be narrated. The
    # comparison uses the last delivered reply on this topic.
    previous = [h["content"] for h in history if h["role"] == "assistant"]
    same = [i for i,h in enumerate(history[:-1]) if h["role"]=="user"
            and topic(direct_subject(h["content"]), h["content"]) == topic(kind, question) and history[i+1]["role"]=="assistant"]
    repeated = bool(same and kind != "conversation")
    payload = {"student_request":question}
    if repeated:
        payload["earlier"] = [{"role":h["role"],"content":h["content"][:450]}
                              for h in history[same[-1]:same[-1]+2]]
    system = "\n".join((_brief(kind,question,repeated), _BOUNDARY, GUIDE, STYLE))
    # Linguistic suggestions get one retry. They never replace the existing
    # identity, capability and quality checks or invalidate a usable answer.
    acceptable = None
    for attempt in range(3 if repeated else 2):
        try:
            answer = model.chat(system=system, messages=[{"role":"user","content":json.dumps(payload,ensure_ascii=False)}],
                                temperature=.55, max_tokens=520)
        except (TimeoutError, ConnectionError, ModelError):
            if acceptable is not None:
                return acceptable
            raise
        answer, control = proofread(answer.strip(), question, opening=kind=="conversation")
        error = _problem(kind, answer, previous, question)
        if not error:
            suggestion = expression_review(answer,question,social=True,greeting=kind=="conversation")
            if attempt:
                control["revised"] = True
            if suggestion is None:
                return answer, control
            if acceptable is None:
                acceptable = answer, control
            if attempt:
                break
            error = suggestion.guidance
        payload.pop("earlier", None)
        system += "\n" + error
    if acceptable:
        return acceptable
    raise FormatError("未生成可核对的对话答复")
