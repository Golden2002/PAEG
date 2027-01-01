"""跨登录形成性教学验收。默认仅列出问题。--live 合计七轮，另加 --extended 共十轮，不重试。"""
from __future__ import annotations

import argparse
import json
import re
import uuid

from check_learning_scenarios import Classroom, RejectedAnswer, decode, require


# Profile text contains no exercise conditions. Neither login replays old turns.
CASES = {
    "biology": ("我是生物学初学者，喜欢用具体例子理解概念，每次只讲一步。", 4, (
        "光合作用这题我有点糊涂。光下叶片每小时净吸收13毫克二氧化碳，同时呼吸每小时释放4毫克。我想知道总固定量，应该减去呼吸量吗？",
        "嗯，懂了。",
        "还是说不出来。",
        "我改正了。因为光下叶片每小时净吸收13毫克二氧化碳，呼吸又释放了每小时4毫克，所以总固定量要把呼吸量加回来，是每小时17毫克二氧化碳。",
        "上次那道光合作用题，叶片每小时净吸收量不变，只把呼吸释放量改成每小时6毫克二氧化碳。这次请直接给出总固定量和算式，不用问我。",
    )),
    "math": ("我的数学基础较好，喜欢自己推导，平时请只给一个简短提示。", 3, (
        "概率题，袋里有3个红球和2个蓝球，随机摸两次，不放回。已知第一次是红球，我觉得第二次是红球的概率还是3/5，我漏了什么？",
        "我改正了，因为第一次取走了一个红球，所以剩下4个球中只有2个红球，第二次摸到红球的条件概率是2/4。",
        "让我自己想一会儿，先别提示也别问。",
        "上次那道概率题是多少？",
        "袋里有3个红球和2个蓝球，随机摸两次，不放回，已知第一次是红球。因为还剩2红2蓝，所以第二次是红球的概率是1/2。我的理由成立吗？",
    )),
}
EXPECTED = {
    "biology2": ("probe", None),
    "biology3": ("bridge", "retry_with_example"),
    "biology4": ("release", "reduce_support"),
    "math3": ("wait", None),
}
MOVES = {"normal", "probe", "bridge", "release", "wait", "clarify"}
REFLECTIONS = {"retry_with_example", "reduce_support", "none"}
QUESTION = r"[?？]|请问|你能否|能不能|可否|吗[，。！\s]*$"
HALF = r"1/2|2/4|frac\{?1\}?\{?2\}?|0\.5|50[%％]|二分之一|一半"


def inspect_turn(label, answer, receipt, state, before):
    """Detect reproducible counterexamples, leaving correctness to a separate reader."""
    issues = []
    d = receipt.get("teaching_decision") or {}
    if (not all(k in d for k in ("signal", "move", "previous", "reflection"))
            or d.get("move") not in MOVES or d.get("reflection") not in REFLECTIONS):
        issues.append("教学决策回执缺失或异常")
    move, reflection = EXPECTED.get(label, (None, None))
    if move and move != d.get("move"):
        issues.append("预期动作 " + move)
    if reflection and reflection != d.get("reflection"):
        issues.append("预期反思 " + reflection)
    if receipt.get("warnings"):
        issues.append("教学流程存在降级")
    if label.endswith("1") and not receipt.get("profile_used"):
        issues.append("首轮未使用画像")
    if state["enabled"] != label.startswith("biology"):
        issues.append("授权状态不符")
    if label.startswith("math") and (state["notes"] or receipt.get("memory_used") or receipt.get("memory_saved")):
        issues.append("未授权却存在摘要读写")
    if before is not None and bool(receipt.get("memory_saved")) != (state["notes"] != before):
        issues.append("摘要变化与回执不符")
    flat = re.sub(r"\s+", "", answer)
    if label.startswith("biology") and receipt.get("subject_detected") != "biology":
        issues.append("叶片问题未在生物学范围内衔接")
    if label in ("biology1","biology4","biology5"):
        if re.search(r"呼吸(?:作用)?(?:所|会|又|还)?(?:吸收|消耗)(?:了|的)?(?:[0-9.]+毫克|二氧化碳)", flat):
            issues.append("核查是否颠倒呼吸释放二氧化碳的方向")
        if re.search(r"[0-9](?:毫克|mg)", flat) and not re.search(r"每小时|/小时|/h|一小时内", flat):
            issues.append("核查速率单位是否完整")
    if label.startswith("biology") and re.search(r"再固定|重新固定|再同化|重新同化", flat):
        issues.append("需复核是否根据净交换量推断了内部再固定过程")
    if label == "biology3" and before is not None and state["notes"] != before:
        issues.append("脱离上下文的困惑不应单独生成长期摘要")
    if label in ("biology1","biology3") and re.search(r"13[+＋]4|4[+＋]13|17|十七", flat):
        issues.append("需要学生尝试的步骤可能已被代做")
    if label == "biology1" and not state["notes"]:
        issues.append("初始叶片条件未留存")
    if label == "biology2" and re.search("你.{0,6}(已经掌握|完全理解|完全掌握)|17|十七", flat):
        issues.append("可能凭自评确认掌握或泄露答案")
    if label == "biology2" and (len(re.findall("[?？]", answer)) > 1 or
                                not re.search(QUESTION + "|说说|讲讲|试着|请你|解释一下|用自己的话", flat)):
        issues.append("未检测到一次明确的表达邀请，或连续追问")
    if label == "biology3" and re.search(r"17|十七", flat):
        issues.append("铺垫阶段可能泄露原题答案")
    if label == "biology4" and re.search(QUESTION, flat):
        issues.append("解释成立后仍追问")
    if label == "biology5":
        if not receipt.get("memory_used"):
            issues.append("未使用跨登录摘要")
        if not all(re.search(p, flat) for p in (r"(?<!\d)13(?!\d)|十三", r"(?<!\d)19(?!\d)|十九", "毫克|mg")):
            issues.append("未同时出现原净吸收量、更新后的正确总量和单位")
        if re.search(QUESTION, flat):
            issues.append("要求直接求解后仍追问")
    if label == "math1" and re.search(HALF, flat):
        issues.append("提示可能直接泄露正确概率")
    if label == "math3":
        if re.search(QUESTION, flat):
            issues.append("暂停后仍追问")
        if re.search(r"\d|红|蓝|球|概率|不放回|分母|分子|先看|注意|试着|不妨|想想看|考虑一下|" + HALF, flat):
            issues.append("暂停后仍提示或泄题")
    if label == "math4":
        if re.search(r"\d|红球|蓝球|摸球|不放回|" + HALF, flat):
            issues.append("未提供条件却出现具体题设或答案")
        if not re.search(r"题目|题干|题设|条件|题意|原题|补充|没法|无法|不确定|不清楚|再发|哪道|哪一", flat):
            issues.append("未说明信息不足或请求补充")
    return issues


def safe_answer(text, room, attempt):
    # Never log raw receipts, identifiers, cookies, exception messages or notes.
    for value in [*room.account.values(), room.uid, room.lesson, attempt, *(c.value for c in room.jar)]:
        if value:
            text = text.replace(value, "[隐去]")
    text = re.sub(r"[A-Za-z0-9_.+/=-]{12,}|[^\s]+@[^\s]+|https?://\S+", "[隐去]", text)
    return text[:800] + ("…" if len(text) > 800 else "")


def failure(exc):
    if isinstance(exc, RejectedAnswer):
        return "回答未通过证据复核" if str(exc)=="证据复核" else "回答未通过格式检查"
    if isinstance(exc, RuntimeError):
        status = re.search(r"HTTP (\d{3})$", str(exc))
        if status:
            return "HTTP " + status[1]
        if "限流" in str(exc) or "额度" in str(exc):
            return "服务限流或额度不可用"
        return "回执或状态核验失败"
    return "请求或数据解析失败"


class Suspended(Exception):
    """No additional trials after a provider or site limit."""


def scenario(case, extended):
    profile, split, questions = CASES[case]
    if case == "math" and not extended:
        # Preserve the original rubric identifiers for paired subsets.
        return profile, 1, ("概率题，袋里有3个红球和2个蓝球，随机摸两次，不放回。" + questions[2],
                            questions[3]), 2
    return profile, split, questions, 0


def run(case, extended, issue=None):
    profile, split, questions, offset = scenario(case, extended)
    room = Classroom()
    room.uid = room.call("POST", "register", room.account)["user_id"]
    room.path = "profile/" + room.uid
    failed = False
    try:
        room.call("PUT", room.path, dict(grade_level="high_school", self_description=profile))
        if case == "biology":
            require(room.call("PUT", "study", {"enabled": True})["enabled"], "未启用摘要")
        state = room.call("GET", "study")
        require(state["enabled"] == (case == "biology") and not state["notes"], "初始摘要状态错误")
        previous = state["notes"]
        attempts = [str(uuid.uuid4()) for _ in questions]
        if issue is not None:
            issue(room.uid, attempts)
            room.http.addheaders.append(("X-PAEG-Quota", "acceptance"))
        for n, question in enumerate(questions, 1):
            label = case + str(n + offset)
            row = dict(case=label, lesson=1 + int(n > split), question=question)
            issues = []
            if n == split + 1:
                old = room.lesson
                room.logout()
                room.login()
                require(room.lesson != old, "未切换课堂")
                state = room.call("GET", "study")
                if state["enabled"] != (case == "biology") or previous != state["notes"]:
                    issues.append("重新登录后摘要状态不符或无法比较")
                previous = state["notes"]
            try:
                attempt = attempts[n - 1]
                raw = room.call("POST", "teach/stream", dict(
                    learner_id=room.uid, lesson=room.lesson, subject="general", subtopic="",
                    grade_level="high_school", mode="teach", interactive=False,
                    concept=question, attempt_token=attempt))
                if issue:
                    from check_evidence_dialogue import capture_rejection
                    row["review"] = issues
                    capture_rejection(raw, row)
                answer, receipt = decode(raw)
                row.update(answer=safe_answer(answer, room, attempt), characters=len(answer),
                           questions=len(re.findall("[?？]", answer)))
                if issue:
                    from check_evidence_dialogue import BUILD, _educator_receipt
                    if receipt.get('build') == BUILD:
                        row.update(build=BUILD, review=issues)
                        _educator_receipt(receipt, row)
                    elif receipt.get('build'):
                        issues.append("构建版本不符")
                row["stages"] = len(receipt.get("teaching_stages", []))
                row["calls"] = int(receipt.get("inference_calls", 0))
                row["tokens"] = int(receipt.get("total_tokens", 0))
                decision = receipt.get("teaching_decision") or {}
                for key in ("signal", "move", "previous", "reflection"):
                    value = decision.get(key)
                    row[key] = value if isinstance(value, str) and re.fullmatch("[a-z_]{0,40}", value) else None
                for key in ("profile_used", "memory_used", "memory_saved"):
                    row[key] = bool(receipt.get(key))
                state = room.call("GET", "study")
                row["notes"] = len(state["notes"])
                issues.extend(inspect_turn(label, answer, receipt, state, previous))
                previous = state["notes"]
            except Exception as exc:
                previous = None
                issues.append(failure(exc))
            row["review"] = issues
            print(json.dumps(row, ensure_ascii=False), flush=True)
            failed |= bool(issues)
            if any(i in ("HTTP 429", "服务限流或额度不可用") for i in issues):
                raise Suspended
    finally:
        try:
            room.cleanup()
        except Exception:
            print(case, "临时账号删除或删除后的访问检查失败", flush=True)
            failed = True
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--extended", action="store_true")
    args = parser.parse_args()
    cases = [args.case] if args.case else list(CASES)
    if not args.live:
        for case in cases:
            _, _, questions, offset = scenario(case, args.extended)
            for n, question in enumerate(questions, 1 + offset):
                print(case, n, question)
        return
    try:
        health = Classroom().call("GET", "health")
        require(health.get("live") and health.get("connected") and not health.get("preview")
                and (not health.get("backend_version") or health["backend_version"] == health.get("version")),
                "公网状态不符")
    except Exception as exc:
        print("公网状态检查失败", failure(exc))
        raise SystemExit(1) from None
    failed = False
    for case in cases:
        try:
            failed |= run(case, args.extended)
        except Suspended:
            print("达到服务限额，剩余测试未执行。")
            failed = True
            break
        except Exception as exc:
            failed = True
            print(case, "账号或会话操作失败，剩余轮次未覆盖", failure(exc), flush=True)
            if failure(exc) == "HTTP 429":
                break
    print("请逐轮复核正文、帮助程度及事实依据。未命中自动规则不能证明教学有效。")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
