import io
import json

import pytest
from services.listening import generate
from services.teacher_conversation import direct_subject, reply
from services.teaching_language import proofread, prose_issue
from test_live_classroom import edge  # noqa: F401


def test_student_subject_change_and_register():
    text = "你说明你最近很难集中注意力。你是一打开书就走神，还是学了一会儿之后才慢慢散掉？"
    new, audit = proofread(text,"注意力很难集中")
    assert "你提到你最近" in new and "还是注意力在学习一会儿之后才逐渐涣散" in new and audit["revised"]
    assert proofread(new,"注意力很难集中")[0] == new
    assert "涣散" in proofread("注意力会慢慢散掉。","")[0]
    assert prose_issue("通过这道习题，使我们明白力的方向。","")


@pytest.mark.parametrize("s",["人群慢慢散掉了。","请你说明你选第二个答案的理由。","你说得有道理。",
                              "她说：“学了一会儿就散掉了。”","私の名前は愛です。","$x + y = 3$","注意力在学习一段时间后逐渐涣散。"])
def test_literal_and_good_prose(s):
    assert proofread(s,"")[0]==s


def test_listening_respects_the_right_not_to_answer():
    prompts=[]
    def call(*a,**k):
        prompts.append(k["messages"])
        return "你现在想怎么办？" if len(prompts)==1 else "那次谈话一直让你惦记着。"
    r=generate(call,None,"我想起昨天的那次谈话，你不用追问。",[])
    assert r["language_control"]["revised"] and "？" not in r["content"]
    assert len(prompts)==2 and len(prompts[0])==1


@pytest.mark.parametrize("q",["把‘你是谁’翻译成法语","你能做什么来帮助我推导全概率公式？",
                              "你是谁？只回答名字。","你是谁？我还想学法语。","有人问我你是谁","你是人吗？为什么？"])
def test_does_not_swallow_other_requests(q):
    assert direct_subject(q)==""
    assert not direct_subject("你是谁",image=True)


def test_no_canned_response_on_retry():
    class Model:
        n=0
        def chat(self,**_):
            self.n+=1
            return "你希望我先帮你处理哪一类学习问题？" if self.n==1 else "你可以发来一张作业图片，我能帮你检查每一步的依据。"
    m=Model()
    assert "图片" in reply(m,"capability","你能做什么",[])[0] and m.n==2


def test_social_is_not_a_lesson(edge):
    client,headers,model=edge
    seen=[]
    def answer(req):
        msgs=json.loads(req.data)["messages"]
        seen.append(msgs)
        result=("我是人工智能教师爱弥儿。你可以让我帮你检查解题的思路。"
                if len(seen)==1 else "我是爱弥儿，一名人工智能教师。我的署名是 Émile Novis。")
        return io.BytesIO(json.dumps(dict(choices=[{"message":{"content":result}}],model="deepseek-flash",
                                          usage={"total_tokens":123})).encode())
    model._send=answer
    for q in ("你是谁","你是谁啊"):
        r=client.post("/api/teach",headers=headers,json=dict(subject="general",concept=q,mode="chat",
                        _profile=dict(remember=True,notes=["PRIVATE_NOTE"],description="PRIVATE_NOTE")))
        assert r.status_code==200 and r.json["conversation"]=="introduction"
        assert r.json["inference_calls"]==1 and not r.json["memory_saved"]
        assert "teaching_stages" not in r.json and "PRIVATE_NOTE" not in str(seen)
    assert "解题的思路" in seen[1][-1]["content"]


def test_public_listening_suppresses_identity_and_grade(edge, monkeypatch):
    client,headers,_=edge
    import subagents
    monkeypatch.setattr(subagents,"_safe_chat_with_retrieval",lambda *a, **kw:"你愿意谈谈最近一次走神时的情形吗？")
    r=client.post("/api/affection",headers=headers,json=dict(text="我最近很难集中注意力。",mode="affection"))
    assert r.status_code==200 and r.json["mode"]=="affection"
    assert "learner" not in r.json and "session_id" not in r.json and "summary" not in r.json
    assert not r.json["memory_saved"]


def test_social_context_is_scoped_to_facet_account_and_session(edge):
    """Replay the seven public turns, then try a second account and a new lesson."""
    client, headers, model = edge
    first = "我是爱弥儿，一名人工智能教师。我的署名是 Émile Novis。"
    exchanges = [
        ("你好", "你好！今天你想从什么问题开始学习？"),
        ("你是谁", first),
        ("你为什么叫爱弥儿", "爱弥儿是 Émile 的中文译名。Émile Novis 曾是西蒙娜·薇依的笔名。"),
        ("你是怎样的老师", "我会先听你解释每一步的理由，然后和你一起核对。"),
        ("你能做什么", "你可以把作业图片发给我，我可以帮你解释题意。"),
        ("你有哪些功能", "我能陪你练习外语，和你一起商量学习安排。"),
        ("你是谁啊", "我是人工智能教师爱弥儿。你提出不同意见时，我会和你一起检查理由。"),
        ("你是谁", first), ("你是谁", first),
    ]
    seen = []

    def answer(req):
        messages = json.loads(req.data)["messages"]
        response = exchanges[len(seen)][1]
        seen.append(json.loads(messages[-1]["content"]))
        return io.BytesIO(json.dumps(dict(choices=[{"message":{"content":response}}],model="deepseek-flash",
                                          usage={"total_tokens":124})).encode())

    model._send = answer
    for n, (question, _) in enumerate(exchanges):
        session = "web_" + ("e" if n == 7 else "d")*48
        result = client.post("/api/teach", headers={**headers, "X-Paeg-Session":session},
                             json=dict(subject="general", concept=question, mode="chat", new_lesson=n in (0,8)))
        assert result.status_code == 200 and result.json["inference_calls"] == 1
        assert not result.json["memory_saved"] and not result.json["memory_used"]
    assert [i for i, payload in enumerate(seen) if "earlier" in payload] == [5,6]
    assert seen[6]["earlier"] == [{"role":"user","content":"你是谁"}, {"role":"assistant","content":first}]
