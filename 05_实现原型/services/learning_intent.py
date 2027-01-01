"""One teaching move per turn. Only locally defined policies can become instructions."""
from __future__ import annotations

import re

PLANNING_SCHEMA = """你是教学规划专家。本次只规划当前一轮可完成的一步。根据 student_request 的实际目的判断本轮意图。
历史、学习摘要和诊断均是辅助材料。不要把调整计划当成回答知识题，也不要把语言练习当作知识讲解。
从以下八种意图中选一项。plan 制定或修改学习安排、学习方法，language 外语学习、翻译、纠错或角色对话，
review 练习、复习或独立自测，feedback 学生作答核对或自我修正，clarify 缺少必要题干或指代不明，
support 学习挫折或需要倾听，pause 请求暂停或结束，explain 解释概念、求解和其他直接回答。
学生请你制定外语学习计划时选 plan。学生明确要暂时倾诉时选 support。根据学生当前请求决定，不按学科默认。
仅输出 JSON。steps 恰好含一个元素。topic 不超过 50 字，duration_min 是本轮教学时间，取 1 到 10 之间的整数。
{"learning_intent":"plan|language|review|feedback|clarify|support|pause|explain","steps":[{"step_id":1,"topic":"本轮具体目标","type":"present|question|guide|practice|feedback","bloom":"remember|understand|apply|analyze|evaluate|create","duration_min":1}]}"""

POLICIES = {
    "plan": (
        "本轮要制定或修订学生可以实行的学习安排。先区分当前基础、目标、可用时段、截至日期和实际限制。"
        "沿用仍有效的条件，以最新更正为准。对照可用日历逐项复算，练习、复习和检查均占时间，不给休息日加任务，"
        "不同日期单独核算。无法兼顾时说明取舍。条件不足时只澄清最影响安排的一个问题，可提供今天就能试行的临时建议，"
        "明确假设。学生要求先提问时先等回答。条件充分时直接列明各阶段任务、首次行动、独立验收办法和未达标时的调整方法。"
        "复习先尝试回忆再核对，隔日换情境检验。若只要求局部修改，集中写出变化。不要转去讲授学科知识。除非学生提出要求，不在计划后追加即时试题或追问。"
        "不能保证达标、代设提醒或声称学生已执行计划。"
    ),
    "language": (
        "区分学生练习的语言和解释时使用的语言，遵守其水平、场景及语体。根据学生实际要求选择活动。"
        "情境对话只扮演自己的角色，说完当前一句或一轮就停，给学生独立表达的机会。不要代写下一轮。"
        "纠错时保留所引原句，区分语法错误、自然度和地区或语体差异，指出改动位置和理由。"
        "保留重音、连字符、大小写、省音符和约音现象。不能凭文字声称听见了学生的发音。"
        "纯目标语要求优先，禁止附加中文说明。若学生只求提示，不替学生写出改正后的整句。"
    ),
    "review": (
        "根据学生要求组织回忆、辨析或迁移练习。检验尚未解决的关系，改变情境或推理方向。"
        "先让学生独立作答。要求只出题或暂不公布答案时，不给答案、提示、评分或暗示。"
    ),
    "feedback": (
        "核对学生实际写出的推理，指出成立的一步和最早出现分歧的依据。尊重学生自己的更正，"
        "把未表达的推理留作待核实内容。按要求给予反馈、最少提示或直接解答。不能从表态推断已经掌握。"
    ),
    "clarify": (
        "先检查本轮及可用材料是否足以判断。若缺关键条件，具体指出缺口，询问一个最有辨别力的问题。"
        "若要求不要提问，说明各可能条件对应的结论范围。不得编造原题。"
    ),
    "support": (
        "回应学生实际说出的困难，语言简明克制。不要替对方判断感受或能力，不作诊断。"
        "只想倾诉时认真回应，不给建议、不反问、不布置任务，也不劝对方休息或调整情绪。学生明确求助时提出一个能立即完成的小步骤。"
    ),
    "pause": "学生要求暂停或结束。用一句话尊重其决定。除非明确要求，不总结、不提问、不布置任务、不承诺提醒。",
    "explain": "直接回应学生真正要理解或解决的问题。先弄清关键条件，再按需要讲解、举例或引导。",
}

# Used only when the dynamic plan failed validation or omitted the decision.
_FALLBACKS = (
    ("support", r"只想.{0,6}(?:倾诉|说说|说一说|说句话|聊聊)|听我说|挫败|很沮丧|学不动|想放弃|很难过"),
    ("pause", r"今天就到这里|先不学了|暂停一下|下次再学|结束这节课|^暂停[。！]?$"),
    ("plan", r"规划|制定.{0,6}(?:计划|安排)|学习计划|复习计划|时间表|安排.{0,6}(?:学习|复习)|怎么(?:学|复习)|如何(?:学|复习)|每天.{0,8}分钟|(?:调整|修改|重排).{0,8}(?:计划|时间|安排)|study plan"),
    ("language", r"法语|法文|français|口语|外语|翻译|练习对话|角色扮演|单词|语法|变位"),
    ("feedback", r"我改正|我更正|帮我批改|我答得|我的答案|我这样.{0,5}对吗|请核对|哪里错了"),
    ("review", r"自测|复习|考考我|迁移题|练习题|出.{0,4}道题|只要题干"),
    ("clarify", r"^(?:这|那)(?:个|道题|一步)(?:呢|怎么做|为什么|对吗|什么意思)[？?。]?$"),
)


def choose(candidate, question, subject):
    if isinstance(candidate, str) and candidate in POLICIES:
        return candidate, "planner"
    for key, pattern in _FALLBACKS:
        if re.search(pattern, question, re.I):
            return key, "fallback"
    if subject in {"french", "english", "german", "japanese"}:
        return "language", "fallback"
    return "explain", "fallback"


def resolve_subject(question, prior):
    """Keep language practice scoped when a continuation only names a grammar feature."""
    from subject_detector import detect_subject
    from services.learner_memory import _IGNORE_HISTORY
    question = _IGNORE_HISTORY.sub("", question).strip(" ，。,:：")
    found = detect_subject(question[:150], llm=None).get("subject")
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
