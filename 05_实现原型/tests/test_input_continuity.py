"""A rejected teacher answer must not consume the learner's contribution."""
import json

import pytest

from services.learner_memory import submission_evidence
from services.tutorial_response import FormatError, ReviewError
from test_live_classroom import edge  # noqa: F401

FACT = "补充题设，已知两项活动至少参加一项的概率为80%"
ATTEMPT = "我算出的交集概率为15%"
QUESTION = f"{FACT}。{ATTEMPT}。请只提示一句。"


@pytest.mark.parametrize("stream,error", [(False, FormatError), (True, ReviewError)])
@pytest.mark.parametrize("allow,suffix,propose", [
    (True, "", True),
    (False, "", False),
    (True, "这次不要保存。", False),
    (True, "本轮忽略历史。", False),
])
def test_private_input_only_on_rejected_presentation(edge, monkeypatch, stream, error, allow, suffix, propose):
    from infra.runtime import get_paeg
    client, headers, _ = edge

    def reject(*args, **kwargs):
        raise error("PRIVATE DRAFT")

    monkeypatch.setattr(get_paeg().presenter, "run", reject)
    body = dict(subject="math", concept=QUESTION + suffix, _profile={"remember":allow})
    r = client.post("/api/teach" + ("/stream" if stream else ""), json=body, headers=headers)
    assert "PRIVATE DRAFT" not in r.text
    if stream:
        assert r.status_code == 200
        events = {block.splitlines()[0][7:]: json.loads(block.partition("data: ")[2])
                  for block in r.text.strip().split("\n\n")}
        assert "presentation" not in events
        result, note = events["done"], events.get("study_note")
    else:
        assert r.status_code == 502
        result, note = r.json, r.json.get("_student_input")
        assert "_study_note" not in result
    assert result["status"] == "failed"
    assert result["rejection"] == ("evidence" if error is ReviewError else "format")
    assert result["build"] and not result.get("memory_saved")
    assert note == ({"source":"student_only", "subject":"math", "excerpts":[FACT,ATTEMPT]} if propose else None)


def test_selector_can_only_choose_student_clauses():
    class Model:
        def chat(self, **kw):
            assert "请只提示" not in str(kw)
            return '{"excerpts":[1,1]}'
    assert submission_evidence(Model(), QUESTION, "math", "explain")["excerpts"] == [ATTEMPT]
    for suffix in ("我的学号为123456。", "联系我 a@example.net", "我的成绩是90分。", "请勿记录。"):
        assert not submission_evidence(Model(), QUESTION + suffix, "math", "explain")
    assert not submission_evidence(None, QUESTION, "math", "pause")
    assert not submission_evidence(None, "是不是概率为15%？请给我提示。", "math", "explain")


def test_real_format_gate_keeps_student_input_without_publishing_invalid_answer(edge):
    client, headers, _ = edge
    r = client.post("/api/teach", json={
        "subject": "math", "concept": FACT + "。请只用一个问句提示我，不超过1字。",
        "_profile": {"remember": True}
    }, headers=headers)
    assert r.status_code == 502 and r.json["rejection"] == "format"
    assert r.json["_student_input"]["excerpts"] == [FACT]
    assert not any(page["content"] for page in r.json.get("presentations", []))
    assert "先验与后验" not in r.text
