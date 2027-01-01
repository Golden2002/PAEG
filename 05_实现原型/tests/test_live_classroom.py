"""No real secrets or inference; verify the deployed gateway and its transport."""
import json
import io
import pytest
from services.live_classroom import profile_for, study_note

@pytest.fixture
def edge(monkeypatch):
    import server
    import subagents
    from infra import runtime
    from llm_api import OpenAICompatModelAPI
    from paeg import PAEG
    from knowledge_base import KnowledgeBase
    monkeypatch.setenv("PAEG_GATEWAY_KEY","x"*48)
    monkeypatch.setenv("PAEG_GRADE_GATE","0")
    monkeypatch.setattr(subagents,"_pre_retrieve",lambda *a,**k:"")
    model = OpenAICompatModelAPI("fixture","https://api.deepseek.com/v1","deepseek-flash")
    def fake(req):
        body=json.loads(req.data)
        system=body["messages"][0]["content"]
        reply = (json.dumps(dict(issue="none", quote="")) if "课堂证据复核员" in system
                 else "请比较两种条件下的后验概率，再解释原因。" if "教学助手" in system
                 else "学生询问贝叶斯定理，仍需解释分母。" if "仅返回一个简短中文学习记录" in system
                 else "normal" if "教学模式识别" in system else "{}")
        return io.BytesIO(json.dumps({"choices":[{"message":{"content":reply}}],
                            "model":"deepseek-flash","usage":{"total_tokens":133}}).encode())
    monkeypatch.setattr(model,"_send",fake)
    core=PAEG(model,KnowledgeBase(),enable_self_update=False,enable_refiner=False,use_agents_config=False)
    monkeypatch.setattr(runtime,"get_paeg",lambda:core)
    monkeypatch.setitem(server.app.config,"PAEG_BIND_LEARNER",True)
    headers={"X-Paeg-Session":"web_"+"a"*48,"X-Paeg-Service":"x"*48}
    return server.app.test_client(), headers, model


def test_edge_access_and_actual_kernel(edge):
    client,headers,model=edge
    url="/api/teach/stream"
    body=dict(subject="math",concept="什么是贝叶斯定理",_profile={"remember":True,
              "notes":["上次混淆了先验与后验。"],"answers":{"depth_pref":"深入钻研"}})
    assert client.post(url,json=body).status_code==403
    assert client.post("/api/admin",json=body,headers=headers).status_code==403
    assert client.post(url,json=body,headers=dict(headers,**{"X-Paeg-Session":"web_bad"})).status_code==403
    resp=client.post(url,json=body,headers=headers)
    assert resp.status_code==200
    events=[(block.splitlines()[0][7:],json.loads(block.partition("data: ")[2]))
              for block in resp.text.strip().split("\n\n")]
    result=events[-1][1]
    assert result["status"]=="completed",events
    assert result["memory_used"] and result["profile_used"]
    assert result["sources"] and result["model"]=="deepseek-flash" and result["total_tokens"]>0
    assert len(result["teaching_stages"])==6 and "study_note" in dict(events)
    body["concept"]="本轮不要参考历史，请解释贝叶斯定理"
    data=client.post("/api/teach",json=body,headers=headers).json
    assert not data["memory_used"] and not data["profile_used"]
    assert "study_note" not in data
    model._send=lambda _: (_ for _ in ()).throw(ValueError())
    assert client.post("/api/teach",json=body,headers=headers).status_code == 502


def test_memory_opt_in_and_redaction():
    for allow in (True,False):
        p=profile_for({"learner_id":"web_someone","_profile":{"remember":allow,"notes":["test"]}})
        assert bool(p._study_notes) == allow
    class Provider:
        def chat(self,**kw):
            return "记住密码或账号 test@example.org"
    assert not study_note(Provider(),"test","test","physics")
