"""离线复盘入口。不得注册为课堂工具、HTTP 接口或对话回调。

受信维护者先核对学科、学段、课程与样本独立性，按独立案例分配稳定的
随机 UUID.hex，同一案例多次转录沿用原编号。仅摘录 teaching_decision
中的 reflection，禁止传入原文、账号或画像。样本独立性无法由编号证明。
保留返回的批次摘要供复核。发现问题的样本须与后续支持及复评集隔离。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Mapping

from .course_policy import CATALOG, GRADES, Policy, digest

MIN_RETRIES = 3
RETEACH = (
    "如果学生收到提示后仍然困惑，请用一个具体例子补充必要的先修知识，"
    "只示范第一步，随后停下来，让学生自己尝试。学生能说明理由后，请逐步撤去提示。"
)


@dataclass(frozen=True)
class ReviewReport:
    unique_samples: int
    retries: int
    reductions: int
    batch_digest: str
    proposal_id: str | None


def propose_from_review(policy: Policy, samples: Iterable[Mapping[str, str]], *,
                        subject: str, grade_level: str, actor: str, course_id: str = "") -> ReviewReport:
    """仅发现反复重教的线索，不评价教学成效。原有提议的 ID 不代表状态改变。"""
    if not all(isinstance(v, str) for v in (subject, grade_level, actor, course_id)):
        raise ValueError("复盘范围与维护者编号必须为文本")
    grade = GRADES.get(grade_level, grade_level)
    if (not re.fullmatch("[a-z_]{2,60}", subject) or grade not in GRADES.values()
            or not actor.strip()):
        raise ValueError("必须明确指定学科、学段和维护者")
    if course_id:
        course = CATALOG.get(course_id)
        if not course or (course["subject"], course["grade"]) != (subject, grade):
            raise ValueError("课程与复盘范围不符")

    cases = {}
    for sample in samples:
        if not isinstance(sample, Mapping) or set(sample) != {"sample_id", "reflection"}:
            raise ValueError("仅允许提供去标识的样本编号与复盘信号")
        key, signal = sample["sample_id"], sample["reflection"]
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise ValueError("请使用随机生成的匿名样本编号")
        if signal not in ("retry_with_example", "reduce_support", "none"):
            raise ValueError("未知的复盘信号")
        if cases.setdefault(key, signal) != signal:
            raise ValueError("同一案例的复盘信号冲突，请先核实")

    retries = sum(s == "retry_with_example" for s in cases.values())
    reductions = sum(s == "reduce_support" for s in cases.values())
    fingerprint = digest(["turn-review-v1", subject, grade, course_id, cases])
    pid = None
    # “none”不能视为掌握或困难。“reduce_support”仅用于避免单方面采信困难案例。
    if retries >= MIN_RETRIES and retries > reductions:
        pid = policy.propose(subject, RETEACH, actor, grade_level=grade, course_id=course_id)
    return ReviewReport(len(cases), retries, reductions, fingerprint, pid)
