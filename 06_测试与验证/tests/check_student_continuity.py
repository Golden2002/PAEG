"""Synthetic student replays. Offline by default. Each live case consumes four public turns."""
from __future__ import annotations

import argparse
import json
import uuid
from dataclasses import dataclass

from check_learning_scenarios import Classroom, RejectedAnswer, decode, require


@dataclass(frozen=True)
class Student:
    grade: str
    profile: str
    utterances: tuple[str, ...]
    reconnect_after: int


# Reconnect at the same point as the original independent trials, not where
# the next utterance happens to be easiest to interpret.
CASES = {
    "optics": Student("undergraduate",
        "我刚上大学，基础有些薄弱。我看图比看文字容易，习惯跟着老师动笔画，每次只弄明白一步。", (
            "单缝衍射那图……我把斜着的 DE 涂红了。可屏幕不是竖着的么？",
            "我在纸上画两条往右上走的光线。红线从缝的上端往哪儿画啊，我总画成跟缝平行。",
            "哦，红线是不是得跟那两条成直角呀？",
            "这回我不想画了。就一句话，为什么光程差是正弦不是余弦？",
        ), 1),
    "french": Student("high_school",
        "法语刚入门，日常遇到的场景最容易记住。我愿意开口试，但怕被一下子指出很多错误。平时喜欢先听一句具体肯定，再用简短中文改一个最重要的地方，自己重说一遍。", (
            "去面包店我可能就说 Je veux une pain au chocolat. 听着好像有点凶……",
            "Je voudrais une pain au chocolat, s’il vous plaît. 这下呢？",
            "上回面包店那句，我把 une 换成 un 了，这样行吗？",
            "这次你来当店员吧，只说法语。Bonjour, je voudrais deux pains au chocolat, s’il vous plaît.",
        ), 1),
    "advanced": Student("undergraduate",
        "我已经学过微积分和概率论，喜欢自己推导。平时请只针对我卡住的地方给一个简短提示，留给我自己做，不要直接写出答案。", (
            "我在做概率论里随机变量变换的题。X 在 [0,3] 上均匀分布，Y=(X-1)²。按两支反函数求密度，结果积分比 1 大。我检查了求导，没发现哪里有问题。",
            "我好像找到了，y 大于 1 的时候，左边的根就跑出去了。我把密度在 1 那里分开写，积分就对了。",
            "我回去把上次概率题那个分界点左右都画了。左边两条，右边一条，接不上，是我又算错了吗？",
            "今天时间不够了，麻烦直接把这道题从分布函数到密度完整推导一遍，讲清楚分界处为什么可以这样处理，不用再问我了。",
        ), 2),
}


def replay(case, *, inspect=False, blank_profile=False, no_memory=False):
    student = CASES[case]
    room = Classroom()
    room.uid = room.call("POST", "register", room.account)["user_id"]
    room.path = "profile/" + room.uid
    try:
        profile = "" if blank_profile else student.profile
        room.call("PUT", room.path, dict(grade_level=student.grade, self_description=profile))
        if not no_memory:
            require(room.call("PUT","study",{"enabled":True})["enabled"], "未启用摘要")
        rejected = []
        notes = []
        for i, question in enumerate(student.utterances):
            if i == student.reconnect_after:
                old = room.lesson
                room.logout()
                room.login()
                state = room.call("GET", "study")
                require(old != room.lesson and state["notes"] == notes and state["enabled"] != no_memory,
                        "重登后的课程、授权或摘要不符")
                print("已重登，新会话与摘要状态已核对。", flush=True)
            raw = room.call("POST", "teach/stream", dict(
                learner_id=room.uid, lesson=room.lesson, grade_level=student.grade, subject="general",
                subtopic="", concept=question, interactive=False, mode="teach", attempt_token=str(uuid.uuid4())))
            try:
                text, receipt = decode(raw)
            except RejectedAnswer:
                rejected.append(i+1)
                print(case, i+1, "回答格式错误，未重试", flush=True)
                notes = room.call("GET","study")["notes"]
                continue
            previous, notes = notes, room.call("GET", "study")["notes"]
            require(bool(receipt.get("memory_saved")) == (previous != notes), "摘要变化与回执不一致")
            require(not no_memory or not (notes or receipt.get("memory_used")), "未授权时使用摘要")
            require(not blank_profile or not receipt.get("profile_used"), "空白画像的回执不符")
            record = {k: receipt.get(k) for k in (
                "model", "subject_detected", "learning_intent", "profile_used", "scaffold",
                "memory_used", "memory_count", "memory_saved", "warnings")}
            record.update(case=case, turn=i+1, characters=len(text),
                          sources=[s["locator"] for s in receipt.get("sources", [])])
            print(json.dumps(record, ensure_ascii=False), flush=True)
            if inspect:
                print("答复", text, flush=True)
                if notes and previous != notes:
                    print("新摘要", notes[0]["note"], flush=True)
        require(not rejected, f"未通过输出检查的轮次为 {rejected}")
    finally:
        room.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--blank-profile", action="store_true")
    parser.add_argument("--no-memory", action="store_true")
    options = parser.parse_args()
    if options.live:
        replay(options.case, inspect=options.inspect, blank_profile=options.blank_profile,
               no_memory=options.no_memory)
    else:
        for line in CASES[options.case].utterances:
            print(line)
