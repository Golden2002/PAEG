"""Project validated activities into the legacy lesson, worksheet and script slots."""
from __future__ import annotations

import json
import re

from services.material_draft import DraftError, draft


def fallback_assets(d):
    topic = d["topic"]
    activities = d["activities"]
    goals = "\n".join(f'- {g["text"]}' for g in d["goals"])
    first, last = activities[0], activities[-1]
    body = "\n\n".join(f'### {i}. {a["title"]}\n{a["task"]}\n\n{a["check"]}'
                       for i, a in enumerate(activities[1:-1], 1))
    if not body:
        body = "与同伴对照各自的预测，写出你们的理由有何不同。"
    handout = (f'# {topic} · 学习单草案\n\n## 学习目标\n{goals}'
               f'\n\n## 导入\n{first["task"]}\n\n{first["check"]}'
               f'\n\n## 新课讲授与核心内容\n{body}'
               f'\n\n## 巩固练习\n{last["task"]}\n\n{last["check"]}\n\n## 课堂小结\n'
               '请对比最初的回答与现在的解释。哪一条证据改变了你的判断？'
               '\n\n## 作业与拓展\n另找一个符合条件的例子，写出检验办法和仍然缺少的证据。')
    script = [f'# {topic} · 教师讲稿草案\n\n请先让学生独立作答。接下来，我们对照具体例子核查推理。']
    tree = [f"- {topic}"]
    slides = []
    for i,a in enumerate(activities,1):
        stage = "开场" if i == 1 else "小结" if i == len(activities) else "主体"
        script.append(f'## {stage} · {a["title"]}（{a["minutes"]} 分钟）\n\n'
                      f'{a["task"]}\n\n{a["check"]}\n\n判断依据　{a["criterion"]}\n\n'
                      f'需要帮助时　{a["repair"]}')
        tree.extend([f'  - {a["title"]}', f'    - {a["check"]}'])
        slides.append({"slide": i, "title": a["title"], "points": [a["task"],a["check"]],
                       "activity_id": a["id"], "goal_id": a["goal_id"]})
    scenes = []
    for i,a in enumerate((activities[0], activities[len(activities)//2], last),1):
        scenes.append(f'## 镜头 {i}（约 30 秒）\n画面：显示“{a["title"]}”，再分行呈现任务。'
                      f'\n旁白：{a["check"]}\n暂停后提示：{a["repair"]}')
    return {"handout": handout, "script": "\n\n".join(script),
            "mindmap": "\n".join(tree), "ppt_outline": slides, "video_script": "\n\n".join(scenes)}


def usable_pages(raw):
    if not isinstance(raw,str):
        return None
    # Decode the array itself. The generic plan parser only recognizes objects.
    try:
        start = raw.index("[")
        pages, _ = json.JSONDecoder().raw_decode(raw[start:])
    except (ValueError,RecursionError):
        return None
    if not isinstance(pages,list) or not 3 <= len(pages) <= 20:
        return None
    result = []
    for i,p in enumerate(pages,1):
        if not isinstance(p,dict):
            return None
        points = p.get("points",p.get("key_points"))
        title = p.get("title")
        if not isinstance(points,list) or not 1 <= len(points) <= 8:
            return None
        if not all(isinstance(s,str) and 1 <= len(s.strip()) <= 240 for s in [title,*points]):
            return None
        result.append({"slide":i,"title":title,"points":points,**{
            k:p[k] for k in ("layout","visual_focus","activity_id") if isinstance(p.get(k),str) and len(p[k]) <= 240}})
    return result


def page_text(pages):
    return "\n".join(f'## {p["title"]}\n' + "\n".join("- " + point for point in p["points"])
                     for p in pages)


def from_plan(plan, topic, subject, grade, duration, objectives, sources):
    """Take only validated classroom fields from the model. Retain useful plan metadata."""
    if not isinstance(plan,dict):
        plan = {}
    dims = plan.get("objectives_3d")
    if not isinstance(dims,dict):
        dims = {}
    goal_list = objectives or dims.get("knowledge_skill") or dims.get("knowledge") or []
    goal_list = [s.strip() for s in goal_list if isinstance(s,str) and 4 <= len(s.strip()) <= 160][:6] if isinstance(goal_list,list) else []
    model_rows = plan.get("sections")
    applied, issues = False, []
    if isinstance(model_rows,list) and 2 <= len(model_rows) <= 12 and goal_list:
        try:
            d = draft(topic,subject,grade,duration,goal_list,sources,model_sections=model_rows)
            applied = True
        except DraftError as exc:
            issues.append(str(exc))
    if not applied:
        issues.append("模型未提供完整的课堂活动，已转为离线草案。请核对任务与目标。")
        d = draft(topic,subject,grade,duration,objectives,sources)
    goals = [g["text"] for g in d["goals"]]
    sections = []
    for i,row in enumerate(d["activities"]):
        prior = model_rows[i] if applied else {}
        sections.append({**{k:prior[k] for k in ("teacher_activity","student_activity","design_intent",
                                               "case_teaching","interaction","stage") if k in prior},
                         "id": i+1,"name":row["title"],"duration_min":row["minutes"],
                         "goal_number":int(row["goal_id"][1:]),"activity_id":row["id"],
                         **{k:row[k] for k in ("task","check","criterion","repair","source_ids")}})
    plan = {k:v for k,v in plan.items() if k in ("framework","student_analysis","key_points","difficulties",
                                                   "blackboard","reflection","_static_fallback")}
    for k, default in (("key_points",goals),("difficulties",[d["activities"][0]["check"]])):
        if not isinstance(plan.get(k),list) or not plan[k]:
            plan[k] = default
    if not applied:
        plan.update({"framework":"预测、核对证据与独立修订","_static_fallback":True,
                     "student_analysis":"先评估学生的原始解释，不预设其掌握水平。",
                     "reflection":"记录学生独立修订的内容及其依据。",
                     "blackboard":"\n".join(f'{a["title"]}　{a["check"]}' for a in d["activities"])})
    plan.update({"sections":sections, "objectives_3d":{
         "knowledge_skill": goals,
         "process_method":dims.get("process_method") or ["能依据材料说明判断的理由。"],
         "affection":dims.get("affection") or ["能听取不同解释，依据证据修订原判断。"]}})
    return plan, d, issues


def validate_asset(key, value, fallback):
    from services.material_quality import check_handout, check_lecture_script, check_mindmap, check_ppt_outline
    from visual_script_validator import validate_lesson_script
    checks = {"handout": check_handout,"script":check_lecture_script,
              "mindmap":check_mindmap,"ppt_outline":check_ppt_outline,"video_script":validate_lesson_script}
    if not value:
        return fallback, "模型未返回可用内容。"
    text = page_text(value) if key == "ppt_outline" else value
    if not isinstance(text,str) or len(text)>24000 or re.match(r"^\s*(?:\{|\[\{|\x60{3}json)",text):
        return fallback, "内容格式不符合要求。"
    try:
        report = checks[key](text)
    except Exception:
        return fallback, "校验器暂不可用，请人工检查。"
    if not report.get("passed"):
        return fallback, "、".join(report.get("errors",[]))[:180] or "结构检查未通过。"
    return value, ""


def offline_assets(topic, subject, grade):
    """Use the same classroom for single-file and multi-file fallback requests."""
    return fallback_assets(draft(topic, subject or "通用", grade or "high_school"))
