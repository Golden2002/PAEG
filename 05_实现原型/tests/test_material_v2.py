"""Offline classroom acceptance tests. No API key, downloads directory or model required."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

from flask import Flask
from pptx import Presentation
import pytest

from services.material_api import bp
from services.material_draft import canonical, draft, DraftError
from services.material_export import export
from services.material_projection import fallback_assets, usable_pages

SOURCE = {"title": "课堂材料", "locator": "教师本第 11 页，第 2 段",
          "excerpt": "<script>教师专有摘录</script>"}


@pytest.fixture
def client(monkeypatch):
    import tool_registry
    monkeypatch.setattr(tool_registry, "_active_preset", "standard")
    app = Flask(__name__)
    app.register_blueprint(bp)
    app.testing = True
    return app.test_client()


@pytest.mark.parametrize("minutes", [5, 7, 37, 45, 90, 180])
def test_reproducible_schedule_covers_every_goal(minutes):
    d = draft("细胞呼吸", duration_min=minutes)
    assert d["origin"] == "example"
    assert sum(a["minutes"] for a in d["activities"]) == minutes
    assert min(a["minutes"] for a in d["activities"]) > 0
    assert {a["goal_id"] for a in d["activities"]} == {g["id"] for g in d["goals"]}
    assert d == canonical(d)
    assert d["revision"] == draft("细胞呼吸", duration_min=minutes)["revision"]


@pytest.mark.parametrize("mutation", [
    lambda d: d.update(status="approved", origin="verified"),
    lambda d: d["activities"][1].update(id="A1"),
    lambda d: d["activities"][0].update(source_ids=["missing"]),
    lambda d: d["activities"][0].update(goal_id="G3"),
    lambda d: d["activities"][0].update(minutes=True),
    lambda d: d["activities"][0].update(repair="待补充"),
    lambda d: d["activities"][0].update(criterion=d["activities"][0]["check"]),
    lambda d: d["activities"][0].update(task=""),
    lambda d: d["sources"][0].update(locator=" "),
    lambda d: d["sources"][0].update(excerpt=""),
    lambda d: d.update(duration_min=12),
    lambda d: d["goals"].append({"id": "G3", "text": "尚未设计检查的学习目标"}),
    lambda d: d.update(topic="导数\x00"),
])
def test_invalid_draft_never_reaches_export(client, mutation):
    d = draft("导数", sources=[SOURCE])
    mutation(d)
    with pytest.raises(DraftError):
        export(d, "bundle")
    resp = client.post("/api/lesson_prep/export", json={"classroom":d})
    assert resp.status_code == 422 and resp.json["error"]
    assert "Content-Disposition" not in resp.headers


def test_bundle_round_trip_with_real_editable_slides(client):
    response = client.post("/api/lesson_prep/draft", json={
        "topic":"细胞呼吸", "duration_min":40, "sources":[SOURCE]})
    assert response.status_code == 200
    d = response.json["classroom"]
    old_revision = d["revision"]
    d.update(approved_by="伪造签名", status="approved")
    d["activities"].reverse()
    d["activities"][0].update(source_ids=["S1"], criterion="教师独有判断依据",
                              title="重新设计后的观察活动")
    response = client.post("/api/lesson_prep/export", json={"classroom":d, "format":"bundle"})
    assert response.status_code == 200
    assert response.mimetype == "application/zip"
    assert "no-store" in response.headers["Cache-Control"]
    with ZipFile(BytesIO(response.data)) as output:
        assert output.testzip() is None
        manifest = json.loads(output.read("manifest.json"))
        assert manifest["activity_order"] == ["A5", "A4", "A3", "A2", "A1"]
        assert set(output.namelist()) == {row["name"] for row in manifest["files"]} | {"manifest.json"}
        for entry in manifest["files"]:
            blob = output.read(entry["name"])
            assert len(blob) == entry["size"] > 0
            assert sha256(blob).hexdigest() == entry["sha256"]
        teacher = output.read("teacher/teacher.html").decode()
        student = output.read("student/worksheet.html").decode()
        assert "<script>" not in teacher
        assert "&lt;script&gt;教师专有摘录" in teacher
        assert "核对位置　S1" in teacher and SOURCE["locator"] in teacher
        assert "教师独有判断依据" in teacher
        updated = json.loads(output.read("teacher/classroom.json"))
        assert updated == canonical(d)
        assert updated["revision"] == manifest["revision"] != old_revision
        assert updated["status"] == "draft" and "approved_by" not in updated
        slides = Presentation(BytesIO(output.read("student/classroom.pptx")))
        assert len(slides.slides) >= len(d["activities"]) + 2
        text = "\n".join(s.text for page in slides.slides for s in page.shapes if s.has_text_frame)
        for part in (student, text):
            assert "重新设计后的观察活动" in part and d["goals"][0]["text"] in part
            assert "教师独有判断依据" not in part and "教师专有摘录" not in part
            assert updated["revision"] in part


def test_long_slides_paginate_and_stay_in_bounds():
    d = draft("导数")
    d.update(topic="题"*120)
    d["activities"][0].update(task="任"*239+"甲", title="题"*54, check="问"*159+"乙")
    d["goals"][0]["text"] = "标"*159+"丙"
    blob, name, _ = export(d, "pptx")
    deck = Presentation(BytesIO(blob))
    assert name == "classroom.pptx"
    assert len(deck.slides) > len(d["activities"])+2
    text = []
    for slide in deck.slides:
        for shape in slide.shapes:
            assert 0 <= shape.left < shape.left + shape.width <= deck.slide_width
            assert 0 <= shape.top < shape.top + shape.height <= deck.slide_height
            if shape.has_text_frame:
                text.append(shape.text)
    assert all(c in "".join(text) for c in ("甲","乙","丙"))


def test_api_denies_malformed_cross_site_and_locked_modes(client, monkeypatch):
    import tool_registry
    path = "/api/lesson_prep/draft"
    assert client.post(path, data="text").status_code == 415
    assert client.post(path, json=[]).status_code == 422
    assert client.post(path, json={"topic":"导数"}, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403
    assert client.post(path, json={"topic":"x"*(193*1024)}).status_code == 413
    monkeypatch.setattr(tool_registry, "_active_preset", "exam")
    assert client.post(path, json={"topic":"导数"}).status_code == 403
    assert client.post("/api/lesson_prep/export", json={"classroom":draft("导数")}).status_code == 403


def test_browser_editor_matches_static_examples(client):
    resp = client.get("/materials/")
    assert resp.status_code == 200
    page = resp.get_data(as_text=True)
    assert 'data-server="on"' in page and 'paeg.materials.transfer.v1' in page
    assert "frame-ancestors 'self'" in resp.headers["Content-Security-Policy"]
    samples = json.JSONDecoder().raw_decode(page.split("const examples = ",1)[1])[0]
    assert [canonical(x) for x in samples] == [draft("细胞呼吸"), draft("导数","math"), draft("通用课题")]


def test_unavailable_export_reports_retry_without_error_leak(client, monkeypatch):
    def broken(*args):
        raise RuntimeError("internal-credential")
    monkeypatch.setattr("services.material_api.export", broken)
    res = client.post("/api/lesson_prep/export", json={"classroom":draft("导数")})
    assert res.status_code == 503 and "JSON" in res.json["error"]
    assert "internal-credential" not in str(res.json)


def test_model_plan_controls_all_fallback_assets(monkeypatch):
    import subagents
    lp = subagents.LessonPrep(None)
    source_doc = draft("细胞呼吸")
    rows = [{"name":a["title"], "goal_number":int(a["goal_id"][1:]), "duration_min":6,
             **{k:a[k] for k in ("task", "check", "criterion", "repair")}, "source_ids":["S1"]}
            for a in source_doc["activities"]]
    rows[1]["task"] = "独立标记两个观察尺度，说明各自所指。"
    goal_texts = [g["text"] for g in source_doc["goals"]]
    response = json.dumps({"objectives_3d":{"knowledge_skill":goal_texts}, "sections":rows})
    prompts = {}
    def mock_step(system, user, step):
        prompts[step] = user
        return response if step=="lesson_plan" else "未通过结构检查"
    monkeypatch.setattr(lp, "_step_chat", mock_step)
    result = lp.run(subagents.LessonPlanInput(topic="细胞呼吸", duration_min=43, constraints={"sources":[SOURCE]}))
    doc = result["lesson_plan"]["classroom"]
    assert doc["origin"] == "model" and doc["status"] == "draft"
    assert sum(a["minutes"] for a in doc["activities"]) == 43
    assert doc["activities"][1]["source_ids"] == ["S1"]
    assert rows[1]["task"] in prompts["handout"]
    for key, projected in fallback_assets(doc).items():
        assert result[key] == projected
        assert key in result["quality_report"]["classroom"]["fallback_assets"]
    assert rows[1]["task"] in result["handout"] and rows[1]["task"] in result["script"]
    assert "教师专有" not in result["handout"]


def test_unknown_topic_is_a_framework_never_an_approved_lesson():
    from subagents import LessonPrep, LessonPlanInput
    result = LessonPrep(None).run(LessonPlanInput(topic="诗歌叙事", subject="语文"))
    assert result["lesson_plan"]["classroom"]["origin"] == "framework"
    assert result["quality_report"]["overall"] == "FAIL"
    assert "待补充" not in result["handout"]
    assert not result["video_script"]
    assert len(result["quality_report"]["classroom"]["unlinked_activities"]) == 5


def test_model_page_array_parser_preserves_order():
    pages = fallback_assets(draft("导数"))["ppt_outline"]
    parsed = usable_pages("JSON\n" + json.dumps(pages))
    assert [a["title"] for a in parsed] == [a["title"] for a in pages]
    pages[2]["points"] = [""]
    assert usable_pages(json.dumps(pages)) is None


@pytest.mark.parametrize("bad", ["false", 1, [], 0.0])
def test_invalid_judge_evidence_cannot_be_counted_as_review(monkeypatch, bad):
    from services.material_judge import judge_material, DIMS, DEEP_CHECKS
    response = {"dims":dict.fromkeys(DIMS, 5), "deep_checks":dict.fromkeys(DEEP_CHECKS, True)}
    response["deep_checks"]["literature"] = bad
    monkeypatch.setattr("subagents._safe_chat", lambda *a, **kw:json.dumps(response))
    assert not judge_material("课件", "数学", llm=object())["checked"]
    response["deep_checks"]["literature"] = None
    response["dims"]["factuality"] = 8
    assert not judge_material("课件", "数学", llm=object())["checked"]
    response["dims"]["factuality"] = 5
    assert judge_material("课件", "数学", llm=object())["checked"]
