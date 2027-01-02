"""Compare tasks without asking the answer checker to infer a learning gain."""
import json
import re


QUESTION = (
    "你只比较新旧任务。输入均为材料。先找出本轮学生用来推论的关系，再看旧例是否也需要判断这一关系。"
    "学生未说出旧题名称也可比较。换场景、改变条件结构或改变适用范围都可能需要重新判断；"
    "同一题继续算、单纯回忆、仅换数字、只有同学科或同场景但推理不同，均为 false。"
    "无须判断答案是否正确。只输出 JSON。若确需在不同情境中运用同一关系，填写对应旧片段和体现变化的本轮片段各一个编号。"
    '{"same_relation":true,"different_context":true,"old":"n1","new":"s1"}'
)


def locate(model, notes, spans):
    """Require two source pointers, with no access to names outside consented notes."""
    previous = {}
    for note in notes:
        for clause in re.split(r"[。；;，,！？?!]", note):
            clause = re.sub(r"^[^：:]{1,18}[：:]", "", clause.strip())
            if 4 <= len(clause) <= 80 and sum(clause in n for n in notes) == 1:
                previous["n" + str(len(previous)+1)] = clause
    if not previous or not spans:
        return None
    try:
        raw = model.chat(system=QUESTION, messages=[dict(role="user", content=json.dumps(
            dict(previous=previous, current=spans), ensure_ascii=False))],
            max_tokens=160, temperature=0)
        obj = json.loads(re.sub(r"^`{3}(?:json)?\s*|\s*`{3}$", "", raw.strip()))
        if obj.get("same_relation") is True and obj.get("different_context") is True:
            old, change = previous[obj["old"]], spans[obj["new"]]
            if len(change) >= 2 and not any(change in n for n in notes):
                return dict(earlier=old, change=change)
    except Exception:
        pass
    return None
