"""Bounded scaffolding for a live turn. Only local constants become instructions."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Move:
    guidance: str
    budget: int


MOVES = {
    "hint": Move(
        "只给一个能让学生继续独立推导的短提示。优先回应学生正在怀疑的那一步。未看到计算过程，不能断言其计算正确。一次只提示一个检查方向。用定义确定比较基准，不要让学生按已知答案反推方法。"
        "可以用陈述句指出一个检查方向，不必强行提问。若学生已订正，核对后停下。不要算出未给出的数值、区间或表达式，不揭示分界点，不布置额外练习。", 110),
    "one_change": Move(
        "学生自己修改。若询问用词和理由是否成立，分别明确判断，不假定原句有错。"
        "如果理由尚需修改，只提醒观察哪一处，不给决定词形或结论的规则、替换词或整句。"
        "本轮已给出正确理由就简短确认并停下，不照搬上一轮的错误判断。", 145),
    "sketch": Move(
        "先回应学生困惑，再用一句可跟画的指引或可在图上检查的关系帮学生定位。说明从哪里出发、朝哪个方向或与谁对齐。"
        "每次只推进一个关系，随后停下。若学生要求自行作图，只指出从哪里开始或先标哪个量。不揣测学生想法，不展示整段推导。", 155),
    "step": Move(
        "学生希望逐步理解。若正在选择运算，只说明关系，留给学生自己计算。结合题设解释眼下这一步，给学生留下独立推理的机会。", 150),
}
_LANGUAGES = {"french", "english", "german", "japanese", "spanish", "italian"}
_FULL = re.compile(r"完整|全过程|详细|展开讲|直接(?:把|告诉|说|讲|给|解释|算|写|求|用.{0,12}(?:算|写|求))|逐项|逐一|全部|所有错误|别.{0,4}提示|不要.{0,4}提示|不想.{0,4}提示")
_SELF = re.compile(r"只.{0,10}提示|只(?:需|要)?(?:提醒|指出|告诉我).{0,10}(?:检查|核对|检验)|给.{0,6}(?:提示|线索)|留给我自己|自己(?:推导|先试|推理|思考).{0,12}(?:不给|别|不要)")
_LIMIT = re.compile(r"(?:每次|一次|先|只|改|纠正|指出|改正).{0,12}(?:一处|一点|一个|一个地方|一个错误)|自己重说")
_DRAW = re.compile(r"跟.{0,8}画|动笔画|喜欢画|边画|看图|图示|图解")
_SPATIAL = re.compile(r"图|画|线段|斜着|方向|角度|夹角|直角|垂直|平行|对齐|投影")
_STEP = re.compile(r"(?:一次|每次|只).{0,10}(?:一步|一个关系|一个概念|一个问题|一点)|小步|一步一步")
_ROLE = re.compile(r"扮演|你来当|你是.{0,8}(?:员|顾客|同学)|只(?:用|说).{0,4}语|翻译|原句.{0,8}(?:写|引用)|改写全文")


def self_revision(request):
    """A learner may ask us to verify a claim while retaining the correction."""
    from services.response_scope import _QUOTED
    own = _QUOTED.sub("", request)
    match = re.search(r"(?:让我|我(?:希望|打算|要|想|来|会)?)自己(?:来|先)?(?:修改|改|订正|纠正|重写|重说|补|填|说|写)"
                      r"(?!好了|过了|完了|了|过|的)", own)
    return bool(match and not re.search(r"(?:不想|不要|不用|别|不需要)(?:让)?我?自己", own)
                and not re.search(r"(?:请|还是|现在|改为|这次|直接)(?:你|替我|帮我|给我|直接){0,3}"
                                  r"(?:写出|给出|改好|改写|作答|订正|讲解|说明(?:理由|规则))", own[match.end():]))


def select(learner, subject, intent, request, prefs):
    """Explicit turn instructions win. Never turn a diagnosis or an old note into a preference."""
    if intent not in {"language", "explain", "feedback"}:
        return ""
    from services.response_scope import boundaries
    scope = boundaries(request)
    if scope.compare or scope.recall_facts:
        return ""
    if (subject in _LANGUAGES or intent == "language") and (self_revision(request) or re.search(
            r"(?:别|不要|不用|不必)(?:替我|帮我|为我|直接)?(?:写出?|给出?|补|说|提供)(?:一个|出)?(?:完整|整句|全句)", request)):
        return "one_change"
    if (prefs.get("interaction") in (None, "draw", "try") and prefs.get("format") != "plain"
            and prefs.get("length") != "detail" and not _FULL.search(request)
            and re.search(r"(?:我|让我|自己)(?:想|能|可以|试着|先|自己|来|跟着){0,4}画", request)
            and not re.search("不想画|不要画|别画|不画|替我画|帮我画|你画",request)):
        return "sketch"
    if (prefs.get("interaction") or prefs.get("length") == "detail" or _FULL.search(request)
            or _ROLE.search(request) or re.search(r"不想画|不画|别画|不要画|不需要画|不用画|只要答案", request)):
        return ""
    desc = str(getattr(learner, "self_description", ""))[:800]
    answers = getattr(learner, "questionnaire_answers", {}) or {}
    if subject in _LANGUAGES or intent == "language":
        if ((re.search("改|纠|错误|重说", desc) and _LIMIT.search(desc)
             or re.search(r"(?:我|自己).{0,5}(?:自己|独立).{0,5}(?:改|说|写|补|填|组织)", desc)
             or re.search(r"别替我|不(?:要|用)(?:替我|帮我|给出).{0,6}完整",request))
                and not re.search(r"不想自己|不用自己|不要只|不限", desc)):
            return "one_change"
    elif (re.search(r"(?:每次|一次|先|只)(?:只)?(?:问我|问|提)(?:一|1)个问题",desc)
          and not re.search(r"不用问|不想|不要问|不喜欢|不需要",desc)):
        return "hint"
    elif _SELF.search(desc) and not re.search(r"(?:不想要|不要|不喜欢|不需要|别给).{0,5}(?:提示|线索)", desc):
        return "hint"
    if (_SPATIAL.search(request) and prefs.get("format") != "plain"
            and (_DRAW.search(desc) or answers.get("cognitive_style") in ("视觉型", "visual"))
            and not re.search(r"(?:不|别|讨厌|避免).{0,5}(?:画|看图|图示)", desc)):
        return "sketch"
    if _STEP.search(desc) or answers.get("learning_rhythm") in ("短", "short"):
        return "step"
    return ""


_PHRASE = re.compile(r"[A-Za-zÀ-ɏ]+(?:[ '’,-]+[A-Za-zÀ-ɏ]+){3,}")


def _rewrote_sentence(question, answer):
    """Detect a long near-copy in a student-led drill; allow exact quotes and short replacements."""
    def words(text):
        return re.findall("[a-zà-ɏ]+", text.lower())
    for source in _PHRASE.findall(question):
        before = words(source)
        for result in _PHRASE.findall(answer):
            after = words(result)
            if (before != after and len(after) >= len(before)-1
                    and len(set(before) & set(after)) >= max(3, len(set(before)) // 2)):
                return True
    return False


def check_move(key, answer, question=""):
    if key not in MOVES:
        return ""
    if key == "hint" and re.search(r"看哪.{0,10}(?:结果|算出|得到|等于)|试到.{0,5}(?:正确|相等)", answer):
        return "不要让学生以已知结果选择算法。只提示他从问题含义确定参照对象。"
    if key == "hint" and re.search(r"最终答案|完整解答|最后得到|答案为|解得|所以结果|\\begin\{cases\}", answer):
        return "仅指明需要检查的关系，把解题过程和结果留给学生。"
    if key == "hint" and re.search(r"(?:检查|核对).{0,10}(?:没|未)发现", question) and re.search(
            r"(?:计算|求导|运算|推导)(?:确实|本身)?(?:没错|正确|是对的|没有问题)", answer):
        return "尚未看到学生的计算细节，不能确认无误。仅给一个检查方向。"
    if key == "one_change" and _rewrote_sentence(question, answer):
        return "不要给出完整的新句子。只展示一个需要替换的短语，学生会自己重说。"
    if key == "one_change" and re.search(r"另外|除此之外|第二处|还有一处|顺便|还有一个错误|完整句子是", answer):
        return "只保留最切合本轮疑问的一处修改。"
    return ""


def operation_choice(move, question):
    """A one-step learner asks about the operation. Leave the arithmetic to them."""
    return bool(move in ("step", "hint") and re.search(r"\d", question)
                and re.search(r"(?:应该?|该|要不要|是否|需要|是不是|能不能|可以|到底|是用|用).{0,10}"
                              r"(?:加上|减去|乘以|除以|相加|相减|相乘|相除|加法|减法|乘法|除法|加还是减|乘还是除)", question)
                and not re.search(r"求出|算出|计算出|完整|直接|答案|给出|写出|是多少|等于多少|具体数值|算式", question))


OPERATION_GUIDE = (
    "学生正在判断运算方向，希望一次只理解一步。只说明相关量的含义及其关系，用文字回应其疑问。"
    "让学生自己选择或完成运算。不要写等式、报出新的数字、说出最终结果或接着演算。"
)


def computed_for_student(question, answer):
    def numbers(value):
        return set(re.findall(r"\d+(?:\.\d+)?", value))
    return bool(numbers(answer) - numbers(question)
                or re.search(r"[=＝]|最终答案|计算结果|算得|结果为", answer))


def coaching_edit(action, scaffold, question, answer):
    """Only request editing of an approved draft. Never block on teaching style."""
    if action == "release" and len(answer) > 90 and not _FULL.search(question):
        return "简短核对结论及其依据，保留必要的适用条件，省去重复的题设、学生已经写出的计算和收尾追问。"
    if action == "probe" and re.search(r"收到|不能说明|不代表|是否掌握|还不能判断|你说.{0,5}懂", answer):
        return "保留让学生自己说明依据的那个问题，省去对学生说过的话和理解程度的评论。"
    if scaffold in ("hint", "step", "sketch", "one_change") and len(re.findall("[?？]", answer)) > 1:
        return "核对学生已经完成的部分，只保留一个最有帮助的提示，删去接连追问。"
    if scaffold != "hint" or _FULL.search(question):
        return ""
    # A hint can name a relation, but a computed intermediate value can
    # answer the very question we want the learner to think about.
    if len(answer) > 115 or (re.search(r"\d", question) and computed_for_student(question, answer)):
        return ("学生希望自己思考。只保留一个必要的提示或一个关键问题。"
                "若问题要求学生自己找出某个量，请删去老师先行给出的数值及推算过程。"
                "核对推理时保留判断所需的条件，不再附加练习。")
    return ""


# Distinguish what the student wants to do from how they like it presented.
# Drawing a diagram and reserving the arithmetic are compatible choices.
RESERVE_GUIDE = (
    "先核对学生已经写出的步骤。若有分歧，只指出最先需要检查的关系。"
    "如果只需提醒检查方向，用一个问题引导学生检查自己的推论，不要先讲清规则再让学生复述。"
    "仅提示观察对象。不要先说出决定性判据再让学生套用，保留学生尚未完成的判断、列式和计算。"
    "如果学生已经解释清楚，直接核实，无须追问或布置新题。"
)


def reserve_work(question, intent, action, scaffold, description=""):
    """Protect one learner-owned step, never infer it from a low score."""
    from services.response_scope import _QUOTED, boundaries, withholds_condition
    if action in ("wait", "clarify") or intent not in ("explain", "feedback", "language"):
        return False
    own = _QUOTED.sub("", question)
    scope = boundaries(own)
    if not _ROLE.search(own) and withholds_condition(own):
        return True
    if scope.premise_only or scope.recall_facts or _ROLE.search(own):
        return False
    if scope.defer_solution or scaffold == "one_change" or self_revision(own):
        # select() has already resolved requests to write a full sentence
        # versus requests to leave the final wording to the learner.
        return True
    if _FULL.search(own) or re.search(r"只要答案|给出(?:结果|数值|答案|解法)|(?:不用|不需要|别).{0,4}提示", own):
        return False
    if scope.self_check or _SELF.search(own):
        return True
    if scope.compare or action == "release":
        return False
    if action == "probe" or scaffold == "hint":
        return True
    # A profile is a fallback for a task, not a reason to suppress facts.
    return bool((scaffold in ("sketch", "step") or re.search(r"\d", own)) and
                re.search(r"自己(?:来|先|独立|完成|尝试){0,2}(?:算|计算|推导|列式|判断)", description)
                and not re.search(r"不想自己|不用自己|别让我|不喜欢自己", description))


def reveals_work(question, answer, scope=None):
    """Detect *new* numerical work, allowing verification of a submitted step.

    Only learner material can establish that a value has already been given.
    A previous teacher answer cannot turn a disclosure into verification.
    """
    from unicodedata import normalize

    def compact(text):
        value = normalize("NFKC", text).replace(r"\times", "×").replace(r"\div", "÷")
        return re.sub(r"[\s$`{}]|\\[()\[\]]", "", value).replace("−", "-")

    supplied = [question]
    if scope:
        supplied.extend(item.get("text", "") for item in scope.dialogue
                        if item.get("role") in ("学生发言", "user"))
        supplied.append(scope.notes)
    source = compact("。".join(supplied))
    text = compact(answer)
    number = r"\d+(?:\.\d+)?%?"
    arithmetic = rf"{number}(?:[+×÷*/^-]{number})+(?:={number})?"
    if any(expr not in source for expr in re.findall(arithmetic, text)):
        return True
    known = set(re.findall(number, source))
    from services.response_scope import withholds_condition
    if withholds_condition(question):
        # A new factor, threshold or exponent can give away the entire
        # missing test without an equality or a computed final answer.
        # List numbering is typography, not a supplied mathematical value.
        plain = re.sub(r"(?m)^\s*\d+[、.)）]\s+(?!\d)", "", answer)
        if set(re.findall(number, compact(plain))) - known:
            return True
    assertions = rf"(?:[=≈]|算得|得到|应为|应是|等于|是|为|变成|增加到|减少到|乘以|除以|加上|减去)[:为是]?(-?{number})"
    return any(value not in known for value in re.findall(assertions, text))
