"""Exercise both transports through the shared planner, with a controlled observer."""
import io
import json
import pytest
from test_live_classroom import edge  # noqa: F401


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("elapsed,expected", [
    (119, "baseline"), (120, "observing"), (86400, "taper"), (604800, "expired"), (86500, "rolled_back"),
])
def test_effect_delivery(edge, monkeypatch, stream, elapsed, expected):
    client, headers, model = edge
    wrong = expected == "rolled_back"
    original = model._send
    prompts = []

    def send(req):
        messages = json.loads(req.data)["messages"]
        prompts.append(str(messages))
        if "学习证据核对员" not in messages[0]["content"]:
            return original(req)
        claim = dict(kind="transfer", evidence="s3", basis="s2", change="s1",
                     earlier="整箱质量减去纸箱质量", outcome="correct", warrant="incorrect" if wrong else "correct",
                     origin="independent", check="conflict" if wrong else "consistent", related=True)
        reply = dict(choices=[dict(message=dict(content=json.dumps(claim)))],
                     model="deepseek-flash", usage={"total_tokens":100})
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(model, "_send", send)
    p = dict(remember=True, topic_memory=True, topic_key="b"*32, topic_match="match",
             class_context=[], notes=["整箱质量减去纸箱质量才是苹果的质量。"],
             note_subjects=["physics"], study_lesson="lesson_this_private",
             study_now=1800000000+elapsed, note_meta=[
                 dict(lesson="lesson_before_private", at=1800000000, move="probe", feedback="observed")])
    q = "这次称的是装水的杯子。因为总质量减去空杯质量就是水的质量。我认为水有三百克。"
    if wrong:
        q = q.replace("总质量减去空杯质量", "总质量加上空杯质量")
    response = client.post("/api/teach" + ("/stream" if stream else ""), headers=headers,
                           json=dict(subject="physics", concept=q, _profile=p))
    assert response.status_code == 200
    if stream:
        result = json.loads(response.text.split("event: done\ndata: ")[1].strip())
    else:
        result = response.json
    assert result["topic_route"] == "recall"
    assert result["cognition"]["phase"] == ("right_wrong_reason" if wrong else "transfer_candidate")
    assert result["strategy_review"]["status"] == expected
    assert "reasoning_support" in result["prompt_layers"]
    assert ("省去重复示范" in str(prompts)) == (expected == "taper")
    assert ("避免连续追问" in str(prompts)) == wrong
    assert all(field not in str(prompts) + str(result) for field in (
        "lesson_this_private", "lesson_before_private", "1800000000", "note_index"))


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("conflict", [False, True])
def test_proposal_preserves_student_when_teacher_disagrees(edge, monkeypatch, stream, conflict):
    client, headers, model = edge
    original = model._send
    verdict = "incorrect" if conflict else "correct"

    def send(req):
        system = json.loads(req.data)["messages"][0]["content"]
        if "学习证据核对员" in system:
            content = json.dumps(dict(kind="transfer", evidence="s3", basis="s2", change="s1",
                                     earlier="整箱质量减去纸箱质量", outcome="correct", warrant="correct",
                                     origin="independent", check="consistent", related=True))
        elif "复核已经送达" in system:
            content = json.dumps(dict(outcome=["s3","correct","t1","correct"],
                                      warrant=["s2","correct","t2",verdict],origin="independent"))
        elif "教学助手" in system:
            content = "水的质量正确。" + ("减去空杯质量不对。" if conflict else "从总质量减去空杯质量的方法正确。")
        elif "仅返回一个简短中文学习记录" in system:
            content = ""
        else:
            return original(req)
        reply = dict(choices=[dict(message=dict(content=content))],model="deepseek-flash",usage={"total_tokens":50})
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(model, "_send", send)
    profile = dict(remember=True, topic_memory=True, topic_key="b"*32, topic_match="match",
                   class_context=[], notes=["整箱质量减去纸箱质量才是苹果的质量。"],
                   note_subjects=["physics"], study_lesson="lesson_this", study_now=1800090000,
                   note_meta=[dict(lesson="lesson_before",at=1800000000,move="probe",feedback="none")])
    q = "这次称的是装水的杯子。因为总质量减去空杯质量就是水的质量。我认为水有三百克。"
    response = client.post("/api/teach" + ("/stream" if stream else ""), headers=headers,
                           json=dict(subject="physics", concept=q, _profile=profile))
    if stream:
        events = dict((b.splitlines()[0][7:], json.loads(b.partition("\ndata: ")[2]))
                      for b in response.text.strip().split("\n\n"))
        result, note = events["done"], events["study_note"]
    else:
        result = response.json
        note = result["_study_note"]
    assert result["alignment"]["status"] == ("conflict" if conflict else "aligned")
    assert result["cognition"]["warrant"] == ("unknown" if conflict else "correct")
    assert note["effect"]["feedback"] == ("none" if conflict else "observed")
    assert "我认为水有三百克" in note["fallback"]
