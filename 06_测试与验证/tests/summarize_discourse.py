"""Validate archived synthetic exchanges offline. This never grades answer quality."""
import hashlib
import json
import statistics
from pathlib import Path


def audit(folder):
    folder = Path(folder)
    for entry in (folder/"SHA256SUMS").read_text().splitlines():
        digest, name = entry.split()
        if name not in {f"{key}.json" for key in "ABCDEFGH"}:
            raise ValueError("题集文件名不合法")
        raw = (folder/name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("题目或判据已变更")
        cases = json.loads(raw)
        for path in sorted(folder.glob(name[0]+"[0-9][0-9].json")):
            rows = json.loads(path.read_text())
            if len(rows)!=len(cases):
                raise ValueError("记录不完整")
            for i,(turn,case) in enumerate(zip(rows,cases),1):
                if (turn["turn"]!=i or turn["mode"]!=case["mode"] or
                        ("restored" in turn)!=case["login"]):
                    raise ValueError("记录顺序或重登位置异常")
                if (turn["status"]=="completed") != bool(turn.get("answer","").strip()):
                    raise ValueError("正文与回执不一致")
            delivered = [r for r in rows if r["status"]=="completed"]
            yield dict(record=path.stem, responses=len(delivered), turns=len(rows),
                       restored=sum(r.get("restored") is True for r in rows),
                       logins=sum(c["login"] for c in cases),
                       used_after_login=sum(r.get("restored") and r.get("used",False)
                                            for r in rows if r.get("restored")),
                       median_seconds=round(statistics.median(r["seconds"] for r in rows),1))


if __name__=="__main__":
    for result in audit(Path(__file__).resolve().parents[2]/"docs"/"v1.5.3"):
        print(json.dumps(result,ensure_ascii=False))
