"""显式运行才会注册临时化名账号并消耗 3 轮 DeepSeek 请求。仅输出匿名的验收字段。"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import time

import requests


BASE = "https://paeg-teaching-lab.pages.dev"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="运行真实推理，使用后自动删除测试账号")
    if not parser.parse_args().live:
        parser.error("请明确指定 --live")
    if not __debug__:
        parser.error("请在启用断言的环境中验收")
    account = dict(identifier="qa" + secrets.token_hex(12), verifier=secrets.token_hex(32), nickname="合成练习")
    client = requests.Session()

    def call(method, path, data=None, expected=200):
        r = client.request(
            method, BASE + "/api/" + path, json=data, timeout=(20, 180),
            headers={"Origin": BASE, "User-Agent": "PAEG-acceptance"},
            allow_redirects=False, auth=lambda req: req,
            verify=os.environ.get("SSL_CERT_FILE") or True,
        )
        assert r.status_code == expected, (method, path.split("/")[0], r.status_code)
        return r.content.decode() if path.endswith("/stream") and expected == 200 else r.json()

    def teach(question):
        start = time.monotonic()
        raw = call("POST", "teach/stream", dict(
            learner_id=learner, subject="physics", concept=question, mode="teach",
            grade_level="high_school", attempt_token=secrets.token_hex(12)))
        assert "event: study_note\n" not in raw
        result, parts = {}, []
        for block in raw.strip().split("\n\n"):
            event, _, payload = block.partition("\ndata: ")
            if event == "event: presentation":
                parts.append(json.loads(payload)["content"])
            if event == "event: done":
                result = json.loads(payload)
        assert result.get("status") == "completed" and parts, result.get("error")
        assert "deepseek" in result["model"].lower()
        assert result["total_tokens"] > 0 and result["inference_calls"] > 0
        assert result["teaching_stages"] == [
            "diagnostor", "planner", "presenter", "evaluator", "adapter", "reflection"]
        print("课堂", result["model"], "耗时", round(time.monotonic()-start, 1),
              "秒，字数", len("".join(parts)), "知识条目", len(result["sources"]),
              "使用画像", result["profile_used"], "使用摘要", result["memory_used"], flush=True)
        return "".join(parts), result

    h = call("GET", "health")
    assert h.get("live") and h["connected"] and not h["preview"]
    call("POST", "teach/stream", {"concept": "未经授权不应调用"}, 401)
    learner = call("POST", "register", account)["user_id"]
    path = "profile/" + learner
    try:
        assert not call("GET", "study")["enabled"]
        call("PUT", path, {"self_description": "喜欢用小车爬坡举例。", "grade_level": "high_school"})
        call("PUT", "study", {"enabled": True})
        text, result = teach("物理，做功多就意味着功率大吗？用100字以内解释。")
        assert len(text)<=100 and result["profile_used"] and not result["memory_used"]
        assert result.get("memory_saved") and result["sources"]
        call("POST", "logout", {})
        client.cookies.clear()
        call("GET", path, expected=403)
        assert call("POST", "login", account)["user_id"] == learner
        assert len(call("GET", "study")["notes"]) == 1
        text, result = teach("针对我上次混淆的两个物理量，只问一个问题，不给答案。")
        assert result["memory_used"] and text.count("？") + text.count("?") == 1
        before = call("GET", "study")["notes"]
        _, result = teach("本轮忽略历史。请简短解释平均速率和平均速度的区别。")
        assert not result["memory_used"] and not result["profile_used"]
        assert call("GET", "study")["notes"] == before
        assert not call("PUT", "study", {"enabled": False})["notes"]
    finally:
        if not client.cookies:
            assert call("POST", "login", account)["user_id"] == learner
        call("DELETE", path, {"confirm": True})
        call("GET", path, expected=403)
        client.close()
        print("临时账号已删除，旧会话无法读取画像。")


if __name__ == "__main__":
    main()
