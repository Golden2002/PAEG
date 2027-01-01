"""Read four redacted run_subject logs offline. Print counts only, never student text."""
import argparse
import json
import re
from pathlib import Path

from check_evidence_dialogue import BUILD, JUDGMENTS


def require(value):
    if not value:
        raise ValueError("记录缺失、构建不一致或清理未确认，不能计为完整试验。")


def read_trial(lines, bank):
    """One run uses one account and two pairs of non-reusable grants."""
    entries = [json.loads(row) for row in lines if row.startswith("{")]
    require(len(entries) == 4 and all(isinstance(e,dict) for e in entries))
    name = entries[0].get("subject")
    require(isinstance(name,str) and name in bank)
    require(sum(bool(re.fullmatch(r"专用额度已使用 4 清理 4 残留 0 普通站点计数 [0-9]+",x))
                for x in lines) == 1)
    require(sum(x == "已删除临时账号，原会话读取画像返回 403。" for x in lines) == 1)
    require(entries[2].get("delay_seconds",0) >= 300)
    counts = dict(turns=4, answers=0, matches=0, blocked=0, student_only=0,
                  profile_restored=int(entries[2].get("profile_restored") is True),
                  notes_restored=int(entries[2].get("notes_restored") is True),
                  notes_used=int(entries[2].get("memory_used") is True))
    for no, entry in enumerate(entries):
        require(entry.get("build")==BUILD and entry.get("subject")==name)
        require(entry.get("turn")==no+1 and entry.get("lesson")==1+(no>=2))
        require(entry.get("question")==bank[name]["questions"][no])
        require(entry.get("profile")==bank[name]["profile"])
        if entry.get("rejection") in ("format","evidence"):
            require(not entry.get("answer"))
            counts["blocked"] += 1
            if entry.get("memory_saved") is True:
                require(entry.get("memory_source")=="student_only" and entry.get("notes_changed") is True)
                counts["student_only"] += 1
            continue
        if entry.get("answer"):
            counts["answers"] += 1
            value = entry.get("educator",{}).get("judgment")
            if isinstance(value,str) and value in JUDGMENTS and value in bank[name]["expected"][no]:
                counts["matches"] += 1
    return name, counts


def summarize(logs, bank):
    trials = {}
    for log in logs:
        name, counts = read_trial(log,bank)
        require(name not in trials)
        trials[name] = counts
    require(len(trials) == 4 and set(trials) == set(bank))
    return trials


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="每次只汇总同版、同套的四个学科。理解判断相符不能证明真实学习效果。")
    parser.add_argument("suite", choices=["first","second","third","fourth","fifth"])
    parser.add_argument("logs",nargs=4,type=Path)
    args = parser.parse_args()
    if args.suite=="first":
        from blind_agency_cases import CASES
    elif args.suite=="fifth":
        from fifth_agency_cases import CASES
    elif args.suite=="fourth":
        from fourth_agency_cases import CASES
    elif args.suite=="second":
        from second_agency_cases import CASES
    else:
        from third_agency_cases import CASES
    try:
        stats=summarize([p.read_text(encoding="utf-8").splitlines() for p in args.logs], CASES)
    except (OSError,KeyError,TypeError,ValueError,AttributeError):
        parser.error("请核对四科的日志、构建号、题本和清理结果。")
    print(json.dumps(stats,ensure_ascii=False,sort_keys=True))
