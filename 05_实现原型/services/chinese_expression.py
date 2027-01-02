"""Context-sensitive checks on an utterance, separate from literal-safe proofreading.

A finding suggests revision. It never supplies a missing fact, changes a
question, attributes a motive to a student, or evaluates a learner.
"""
from dataclasses import dataclass
from difflib import SequenceMatcher
import re


# Generator and reviewer use the same distinctions. No numeric grammar score.
PRINCIPLES = (
    "先确定学生需要知道什么。提问时，用与预期回答相符的疑问词，明确询问对象。"
    "根据动词补足必要的成分。交谈要分清双方，比较要指明对象和标准，变化要说明条件和方向。"
    "描述注意、理解、判断等心理活动时，说明主体、对象和变化，区分真实动作与抽象关系。"
    "用具体行为说明抽象观念。上文已有明确所指时允许省略，不重复双方刚才说过的话。"
)
REVIEW = (
    "按语境检查动词所需的成分、动作对象、主语转换和指代。"
    "分清学习内容与空间位置、认知变化与物体移动。只有影响理解的错误才判为 language。"
    "学生原话、学科术语、算式、外语、标题和语境明确的省略均应保留。"
)
# Only recognize a free-standing invitation. A coordinate, page, drawing,
# quotation or exercise about word choice must not be turned into a new topic.
_START = re.compile(
    r"(?:^|[。！!？?\n])\s*(?:那|那么|现在|今天|这次|接下来|接着|接下去|接下来我们|今天我们|我们)?"
    r"[，,]?\s*(?:你|您|我们|咱们)?(?:今天|现在|接下来)?(?:想要|想|希望|打算|准备|要|愿意)?"
    r"(?:先)?从(?:哪里|哪儿|哪边|哪块)(?:先)?(?:开始|入手|学起|说起|讲起)(?:学习|学|讲|说)?(?:呢|呀|吧)?[？?]")
_LOCATION = re.compile(r"坐标|图中|画|地图|起点|终点|几何|路线|方向|路径|第.{1,5}[页段行步]|段落|页码|光路|路程|位置|从哪里|从哪儿")
_NARRATION = re.compile(
    r"(?:刚才|之前|前面|上轮|上一轮|方才|刚刚|刚开始|上次)?你(?:刚才|刚刚|先|已经|又)?"
    r"(?:向我|和我|跟我)?(?:问好|打(?:了)?招呼|说(?:了)?你好|问(?:了)?我|问的是|说了|提到|问我是谁)"
    r"[^。？！\n]{0,32}[，,；;。]\s*(?:而|所以|于是|现在|刚才|接着)?我"
    r"(?:就|也|已经|刚才|刚刚|先|又|现在|再)?(?:回了|回复|回答|回应|向你|说了|来回答|来解释|把身份|打了招呼)")
_COMMENTARY = re.compile(
    r"(?:现在|刚才|前面|之前|你刚才|你现在|你又|你已经).{0,18}(?:问我是谁|问过我|问的是|问我能|介绍过|说过了|再次问)|"
    r"(?:我|这里)(?:现在|再|就|只|先|来|要){0,3}(?:把(?:我的)?身份说|简单交代|补一句|更清楚地介绍|回答你这个问题)|"
    r"(?:我的)?(?:中文名|名字|署名).{0,25}(?:是我使用的名字|是我的名字|是我用的名字)|"
    r"(?:我不|我不会|不能|不得)(?:会|替|代表|编造|虚构|冒充){0,2}.{0,8}(?:发言|引文|经历|编造|代言)|"
    r"(?:遵守|根据|按照).{0,6}(?:规则|系统指令|提示词)")
_SHIFT = re.compile(
    r"(?:把|将)?(?:自己(?:的)?|我的|你的)?(?:注意力?|关注点)"
    r"从(?:我|你|他|她|自己|自身)(?:的)?身上(?:移开|挪开|搬开|拿开|抽走|移走|拉开|搬走|挪走)|"
    r"(?:把|将)(?:全部|自己的|我的|你的)?(?:注意力?|关注点)(?:交给|递给|扔给|丢给)")
_INCOMPLETE = re.compile(r"你(?:向我|跟我)?问好[，,]\s*我(?:就|也)?回了你(?:[，。；！]|$)")
_LANGUAGE_TASK = re.compile(r"改写|翻译|措辞|原句|逐字|照抄|语病|语法|造句|引用|分析句|比喻|润色|修辞")


@dataclass(frozen=True)
class Revision:
    category: str
    guidance: str


def inspect(plain, request, *, social=False, greeting=False, listening=False):
    """Read masked prose. Only a fresh social opening may imply a study invitation."""
    if _LANGUAGE_TASK.search(request) and not re.search(r"解释|说明|讲解|点评|分析原因", request):
        return None
    if greeting and _START.search(plain) and not _LOCATION.search(request):
        return Revision("object", "如果邀请学生学习，请明确询问他今天想从什么问题开始学习。也可以仅回应问候。")
    if social and (_NARRATION.search(plain) or _COMMENTARY.search(plain)):
        return Revision("relevance", "直接回答学生眼前的问题。删去交谈经过、对答复步骤的说明、同义反复和关于内部约束的声明。")
    if _INCOMPLETE.search(plain):
        return Revision("participants", "若需要交代交谈过程，请指明问候的对象和回复的对象，使用完整动词。")
    if _SHIFT.search(plain) and not re.search(r"目光|身体|衣服|舞台|镜头|视线|摄影", request + plain):
        return Revision("meaning", "说明原来关注什么、后来关注什么。例如教师暂时放下自己的预想，仔细听学生怎样解释眼前的问题。")
    if listening:
        # A short acknowledgement is often appropriate. A near-verbatim
        # monologue usually adds nothing. Only request a softer second draft.
        def normalized(s):
            return re.sub(r"(?:你说|你提到|你刚才说|我听到)|[你我\W_]", "", s)
        a, b = normalized(request[:1200]), normalized(plain[:1200])
        if len(a) >= 12 and SequenceMatcher(None, a, b, autojunk=False).ratio() >= .84:
            return Revision("echo", "不要仅将学生原话中的人称改为第二人称。回应他在意的一件事，给他继续表达的机会，不代替他判断原因。")
    return None
