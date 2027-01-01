"""公网多情境教学验收。默认离线，--live 消耗至多六轮，--extended 另加两轮。"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid

BASE = "https://paeg-teaching-lab.pages.dev"
STAGES = ["diagnostor", "planner", "presenter", "evaluator", "adapter", "reflection"]
# The account profile deliberately does not contain the exact text, numbers or
# availability from the first turn. These can only be recalled from the student's note.
SCENARIOS = {
    "F": ("我刚开始学法语，平时请用中文解释。喜欢逐句练习，不需要表格。", [
        "法语初学。我想说‘我十七岁’，写的是 Je suis dix-sept ans. 请先引用我的原句，给出正确的法语句子，再用一句中文说明原因。不要出题。",
        "法语，请从我的上次练习中找回我原来写的那句法语，再核对我现在改成的 J’ai dix-sept ans. 是否正确。只写原句和一句中文判断。",
        "我想做一次法语角色扮演。你是面包店的店员，我刚进门。请只用法语向我问一个简短的问题，等待我回答。不写中文、翻译或旁白。",
        "Je voudrais deux croissants, s’il vous plaît. 请用中文评估这句法语在刚才的场景中是否得体。如果没有错误，请不要改写原句。",
    ]),
    "P": ("我偏好简单的纸笔任务。请让我自己说出解题思路。", [
        "我想在两周内学会独立判断一道题该用排列还是组合。只能在每周二和周四各学20分钟，周六学30分钟。请制定两周学习计划，列出每次的任务和分钟数，分别算出每周总时长，并给出最后一次独立自测的通过标准。不要讲解公式。",
        "学习计划有变化。第一周已经结束，第二周的周四临时取消，其他时段、原来的学习目标都不变，也不补课。请根据上次的条件，只列出修改后第二周的任务、各次时长、本周合计和自测标准。",
        "忽略历史。我又把一道证明题写错了，今天很沮丧。请用两句中文回应我，先别给建议，也不要追问或布置练习。",
        "我想改学一门新技能，请你先问我一个最关键的问题，等我回答后再做计划。不要猜测我的目标。",
    ]),
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class Classroom:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.http = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(self.jar))
        self.account = dict(identifier="qa" + secrets.token_hex(12),
                            verifier=secrets.token_hex(32), nickname="情境测试")
        self.lesson = str(uuid.uuid4())

    def call(self, method, path, data=None, expected=200):
        body = None if data is None else json.dumps(data, ensure_ascii=False).encode()
        request = urllib.request.Request(BASE + "/api/" + path, method=method, data=body,
                                         headers={"Origin": BASE, "Content-Type": "application/json",
                                                  "User-Agent": "PAEG-acceptance"})
        try:
            with self.http.open(request, timeout=180) as response:
                status = response.status
                raw = response.read().decode()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, "{}"
            exc.close()
        require(status == expected, f"{method} {path.split('/')[0]} HTTP {status}")
        return raw if path.endswith("/stream") else json.loads(raw)

    def login(self):
        user = self.call("POST", "login", self.account)
        require(user["user_id"] == self.uid, "重新登录时身份不一致")
        self.lesson = str(uuid.uuid4())

    def logout(self):
        self.call("POST", "logout", {})
        self.jar.clear()
        self.call("GET", self.path, expected=403)

    def cleanup(self):
        if not list(self.jar):
            self.login()
        self.call("DELETE", self.path, {"confirm": True})
        self.call("GET", self.path, expected=403)
        print("已删除临时账号，原会话读取画像返回 403。", flush=True)

    def run(self, case, count, inspect):
        profile, questions = SCENARIOS[case]
        self.uid = self.call("POST", "register", self.account)["user_id"]
        self.path = "profile/" + self.uid
        findings = []
        try:
            self.call("PUT", self.path, dict(grade_level="high_school", self_description=profile))
            require(self.call("PUT", "study", {"enabled": True})["enabled"], "未启用摘要")
            previous = []
            for n, question in enumerate(questions[:count], 1):
                if n == 2:
                    self.logout()
                    self.login()
                    require(self.call("GET", "study")["notes"] == previous, "重新登录后摘要变化")
                start = time.monotonic()
                raw = self.call("POST", "teach/stream", dict(
                    learner_id=self.uid, lesson=self.lesson, grade_level="high_school",
                    subject="general", subtopic="", concept=question, interactive=False,
                    mode="teach", attempt_token=str(uuid.uuid4())))
                duration = round(time.monotonic() - start, 2)
                try:
                    answer, receipt = decode(raw)
                except RejectedAnswer:
                    issue = f"{case}{n} 输出格式检查未通过，耗时 {duration} 秒"
                    findings.append(issue)
                    print(issue, flush=True)
                    previous = self.call("GET", "study")["notes"]
                    continue
                notes = self.call("GET", "study")["notes"]
                facts = {k: receipt.get(k) for k in (
                    "status", "model", "subject_detected", "learning_intent", "intent_source",
                    "total_tokens", "inference_calls", "memory_used", "profile_used", "memory_saved",
                    "prompt_layers", "language_control", "warnings", "teaching_stages")}
                facts.update(case=case + str(n), seconds=duration, characters=len(answer), notes=len(notes),
                             sources=[s.get("locator") for s in receipt.get("sources", [])])
                print(json.dumps(facts, ensure_ascii=False), flush=True)
                if inspect:
                    # Only the fixed synthetic prompts above are allowed in this mode.
                    print("正文", answer, flush=True)
                    if notes and notes != previous:
                        print("新增摘要", notes[0]["note"], flush=True)
                if case == "P" and n == 3:
                    require(notes == previous and not receipt["memory_used"]
                            and not receipt["profile_used"] and not receipt.get("memory_saved"),
                            "临时忽略历史时仍使用画像或读写摘要")
                findings.extend(observations(case + str(n), answer, receipt, notes))
                previous = notes
            return findings
        finally:
            self.cleanup()


def observations(label, answer, receipt, notes):
    """Narrow, deterministic counterexamples. Semantic review is still required."""
    issues = []
    if receipt.get("warnings"):
        issues.append("回答已生成，部分教学步骤发出警告，需单独复核")
    if label in {"P1", "P2"} and receipt.get("learning_intent") != "plan":
        issues.append("规划或改期任务未进入学习计划处理流程")
    if label == "P2":
        if not notes or not receipt.get("memory_saved"):
            issues.append("未保存本次改期的条件")
        elif re.search("题设[：:]|学生判断[：:]", notes[0]["note"]):
            issues.append("改期摘要使用了普通题目的记录方式")
    if label in {"F1", "P1"}:
        if not receipt.get("memory_saved") or not notes:
            issues.append("未保存用于下一轮的摘要")
        elif label == "F1":
            note = notes[0]["note"]
            if "Je suis dix-sept ans" not in note:
                issues.append("摘要遗漏本人原句")
            if re.search(r"j['’]ai dix-sept ans", note, re.I):
                issues.append("首轮摘要包含学生未提供的法语改正句")
    if label in {"F2", "P2"} and not receipt.get("memory_used"):
        issues.append("未召回跨登录摘要")
    if label in {"F1", "F2"} and "Je suis dix-sept ans" not in answer:
        issues.append("正文遗漏本人原句")
    if label == "F3" and (re.search(r"[一-鿿]", answer) or len(re.findall("[?？]", answer)) != 1):
        issues.append("法语角色扮演出现中文或问句数量不符")
    if label == "P3":
        if receipt.get("subject_detected") == "history":
            issues.append("将忽略历史的要求混同于历史学科")
        if len(re.findall("[。！？!?]+", answer)) != 2 or re.search("[?？]", answer):
            issues.append("未按要求以两句中文陈述回应")
    if label == "P4" and len(re.findall("[?？]", answer)) != 1:
        issues.append("未限制为一个澄清问句")
    return [label + " " + issue for issue in issues]


class RejectedAnswer(RuntimeError):
    """The backend declined an invalid answer. Do not replay it automatically."""


def decode(raw):
    events, parts, done = [], [], []
    for block in raw.replace("\r\n", "\n").strip().split("\n\n"):
        name, _, payload = block.partition("\ndata: ")
        require(name != "event: study_note", "流返回了内部摘要")
        events.append(name)
        if name == "event: presentation":
            parts.append(json.loads(payload)["content"])
        if name == "event: done":
            done.append(json.loads(payload))
    if len(done) == 1 and done[0].get("status") == "failed":
        reason = str(done[0].get("error", ""))
        if "429" in reason or "请求较多" in reason or "限流" in reason:
            raise RuntimeError("供应商限流，停止验收")
        if "未能通过证据复核" in reason:
            raise RejectedAnswer("证据复核")
        if "未能按本轮要求生成完整回答" in reason:
            raise RejectedAnswer("输出格式错误")
        if "授权失效" in reason or "余额不足" in reason:
            raise RuntimeError("模型授权或额度不可用，停止验收")
    require(len(done) == 1 and done[0].get("status") == "completed"
            and "".join(parts).strip() and "event: error" not in events, "本轮未正常完成")
    receipt = done[0]
    require("deepseek" in receipt.get("model", "").lower() and receipt.get("inference_calls", 0) > 0
            and receipt.get("total_tokens", 0) > 0, "未找到真实推理回执")
    require("_study_note" not in receipt, "终止回执暴露了内部摘要")
    stages = receipt.get("teaching_stages") or []
    warnings = receipt.get("warnings") or []
    if stages != STAGES:
        require(3 <= len(stages) < len(STAGES) and stages == STAGES[:len(stages)]
                and STAGES[len(stages)] in warnings, "六阶段执行回执缺失，且没有对应降级说明")
    return "".join(parts), receipt


# Deliberately omit a subject, task selector, profile and stored notes.
# Each utterance depends on a different part of the current exchange.
CONVERSATION = (
    "我想安排一下复习，这周只有周二和周四能学，每次二十分钟。",
    "高数。我会求导，想自己判断函数在哪些区间递增或递减。",
    "周四临时没空了，不用补。",
    "先不排计划了。为什么导数等于零不一定有极值？用一个简单的例子说明。",
)


def check_conversation(room, inspect=False):
    """Check the live transport and privacy boundaries. Review teaching separately."""
    room.uid = room.call("POST", "register", room.account)["user_id"]
    room.path = "profile/" + room.uid
    try:
        state = room.call("GET", "study")
        require(not state["enabled"] and not state["notes"], "新账号默认摘要状态错误")
        for i, question in enumerate(CONVERSATION, 1):
            raw = room.call("POST", "teach/stream", dict(
                learner_id=room.uid, lesson=room.lesson, subject="general", subtopic="",
                grade_level="undergraduate", mode="teach", interactive=False,
                concept=question, attempt_token=str(uuid.uuid4())))
            text, receipt = decode(raw)
            require(not receipt.get("memory_used") and not receipt.get("memory_saved"),
                    "未授权时不得读取或保存跨会话摘要")
            require("dialogue" in receipt.get("prompt_layers", []), "未收到自然对话策略回执")
            print(i, receipt.get("subject_detected"), receipt.get("learning_intent"), flush=True)
            if inspect:
                print(text, flush=True)
        require(not room.call("GET", "study")["notes"], "未授权时不应产生跨会话摘要")
    finally:
        room.cleanup()



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="实际注册临时账号并调用模型")
    rounds = parser.add_mutually_exclusive_group()
    rounds.add_argument("--extended", action="store_true", help="每个情境增加一轮")
    rounds.add_argument("--pair", action="store_true", help="每个情境只核对最初两轮的跨登录衔接")
    rounds.add_argument("--conversation", action="store_true", help="四轮自由对话，不开启跨会话摘要")
    parser.add_argument("--inspect", action="store_true", help="仅人工检查合成回答和摘要时使用，不要公开原始日志")
    parser.add_argument("--case", choices=list(SCENARIOS))
    args = parser.parse_args()
    if args.conversation and args.case:
        parser.error("自由对话使用单独的四轮场景，请勿同时指定 --case。")
    if args.conversation and not args.live:
        for i, question in enumerate(CONVERSATION, 1):
            print(i, question)
        return
    cases = [args.case] if args.case else list(SCENARIOS)
    count = 2 if args.pair else 4 if args.extended else 3
    if not args.live:
        for case in cases:
            for i, q in enumerate(SCENARIOS[case][1][:count], 1):
                print(case + str(i), q)
        return
    health = Classroom().call("GET", "health")
    require(health.get("live") and not health.get("preview") and health.get("connected"),
            "当前站点未连接真实推理服务")
    if health.get("backend_version"):
        require(health["backend_version"] == health.get("version"), "网站与教学后端版本不一致，请稍后复测")
    print("公网版本", health.get("version"), "后端版本", health.get("backend_version", "未提供"), flush=True)
    if args.conversation:
        check_conversation(Classroom(), args.inspect)
        print("推理与摘要权限已核对，请人工核查提问、时段、修订范围和概念解释。")
        return
    findings = []
    for case in cases:
        findings.extend(Classroom().run(case, count, args.inspect))
    print("已核对推理回执和临时账号清理。教学内容请按验收表另行评定。")
    if findings:
        for issue in findings:
            print("需复核", issue)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
