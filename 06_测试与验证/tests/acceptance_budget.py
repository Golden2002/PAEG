"""Operator-only for bounded public tests. Supply a trusted D1 query function.

The callable receives (SQL, parameters) and returns the rows of one statement.
No public handler, browser credential, D1 discovery or token is provided here.
"""
import hashlib
import re
import time

from check_formative_dialogue import Classroom, require, run


def run_seven(query):
    def exercise(issue):
        failed = False
        for case in ("biology", "math"):
            failed |= run(case, False, issue=issue)
        return failed
    return _budgeted(query, (5, 2), exercise)


def run_subject(query, subject):
    """Four non-repeatable grants for one synthetic learner. True means review needed."""
    from check_evidence_dialogue import CASES, run_dialogue
    require(subject in CASES and len(CASES[subject]["questions"]) == 4, "未知学科或轮数不符")
    return _budgeted(query, (4,), lambda issue: run_dialogue(subject, issue))


def run_holdout(query):
    """Use a fresh login and a separate frozen case, never mutate the original set."""
    from check_evidence_dialogue import run_dialogue
    from transfer_holdout import CASES
    subject, = CASES
    require(subject == "math" and len(CASES[subject]["questions"]) == 4, "留出组结构有误")
    return _budgeted(query, (4,), lambda issue: run_dialogue(subject, issue, cases=CASES))


def _budgeted(query, groups, exercise):
    health = Classroom().call("GET", "health")
    require(health.get("live") and health.get("connected") and not health.get("preview")
            and health.get("acceptance_quota") == 1
            and health.get("version") and health.get("version") == health.get("backend_version"),
            "公网未启用专用验收额度")
    keys = []
    pending = iter(groups)
    day = int((time.time() + 8 * 3600) / 86400)

    def count():
        rows = query("SELECT hits FROM inference_usage WHERE bucket=?", [str(day)+":all"])
        return rows[0]["hits"] if rows else 0

    def issue(uid, attempts):
        require(re.fullmatch(r"u[a-f0-9]{32}", uid) and len(attempts) == next(pending, None)
                and len(set(attempts)) == len(attempts), "请检查合成账号和轮数")
        items = ["qa:"+hashlib.sha256((uid+"|"+a).encode()).hexdigest() for a in attempts]
        keys.extend(items)
        values = ",".join(["(?,unixepoch()+1200,1)"]*len(items))
        rows = query("INSERT INTO inference_usage(bucket,until_time,hits) VALUES "+values+" RETURNING hits", items)
        require(len(rows)==len(items), "签发失败")
        print("本组已签发", len(rows), "笔一次性额度，有效期20分钟。", flush=True)

    before = count()
    print("普通站点计数", before, flush=True)
    try:
        failed = exercise(issue)
    finally:
        if keys:
            scope = " WHERE bucket IN ("+",".join(["?"]*len(keys))+")"
            rows = query("DELETE FROM inference_usage"+scope+" RETURNING hits", keys)
            spent = sum(r["hits"]==0 for r in rows)
            left = query("SELECT COUNT(*) AS n FROM inference_usage"+scope, keys)[0]["n"]
            print("专用额度已使用",spent,"清理",len(rows),"残留",left,"普通站点计数",count(),flush=True)
            require(not left, "本批仍有未清理的验收额度")
    require(len(keys) == sum(groups) and spent == len(rows) == len(keys), "请复核实际使用的额度")
    return failed
