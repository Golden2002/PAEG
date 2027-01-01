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
    "数学": "math", "物理": "physics", "生物": "biology", "生物学": "biology",
    "化学": "chemistry", "语文": "chinese", "英语": "english", "政治": "politics",
    "历史": "history", "地理": "geography", "哲学": "philosophy", "逻辑": "logic",
    "心理学": "psychology", "经济学": "economics", "计算机": "computer_science",
    "人工智能": "artificial_intelligence", "语言学": "linguistics", "美术": "art",
}
# Names used when a node lacks an explicit short Chinese heading, plus a few
# independently useful topic aliases. Never use learner text as a displayed title.
_NAMES = {
    "math.algebra.quadratic_function": ("二次函数",),
    "math.calculus.derivative": ("导数", "函数导数", "瞬时变化率"),
    "math.calculus.limit": ("极限", "函数极限", "数列极限"),
    "math.geometry.triangle": ("三角形", "三角形基础"),
    "math.probability.bayes": ("贝叶斯定理", "贝叶斯公式"),
    "math.linear_algebra.vector": ("向量",),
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


def retrieve(learner, subject, concept) -> list[dict]:
    """Return at most one exact reviewed or public excerpt, otherwise abstain."""
    if not isinstance(subject, str) or not isinstance(concept, str) or not 1 <= len(concept) <= 200:
        return []
    subject = _norm(subject)
    subject = _SUBJECT.get(subject, subject)
    if not re.fullmatch(r"[a-z_]{2,48}", subject) or subject == "general":
        return []
    topic = _norm(concept).strip("，。,:!?、")
    topic = _SUFFIX.sub("", _PREFIX.sub("", topic)).strip('“”"《》')
    if not topic or not re.search("[一-龥]", topic):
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
