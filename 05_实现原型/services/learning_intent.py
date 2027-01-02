"""Compatibility services and narrowly scoped classroom checks."""
from __future__ import annotations

import re

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Literal
from services import formative


_WEEK = re.compile(r"第\s*([一二三四五六七八九十\d]+)\s*(?:周|星期)")
_WEEK_SCOPE = re.compile(r"(?:只|仅|限于|局限于|限定在).{0,15}第\s*[一二三四五六七八九十\d]+\s*周")
_RESTRICTED_TIME = re.compile(r"不(?:用|能|可|许|要|准)?(?:再|安排|另外|额外)?补课|不加课|不要挪到|不顺延|原时段内|仅限.{0,10}时段")
_NEXT_SLOT = re.compile(r"(?:下(?:一|个|一个)?|再下|下下|翌|次)(?:周|星期|礼拜|次|日|天|月)|明天|后天|另找时间|另加一节")
_NO_ADDITION = re.compile(r"(?:不|无须|禁止|别|无需|不用|取消)[^，。；\n]{0,9}(?:补课|顺延|下(?:一|个|一个)?(?:周|次|星期)|另加|明天)")


_WEEKDAY = r"(?:周|星期|礼拜)([一二三四五六日天])"
_CANCEL_DAY = re.compile(r"(?:取消|去掉|删除|跳过|不安排)\s*" + _WEEKDAY + "|" + _WEEKDAY + r"(?:的课|的安排)?(?:取消|休息|没空|不能学习)")
_NO_TASK = re.compile(r"休息|取消|留空|没空|不(?:补课|安排|学习|上课|用学习)|无任务")
_MINUTES = r"([一二三四五六七八九十\d]+)\s*分钟"
_DAILY = re.compile(r"(?:每天|每日)(?:只有|最多|至多|不超过|仅有|上限为)?\s*" + _MINUTES)


def _number(value):
    if value.isdecimal() and len(value) <= 5:
        return int(value)
    units = "〇一二三四五六七八九"
    if len(value) == 1 and value in units:
        return units.index(value)
    tens, _, ones = value.partition("十")
    if len(tens) <= 1 and len(ones) <= 1 and tens in units and ones in units:
        return 10 * (units.index(tens) if tens else 1) + units.index(ones)
    return value


def schedule_issue(question, answer):
    """Reject definite extensions of an explicitly limited timetable, never fabricate a new schedule."""
    scope = _WEEK_SCOPE.search(question)
    restricted = _RESTRICTED_TIME.search(question)
    cancelled = {(a or b).replace("天", "日") for a, b in _CANCEL_DAY.findall(question)}
    limits = {_number(n) for n in _DAILY.findall(question)}
    if cancelled or limits:
        for part in re.split("[。；\n]", answer):
            days = [d.replace("天", "日") for d in re.findall(_WEEKDAY, part)]
            if len(days) != 1 or _NO_TASK.search(part):
                continue  # Mixed calendars and negative statements require semantic review.
            if days[0] in cancelled and re.search(r"分钟|学习|复习|练习|自测|重做|背诵", part):
                return "删除已明确取消的时段，不要给休息日布置任务。"
            if len(limits) == 1 and not re.search(r"合计|总计|累计|一共|每周", part):
                limit = next(iter(limits))
                durations = [_number(n) for n in re.findall(_MINUTES, part)]
                if not isinstance(limit, int) or not all(isinstance(n, int) for n in durations):
                    continue
                if any(n > limit for n in durations):
                    return "重新核对每天的可用时间，单日任务不得超过学生明确的分钟数。"
                # Add only explicit, independent items on one day. Totals, nested
                # subtasks, alternatives and ranges must not be double counted.
                if len(durations) > 1 and not re.search(
                        r"共|[()（）]|其中|包括|包含|分配|前|后|剩余|最后|内|或|任选|如|若|改为|替换|至|到|[-~～]", part):
                    items = [p for p in re.split("[，,、+＋]", part) if re.search(_MINUTES, p)]
                    if len(items) == len(durations) and sum(durations) > limit:
                        return "各项任务所需的分钟数相加后超出当日时限，请删减任务并重新计算。"
    if not (scope or restricted):
        return ""
    explicitly_named = {_number(w) for w in _WEEK.findall(question)}
    if scope and len(explicitly_named) == 1:
        response_weeks = {_number(w) for w in _WEEK.findall(answer)}
        if response_weeks - explicitly_named:
            return "仅列学生指定周次的日程，删去其他周次的内容。"
    for line in re.split("[。；\n]", answer):
        line = _NO_ADDITION.sub("", line)
        shifted = _NEXT_SLOT.search(line)
        if shifted and shifted[0] not in question:
            return "不要增加日期或顺延任务。请按学生指定的周次编号，仅在原时段内安排。"
        if restricted and re.search(r"补课|加课|另加.{0,8}分钟|额外安排|另行安排|另外安排", line):
            return "学生不补课，必须删除新增安排。若学生要求补救，仅在原时段内替换原任务。"
    return ""


_LISTEN = re.compile(
    r"只想.{0,6}(?:倾诉|说说|说一说|聊聊|有人听)|(?:只|先|就).{0,4}听我说|只听|"
    r"(?:不要|不用|别|无需|请勿|不想听).{0,8}(?:建议|指导|安慰|布置|安排|方法|说教|方案)")
_ADVICE = re.compile(
    r"建议你|你(?:也)?(?:可以|应该|需要|最好|不妨|不如|要不要|试着)|不妨|试试看|"
    r"(?:先|不如|请)(?:放松|休息|深呼吸|缓一缓|缓缓|停一停|停下来|喝点水|暂停)|"
    r"(?:请|让我们).{0,8}(?:练习|制定|规划|完成|写下来)|"
    r"(?:别|不要|不用|不必|无需|没必要)(?:那么|着急|太)?(?:急|着急|担心|焦虑|想太多|马上|立刻)|"
    r"(?:先|暂时)(?:不用|不必|别|不要|放下|搁置)|慢慢来|给自己.{0,4}(?:时间|空间)")
_EFFORT = re.compile(r"你(?:也|其实|一定|肯定|已经|一直|真的|很|非常|确实|足够|这么|那么|够|都|付出了|了|尽了|不少|很多)*"
                     r"(?:认真|投入|努力|用功|用心|尽力|下了功夫|付出)")


def support_issue(question, answer):
    # Respect explicit listening requests. Quoted student words are not advice.
    if _LISTEN.search(question):
        prose = re.sub(r"“[^”]*”|「[^」]*」", "", answer)
        stated = re.sub(r"(?:没有|没|不|并未|谈不上|不够)(?:很|怎么|太)?(?:认真|投入|努力|用功|用心|尽力|下了功夫|付出)", "", question)
        if _EFFORT.search(prose) and not re.search(r"认真|投入|努力|用功|用心|尽力|下了功夫|付出", stated):
            return "学生没有说明投入程度。不要推测其付出或给出评价，只回应学生实际描述的经历，不提问也不劝其推迟处理。"
        if _ADVICE.search(prose) or re.search("[？?]", prose):
            return "学生明确只想倾诉。只用陈述句回应其具体处境，不要提出问题、建议、指令、安慰口号或活动。"
    return ""


_QUOTED = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|[‘][^’]*[’]|' + r"'[^']*'|[\x60][^\x60]*[\x60]")
_PLAN_OBJECT = r"(?:计划|课表|时间表|日程|安排|任务|学习时段|复习表)"
_REVISION = r"(?:调整|修改|修订|变更|改期|更改|更新|重排|重新安排|重新规划|重做|改成|改为)"
_SLOT = re.compile(r"(?:周|星期|礼拜)[一二三四五六日天末]|(?:第[一二三四五六七八九十\d]+|这|下|本)周|每天|每日|[一二三四五六七八九十\d]+(?:分钟|小时|点钟)")
_META = re.compile(r"这句话|这段话|原话|举例说明|翻译|转述|引用|摘录|他人说|老师说|示例|是什么意思|为什么|"
                   r"(?:计划|任务|安排)(?:的)?(?:方法|原则|步骤|理由|原因|含义|是什么意思)|"
                   r"(?:如何|怎样|怎么|能否|是否).{0,6}(?:修改|调整|安排|改期|重排)|"
                   r"(?:解释|分析|评价|评估|判断|说明|讨论|教我|询问).{0,15}(?:计划|安排|任务|改期|调整|重排)")
_NEGATED_PLAN = re.compile(r"(?:不要|不用|先别|别|无需|不必|不想|不需要|不要求|请勿|不许|禁止|不准|不打算|拒绝|不是要|暂不|不再|不要求你|不能|并非要)"
                           r"[^。！？\n]{0,14}(?:" + _REVISION + r"|列出|列明|给出|安排|制订|制定|做计划)")
_EXECUTE = re.compile(r"(?:^|[，。；！\n]|请|帮我|替我|给我|麻烦|希望你|需要你|只|仅)\s*"
                      r"(?:" + _REVISION + r"|列(?:出|明)?|给出|写出|排出|制定|制订|安排)(?!了|过)[^。！？\n]{0,20}" + _PLAN_OBJECT)


def _schedule_revision(candidate, question):
    """Override a generic model label only for an explicit rescheduling instruction."""
    if candidate not in ("clarify", "explain"):
        return False
    request = _QUOTED.sub("", question)
    if _META.search(request) or _NEGATED_PLAN.search(request) or _LISTEN.search(request):
        return False
    return bool(_SLOT.search(request) and _EXECUTE.search(request)
                and re.search(_REVISION + r"|取消|改动|有变化|变了|没空|不能上课", request))


@dataclass(frozen=True)
class Scenario:
    purpose: str
    instruction: str
    fallback: str = ""
    memory: Literal["summary", "extract", "off"] = "off"
    use_feedback: bool = False
    single_step: bool = True
    check: Callable[[str, str], str] | None = None
    arbitrate: Callable[[str, str], bool] | None = None


# The order matters only for invalid/missing plans. No uploaded policy or model
# response can add a scenario, a handler or a memory permission.
SCENARIOS = MappingProxyType({
    "support": Scenario(
        "学生遇到挫折或希望倾诉",
        (
            "回应学生实际说出的困难，语言简明克制。不推测学生的投入、感受或能力，不作诊断。"
            "只想倾诉时认真回应，不给建议、不反问、不布置任务，也不劝对方休息、推迟处理或调整情绪。学生明确求助时提出一个能立即完成的小步骤。"
        ),
        fallback=r"只想.{0,6}(?:倾诉|说说|说一说|说句话|聊聊)|听我说|挫败|很沮丧|学不动|想放弃|很难过",
        memory="off", check=support_issue,
    ),
    "pause": Scenario(
        "暂停或结束",
        (
            "学生要求暂停或结束。用一句话尊重其决定。除非明确要求，不总结、不提问、不布置任务、不承诺提醒。"
        ),
        fallback=r"今天就到这里|先不学了|暂停一下|下次再学|结束这节课|^暂停[。！]?$",
        memory="off",
    ),
    "plan": Scenario(
        "学习方法、制定或修改学习安排",
        (
            "制定或修订可执行的学习安排。区分基础、目标、可用时段、期限和限制，以学生最新更正为准。"
            "改期时保留原任务、难度和独立验收目标，只改指定时段。不得引入新技能、提高要求或增加原目标之外的验收项目。例如只要求辨析时，不增加列式或计算。"
            "学生摘要只记录学生陈述，不含教师上次的建议。若要求沿用原标准而当前材料没有原文，明确说明无法还原原标准，"
            "仍按已知目标完成安排。学生未给定时，以“建议的自测标准”为标题标明新建议，不能冒充旧约定。不能把教师输出当作学生承诺或已完成的任务。"
            "逐日复算，练习、复习和检查均占时间，不给休息日加任务。无法兼顾时说明取舍。"
            "只问学习方法时给出可尝试的第一步，不自动排课。目标未明时只问一个关键问题，等待回答。"
            "学生需要日程且条件充分时列明任务、首次行动和独立验收办法。按周次编号和星期标明日程，不以本周、下周或下次代替周次。"
            "复习以主动回忆和独立核对为主。局部修改只列指定部分。未经要求不追加补救方案、即时试题或追问。"
            "不补课或限时时，补救仅在原时段内替换任务，不新增日期、延时或顺延。不保证达标或代设提醒。"
        ),
        fallback=r"规划|改期|调整课表|补课|重排|制定.{0,6}(?:计划|安排)|学习计划|复习计划|时间表|安排.{0,6}(?:学习|复习)|怎么(?:学|复习)|如何(?:学|复习)|每天.{0,8}分钟|(?:调整|修改|重排).{0,8}(?:计划|时间|安排)|study plan",
        memory="extract", check=schedule_issue, arbitrate=_schedule_revision,
    ),
    "language": Scenario(
        "外语学习、翻译、纠错或角色对话",
        (
            "区分学生练习的语言和解释时使用的语言，遵守其水平、场景及语体。根据学生实际要求选择活动。代拟话语时只用已说明的身份和经历。学生只问怎样开口时，给出一句自然的说法即可。"
            "情境对话只扮演自己的角色，说完当前一句或一轮就停，给学生独立表达的机会。不要代写下一轮。"
            "纠错时保留所引原句，区分语法错误、自然度和地区或语体差异，指出改动位置和理由。"
            "保留重音、连字符、大小写、省音符和约音现象。不能凭文字声称听见了学生的发音。"
            "纯目标语要求优先，禁止附加中文说明。若学生只求提示，不替学生写出改正后的整句。"
        ),
        fallback=r"法语|法文|français|口语|外语|翻译|练习对话|角色扮演|单词|语法|变位",
        memory="extract",
    ),
    "feedback": Scenario(
        "核对作答或学生自行修正",
        (
            "核对学生实际写出的推理，指出成立的一步和最早出现分歧的依据。尊重学生自己的更正，"
            "把未表达的推理留作待核实内容。按要求给予反馈、最少提示或直接解答。不能从表态推断已经掌握。"
        ),
        fallback=r"我改正|我更正|帮我批改|我答得|我的答案|我这样.{0,5}对吗|请核对|哪里错了",
        memory="summary", use_feedback=True,
    ),
    "review": Scenario(
        "练习、复习或独立自测",
        (
            "根据学生要求组织回忆、辨析或迁移练习。检验尚未解决的关系，改变情境或推理方向。"
            "先让学生独立作答。要求只出题或暂不公布答案时，不给答案、提示、评分或暗示。"
        ),
        memory="summary", fallback=r"自测|复习|考考我|迁移题|练习题|出.{0,4}道题|只要题干",
    ),
    "clarify": Scenario(
        "缺少必要题干或指代不明",
        (
            "先检查本轮及可用材料是否足以判断。若缺关键条件，具体指出缺口，询问一个最有辨别力的问题。"
            "若要求不要提问，说明各可能条件对应的结论范围。不得编造原题。"
        ),
        memory="summary", fallback=r"^(?:这|那)(?:个|道题|一步)(?:呢|怎么做|为什么|对吗|什么意思)[？?。]?$",
    ),
    "explain": Scenario(
        "解释概念、求解和其他直接回答",
        (
            "直接回应学生真正要理解或解决的问题。先弄清关键条件，再按需要讲解、举例或引导。"
        ),
        memory="summary", use_feedback=True, single_step=False,
    ),
})
# Keep this guidance independent of scenario classification. A terse student
# reply can complete the previous request or change what the teacher should do.
DIALOGUE_GUIDE = (
    "学生可以只说困惑、补充半句话或更改一个条件。结合最近师生对话理解省略的内容，history_0 最近。"
    "优先采用学生本轮的更正。不要把老师的建议当作学生的承诺。学生已改变目标时，停止原任务。"
    "能直接回答就回答。只有缺少会实质改变下一步的信息时，才问一个具体问题，等学生回答。"
    "不要让学生选模式、填表、逐项交代情况或重复已说过的内容。"
)
from services.intent_attention import GUIDE as INTENT_GUIDE, _SCHEMA
PLANNING_SCHEMA = (
    "你是教学规划专家。保留本轮真实的分歧和学生已经指出的关系。学生反驳教师时检验双方的论据，不能为了维护教师权威而忽视事实。"
    "本次只规划当前一轮可完成的一步。理解 student_request 中的各项需要。"
    "历史、学习摘要和诊断均是辅助材料。不要把调整计划当成回答知识题。"
    + INTENT_GUIDE + _SCHEMA + formative.SCHEMA +
    "evidence_focus 仅选本轮需要的复核类型，例句或故事人物的身份选 speaker，推测他人心理选 reaction，"
    "从有限观察推断新情形选 extrapolation。无对应内容时留空数组。"
    "仅输出 JSON。steps 恰好含一个元素。topic 不超过 50 字，duration_min 是本轮教学时间，取 1 到 10 之间的整数。"
    '{' + formative.FIELD + '"evidence_focus":[],"steps":[{"step_id":1,"topic":"本轮具体目标",'
    '"type":"present|question|guide|practice|feedback","bloom":"remember|understand|apply|analyze|evaluate|create","duration_min":1}]}'
)


def named_days(text):
    return tuple(dict.fromkeys(d.replace("天", "日") for d in re.findall(_WEEKDAY, text)))


def pending_days(history, student):
    """Recover explicit positive slots from the student, never the teacher's example."""
    if len(history) < 2 or not isinstance(history[-2], dict) or history[-2].get("role") != "user":
        return ()
    prior = _QUOTED.sub("", str(history[-2].get("content", "")))
    if not re.search(r"安排|规划|计划|排课|时间表|日程", prior):
        return ()
    if (_META.search(prior) or _NEGATED_PLAN.search(prior)
            or re.search(r"不|没|取消|除外|休息|或者|任选|挑选|二选一|周末|到周|至周", prior)
            or _SLOT.search(student) or _NEGATED_PLAN.search(student)
            or re.search(r"取消|改期|改成|改为|改问|别排|不.{0,6}(?:安排|计划|排课)|先讲|只讲|只问|不用排|不排|换个话题", student)):
        return ()
    return named_days(prior)


def slot_correction(text):
    """A slot edit in an active plan, not a general rule for the word 'cancel'."""
    request = _QUOTED.sub("", text)
    if _LISTEN.search(request) or _META.search(request) or _NEGATED_PLAN.search(request):
        return False
    return bool(re.fullmatch(
        r"(?:我|那|这周|下周|本周|第[一二三四五六七八九十\d]+周|请|把|取消|去掉|跳过|临时|\s)*"
        + _WEEKDAY + r"(?:的课|的安排|的复习|临时|突然|我|就|也|还是|又|这次|那天|\s)*"
        r"(?:没空|有事|来不了|取消|不能学|没时间|改[为成][一二三四五六七八九十百两\d]+分钟|去掉|跳过)"
        r"(?:了|[，,。！!\s]|不补课?|不用补课?|不顺延|其他不变|其余不变)*", request))


def choose(candidate, question, subject, *, method=False, prior_intent=""):
    if prior_intent == "plan" and isinstance(candidate, str) and candidate in {
            "pause", "clarify", "explain"} and slot_correction(question):
        return "plan", "scene_rule"
    if isinstance(candidate, str) and candidate in SCENARIOS:
        for key, scene in SCENARIOS.items():
            if key != candidate and scene.arbitrate and scene.arbitrate(candidate, question):
                return key, "scene_rule"
        return candidate, "planner"
    for key, scene in SCENARIOS.items():
        if scene.fallback and re.search(scene.fallback, question, re.I):
            return ("plan" if method and scene.memory != "off" else key), "fallback"
    if method:
        return "plan", "fallback"
    if subject in {"french", "english", "german", "japanese"}:
        return "language", "fallback"
    return "explain", "fallback"


_NO_STORAGE = re.compile(
    r"(?:不要|不用|别|请勿|禁止|无需|拒绝|不许|不再|不要再|不必|不想|不|不希望)(?:你|再|给我|帮我|把.{1,12})?"
    r"(?:保存|存入|储存|存储|保留|记住|记录|记下|记入|写入|写进|留记录|留存|做笔记|记笔记)|"
    r"(?:do not|don't|never)\s+(?:save|remember|store|record)|ne (?:mémorise|garde|conserve) pas|"
    r"不要记|别记|不参考|忽略历史", re.I)


def can_store(intent, question):
    """Explicit refusal, pausing or listening never depend on a model classifying them correctly."""
    scene = SCENARIOS.get(intent) if isinstance(intent, str) else None
    return bool(scene and scene.memory != "off" and not _LISTEN.search(question)
                and not re.search(SCENARIOS["pause"].fallback, question)
                and not _NO_STORAGE.search(question))


def resolve_subject(question, prior):
    """Keep language practice scoped when a continuation only names a grammar feature."""
    from subject_detector import detect_subject
    from services.learner_memory import _IGNORE_HISTORY
    question = _IGNORE_HISTORY.sub("", question).strip(" ，。,:：")
    found = detect_subject(question[:150], llm=None).get("subject")
    if "分母" in question and "分子" in question and not re.search(r"化学|生物|分子式|分子量", question):
        return "math"
    # Require a pair of domain cues before overriding an unclassified turn.
    if not found or found in {"general", "learning"}:
        if re.search(r"抽取|抽出|随机抽|摸出|抽样|任取|摸球", question) and re.search(
                r"放回|概率|随机变量|样本空间|等可能", question):
            return "math"
        if re.search(r"动能|势能|机械能|力做功|摩擦力", question) and re.search(
                r"滑块|速度|轨道|直轨|位移|质量|合力|拉力|焦耳", question):
            return "physics"
    if ((not found or found in {"general", "learning", "math"})
            and re.search(r"拉力|推力|合力|恒力|摩擦力|重力", question)
            and re.search(r"位移|做功|力的方向|夹角|焦耳", question)):
        return "physics"
    if not found or found in {"english", "expression", "linguistics", "writing"}:
        if (not re.search(r"英语|英文|翻译成|日语|德语", question)
                and re.search(r"(?<![a-zà-ɏ])(?:je (?:veux|voudrais|suis|peux|vais|prends|cherche)|j[’']ai|je m[’']appelle|bonjour|merci)(?![a-zà-ɏ])", question, re.I)):
            return "french"
    if not found or found in {"learning", "english", "chinese", "expression", "linguistics", "writing", "french"}:
        if re.search(r"法语|法文|\b(?:français[e]?|bonjour|bonsoir|merci|j['’]ai|je suis|je voudrais|je m['’]appelle|vous avez|s['’]il vous plaît|pass[ée] compos[ée]|imparfait|participe pass[ée]|conditionnel|avoir|être|adjectif|pourriez-vous)\b", question, re.I):
            return "french"
        if (prior in {"french", "german", "japanese"} and
                re.search(r"语法|单词|变位|发音|冠词|时态|这句话|这句|用中文解释", question)
                and not re.search(r"英语|英文|语文|日语|德语", question)):
            return prior
    if found == "learning" and prior:
        return prior
    return found or prior or "general"
