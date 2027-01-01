"""Count a complete live classroom campaign. Offline only, no raw text output.

The evaluator binds every log to a named suite. A successful request does not
earn a teaching-quality score. A refused answer never counts as delivered.
"""
import argparse
import json
from pathlib import Path
import re

from check_evidence_dialogue import BUILD, CASES
from check_formative_dialogue import scenario
from check_novis import PROBES
from check_topic_dialogue import QUESTIONS, CHAT, AFFECTION
from fifth_agency_cases import CASES as UNSEEN
from summarize_agency import require, summarize
from transfer_holdout import CASES as HOLDOUT


def manifest():
    cases = {"blind_" + name: case["questions"] for name, case in UNSEEN.items()}
    cases.update({"public_" + name: case["questions"] for name, case in CASES.items()})
    cases["holdout"] = HOLDOUT["math"]["questions"]
    cases["seven"] = [*scenario("biology", False)[2], *scenario("math", False)[2]]
    cases["topics"] = [*QUESTIONS, *(q for q, _ in CHAT), *AFFECTION]
    cases["educator"] = [q for _, _, items in PROBES for q in items]
    # This probe deliberately emits only the status and restoration receipts.
    cases["recovery"] = [None] * 3
    return cases


def section(name, questions, lines):
    records = [json.loads(s) for s in lines if s.startswith("{")]
    require(len(records) == len(questions) and not any(s.startswith("operator error") for s in lines))
    require(all(isinstance(row, dict) and row.get("build") == BUILD for row in records))
    require([row.get("question") for row in records] == list(questions))
    if name == "educator":
        require([(r.get("case"), r.get("turn"), r.get("profile")) for r in records] ==
                [(key, n, profile) for key, profile, items in PROBES for n in range(1, len(items)+1)])
    elif name != "seven":
        require([r.get("turn") for r in records] == list(range(1, len(records)+1)))
    accounts = {"educator": 3, "seven": 2}.get(name, 1)
    require(lines.count("已删除临时账号，原会话读取画像返回 403。") == accounts)
    credits = len(questions) + int(name == "topics")
    receipts = [s for s in lines if s.startswith("专用额度已使用")]
    require(len(receipts) == 1 and re.fullmatch(
        rf"专用额度已使用 {credits} 清理 {credits} 残留 0 普通站点计数 [0-9]+", receipts[0]))
    if name == "recovery":
        require(all(r.get("status") in {"completed", "failed"} for r in records))
        delivered = sum(r["status"] == "completed" for r in records)
    else:
        delivered = sum(isinstance(r.get("answer"), str) and bool(r["answer"].strip())
                        and not r.get("rejection") and r.get("status") != "failed" for r in records)
    result = dict(turns=len(records), delivered=delivered, accounts=accounts, credits=credits,
                  flagged=sum(bool(r.get("review")) for r in records))
    if name == "recovery":
        first, refused, last = records
        result.update(original=first.get("status") == "completed",
                      withheld=refused.get("status") == "failed" and refused.get("no_grade") is True,
                      protected=refused.get("memory_source") == "student_only" and refused.get("memory_saved") is True,
                      restored=last.get("restored") is True,
                      used=last.get("memory_used") is True,
                      restated=last.get("restated") is True and last.get("status") == "completed")
    return result


def measure(logs):
    suites = manifest()
    require(set(suites) == set(logs))
    groups = {name: section(name, qs, logs[name]) for name, qs in suites.items()}
    delayed = summarize([logs["blind_"+name] for name in UNSEEN], UNSEEN)
    totals = {key: sum(row[key] for row in groups.values())
              for key in ("turns", "delivered", "accounts", "credits", "flagged")}
    return dict(build=BUILD, totals=totals, groups=groups, delayed=delayed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="one <suite>.log file per group")
    args = parser.parse_args()
    try:
        data = {key:(args.directory/(key+".log")).read_text(encoding="utf8").splitlines()
                for key in manifest()}
        print(json.dumps(measure(data), ensure_ascii=False, indent=2))
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise SystemExit("无法核实全部记录、试题、版本或清理回执。") from exc
