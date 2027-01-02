"""Classroom decisions must be observable without publishing learner evidence."""
import io
import json

import pytest
from services.formative import decide, issue, wants_space
from test_live_classroom import edge


def observe(text, kind="reason", **kwargs):
    return dict(kind=kind, evidence=text, related=True, check="consistent") | kwargs


def follow(text, raw=None, previous="normal", earlier="你比较了哪两个量？"):
    history = [{"role":"assistant", "content":earlier, "move":previous}]
    return decide(text, "feedback", raw, history, (), "explain")


@pytest.mark.parametrize("text", ["先别说，我自己想一想。", "让我自己想一会儿，先别提示也别问。",
                                  "我先自己试。", "先让我说。", "请等我一下"])
def test_right_to_pause(text):
    assert wants_space(text)
    assert follow(text, observe(text)).move == "wait"


@pytest.mark.parametrize("text", ["请翻译‘让我自己想’", "给一点提示让我自己做", "别让我自己想，请完整推导",
                                  "我自己算出来了。", "我自己想好了，请帮我判断", "请给我一个提示。", "先别说答案，问我一个问题。"])
def test_not_a_pause(text):
    assert not wants_space(text)


def test_progress_and_limits():
    assert follow("嗯，懂了。", observe("懂了")).move == "probe"
    assert follow("嗯，懂了。", previous="probe").move == "wait"
    assert follow("不明白了", previous="probe").reflection == "retry_with_example"
    assert follow("还是说不出来。", previous="probe").move == "bridge"
    s = "因为减少了一个红球，所以只剩下两个红球。"
    good = follow(s, observe(s,"revision"), "bridge")
    assert (good.signal,good.move,good.reflection) == ("revision","release","reduce_support")
    assert s not in str(good.public())
    assert follow(s, observe(s,check="conflict"), "bridge").move == "bridge"
    assert follow(s, observe(s), "bridge", s).move == "probe"
    assert follow(s, observe(s,related=False), "bridge").reflection == "none"
    assert follow(s, observe(s,check="unknown"), "bridge").reflection == "none"
    assert decide(s, "feedback", observe(s), notes=[s]).previous == "none"
    assert decide("上次那道概率题是多少？", "explain", {}).move == "clarify"


def test_isolation_and_misattribution():
    for raw in ([], {"kind":[]}, observe("模型编造的话"), observe("我理解了",kind="mastered")):
        assert follow("一个人说我理解了",raw).signal == "unknown"
    assert follow("老师说“因为是奇函数”。",observe("因为是奇函数")).signal == "unknown"
    assert decide("嗯", "feedback", {}).move != "probe"
    assert decide("嗯", "plan", observe("嗯")).move == "normal"
    assert follow("我懂了，请完整讲一遍", observe("我懂了","assent")).move == "normal"


@pytest.mark.parametrize("move,draft", [("bridge","是什么？然后呢？"),("release","你已经掌握了。"),
                                        ("wait","好的，先看第二行。"),("wait","你可以先想想分母。")])
def test_draft_boundary(move,draft):
    assert issue(move,draft)


def test_live_sync_and_stream_share_moves(edge):
    client, headers, model = edge
    headers = dict(headers, **{"X-Paeg-Session":"web_"+"b"*48})
    text = "两个方向相反，所以净变化量是两者之差。"
    prompts = []
    drafts = iter(["请你想想分母。", "好的，我等你。", "请问哪两个量发生了变化？", "净变化量确实要考虑两个相反的方向。"])
    def fake(req):
        system=json.loads(req.data)["messages"][0]["content"]
        reply = "{}"
        if "课堂证据复核员" in system:
            reply = json.dumps(dict(issue="none", quote=""))
        elif "教学规划专家" in system:
            reply=json.dumps({"learning_intent":"feedback","observation":observe(text),
                              "steps":[dict(step_id=1,topic="变化量",type="present",bloom="apply")]})
        elif "一对一交流" in system:
            prompts.append(system)
            reply=next(drafts)
        return io.BytesIO(json.dumps({"choices":[{"message":{"content":reply}}],
                          "model":"deepseek-flash","usage":{"total_tokens":133}}).encode())
    model._send = fake
    def post(q, stream=False):
        res = client.post("/api/teach"+("/stream" if stream else ""),headers=headers,
                          json=dict(subject="math",concept=q,_profile={"description":"只给一个提示"}))
        assert res.status_code==200 and "请你想想分母" not in res.text
        if stream:
            return json.loads(res.text.strip().split("\n\n")[-1].partition("data: ")[2])
        return res.json
    paused = post("让我自己想一会儿，先别提示也别问。",True)
    assert paused["teaching_decision"]["move"] == "wait"
    assert paused["learning_intent"] == "pause"
    assert post("上次那道概率题是多少？")["teaching_decision"]["move"] == "clarify"
    result = post(text,True)
    assert result["teaching_decision"]["move"] == "release"
    assert result["scaffold"] == ""
    assert all(text not in system for system in prompts)


def test_subject_scoping_for_unlabelled_plant_question():
    from services.learning_intent import resolve_subject
    assert resolve_subject("叶片的光合作用和呼吸速率一样吗？", "math") == "biology"
    assert resolve_subject("还是说不出来。", "biology") == "biology"
    assert resolve_subject("上次那道光合作用题", "") == "biology"
    assert resolve_subject("换个问题，求两次摸球的条件概率。", "biology") == "math"


def test_same_question_different_help_and_session_boundaries(edge):
    """Only the reviewed lesson can grade. A retained note cannot replay a prior move."""
    client, headers, model = edge
    question = "当导数在该点等于零时，这个点一定是极值点吗？"
    reason = "我改正了。因为原点两侧函数都递增，所以这里没有极值。"
    note = "修正：原点两侧函数都递增，原点不是极值点。"
    drafts = iter(["你可以比较这个点左右两侧的函数值。", "你能用自己的话解释要比较的是什么吗？",
                   "例如在一条上坡路上，先看停下前的高度变化。", "这个判断有依据，原点两侧都在增加。",
                   "这里的关键是原点两侧的单调性。", "能补充一下原来的函数吗？"])
    users = []
    def fake(req):
        messages = json.loads(req.data)["messages"]
        system = messages[0]["content"]
        reply = "{}"
        if "课堂证据复核员" in system:
            reply = json.dumps(dict(issue="none", quote=""))
        elif "学习证据核对员" in system and reason in messages[-1]["content"]:
            reply = json.dumps(dict(observe(reason, "revision"), basis="原点两侧函数都递增"))
        elif "教学规划专家" in system:
            reply = json.dumps({"learning_intent":"feedback","observation":observe(reason,"revision"),
                                "steps":[dict(step_id=1,topic="极值",type="present",bloom="apply")]})
        elif "一对一交流" in system:
            users.append(messages[-1]["content"])
            reply = next(drafts)
        elif "仅返回一个简短中文学习记录" in system:
            reply = note if reason in messages[-1]["content"] else ""
        return io.BytesIO(json.dumps({"choices":[{"message":{"content":reply}}],
                          "model":"deepseek-flash","usage":{"total_tokens":133}}).encode())
    model._send = fake
    def post(q, session="c", enabled=True, notes=()):
        profile = dict(remember=enabled,notes=list(notes),note_subjects=["math"]*len(notes))
        response = client.post("/api/teach",headers={**headers,"X-Paeg-Session":"web_"+session*48},
                               json=dict(subject="general",concept=q,_profile=profile))
        assert response.status_code == 200
        return response.json

    assert post(question)["subject_detected"] == "math"
    first = post("嗯，懂了。")
    assert first["teaching_decision"]["move"] == "probe" and "_study_note" not in first
    assert post("还是说不出来。")["teaching_decision"]["reflection"] == "retry_with_example"
    result = post(reason)
    assert result["teaching_decision"]["reflection"] == "reduce_support"
    saved = result["_study_note"]["text"]
    assert "本人订正" in saved and "待核实" in saved
    resumed = post("上次那道导数题，请直接解释。", "d", True, [saved])
    assert resumed["memory_used"] and saved in users[-1] and question not in users[-1]
    assert resumed["teaching_decision"]["previous"] == "none"
    isolated = post("上次那道导数题是多少？", "e", False, [saved])
    assert isolated["teaching_decision"]["move"] == "clarify"
    assert not isolated["memory_used"] and saved not in users[-1]


def test_gas_balance_rejects_inverted_explanation_even_with_correct_arithmetic():
    from services.gas_exchange import applies, issue
    from test_tutorial_response import answer
    question = "光下叶片每小时净吸收13毫克二氧化碳，同时呼吸每小时释放4毫克。总固定量怎么算？"
    bad = "净吸收量＝总固定量－呼吸释放量，所以总固定量＝13＋4＝17毫克。呼吸消耗的4毫克也要算进光合作用固定的总量。"
    good = "呼吸每小时释放了4毫克二氧化碳，所以光合作用每小时固定的二氧化碳为13＋4＝17毫克。"
    assert applies(question) and not applies(question+"还要考虑氧气。")
    assert issue(question, bad) and issue(question, "总固定速率为17毫克。")
    assert issue(question, "呼吸消耗了4毫克二氧化碳。")
    assert not issue(question, "呼吸消耗有机物，每小时释放4毫克二氧化碳。")
    assert not issue(question, "“呼吸消耗二氧化碳”这个说法有误。")
    assert answer(question, bad, good) == good
    with pytest.raises(ValueError):
        answer(question, bad, bad)


def test_not_every_obstacle_is_a_useful_long_term_note():
    from services.formative import context_only
    assert context_only("还是说不出来。")
    assert not context_only("我还是说不出来导数为零为什么不够。")


def test_leave_the_arithmetic_to_the_learner_until_explicitly_requested():
    from types import SimpleNamespace
    from services.dialogue_strategy import operation_choice
    from services.tutorial_response import respond
    from test_tutorial_response import Replies
    q = "叶片光合作用每小时净吸收13毫克二氧化碳，呼吸每小时释放4毫克。应该减去呼吸量吗？"
    bad = "总固定量为每小时17毫克。"
    good = "叶片每小时净吸收的13毫克是光合作用固定后又扣除了呼吸释放量的差额。"
    prompt = SimpleNamespace(system="课堂",user="{}",trace={"layers":[], "scaffold":"step"})
    assert respond(Replies(bad, good), prompt, q) == good
    assert operation_choice("hint", "每盒有12支，一共3盒，是用乘法吗？")
    assert not operation_choice("step", q+"请直接给出算式。")
    assert not operation_choice("step", "解释细胞呼吸的意义。")
    assert not operation_choice(None, q)


def test_bridge_can_use_an_example_without_working_the_original_pair():
    problem = ("叶片每小时净吸收13毫克，呼吸释放4毫克。", "嗯，懂了。")
    assert issue("bridge", "所以是13＋4。", problem)
    assert not issue("bridge", "例如，收入和支出分别为8元和2元，净增加量是8－2。", problem)
    assert not issue("release", "你的算式13＋4有依据。", problem)


def test_full_reasoning_overrides_short_extracted_result_but_not_a_contradiction():
    from services.gas_exchange import rate_relation
    q = "换一片叶子。因为每小时光合作用固定16毫克二氧化碳，同时呼吸每小时释放了5毫克，所以叶片每小时净吸收11毫克二氧化碳。"
    assert rate_relation(q) is True
    assert rate_relation(q.replace("5毫克", "5克")) is None
    assert rate_relation(q.replace("每小时", "", 1)) is None
    assert follow("因为此处导数是零，所以一定是极值点。", observe("极值点", "attempt", check="conflict")).move == "bridge"
    assert rate_relation(q.replace("11毫克", "21毫克")) is False
    raw = observe("11","attempt")
    assert follow(q,raw).signal == "transfer"
    assert follow(q,raw).move == "release"
    assert follow(q.replace("11毫克", "21毫克"), observe("21","attempt")).move == "bridge"
    assert follow("我算出11毫克。", raw).move == "probe"
    assert follow("同学说“"+q+"”", raw).signal == "unknown"
    assert issue("bridge", "净吸收就是余额。")
    assert not issue("bridge", "净吸收相当于余额的变化。")


def test_interleaved_probes_and_first_party_attempts():
    from services.learning_intent import resolve_subject
    from services.learner_memory import _submission_segments
    assert resolve_subject("随机抽取四枚棋子，不放回。", "french") == "math"
    assert resolve_subject("小车质量已知，用动能定理能求拉力吗？", "biology") == "physics"
    assert issue("probe", "所以应该乘 4/9。你知道原因吗？")
    assert not issue("probe", "你能解释分母为什么会改变吗？")
    assert _submission_segments("我把第二项写成了 9，行吗？") == ["我把第二项写成了 9"]
    assert not _submission_segments("能求出加速度吗？")
