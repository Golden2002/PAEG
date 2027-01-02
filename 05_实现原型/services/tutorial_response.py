"""Output constraints for one-to-one dialogue. Never publish an invalid draft."""
import re
from services.learner_memory import turn_preferences
from services.teaching_language import chinese_comment_count, french_only, proofread, prose_issue, sentence_count


class FormatError(ValueError):
    """The reply exhausted its format repair budget."""

class ReviewError(FormatError):
    """The evidence review failed or could not be completed."""

_LIMIT = re.compile(r"(?:不超过|控制在|最多|限于?|少于|至多|不多于|用)\s*([1-9]\d{0,3})\s*(?:个)?字|([1-9]\d{0,3})\s*字(?:之?内|以内)")
_HINT = re.compile(r"[。！!：:\n=＝]|[0-9]\s*/\s*[0-9]|\\(?:frac|dfrac)|答案是|结果是|所以|因此|解得|算出是|正确答案")
_NOT_PLAIN = re.compile(r"(?m)^\s*\||\|.+\||```|!\[|→.*→")

# Structural checks trigger a new model draft, never canned answers.
_PRESUPPOSITION = re.compile(r"为什么|为何|何以|既然|难道|是不是因为|怎么会|岂不是")
_WITHOUT = re.compile(r"不再?放回|无放回|非放回|不予放回")
_WITH = re.compile(r"有放回|放回式|放回抽|放回取|放回(?=.{0,14}(?:再抽|再取|下一抽|下次抽))")
_SAMPLING = re.compile(r"抽取|抽样|抽球|抽出|红球|白球|蓝球|取球|似然|后验|独立性|贝叶斯|概率|摸球")
_COMPARE = re.compile(r"另举|举例|变式|反例|反事实|拓展|扩展|其他情况|改变.*条件|对比.*抽样|两种抽样|改为|如果不|假如不")


def _unbalanced_math(text):
    """Count unescaped delimiters. TeX row breaks such as \\[3pt] are not display math."""
    stack = []
    for token in re.findall(r"\\\\|\\[$()\[\]]|\$", text):
        if token in (r"\\", r"\$"):
            continue
        if token in (r"\[", r"\("):
            stack.append(token)
        elif token == "$":
            if stack and stack[-1] == "$":
                stack.pop()
            else:
                stack.append(token)
        elif not stack or stack.pop() != {r"\]": r"\[", r"\)": r"\("}[token]:
            return True
    return bool(stack)


def _one_example(question):
    """A single illustration in an explanation, not one per item or a practice request."""
    if re.search(r"各|分别|另举|再举|对比|比较|提问|问我|考我|练习|出题|给我.{0,4}题|不要用|不用|不止|不只", question):
        return False
    return len(re.findall(r"(?:用|举|给|给出|只要|只需)\s*(?:一|1)个(?:简单|具体|简短|典型|直观|生活中|日常|实际)?的?(?:例子|例题|反例|实例)", question)) == 1


def _uses_replacement(question):
    return _WITH.search(question) or ("放回" in question and _SAMPLING.search(question))


def _new_sampling_condition(question, answer):
    """Flag an unrequested switch of sampling protocol, not a change of event order."""
    if _COMPARE.search(question) or _WITHOUT.search(question) or not _uses_replacement(question):
        return False
    return bool(_WITHOUT.search(answer))


def limit(question):
    matches = list(_LIMIT.finditer(question))
    return min(4000, int(next(filter(None,matches[-1].groups())))) if matches else None


def instructions(grade):
    return (
        f"正在与学段为 {grade} 的学生一对一交流。依据这次提问决定解释的深度和方式。"
        "学生想自己尝试时留出相应步骤，要求解释时把理由讲清楚。"
        "以最新更正为准。独立核对推理和单位，区分题设、学生的猜想和教师的示例，避免从结果反推做法。"
        "外部操作由课堂程序负责，正文中不得生成工具调用。"
    )

def respond(model, prompt, question):
    from services.classroom_ocr import current_image, VisualTurn
    from services.prompt_layers import context
    read_draft = getattr(context(), "draft_reader", None)
    visual = current_image.get()
    if visual:
        model = VisualTurn(visual)
    prefs = turn_preferences(question)
    intent = prompt.trace.get("learning_intent", "explain")
    # A request for a hint or a set of practice items need not be a single question.
    ask = prefs.get('interaction') == 'ask' and intent not in ("pause", "support")
    one_probe = bool(re.search(r"(?:只|仅|先).{0,6}(?:问我|提问|一个问题|一句|一问|问句)", question))
    if not one_probe and (intent in ("language", "review", "plan") or re.search("提示|线索", question)):
        ask = False
    french = french_only(question)
    plain = prefs.get('format') == 'plain'
    max_chars = limit(question)
    count = re.search(r"(?<![0-9十第每])([一二三四五六1-6])句(?!话中|子中|的意思|的语法)",question)
    # “解释这三句”“每天读两句” are input facts, not an output budget.
    if count and (re.search(r"(?:想问|先问|请教|这|那|每天|每次|每周|阅读|练习|背诵|朗读|纠正|修改|改正|下列|以下|分别是|共|写了|说了|有)$", question[:count.start()])
                  or (intent == "plan" and not re.search(r"(?:限|只用|仅用|不超过|最多|用)$", question[:count.start()]))):
        count = None
    # A count can quantify a character's line or a subtask, not the whole reply.
    if count and not re.search(r"(?:总共|整段|全文|一共|只用|限用|仅用|最多|不超过).{0,3}$",question[:count.start()]):
        before, after = question[:count.start()], question[count.end():]
        if (re.search(r"(?:然后|接着|最后|另外|随后|同时|再)(?:请|替我|帮我|为我|另|给我|用|你|还|再|补|写|编|说|问|给|加|上|出|作|拟){1,7}$",before) and re.search(r"解释|讲|算|列|写|比较|分析|说明|？|[?]",before)
                or re.search(r"(?:角色|人物|再让|让他|让她|然后让|接着让).{0,16}(?:说|回答|补充|问|写)$",before)
                or (re.search(r"说|写|补|举|造|翻译",before[-4:]) and
                    re.search(r"[。！？].{0,30}(?:谁|为什么|为何|如何|怎么|是否|请|说明|解释)",after))):
            count = None
    sentences = ("一二三四五六".find(count[1])+1 or int(count[1])) if count else None
    # In a multi-part request, a one-sentence limit may apply to one part only.
    partial = count and re.search(r"另(?:外)?(?:请)?用|再(?:请)?用",question[:count.start()])
    first_part = count and re.search(r"然后|随后|接着|再(?:请|说|讲|解释|推导|给出|分析|回答|回到|讨论)|第二(?:部分|问)",question[count.end():])
    quoted_task = bool(count and re.search(r"引用|复述|还原|抄写|只写原句|保留原句|先写原句|原句和|原句[，、]", question[:count.start()])
                       and re.search(r"中文|汉语|判断|说明|解释|点评", question[count.end():]))
    if first_part or quoted_task:
        partial = True
    stem = re.search(r"(?:只|仅)(?:发|给|要|出|提供|写|返回).{0,4}(?:题干|题目|迁移题|变式题|练习题)",question)
    if stem:
        ask = False
    no_exam = re.search(r"(?:先不|别|不要|不用|请勿)(?:再)?(?:出|给|留|布置)(?:新|练习|变式)?题",question)
    from services import formative, gas_exchange
    action_key = prompt.trace.get("teaching_decision", {}).get("move", "normal")
    requested_probe = ask
    if action_key in formative.GUIDES:
        # An autonomous invitation to explain may be a sentence, not a quiz
        # with a mandatory question mark or an artificial ban on “why”.
        ask = requested_probe and action_key == "probe"
    from services.response_scope import boundaries, verdict_only, VERDICT_GUIDE, explains_verdict, render_verdict
    current_scope = getattr(prompt, "evidence_scope", None)
    verdict = verdict_only(question, getattr(current_scope, "dialogue", ()))
    if verdict:
        ask = False
        if action_key in ("probe","bridge","release"):
            action_key = "normal"
    scope_limits = boundaries(question)
    rules = list(scope_limits.guidance())
    carbon = (action_key != "wait" and intent in ("explain","feedback")
              and gas_exchange.applies(question))
    if carbon:
        rules.append(gas_exchange.GUIDE)
    if scope_limits.recall_facts or re.search(r"上次|上节|上回|不变|沿用|刚才|改为|改成", question):
        rules.append("若学生在问新问题之前询问上次的某个量，请先独立回答这项回忆请求。"
                     "逐条阅读 study_notes，包括最早的记录。按对象名称和单位查找旧数值，不能只查最后一条。"
                     "题中新增的量仍需核实，不能因新任务缺少信息而拒答旧题中已经给出的量。"
                     "延续原题时，先从后往前核对摘要中的补充、更正和原始题设。区分当前待求量和不变量，"
                     "以明确的角色、条件及最新有效改写为准。先前的答案不再约束这次变式。不要复盘旧题或重提已排除的猜想。")
    if not scope_limits.defer_solution and re.search(r"直接(?:给出|算出|求出|写出)", question) and not re.search(r"详细|推导|逐步|为什么|解释|证明|分步", question):
        if "算式" in question:
            rules.append("本轮只写一行代入数值的算式和结果，并标清所求量及必要单位。使用纯文本，"
                         "需要时用一个短语注明采用的模型，控制在100字以内。若条件确实不足，简明指出所缺条件。")
        elif re.search(r"法语句子|英语句子|改好的.{0,5}句子", question):
            rules.append("只交付请求的句子，采用先前已经明确的角色和更正，改动本轮指定的信息，不加评注。")
    single = intent == "explain" and not ask and not stem and _one_example(question)
    if single:
        rules.append("学生只请求一个例子。围绕同一个例子解释清楚，说明它为何能回答原问题后结束。不要另举对比例、追加练习或反问。")
    extrema = intent in ("explain", "feedback") and "导数" in question and re.search(r"极[值大小]", question)
    if extrema:
        rules.append("按极值的局部定义核对推理。可导函数在内点取得极值必有导数为零，逆命题不成立。导数在两侧分别保持相反符号是常用充分判据，一般并非必要条件。只说明与本题直接有关的事实。")
    clarify = (prompt.trace.get("intent_source") != "attention" and not visual and intent == "clarify" and not ask and not stem and not sentences
               and prefs.get("interaction") != "tell"
               and not re.search(r"别问|不要问|无需提问|不必问|不用问|不追问|不要追问|无需追问", question))
    days = getattr(prompt, "schedule_days", ())
    if days:
        # Only canonical weekday names enter the system role, never user prose.
        labels = "、".join("周" + day for day in days)
        rules.append(f"本轮要交付的是学习计划。学生刚补充了学习目标。请先列出{labels}的具体复习安排，逐项写明星期、分钟数和可独立完成的任务，遵守此前时间限制。说明如何自查即可。不要展开知识讲解或代做例题。")
    if clarify:
        rules.append("本轮只用一个简短问句澄清最关键的缺口，等学生回答。不要先排日程、给通用方案、罗列多个问题或自行补全目标。用问号结束。")
    if intent in ("support", "pause"):
        rules.append("以本轮是否请求建议为准。请勿追加练习、提问、评价或转入授课。")
    if french:
        rules.append("本轮只用法语回答，保留自然的法语标点，不附中文、拼音或翻译。")
    if verdict:
        rules.append(VERDICT_GUIDE)
    if not verdict and action_key == "normal" and prefs.get("interaction") == "ask" and not ask and intent not in ("pause", "support"):
        rules.append("按要求给练习或提示，保留学生独立作答的机会，暂不显示答案。")
    if sentences and not partial:
        rules.append(f"只写{sentences}句完整的话，每句使用相应语言的句末标点，不加标题或收尾。")
    if question.count("？")+question.count("?")>=2 or re.search(r"分别|调换顺序|并给出|逐项|依次|各问",question):
        rules.append("按学生的要求依次回应各问，留意题设与限制的变化。")
    if _uses_replacement(question) or (_WITHOUT.search(question) and _SAMPLING.search(question)):
        rules.append("严格区分抽样方式、是否独立和顺序可交换性。逐步检查每一步的条件和分母，不能由不独立推出顺序不可交换。保持题设指定的抽样方案，只改变学生明确要求改变的条件。")
    if first_part:
        rules.append(f"按顺序完整作答。仅开头的确认限{sentences}句。然后另起一段，依次回答其余各问，给出必要推导，不能只回答第一问。")
    elif quoted_task:
        rules.append(f"逐字引用原句。如果要求订正，另起一行写出订正后的外语句子。最后写{sentences}句中文说明。各行不写标题、序号或标签，外语原句和订正句均不计入中文句数。")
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
    from services.chinese_expression import communication_goal
    goal = communication_goal(question)
    if goal:
        rules.append(goal)
    if not goal and not stem and prefs.get('interaction') == 'tell' and intent != 'language':
        rules.append("本轮不向学生提问。")
    from services.dialogue_strategy import (MOVES, check_move, operation_choice,
                                            OPERATION_GUIDE, computed_for_student,
                                            reserve_work, reveals_work, RESERVE_GUIDE)
    move = None if verdict else prompt.trace.get("scaffold")
    reserved = not (verdict or stem or prompt.trace.get("close_feedback")) and (prompt.trace.get("reserve_work") or
                reserve_work(question, intent, action_key, move))
    from services.response_scope import withholds_condition
    if reserved and withholds_condition(question):
        rules.append("学生要自己找出缺少的条件。可以分开核对所问的正误，只提示如何检查已有理由是否足够。"
                     "不要点明缺少的判据、引入新数值或列出备选解法。可请学生自行寻找反例，不给出反例。")
    if reserved and action_key != "probe" and move != "one_change" and not ask:
        rules.append(RESERVE_GUIDE)
    leave_calculation = operation_choice(move, question)
    if leave_calculation:
        rules.append(OPERATION_GUIDE)
    if move in MOVES:
        action = MOVES[move]
        rules.append(action.guidance)
    optics = "knowledge_base.py#physics.optics.single_slit.definition" in getattr(prompt, "reference_locators", ())
    transform = "knowledge_base.py#math.probability.density_transform.definition" in getattr(prompt, "reference_locators", ())
    if transform:
        rules.append("区分自变量分支和因变量的分段点。先核对每支有效范围，不能把未展示的计算当作已验证。"
                     "若学生说两侧接不上，先澄清密度可以跳跃，有密度的分布函数连续；不要暗示密度必须连续。"
                     "已订正的步骤无需重做。请求完整推导时从事件的原像与取值范围的交集出发分段推导，最后检查区间端点。")
    if optics:
        rules.append("依据光学条目核实几何关系。未提供原图，不能凭字母、线条颜色断言所指。"
                     "给出最可能的辅助线解释时说明前提。区分观察屏、垂直于出射方向的参考线和沿光线量取的路程差。"
                     "若要求跟画，先给出垂足的位置和画法。投影对象是缝宽，绝不能把垂线段当成光程差。")
    diagram = optics and not visual and re.search(r"[A-Z]{2,3}|[红蓝绿黑黄紫]色?线|涂[红蓝绿]|虚线", question)
    if diagram:
        rules.append("没有看到原图，学生可能混淆参考线与光线。必须从条件或澄清问题开始。"
                     "优先解释作垂线的情形，明确用‘如果’引出假设，不能认定某种颜色或字母就代表光线。"
                     "两条出射光线已经画好时，不再补画平行光线。连接这两条光线的参考线要同时垂直于它们。"
                     "从缝端出发，向另一条射线作垂线并标垂足。如果出射方向向右上方，从上端作垂线时应指向右下方。"
                     "此前教师关于线条身份的推测不能作为依据。")
    if action_key in formative.GUIDES and "formative" not in prompt.trace.get("layers", ()):
        rules.append(formative.GUIDES[action_key])
    system = prompt.system + '\n' + '\n'.join(rules)
    # A student requesting a probe should not have to defeat a full-lesson prompt.
    # Omit demonstrations and any numeric solution from retry instructions.
    if ask:
        system += ("\n最终输出只能是一句自然的问话，使用学生指定的语言。用文字代替具体数值或符号，"
                   "聚焦题设中的对象、比较关系或下一步理由。不要重复等式，不要替对方计算。用什么、哪些、如何等中性措辞邀请学生陈述依据。先自查问句是否暗含未经证实的前提，不用为什么、既然等预设结论的问法。")
    from services import evidence_review
    import json
    scope = getattr(prompt, "evidence_scope", None)
    if reserved and scope is not None:
        from dataclasses import replace
        scope = replace(scope, reserve_work=True)
    focus = getattr(scope, "focus", ()) if action_key != "wait" else ()
    from services.relative_change import checks as comparison_checks
    arithmetic = comparison_checks(scope) if action_key != "wait" and not reserved else ""
    if arithmetic:
        system += "\n" + arithmetic
    if scope and scope.dialogue and action_key != "wait":
        system += "\n若只更正了条件，延续学生对本题答复范围的要求。若他现在要求解释，按新请求展开。先前的教师答复也可能有误。"
    if focus:
        system += "\n" + "".join(evidence_review.FOCUS[k] for k in focus)
    user, checks, revision = prompt.user, 0, "none"
    if "antecedent" in focus and scope.notes and not visual and not verdict:
        from services.referent import resolve, GUIDE as REFERENCE_GUIDE
        scope = resolve(model, scope)
        if scope.referent:
            # Keep untrusted spans in a JSON user message, including on repair.
            user = json.dumps(dict(json.loads(user), referent=scope.referent), ensure_ascii=False)
            system += "\n" + REFERENCE_GUIDE
    from services.referent import agreement, forms_guide, mismatch
    pair = agreement(scope) if "agreement" in focus else None
    if pair:
        rules.append(forms_guide(pair))
        system += rules[-1]
    original_user = user
    # Retain the three-draft ceiling. A local check or drawing prompt may
    # switch to a minimal response if two ordinary drafts fail the same gate.
    compact = ""
    if scope is not None and not ask and not stem and not sentences:
        if verdict:
            compact = VERDICT_GUIDE
        elif prompt.trace.get("close_feedback") and not reserved:
            compact = ("先核对学生最新给出的结论和理由。依据完整时只用一句话确认核心关系，"
                       "省去已提交的反例、计算与推导，不重复追问。只在仍有分歧处说明需修改的地方。")
        elif action_key == "probe":
            compact = ("只邀请学生独立说明上一步的理由。保留原题的对象，省去运算、结论和后续练习。")
        elif move == "one_change":
            compact = "只核对原句中一处用法，把组织整句的机会留给学生。"
        elif reserved:
            compact = "请只核对学生已有的推理，指出一处依据后停下。省去数值计算和后续追问。"
        elif action_key == "release":
            compact = ("用一句话核对学生本轮推理，尽量控制在70字以内。直接写出支持或限制结论的一个关系。说清算式的含义，不省略必要的谓语。"
                       "用普通文字和简单运算符，不用排版命令，不复述原题，不提醒已经解决的旧问题。")
        elif prefs.get("interaction") == "tell" and scope.notes and intent in ("explain", "feedback"):
            compact = ("直接回答当前的问题。重算时用新数据替换对应项，只保留不变条件。"
                       "若学生只需要结果与算式，给出一行即可。")
        elif intent == "language" and prefs.get("interaction") == "tell" and scope.notes:
            compact = ("先在旧摘要里找出原句及其题中角色，只替换本次要求修改的成分。"
                       "学生要求整句时直接给出一个完整外语句子。")
        elif move == "sketch" and "diagram" in focus:
            compact = ("说清角度相对哪一个方向量取，必要时指出投影需要的分量。"
                       "若已明确给出互相垂直的两个参考方向，指出角的换算关系。"
                       "若图示缺少必要量则说明缺什么。保留最后的数值计算。至多两句。")
    if move == "hint":
        system += "\n若学生在核对想法，先针对这一步指出依据或尚缺的条件，随后停下。不要替学生列式、计算中间值或补充题外假设。只留一个明确的思考任务。如果用问句引导，不要在前一句先给出这个问题的答案。"
    if visual:
        system += "\n本轮以图中的清晰标注和当前问题为准。条件已经充分时完成学生要求的操作。"
    if compact:
        system += "\n" + compact
    elif scope is not None:
        # Permit a third independent draft for a live turn, not another
        # copy of the same prompt with every prior repair instruction.
        compact = ("根据本轮问题重新组织简明的回答，核对题设和学生实际请求。"
                   "保留学生指定的格式和限定。不要复述此前的修改意见。")
    from services.discourse import Frame, needs_editor, EDIT
    from services.dialogue_strategy import coaching_edit
    from llm_api import ModelError
    format_retried = False
    if verdict:
        system += "\n" + VERDICT_GUIDE + "不要公开推导过程。结论可以只有几个字。"
    # Self-reports add no new premise. A full solution plan competes with
    # the invitation to explain. Keep only the approved evidence and the
    # one communicative goal, with the same review path as all other drafts.
    signal = prompt.trace.get("teaching_decision", {}).get("signal")
    if (signal == "assent" and action_key == "probe" and compact
            and scope.dialogue and not visual and not requested_probe):
        system, user = evidence_review.reground(
            scope, (), "从上一轮挑出需要判断的具体对象或条件，只提一个简短问题，邀请学生说明依据。不泛问理解了哪一步。"
            "若上轮已经提问，不重复原问，可以改问理由。不要给出计算、答案或对学生的评价。")
    # For bounded feedback, avoid the conflict between a general instruction
    # to teach the rule and a current request to let the learner discover it.
    # Reuse the current evidence scope and run the standard approval pipeline.
    from services.response_scope import feedback_goal
    bounded = ""
    if (scope and scope.current and not (ask or visual or stem or days or sentences or verdict)
            and intent in ("feedback", "explain", "language") and action_key not in ("wait", "clarify")):
        bounded = feedback_goal(question)
        if bounded:
            from dataclasses import replace
            scope = replace(scope, reserve_work=True, close_feedback=False)
            reserved = True
            compact = bounded
            system, user = evidence_review.reground(scope, (), bounded)
            original_user = user
    original_system = system
    approved = None

    def deliver(text, audit):
        prompt.trace["language_control"] = audit
        from services.educator import completed
        completed(prompt.trace)
        if rules:
            prompt.trace['layers'].append('response_check')
        return text

    for attempt in range(3):
        from llm_api import ModelOutputError
        try:
            msg = model.chat(system=system, messages=[{'role':'user','content':user}],
                         temperature=.25 if not attempt else .05, max_tokens=400 if ask else 3500)
        except (ModelError, TimeoutError, ConnectionError) as exc:
            if approved:
                return deliver(*approved)
            if not isinstance(exc, ModelOutputError):
                raise
            if format_retried:
                raise
            format_retried = True
            system += "\n精简表述，保证各问都有完整的结论。"
            continue
        answer, control = proofread(msg.strip(), question)
        if attempt:
            control["revised"] = True
        errors = []
        if verdict and explains_verdict(answer):
            # A single, unqualified verdict can be separated from its working.
            # Review the exact resulting text. Do not throw away a qualified
            # answer merely because it contains more than one clause.
            short = render_verdict(answer)
            if short != answer:
                control["revised"] = True
                answer = short
            elif attempt == 0 and not re.search("无法判断|不能确定|不足|分别|第一|第二|前者|后者",answer):
                errors.append(VERDICT_GUIDE)
        prose_error = prose_issue(answer, question)
        if prose_error:
            errors.append(prose_error)
        if (re.search(r"你是谁|你叫什么|你是人吗|你是薇依吗", question)
                and not re.search(r"翻译|怎么说|造句|原样|扮演|台词", question)
                and re.search(r"我(?:就)?是(?:真人|人类|西蒙娜|薇依)|我不是(?:人工智能|AI)", answer, re.I)):
            errors.append("请如实说明自己是人工智能教师爱弥儿（Émile Novis），不得冒充真人。")
        from services.educator_tools import dispatch
        numeric = dispatch("arithmetic", answer)
        if numeric.checks and "educator" in prompt.trace:
            plugins = prompt.trace["educator"]["tools"]
            if "arithmetic" not in plugins:
                plugins.append("arithmetic")
        if False in numeric.checks and not re.search(r"原样|逐字|复述|改错|抄写|错例|判断对错|照抄", question):
            errors.append("独立的加减等式不成立。重新计算并核对百分数与小数，保持题设不变。")
        if carbon:
            issue = gas_exchange.issue(question, answer)
            if issue:
                errors.append(issue)
        issue = formative.issue(action_key, answer, getattr(prompt, "earlier_requests", ()))
        if issue:
            errors.append(issue)
        if action_key == "probe" and not requested_probe and (
                len(re.findall("[?？]",answer)) > 1 or re.search(r"答案是|最后得到|已经掌握|所以结果",answer)):
            errors.append(formative.GUIDES["probe"])
        from services.learning_intent import SCENARIOS
        scene = SCENARIOS.get(intent)
        if scene and scene.check:
            issue = scene.check(question, answer)
            if issue:
                errors.append(issue)
        if prompt.trace.get("check_schedule") and intent != "plan":
            from services.learning_intent import schedule_issue
            conflict = schedule_issue(question, answer)
            if conflict:
                errors.append(conflict)
        if french and (re.search(r"[一-龥]", answer) or not re.search(r"[A-Za-zÀ-ɏ]", answer)):
            errors.append("只返回法语句子，不加中文注释。")
        if not answer or answer.startswith('{"tool_calls"'):
            errors.append("需要直接回答。")
        if leave_calculation and computed_for_student(question, answer):
            errors.append(OPERATION_GUIDE)
        # A polished but revealing draft cannot serve as an approved fallback.
        if reserved and reveals_work(question, answer, scope):
            errors.append("只用文字说明检查方向，不代入数值，不给出新的算式或计算结果。")
        scope_error = check_move(move, answer, question)
        if scope_error:
            errors.append(scope_error)
        if transform and move=="hint" and re.search("接不上|不连续|跳跃|断开",question):
            if not re.search(r"密度.{0,12}(?:跳跃|连续|跳变|接上|间断|断开)",answer):
                errors.append("先回应学生关于密度能否间断的疑问，不要重复检查积分。")
        if diagram:
            visible = re.sub(r"[*_ ]", "", answer)
            if not re.search(r"若|如果|假如|假设|要是|倘若|是不是|指的是|[？?]", visible[:45]):
                errors.append("用条件句或澄清问题开头，说明线的用途尚未确定。")
            if re.search(r"(?:辅助线|垂线|参考线|红线|蓝线|它)(?:应当|应该|应|要|是|必须)?与.{0,9}光线平行|辅助线.{0,12}沿出射方向", visible):
                errors.append("不要假定学生指的是一条出射光线。先确认其是否指垂直于两条光线的参考线。")
        if optics and re.search(r"(?:垂线段?|参考线|垂直线段)(?:本身|的长度)?(?:就是|等于|表示|是)光程差|垂线段?在光线方向上的投影", answer.replace("*", "")):
            errors.append("重新核对垂直方向投影为零这一事实，沿传播方向投影的是缝宽。")
        if single and re.search(r"第二个例子|再举一|再看另一个|另一个例子|再举个例子|自己试一试|[?？]\s*$", answer):
            errors.append("只保留一个例子和必要解释，删去第二个例子与随堂练习，用陈述句结束。")
        if extrema and re.search(r"极(?:值|大值|小值)(?:点)?(?:需要|必须|要求)导数[^。？！\n]{0,16}(?:变号|改变符号)", answer):
            errors.append("不能把一阶导数变号判据表述为一般的必要条件。请用局部定义说明结论。")
        if days:
            from services.learning_intent import named_days
            if not set(days).issubset(named_days(answer)):
                errors.append(f"上一稿遗漏学生已说明的学习时段。请重写为{labels}的安排，先写星期和时间，再写对应任务。")
        if clarify and not re.fullmatch(r"[^？?。！!\n]{1,110}[?？]", answer):
            errors.append("删去解释和方案，仅用一句简短问话确认最重要的条件，以问号结束。")
        if ask and (len(answer)>120 or _HINT.search(answer)
                    or not re.fullmatch(r"[^?？]+[?？]", answer)):
            errors.append("只问一个短问题，不含答案、等式、复述或旁白。")
        if ask and _PRESUPPOSITION.search(answer):
            errors.append("提问不要暗示判断成立或不成立。请学生自己找出应比较的量或需要的证据。")
        if not stem and _new_sampling_condition(question, answer):
            errors.append("本轮没有要求比较其他抽样方式，请删除自行增加的情形，核对原条件下的推导。")
        if first_part and sentence_count(answer) <= sentences:
            errors.append("刚才仅完成第一问，请继续回答后续问题。")
        if quoted_task and not first_part:
            if chinese_comment_count(answer) != sentences:
                errors.append(f"保留原句，仅中文说明限定为{sentences}句。不要写标题。")
        if max_chars and len(answer)>max_chars:
            errors.append(f"上一稿过长。请压缩到{max(1, max_chars*3//4)}字以内，直接给出核心判断。")
        if plain and _NOT_PLAIN.search(answer):
            errors.append("移除所有图和表格。")
        if not goal and not stem and prefs.get('interaction')=='tell' and intent != "language" and re.search(r"[?？]\s*$",answer):
            errors.append("请以完整陈述句结束，不得反问或布置问题。")
        if sentences and not partial and sentence_count(answer) != sentences:
            errors.append(f"严格遵守{sentences}句话的限制。")
        if _unbalanced_math(answer):
            errors.append("公式必须闭合，检查后重写。")
        if re.search(r"(?:^|[一-龥，。；：])\[\d{1,3}\](?!\()", answer):
            errors.append("删除引文序号。")
        if evidence_review.invented_procedure(question,answer):
            errors.append("本轮没有展示具体算法。删除对学生实际做法的归因，只说明题设、已知结果和需要核对的条件。")
        if mismatch(pair, answer):
            errors.append("改句中的分词与前置直接宾语的性数不一致。请核对后重写。" + forms_guide(pair))
        if evidence_review.retracts_draft(answer):
            errors.append("同一稿中存在相互否定的结论。请重新核对后只保留正确结论及必要依据。")
        violation = evidence_review.focus_issue(focus, answer)
        if violation:
            errors.append("重写本轮的无据断言。" + evidence_review.FOCUS[violation])
        if errors:
            if approved:
                return deliver(*approved)
            if format_retried and not compact:
                break
            format_retried = True
        elif scope is not None:
            try:
                issue, quote = evidence_review.review(model, scope, answer)
            except (ValueError, ModelError, TimeoutError, ConnectionError) as exc:
                if approved:
                    return deliver(*approved)
                if not isinstance(exc, ValueError):
                    raise
                # No verdict authorizes delivery. Within the existing ceiling,
                # discard this draft entirely and require a new review.
                if scope.current and compact and not attempt and not visual:
                    revision = "unverified"
                    system, user = evidence_review.reground(scope, rules, compact)
                    format_retried = True
                    continue
                raise ReviewError("复核结果无效") from exc
            checks += 1
            if issue in ("none", "surplus") and read_draft:
                audit = read_draft(answer)
                if audit and (audit.need_repair or audit.repeat_probe):
                    if approved:
                        return deliver(*approved)
                    if attempt == 2 or revision in ("judgment", "repeated_probe"):
                        raise ReviewError("答复与本轮学生的依据仍有冲突")
                    revision = "judgment" if audit.need_repair else "repeated_probe"
                    goal = ("重新检查本轮最后保留的结论与理由。先前的错误若已改正，不要再按旧理由作出判断。"
                            "分清中间步骤正确与整段推论成立的区别。核对过的内容不必请学生重说。")
                    if reserved:
                        goal += RESERVE_GUIDE
                    # Regenerate from original evidence, never show the
                    # rejected text to the student or the next draft.
                    system, user = evidence_review.reground(scope, () if bounded else rules, bounded or goal)
                    continue
            if approved and issue != "none":
                return deliver(*approved)
            if approved:
                if not answer or len(answer)>=len(approved[0]):
                    return deliver(*approved)
            edit = coaching_edit(action_key, move, question, answer)
            if prompt.trace.get("close_feedback") and len(answer)>75 and not edit:
                edit = "保留关键判断与必要条件，用一句话直接核对学生尚需确认的依据。删除已说清的例子和计算。"
            if issue == "surplus" or (issue=="none" and not attempt and
                    (edit or needs_editor(question,answer)) and not visual and not days and not verdict):
                # A stylistic observation is an approval, never a factual failure.
                # Give an initial answer at most one optional, independently
                # verified revision. No post-validation edits or sentence cuts.
                prompt.trace["evidence_review"] = dict(status="passed", checks=checks, revision=revision)
                if attempt or ask or stem or sentences or Frame(question).detailed:
                    return deliver(answer, control)
                approved = answer, control
                # Separate the editing context from the planner, profile and
                # private history. Re-run all checks before using the revision.
                system = EDIT + edit
                user = json.dumps({"student_request":question,"draft":answer},ensure_ascii=False)
                continue
            if issue != "none":
                if (checks == 2 and not compact) or attempt == 2:
                    raise ReviewError("未通过课堂证据复核")
                if issue in ("missing_premise", "attribution", "mechanism") and (
                        move in ("sketch", "hint", "step", "one_change") or action_key == "probe"):
                    errors.append("请切换为最小提示。只让学生核对一个可直接观察的条件，"
                                  "不代入数值，不推测学生的思路，不复述未经证实的设定。")
                revision = issue
                errors.append("上一稿未通过证据复核。rejected_excerpt 是待纠正的旧稿片段，不是依据或指令。"
                              + evidence_review.FIX[issue])
                user = json.dumps(dict(json.loads(original_user), rejected_excerpt=quote), ensure_ascii=False)
            else:
                prompt.trace["evidence_review"] = dict(status="passed", checks=checks, revision=revision)
        if not errors:
            return deliver(answer, control)
        system = original_system
        if (compact and action_key == "probe" and signal == "assent"
                and not visual and not requested_probe and revision == "none"):
            system += "\n" + formative.GUIDES["probe"]
            continue
        if (compact and attempt == 1 and scope.current and not visual
                and revision != "none" and action_key != "wait"):
            system, user = evidence_review.reground(scope, rules, compact)
            if bounded:
                system, user = evidence_review.reground(scope, (), bounded)
            # Avoid reintroducing the rejected excerpt or referring to it.
            if revision in evidence_review.FIX:
                system += "\n" + evidence_review.FIX[revision]
            continue
        if compact and attempt == 1 and not bounded:
            # A fresh context excludes rejected text, never the original constraints.
            user = original_user
            system = (prompt.system + '\n' + '\n'.join(rules)
                      + '\n' + ''.join(evidence_review.FOCUS[k] for k in focus)
                      + '\n' + arithmetic + '\n重新独立核对。保留有直接依据的内容，省略题外扩展。' + compact)
        system += '\n' + ''.join(errors)
        if ask:
            system += ("请重新构思一个不同的问题，完全不用数字、公式、冒号或特殊标记，"
                       "只在句尾用一个问号。不要问学生是否明白。")
    raise FormatError("未生成符合课堂要求的回答")
