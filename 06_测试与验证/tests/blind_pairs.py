"""Prepare randomized reply pairs from synthetic follow-ups. Keep the key private."""
import argparse
import json
from pathlib import Path
import secrets


def pair(records, day, coin=secrets.randbits):
    def first(group):
        record, = [v for v in records if v.get("group")==group and v.get("turn")==1]
        return record
    main, control = first(f"D{day}"), first(f"control{day}")
    if not main["question"] or main["question"] != control["question"]:
        raise ValueError("两组首题不一致")
    answers = [v["answer"] for v in (main, control)]
    index = coin(1)
    return {"question":main["question"], "A":answers[index], "B":answers[1-index]}, "AB"[index]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("day", type=int, choices=[1,7])
    p.add_argument("log", type=Path)
    p.add_argument("key", type=Path, help="new private file outside the repository")
    args = p.parse_args()
    rows = [json.loads(line) for line in args.log.read_text(encoding="utf8").splitlines() if line.startswith("{")]
    sample, key = pair(rows, args.day)
    with args.key.open("x", encoding="utf8") as f:
        args.key.chmod(0o600)
        f.write(key)
    print(json.dumps(sample, ensure_ascii=False))
