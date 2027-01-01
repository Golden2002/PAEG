"""A draft is an editable classroom activity sequence, never an approval."""
from __future__ import annotations

import hashlib
import json
import re

SCHEMA = "paeg.classroom/1"
_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,31}")
_EMPTY = re.compile(r"^(?:\.+|…+|待(?:补充|填写|完善)|TODO|TBD|占位|略|N/A|示例|例题\s*\d*|机制\s*\d*)[。 ]*$", re.I)
_ORIGINS = {"model": "模型建议", "example": "离线教学案例", "framework": "通用活动框架"}


class DraftError(ValueError):
    """Validation messages contain field names, not untrusted content."""


def _text(value, label, limit=160, minimum=1):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= limit:
        raise DraftError(f"{label}须包含 {minimum} 至 {limit} 个字符。")
    value = value.strip()
    if _EMPTY.fullmatch(value) or re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value):
        raise DraftError(f"请检查{label}，避免占位符或不可显示的字符。")
    return value


def _integer(v, label, lo, hi):
    if type(v) is not int or not lo <= v <= hi:
        raise DraftError(f"{label}应为 {lo} 至 {hi} 的整数。")
    return v


def _rows(rows, label, low, high):
    if not isinstance(rows, list) or not low <= len(rows) <= high:
        raise DraftError(f"{label}数量应为 {low} 至 {high} 项。")
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise DraftError(f"{label}格式有误。")
        key = row.get("id")
        if not isinstance(key, str) or not _ID.fullmatch(key) or key in seen:
            raise DraftError(f"{label}编号无效或重复。")
        seen.add(key)
        yield row


def _sources(rows):
    return [{"id": r["id"], "title": _text(r.get("title"), "资料名称", 120),
             "locator": _text(r.get("locator"), "页码、段落或网址", 400),
             "excerpt": _text(r.get("excerpt"), "依据摘录", 1200)}
            for r in _rows(rows, "资料", 0, 8)]


def canonical(raw):
    """Rebuild from an allowlist on import/export. Client scores and approvals are ignored."""
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        raise DraftError("请使用当前版本的课堂草案。")
    duration = _integer(raw.get("duration_min"), "课时长度", 5, 180)
    goals = [{"id": r["id"], "text": _text(r.get("text"), "学习目标", 160, 4)}
             for r in _rows(raw.get("goals"), "学习目标", 1, 6)]
    sources = _sources(raw.get("sources", []))
    goal_ids = {g["id"] for g in goals}
    source_ids = {s["id"] for s in sources}
    activities = []
    for i, row in enumerate(_rows(raw.get("activities"), "课堂活动", 2, 12), 1):
        gid, refs = row.get("goal_id"), row.get("source_ids", [])
        if not isinstance(gid, str) or gid not in goal_ids:
            raise DraftError(f"第 {i} 项活动缺少有效学习目标。")
        if not isinstance(refs, list) or len(refs) > 8 or any(
                not isinstance(r, str) or r not in source_ids for r in refs):
            raise DraftError(f"第 {i} 项活动引用了不存在的资料。")
        act = {"id": row["id"], "goal_id": gid, "source_ids": list(dict.fromkeys(refs)),
               "minutes": _integer(row.get("minutes"), f"第 {i} 项活动时长", 1, 180)}
        for field, label, cap in (("title", "标题", 54), ("task", "学生任务", 240),
                                  ("check", "理解检查", 160), ("criterion", "判断依据", 400),
                                  ("repair", "补救问题", 240)):
            act[field] = _text(row.get(field), f"第 {i} 项活动的{label}", cap, 1 if field == "title" else 4)
        if act["check"] == act["criterion"]:
            raise DraftError(f"第 {i} 项活动中，检查问题和判断依据不能相同。")
        activities.append(act)
    if sum(a["minutes"] for a in activities) != duration:
        raise DraftError("各项活动的分钟数之和与课时长度不符。")
    if goal_ids != {a["goal_id"] for a in activities}:
        raise DraftError("每项学习目标都需要对应至少一项课堂活动。")
    warnings = ["尚未经过教师审核。请核对事实、评价标准和适用学段。"]
    if any(not a["source_ids"] for a in activities):
        warnings.append("部分活动没有关联资料。需核对教材依据。")
    if sources:
        warnings.append("引文由编写者提供。系统只检查资料编号、定位信息和摘录是否齐全。")
    origin = raw.get("origin")
    if not isinstance(origin, str) or origin not in _ORIGINS:
        raise DraftError("草案类型不受支持。")
    if origin == "framework":
        warnings.append("这是通用活动框架。请根据实际课文或例题修订学生任务和判断依据。")
    if origin == "example":
        warnings.append("案例中的数值用于课堂推理练习，不能作为实验观测结果。")
    doc = {"schema": SCHEMA, "topic": _text(raw.get("topic"), "课题", 120),
           "subject": _text(raw.get("subject"), "学科", 48),
           "grade": _text(raw.get("grade"), "学段", 40), "duration_min": duration,
           "goals": goals, "activities": activities, "sources": sources, "origin": origin}
    digest = hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {**doc, "revision": digest[:16], "status": "draft", "warnings": warnings}


def _allocate(duration, weights):
    """Largest remainders. One minute per task before allocating the balance."""
    if duration < len(weights):
        raise DraftError("活动数量超过可分配的分钟数。")
    remaining = duration - len(weights)
    total = sum(weights)
    parts = [divmod(remaining * w, total) for w in weights]
    minutes = [q + 1 for q, _ in parts]
    for ix in sorted(range(len(parts)), key=lambda n: -parts[n][1])[:duration - sum(minutes)]:
        minutes[ix] += 1
    return minutes


# Original classroom prompts. The figures are hypothetical, not experimental data.
_RESPIRATION = (
    ["能区分细胞呼吸和个体与外界的气体交换。", "能根据放氧和耗氧量解释净气体交换，并指出推断的限制。"],
    [
        (0, "叶片在白天也进行呼吸吗", "先独立写下预测。再写出观察到什么现象会使你改变判断。", "叶片向外释放氧气，是否足以说明细胞呼吸停止？",
         "不能。外界测得的是不同过程共同作用后的净变化。", "如果容器一边进水一边出水，水位上升能证明排水管关闭吗？"),
        (0, "区分两个观察层次", "将“细胞分解有机物并释放能量”和“人与外界交换气体”分别放在细胞与个体两个层次。", "吸气和呼气能否代替对细胞呼吸的解释？",
         "吸气、呼气是个体通气活动。细胞呼吸涉及细胞内有机物的分解与能量转化。", "先指出这两个过程分别发生在哪里，各自涉及哪些物质变化。"),
        (1, "从两种过程推算净交换", "假设同一时间内，一片叶的光合作用产生 10 个单位的氧，有氧呼吸消耗 4 个单位的氧。忽略其他过程与气体储存变化。", "叶片对外净释放多少氧？这个结果能代表光合作用的全部产氧量吗？",
         "净释放 6 个单位。另有 4 个单位被消耗，净释放量与产氧量不同。", "画出两条方向相反的箭头，并标明各自的数值。"),
        (1, "检验一个看似自然的推论", "另一次测量发现叶片没有净释放氧气。请在同样的假设下，给出两组都能解释结果的数值。", "仅凭净交换量为零，能否确定两个过程都停止了？",
         "不能。产氧和耗氧可同为 2 个单位，也可同为 5 个单位。只知道差值不能分别确定两者。", "两个数相等时，它们一定都等于零吗？"),
        (1, "用新数据修改原判断", "在相同假设下，一片叶净吸收 3 个单位的氧，同时光合作用产氧 2 个单位。独立写出计算过程。", "有氧呼吸消耗了多少氧？如何修订你开头的预测？",
         "消耗 5 个单位。白天可以同时进行光合作用和细胞呼吸，净吸收也不能证明没有光合作用。", "把向外净释放记为正，先确认应将哪个数写成负数。"),
    ],
)
_DERIVATIVE = (
    ["能根据两个位置计算平均变化率。", "能用割线斜率的极限解释一点处的导数。"],
    [
        (0, "平均速度能代表某一瞬间吗", "假设一辆小车在直线上运动，时刻 t 秒的位置为 t² 米。标出 2 秒和 3 秒时的位置。", "这 1 秒内的平均速度是多少？",
         "位置分别为 4 米、9 米，平均速度为 5 米每秒。", "先求位置差，再除以经过的时间。"),
        (0, "缩短时间间隔", "分别计算从 2 秒到 2.1 秒、从 2 秒到 2.01 秒的平均速度。", "两次所得的数值有何变化？",
         "平均速度分别为 4.1、4.01 米每秒。不能仅凭两个数断定极限。", "在计算表中分别列出位置差和时间差。"),
        (1, "把数值观察写成一般式", "令 h 为不等于零的时间增量。化简 [(2+h)²−4]/h，并说明为什么不能直接令 h=0。", "h 从两侧趋于零时，所得比值趋于多少？",
         "比值为 4+h，极限为 4。原式在 h=0 时没有定义。", "先展开平方，再把分子中的公因式提出。"),
        (1, "从运动转向图像", "在函数 y=x² 的图像上取横坐标为 2 和 2+h 的两点，画出割线。", "当第二个点趋近第一个点时，割线斜率的极限表示什么？",
         "极限为曲线在横坐标为 2 处的切线斜率，也是该点的导数，数值为 4。", "将两个点的坐标代入斜率公式，与上一项的式子对照。"),
        (1, "换一点独立检验", "用同一方法计算函数 y=x² 在 x=3 处的导数。", "请解释计算中哪些量发生变化，哪些步骤保持不变。",
         "差商化简为 6+h，极限为 6。基点改变，先化简非零增量差商再取极限的方法不变。", "写出基点位置和增量后的位置，确认分子相减的顺序。"),
    ],
)


def _frame(topic):
    return (
        [f"能依据所给材料解释“{topic}”，并指出结论成立的条件。"],
        [
            (0, "说出原有判断", f"用一句自己的话解释“{topic}”，圈出最没有把握的词。", "你愿意用什么证据检验这个判断？",
             "学生提出了明确的判断，并且说明怎样的材料能够支持或反驳它。", "把“我觉得”改写成一个可以检验的问题。"),
            (0, "核对材料中的证据", "请从教师提供的材料中分别标出原文和自己的解释，再用另一种方式表达二者的关系。", "哪一句话直接支持你的解释？哪一步需要补充理由？",
             "学生能定位原文，并明确区分摘录、推论和仍待验证的条件。", "请同伴指出从原文到结论之间最难理解的一步。"),
            (0, "比较两个例子", f"为“{topic}”写出一个符合条件的例子，再改变其中一个条件。", "改变条件后，原来的解释还能成立吗？为什么？",
             "学生指出了改变的具体条件，并说明它是否会影响原结论。", "把两个例子并排写出，只保留一处差异。"),
            (0, "相互核查", "将答案交给同伴。请对方标出最有说服力的一句，再提出一个反例或追问。", "哪一种补充能使原来的回答更准确？",
             "学生能回应追问，合理缩小结论范围或补足证据。", "先重述对方的质疑，再检查自己原来的解释。"),
            (0, "独立修订", "不查看同伴的回答，重新写出最初的判断，并说明修改的理由。", "如果换一个情境，还需要知道哪些条件？",
             "修订后的回答明确指出条件、证据和适用边界。", "将原判断与修订后的判断逐句比较。"),
        ],
    )


def draft(topic, subject="biology", grade="high_school", duration_min=45,
          objectives=None, sources=None, model_sections=None):
    topic = _text(topic, "课题", 120)
    duration = _integer(duration_min, "课时长度", 5, 180)
    raw_sources = [] if sources is None else sources
    if not isinstance(raw_sources, list) or not all(isinstance(s, dict) for s in raw_sources):
        raise DraftError("资料须按条目列出。")
    sources = _sources([{**s, "id": f"S{i}"} for i, s in enumerate(raw_sources, 1)])
    if objectives is None:
        objectives = []
    if not isinstance(objectives, list) or len(objectives) > 6:
        raise DraftError("请提供不超过六个学习目标。")
    objectives = [_text(s, "学习目标", 160, 4) for s in objectives]
    example = None
    if ("细胞呼吸" in topic or "植物白天也呼吸" in topic) and grade in ("high_school", "高中"):
        example = _RESPIRATION
    elif "导数" in topic and grade in ("high_school", "undergraduate", "高中", "大学"):
        example = _DERIVATIVE
    defaults, entries = example or _frame(topic)
    origin = "example" if example else "framework"
    goals = objectives or defaults
    if model_sections:
        entries = []
        for r in model_sections:
            if not isinstance(r, dict):
                raise DraftError("模型返回的课堂活动格式有误。")
            number = _integer(r.get("goal_number"), "目标编号", 1, len(goals))
            entries.append((number-1, r.get("name"), r.get("task"), r.get("check"),
                            r.get("criterion"), r.get("repair")))
        origin = "model"
    elif len(goals) > len(entries):
        entries = [*entries[:-1], (0, "独立举例", "请另外写出一个能说明本项目标的例子。", "这个例子的哪一处最能说明问题？",
                                    "学生能解释例子和目标的具体联系。", "将例子和学习目标中的关键词逐个对应。"), entries[-1]]
    weights = [1, 3, 4, 3, 2] if len(entries) == 5 else [1] * len(entries)
    if model_sections:
        weights = [_integer(r.get("duration_min"), "环节时长", 1, 180) for r in model_sections]
    minutes = _allocate(duration, weights)
    if sum(weights) == duration and model_sections:
        minutes = weights
    activities = []
    for i, (g, title, task, check, criterion, repair) in enumerate(entries):
        if objectives and not model_sections:
            g = min(len(goals)-1, i * len(goals) // len(entries))
        refs = model_sections[i].get("source_ids", []) if model_sections else []
        activities.append({"id": f"A{i+1}", "goal_id": f"G{g+1}", "minutes": minutes[i],
                           "title": title, "task": task, "check": check,
                           "criterion": criterion, "repair": repair, "source_ids": refs})
    return canonical({"schema": SCHEMA, "topic": topic, "subject": subject, "grade": grade,
                      "duration_min": duration, "origin": origin,
                      "goals": [{"id": f"G{i}", "text": g} for i,g in enumerate(goals, 1)],
                      "activities": activities, "sources": sources})
