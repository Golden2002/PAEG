"""Synthetic identities, fake credentials, no outbound calls."""
import json
import os

import pytest
from cryptography.fernet import Fernet
from services import material_generation as mg
from services.model_credential import deepseek_key, sealed
from services.material_draft import DraftError
from services.turn_runtime import receipts
from services.learning_evidence import Evidence, DAY


def test_ciphertext_is_not_a_provider_key(monkeypatch):
    key = Fernet.generate_key()
    raw = "sk-" + "example"*5
    token = "fernet:v1:" + Fernet(key).encrypt(raw.encode()).decode()
    monkeypatch.setenv("DEEPSEEK_API_KEY", token)
    monkeypatch.setenv("PAEG_DEEPSEEK_WRAP", key.decode())
    assert sealed() and deepseek_key() == raw
    assert os.environ["DEEPSEEK_API_KEY"] == token
    for replacement in (Fernet.generate_key().decode(), "", "invalid"):
        monkeypatch.setenv("PAEG_DEEPSEEK_WRAP", replacement)
        with pytest.raises(RuntimeError) as exc:
            deepseek_key()
        assert raw not in str(exc.value) and token not in str(exc.value)
    monkeypatch.setenv("DEEPSEEK_API_KEY", raw)
    with pytest.raises(RuntimeError):
        deepseek_key()
    monkeypatch.delenv("PAEG_DEEPSEEK_WRAP")
    assert not sealed() and deepseek_key() == raw


def proposal():
    return {"objectives":["请根据任务结果解释学到的概念。"],
            "activities":[dict(goal_number=1,name=f"图表 {i}",task=f"请比较图中第{i}组数据。",
              check=f"第{i}组数据满足条件吗？",criterion="需要指出两个变化量。",
              repair="请先标出测量的对象。",source_ids=["S1"],duration_min=10) for i in (1,2)]}


def test_materials_preserve_teacher_scope_and_require_actual_inference():
    inputs=mg.prepare(dict(topic="位移", subject="物理", duration_min=32,
        objectives=["能说出位移的定义。"],sources=[dict(title="片段",locator="第一段",excerpt="位移表示位置的变化。")]))
    class Provider:
        def chat(self,**kw):
            receipts.get().append(dict(model="test-model",tokens=50))
            return json.dumps(proposal()) if len(receipts.get())==2 else "not JSON"
    result=mg.generate(Provider(), inputs)
    doc=result["classroom"]
    assert (doc["origin"],doc["status"])==("model","draft")
    assert doc["goals"][0]["text"]==inputs["objectives"][0]
    assert doc["sources"]==inputs["sources"]
    assert sum(a["minutes"] for a in doc["activities"])==32
    assert result["inference_calls"]==2 and result["total_tokens"]==100
    assert receipts.get() is None
    invalid=proposal()
    invalid["activities"][0]["source_ids"]=["S2"]
    with pytest.raises(DraftError):
        mg.assemble(inputs, json.dumps(invalid))
    invalid["activities"]=[invalid["activities"][1]]*2
    with pytest.raises(DraftError):
        mg.assemble(inputs, json.dumps(invalid))
    class NoInference:
        def chat(self,**kw):
            return json.dumps(proposal())
    with pytest.raises(RuntimeError):
        mg.generate(NoInference(),inputs)


def test_report_does_not_reanchor_on_a_later_correct_answer(tmp_path):
    db=Evidence(tmp_path/"tmp.db",b"a"*32)
    for i,day in enumerate([1,40,71]):
        db.record("anon",dict(kind="objective", subject="math", concept="sample", quiz_id=str(i),
                               stem="item"+str(i),source="teacher_reviewed"),True,now=day*DAY)
    m=db.summary(10,now=80*DAY,reviewed_only=True)
    assert m["eligible_pairs"]==0 and m["coverage"] is None
    m=db.summary(55,now=80*DAY,reviewed_only=True)
    assert m["eligible_pairs"]==1 and m["coverage"]==0



def test_wrapping_binding_not_inherited_by_tools(monkeypatch):
    from services import model_credential as mc
    monkeypatch.setattr(mc, "_process_wrap", None)
    key = Fernet.generate_key()
    raw = "sk-" + "fixture"*4
    token = "fernet:v1:" + Fernet(key).encrypt(raw.encode()).decode()
    monkeypatch.setenv("DEEPSEEK_API_KEY", token)
    monkeypatch.setenv("PAEG_DEEPSEEK_WRAP", key.decode())
    mc.bind_container_secret()
    assert mc.deepseek_key() == raw and mc.sealed()
    assert "PAEG_DEEPSEEK_WRAP" not in os.environ
    assert os.environ["DEEPSEEK_API_KEY"] == token
