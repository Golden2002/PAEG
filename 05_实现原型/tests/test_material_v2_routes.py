"""Final delivery paths and gate failures, with isolated storage and no network."""
import json
from pathlib import Path

from pptx import Presentation
import pytest

import material_pipeline as mp
import material_router as mr
from services import material_bridge


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(mr, "__file__", str(tmp_path / "material_router.py"))
    monkeypatch.setattr(mr, "_collect_sources", lambda *a, **kw: "教师资料库私有记录")
    monkeypatch.setattr(mr, "_safe_chat_wrap", lambda *a, **kw: "")
    monkeypatch.setattr(mr, "_material_lang_gate", lambda text, step: text)
    monkeypatch.setattr(mp, "_MATERIAL_DIR", str(tmp_path))
    monkeypatch.setattr(mp, "language_gate", lambda *a, **kw: [])
    monkeypatch.setattr(mp, "language_refine", lambda text, **kw: text)
    monkeypatch.setenv("PAEG_USE_MATERIAL_PLUGIN", "0")


def test_direct_ppt_offline_is_real_download_with_distinct_names(tmp_path):
    output = [mr._gen_ppt(None, "细胞呼吸", "生物", "test") for _ in range(2)]
    assert all(r["ok"] and "离线课件草案" in r["content"] for r in output)
    assert output[0]["url"] != output[1]["url"]
    for r in output:
        file = tmp_path / "downloads" / r["url"].removeprefix("/api/download/")
        slides = Presentation(str(file)).slides
        assert len(slides) >= 7
        text = "\n".join(s.text for p in slides for s in p.shapes if s.has_text_frame)
        assert "细胞呼吸" in text and "氧" in text
        assert "教师资料库私有记录" not in text and "例题1" not in text


def test_handout_never_uses_filename_or_placeholder_as_content(monkeypatch, tmp_path):
    import file_generator
    monkeypatch.setattr(file_generator, "_safe_chat", lambda *a, **kw: "空文档")
    monkeypatch.setattr(file_generator, "__file__", str(tmp_path / "file_generator.py"))
    monkeypatch.setattr("services.library.collect_all_resources", lambda *a, **kw: {})
    for learner in (None, object()):
        result = mr._gen_handout(None, "导数", "数学", "test", learner=learner)
        assert result["ok"] and "平均速度" in result["content"]
        assert "巩固练习" in result["content"] and "待补充" not in result["content"]
        assert "此处应补充" not in result["content"] and ".md" not in result["content"]


@pytest.mark.parametrize("fake", [
    {"ok":True,"content":"  "}, {"ok":False,"content":"失效","error":"private-key"}, None,
])
def test_sse_rejects_empty_or_broken_results_without_archiving(fake, monkeypatch):
    monkeypatch.setattr(mr, "_gen_script", lambda *a, **kw:fake)
    archive = []
    events = list(mr.route_material({"intent":"script","matched_text":"生成讲稿：导数"},
                                    None, "数学", "test", save_turn=lambda *a:archive.append(a)))
    assert events[-1].startswith("event: done")
    end = json.loads(events[-1].split("data: ",1)[1])
    assert end["status"] == "error" and end["mode"] == "script"
    assert "private-key" not in "".join(events) and not archive


def test_plugin_local_audit_path_does_not_create_false_success(monkeypatch):
    monkeypatch.setattr(material_bridge, "execute_typed", lambda *a:{"ok":True,"path":"/local/job.json"})
    assert mr._try_plugin("handout","导数","数学","test") is None
    with pytest.raises(material_bridge.BridgeError):
        list(material_bridge.execute_generator("generate_handout"))


def test_short_or_silent_scene_sequence_is_not_a_finished_script():
    assert mr._validate_video_scenes([{"duration_s":8}])[0] is False
    scenes = [{"duration_s":8, "narration":"哪一步用了这个条件？","visual_goal":"标出条件"} for _ in range(4)]
    ok, repaired = mr._validate_video_scenes(scenes)
    assert ok and sum(s["duration_s"] for s in repaired) >= 60
    assert all(8 <= s["duration_s"] <= 15 for s in repaired)
    scenes[0]["narration"] = " "
    assert not mr._validate_video_scenes(scenes)[0]
    result = mr._gen_video(None, "导数", "数学", "test")
    assert "离线分镜草案" in result["content"] and result["content"].count("旁白") == 5


def stages(draft, **extra):
    return {"plan":lambda *a, **kw:{"topic":"导数"},
            "draft":lambda *a, **kw:draft,
            "implement":lambda model, content, *a, **kw:content, **extra}


def test_repairs_recheck_every_gate_and_do_not_archive_bad_drafts(tmp_path):
    gates = [lambda doc,ctx:(doc.startswith("甲"),"缺甲"), lambda doc,ctx:(doc.endswith("乙"),"缺乙")]
    always_wrong = mp.MaterialPipeline("handout", stages("甲"), ["topic"], min_content_len=1,
        gates=gates, fix_strategy=lambda *a:"乙").run(None,"导数")
    assert not always_wrong["ok"]
    assert always_wrong["repair_count"] == mp.MAX_FIX_ROUNDS
    assert always_wrong["stages"]["gate0"] == "fail" and not list(tmp_path.iterdir())
    fixed = mp.MaterialPipeline("handout", stages("甲"), ["topic"], min_content_len=1,
        gates=gates, fix_strategy=lambda *a:"甲乙").run(None,"导数")
    assert fixed["ok"] and not fixed["errors"] and fixed["output"] == "甲乙"
    assert json.loads(Path(fixed["path"]).read_text(encoding="utf-8"))["output"] == "甲乙"


def test_failed_structure_and_review_stop_composition(tmp_path, monkeypatch):
    monkeypatch.setattr("subagents._safe_chat",lambda *a,**kw:"{}")
    failed = mp.MaterialPipeline("handout", stages("甲乙"), ["topic","missing"]).run(None,"导数")
    assert not failed["ok"] and "draft" not in failed["stages"]
    failed = mp.MaterialPipeline("handout", stages("甲乙", review=lambda *a:["重审"]),
                                 ["topic"],min_content_len=1).run(None,"导数")
    assert not failed["ok"] and not failed["path"] and not list(tmp_path.iterdir())


def test_structured_video_scenes_survive_implementation_and_archive(monkeypatch):
    scenes = [{"id":"S"+str(i), "narration":"请说明你的推导过程。", "visual_goal":"写出等式",
               "duration_sec":10} for i in range(3)]
    monkeypatch.setattr("subagents._safe_chat",lambda *a,**kw:json.dumps(scenes))
    out = mp.video_pipeline().run(None,"导数")
    assert out["ok"] and out["output"] == scenes
    assert json.loads(Path(out["path"]).read_text(encoding="utf-8"))["output"] == scenes

def test_material_plugin_obeys_runtime_shutdown(monkeypatch):
    monkeypatch.setenv("PAEG_USE_MATERIAL_PLUGIN", "1")
    assert material_bridge.bridge_status()["use_plugin"]
    monkeypatch.setenv("PAEG_USE_MATERIAL_PLUGIN", "0")
    with pytest.raises(material_bridge.BridgeError):
        material_bridge.execute_typed("generate_handout", {"topic":"导数"})
