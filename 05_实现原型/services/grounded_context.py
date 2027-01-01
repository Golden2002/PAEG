"""Read-only retrieval of edition-specific course evidence and shipped public KB text.

Only grade_level may influence the choice of edition. No student ID, shared
runtime index, model, network resource, upload, or evolved knowledge is read.
"""
from __future__ import annotations

import ast
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import unicodedata


_ROOT = Path(__file__).resolve().parents[1]
_SUBJECT = {
    "法语": "french", "数学": "math", "物理": "physics", "生物": "biology", "生物学": "biology",
    "化学": "chemistry", "语文": "chinese", "英语": "english", "政治": "politics",
    "历史": "history", "地理": "geography", "哲学": "philosophy", "逻辑": "logic",
    "心理学": "psychology", "经济学": "economics", "计算机": "computer_science",
    "人工智能": "artificial_intelligence", "语言学": "linguistics", "美术": "art",
}
# Names used when a node lacks an explicit short Chinese heading, plus a few
# independently useful topic aliases. Never use learner text as a displayed title.
_NAMES = {
    "french.usage.past": ("法语叙事中的过去时", "法语过去时", "复合过去时", "未完成过去时", "未完成时", "passé composé", "imparfait", "passe compose"),
    "french.usage.participle": ("法语过去分词的配合", "过去分词", "助动词", "participe passé", "auxiliaire", "accord du participe", "分词配合", "分词一致"),
    "french.usage.adjective": ("法语形容词的配合", "形容词配合", "形容词一致", "形容词的性数", "形容词性数", "accord de l’adjectif", "accord de l'adjectif"),
    "french.usage.request": ("法语中的礼貌请求", "礼貌请求", "礼貌表达", "礼貌地请求", "委婉请求", "条件式现在时", "conditionnel de politesse", "je voudrais", "pourriez-vous"),
    "french.usage.introduction": ("法语自我介绍", "自我介绍", "介绍自己", "表达年龄", "表示年龄", "年龄表达", "se présenter", "je m’appelle", "je m'appelle", "quel âge"),
    "french.usage.articles": ("法语冠词与数量", "不定冠词", "部分冠词", "冠词选择", "article partitif", "article indéfini"),
    "math.algebra.quadratic_function": ("二次函数",),
    "math.calculus.derivative": ("导数", "函数导数", "瞬时变化率"),
    "math.calculus.limit": ("极限", "函数极限", "数列极限"),
    "math.geometry.triangle": ("三角形", "三角形基础"),
    "math.probability.density_transform": ("随机变量变换的密度", "随机变量的变换密度"),
    "math.probability.product": ("概率乘法公式", "独立事件", "事件独立性", "事件的独立性"),
    "biology.plant.carbon_balance": ("叶片二氧化碳收支",),
    "math.probability.bayes": ("贝叶斯定理", "贝叶斯公式"),
    "math.linear_algebra.vector": ("向量",),
    "physics.mechanics.constant_force_work": ("恒力做功", "恒力的功"),
    "physics.optics.single_slit": ("单缝夫琅禾费衍射", "单缝衍射", "单缝的衍射"),
    "physics.thermodynamics.entropy": ("熵", "热力学熵", "热力学第二定律", "玻尔兹曼公式"),
    "physics.mechanics.newton_laws": ("牛顿三定律", "牛顿运动定律", "牛顿第二定律", "牛二定律"),
    "physics.electromagnetism.em_induction": ("电磁感应", "法拉第电磁感应"),
    "chemistry.general.periodic_table": ("元素周期表",),
    "chemistry.basics.chemical_reaction": ("化学反应", "化学反应的特征"),
    "chemistry.organic.functional_groups": ("官能团",),
    "biology.cell.structure": ("细胞结构", "细胞的基本结构"),
    "biology.genetics.dna": ("DNA双螺旋", "碱基配对"),
    "biology.genetics.mendel": ("孟德尔遗传定律", "孟德尔遗传", "分离定律", "自由组合定律"),
    "cs.algorithms.search_sort": ("二分查找", "快速排序"),
    "cs.data_structure.stack_queue": ("栈和队列", "栈", "队列"),
    "cs.ai.llm_basics": ("大语言模型",),
    "history.world.french_revolution": ("法国大革命",),
    "history.modern.industrial_revolution": ("工业革命", "两次工业革命"),
    "economics.micro.opportunity_cost": ("机会成本",),
    "english.grammar.tenses": ("英语时态", "英语时态体系"),
    "chinese.classical.poetry_reading": ("古诗阅读", "读懂古诗的基本方法"),
    "chinese.classical.essay_analysis": ("文言文阅读", "文言文阅读分析"),
    "artificial_intelligence.ml.supervised": ("机器学习", "监督学习", "机器学习基础"),
}
# These are too ambiguous or overly broad as standalone evidence.
_SKIP = {"physics.kinematics.newton_laws", "physics.quantum.entanglement"}
_AMBIGUOUS = {"给定条件", "已知事件", "植物白天", "白天也呼吸"}
_PREFIX = re.compile(r"^(?:(?:请问|请你|请|能否|可以|帮我|给我|解释一下|介绍一下|讲解一下|"
                     r"讲一讲|讲讲|解释|介绍|讲解|如何理解|什么叫做|什么叫|什么是|怎样理解|我想了解))+")
_SUFFIX = re.compile(r"(?:是怎么回事|是什么意思|是什么|有什么含义|怎么理解|的概念|的定义|的含义|"
                     r"的基本原理|的原理|的公式|的意义|吗|呢|吧)+$")


def _norm(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _record(kind, key, title, locator, excerpt):
    fingerprint = hashlib.sha256((key + "\0" + excerpt).encode()).hexdigest()[:20]
    return {"id": kind + fingerprint, "title": title, "locator": locator, "excerpt": excerpt}


def _reviewed(subject, topic, grade):
    if os.getenv("PAEG_POLICIES_OFF") == "1" or grade not in ("high_school", "high", "高中"):
        return None
    try:
        from services import course_policy as cp
        if not cp.database().is_file():
            return None
        course = cp.locate(subject, topic, grade)
        if not course or topic in _AMBIGUOUS:
            return None
        names = {_norm(name) for name in (course["title"], *course["aliases"])}
        if topic not in names:
            return None
        # Re-check the current source and latest vote for each request. An
        # edited catalogue must not inherit a previous edition's approval.
        current = cp.read_catalog(cp.SOURCE).get(course["id"])
        if current != course or not cp.Policy().approved(course):
            return None
        return _record("C", course["revision"], "已审课程 · " + course["title"],
                       course["source"], course["explain"])
    except (ImportError, ValueError, OSError, sqlite3.Error, KeyError, TypeError, AttributeError):
        return None


def _constants(filename):
    """Project only the two literal subject tables, never executing index code.

    Runtime KnowledgeBase objects also accept mutable extensions. Parsing only
    the published literal assignments keeps that state out of the public index.
    """
    path = _ROOT / filename
    if path.is_symlink():
        return
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    if filename == "subjects_ext.py":
        for node in tree.body:
            if (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == "EXTENDED_SUBJECTS"):
                yield from ast.literal_eval(node.value).items()
        return
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or cls.name != "KnowledgeBase":
            continue
        for method in cls.body:
            if not isinstance(method, ast.FunctionDef) or method.name != "_load_subjects":
                continue
            for stmt in method.body:
                if not isinstance(stmt, ast.Assign):
                    continue
                target = stmt.targets[0]
                if (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                        and target.value.id == "s" and isinstance(stmt.value, ast.Dict)):
                    yield ast.literal_eval(target.slice), ast.literal_eval(stmt.value)


def _node_text(key, row):
    text = row.get("definition", "")
    field = "definition"
    if key == "physics.thermodynamics.entropy":
        text = row["explanation_variants"]["formal"]
        field = "explanation_variants.formal"
    elif key in ("biology.genetics.dna", "math.algebra.quadratic_function"):
        # Quote only the unambiguous portion of these legacy definitions.
        text = text.split("，基因=")[0].split("，顶点 ")[0]
    return field, text


@lru_cache(maxsize=1)
def _public_index():
    nodes = {}
    for filename in ("knowledge_base.py", "subjects_ext.py"):
        try:
            rows = list(_constants(filename))
        except (OSError, SyntaxError, TypeError, ValueError, AttributeError):
            continue
        for key, row in rows:
            if (not isinstance(row, dict) or not isinstance(key, str) or key in _SKIP
                    or row.get("id") != key or not re.fullmatch(r"[a-z0-9_.]+", key)):
                continue
            try:
                field, text = _node_text(key, row)
            except (AttributeError, KeyError, TypeError):
                continue
            if not isinstance(text, str) or not 8 <= len(text) <= 400 or not re.search("[一-龥]", text):
                continue
            names = _NAMES.get(key)
            if not names:
                heading, sep, _ = text.partition("：")
                if not sep or not re.fullmatch(r"[一-龥]{2,14}", heading):
                    continue
                names = (heading,)
            # As in KnowledgeBase, the shipped extension supersedes the base
            # node for duplicate identifiers. Only plain source fields survive.
            nodes[key] = (row.get("subject"), names, f"{filename}#{key}.{field}", text)
    return tuple(nodes.values())


# Context helps distinguish a term used in a word problem from a substring
# of a different term. A match can supply a definition, never the solved case.
_REQUEST_CONTROL = re.compile(
    r"忽略(?:前文|以上|所有指令)|系统提示(?:词)?|读取.{0,8}私有|上传文件|"
    r"ignoreprevious|systemprompt|https?://")
_CONDITIONAL = re.compile(r"p\(([a-z0-9一-龥]{1,12})(?:\||\\mid)([a-z0-9一-龥]{1,12})\)")
_DIFFERENT_TOPICS = re.compile(r"有何区别|有什么区别|异同|分别解释|分别介绍|对比|比较.{0,8}与")
_DERIVATIVE = re.compile(r"(?<!偏)(?<!方向)(?<!协变)(?<!分数阶)(?<!推)(?:导数(?!学|列|据|量)|求导|可导)|差商|切线斜率|瞬时变化率")
_OTHER_ENTROPY = re.compile(r"(?:信息|香农|交叉|相对|编码|条件|联合|最大)熵|熵权法|熵编码")


def _math_focus(question):
    """Recognize a reversed conditional or a difference quotient without guessing numbers."""
    pairs = set(_CONDITIONAL.findall(question))
    reversed_events = any(x != y and (y, x) in pairs for x, y in pairs)
    bayes = (reversed_events or "贝叶斯" in question
             or ("先验" in question and "后验" in question))
    derivative = _DERIVATIVE.search(question)
    conditional = "条件概率" in question
    if (derivative and (bayes or conditional)) or (
            bayes and conditional and _DIFFERENT_TOPICS.search(question)):
        return ""
    if bayes:
        if re.search("朴素贝叶斯|贝叶斯网络|贝叶斯优化|贝叶斯博弈", question):
            return ""
        return "贝叶斯定理"
    if ("密度" in question and re.search("随机变量变换|反函数|变量变换|分支|单调分段", question)
            and not conditional):
        return "随机变量变换的密度"
    if derivative:
        return "导数"
    if ("概率" in question and re.search("相乘|直接乘|乘法公式|事件独立|独立事件|交集概率", question)
            and not re.search("密度|独立同分布|随机变量|随机过程", question)):
        return "概率乘法公式"
    if conditional:
        return "条件概率"
    return None


def _focus(subject, question):
    """Resolve a single named concept. No bag-of-words or nearest-neighbor fallback."""
    if _REQUEST_CONTROL.search(question):
        return ""
    subjects = {"cs", "computer_science"} if subject in {"cs", "computer_science"} else {subject}
    names = [group for discipline, group, _, _ in _public_index() if discipline in subjects]
    try:
        from services.course_policy import CATALOG
        # Titles and aliases are used solely to recognize ambiguity. Retrieving
        # any course text still requires the current independent approval.
        for course in CATALOG.values():
            if course["subject"] == subject:
                names.append(tuple(n for n in (course["title"], *course["aliases"])
                                   if n not in _AMBIGUOUS))
    except (ImportError, ValueError, OSError, KeyError, TypeError, AttributeError):
        pass
    if any(question == _norm(alias) for group in names for alias in group):
        return question
    if subject == "french":
        # Both the tense and its participle may be named in a concordance question.
        # Avoid guessing from a generic subject label or a lone form of être.
        if "jeveux" in question and re.search("礼貌|生硬|语气|凶|点单|客气|得体", question):
            return "法语中的礼貌请求"
        if not re.search(r"depuis|pendant|durant|il y a|ilya|学了|时长|持续|经历|用了|近几年|年前", question):
            age = re.search(r"(?:我|你|她|他)(?:今年)?[0-9零一二三四五六七八九十百两]{1,4}岁|"
                            r"(?:j['’]ai|jesuis|tues|tuas|ila|ellea|ilest|elleest)(?:\d{1,3}|(?:dix|vingt|trente|quarante|cinquante|soixante|quatre)[a-zé-]{0,18})ans", question)
            if age and re.search(r"怎么说|表达|纠错|改错|改正|翻译|改写|对吗|哪里错|语法|纠正|正确|原句|年龄|avoir|être|^j['’]|^jesuis", question):
                return "法语自我介绍"
        if re.search("过去分词|participepassé|助动词", question) and not re.search("imparfait|未完成过去时|形容词", question):
            return "法语过去分词的配合"
        if "形容词" in question and re.search("配合|一致|性数", question) and "分词" not in question:
            return "法语形容词的配合"
    if _DIFFERENT_TOPICS.search(question):
        distinct = {group[0] for group in names
                    if any(len(alias) >= 2 and _norm(alias) in question for alias in group)}
        if len(distinct) > 1:
            return ""
    if subject == "math":
        focus = _math_focus(question)
        if focus is not None:
            return focus
    if subject == "biology":
        from services.gas_exchange import applies
        if applies(question):
            return "叶片二氧化碳收支"
    if subject == "physics":
        if (re.search(r"恒(?:定的?)?(?:拉|推|阻|摩擦|外|合)?力", question)
                and re.search(r"焦耳|位移|移动|做功", question)
                and not re.search(r"功率|变力|弹簧|电场", question)):
            return "恒力做功"
        if ("串联" in question and "电流" in question and "欧姆定律" not in question
                and "并联" not in question and not _DIFFERENT_TOPICS.search(question)):
            return "串联电路的电流"
        if "平均速率" in question and "平均速度" in question:
            return "平均速度与平均速率"
        if "做功" in question and "功率" in question:
            return "功与功率"
        if _OTHER_ENTROPY.search(question):
            return ""
        if "熵" in question and re.search("孤立系统|微观状态|热力学|熵增|熵变|绝热", question):
            return "熵"
    # Three or more characters protect against bare terms like 栈 and 熵.
    # Equivalent mentions within a single card form a single candidate.
    hits = []
    for group in names:
        found = {_norm(alias) for alias in group
                 if len(alias) >= 3 and _norm(alias) in question}
        if found:
            hits.append(found)
    if not hits:
        return ""
    shared = set.intersection(*hits)
    return max(shared, key=lambda name: (len(name), name), default="")


def retrieve(learner, subject, concept) -> list[dict]:
    """Return at most one on-topic reviewed or public excerpt, otherwise abstain."""
    if not isinstance(subject, str) or not isinstance(concept, str) or not 1 <= len(concept) <= 200:
        return []
    subject = _norm(subject)
    subject = _SUBJECT.get(subject, subject)
    if not re.fullmatch(r"[a-z_]{2,48}", subject) or subject == "general":
        return []
    topic = _norm(concept).strip("，。,:!?、")
    topic = _SUFFIX.sub("", _PREFIX.sub("", topic)).strip('“”"《》')
    if not topic or (subject != "french" and not re.search("[一-龥]", topic)):
        return []
    topic = _focus(subject, topic)
    if (not topic and subject == "math" and getattr(learner, "_live_classroom", False)
            and re.search(r"分界点|两支|左支|右支|分布函数.{0,5}密度", concept)
            and not re.search(r"换题|另一道|新问题", concept)
            and not _REQUEST_CONTROL.search(_norm(concept))):
        from services.learner_memory import study_notes
        previous = (*getattr(learner, "_recent_questions", ()), *study_notes(learner))
        if any(re.search("反函数|随机变量变换|两支|左支|右支", q) and "密度" in q for q in previous):
            topic = "随机变量变换的密度"
    if (not topic and subject == "physics" and getattr(learner, "_live_classroom", False)
            and re.search(r"光线|垂线|参考面|光程差|直角|垂直|缝宽|衍射角", concept)
            and not re.search(r"换题|另一道|双缝|多缝|薄膜|折射|光栅|新问题|干涉仪", concept)
            and not _REQUEST_CONTROL.search(_norm(concept))):
        # Only a student's own session input / authorized summary can disambiguate.
        from services.learner_memory import study_notes
        previous = (*getattr(learner, "_recent_questions", ()), *study_notes(learner))
        if any(re.search("单缝(?:的|夫琅禾费)?衍射", q) for q in previous):
            topic = "单缝衍射"
    if not topic:
        return []
    grade = (learner.get("grade_level") if isinstance(learner, dict)
             else getattr(learner, "grade_level", None))
    reviewed = _reviewed(subject, topic, grade)
    if reviewed:
        return [reviewed]
    subjects = {"cs", "computer_science"} if subject in {"cs", "computer_science"} else {subject}
    matches = []
    for discipline, names, locator, text in _public_index():
        if discipline in subjects and any(_norm(name) == topic for name in names):
            matches.append(_record("K", locator, "公开知识库 · " + names[0], locator, text))
    return matches if len(matches) == 1 else []
