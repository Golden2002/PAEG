"""Opt-in evidence from scored quizzes only. No raw learner IDs, topics or answers."""
from __future__ import annotations

from contextlib import closing
import hmac
import json
import os
from pathlib import Path
import sqlite3
import time

DAY = 86400
MAX_DAYS = 120


class Evidence:
    def __init__(self, path, key):
        self.path = Path(path)
        self.key = key

    def tag(self, *parts):
        return hmac.digest(self.key, json.dumps(parts, ensure_ascii=False).encode(), "sha256")

    def record(self, learner, q, correct, confidence=None, now=None):
        if not learner or q["kind"] != "objective":
            return False
        ts = time.time() if now is None else now
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS evidence(
                event BLOB PRIMARY KEY, learner BLOB, topic BLOB, item BLOB,
                ts REAL, correct INTEGER, confidence REAL, source TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS by_ts ON evidence(ts)")
            db.execute("DELETE FROM evidence WHERE ts < ?", (ts - MAX_DAYS * DAY,))
            row = (self.tag("event", q["quiz_id"]), self.tag("learner", learner),
                   self.tag("topic", q["subject"].strip(), q["concept"].strip()),
                   self.tag("item", "".join(q["stem"].split())), ts, int(correct), confidence, q["source"])
            return db.execute("INSERT OR IGNORE INTO evidence VALUES(?,?,?,?,?,?,?,?)", row).rowcount == 1

    def erase(self, learner):
        if self.path.exists():
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("DELETE FROM evidence WHERE learner=?", (self.tag("learner", learner),))

    def summary(self, days=30, now=None):
        days = min(83, max(1, int(days)))
        now = time.time() if now is None else now
        start = now - days * DAY
        anchors, observed, sources = {}, {}, {}
        n = count = correct = 0
        loss = 0.0
        if self.path.exists():
            with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
                rows = db.execute("""SELECT learner, topic, item, ts, correct, confidence, source
                                     FROM evidence WHERE ts >= ? AND ts <= ? ORDER BY ts, rowid""",
                                  (start - 37 * DAY, now))
                for uid, topic, item, ts, y, prediction, source in rows:
                    if ts >= start:
                        n += 1
                        correct += y
                        sources[source] = sources.get(source, 0) + 1
                        if prediction is not None:
                            count += 1
                            loss += (prediction - y) ** 2
                    pair = (uid, topic)
                    if y and ts < now - 37 * DAY:
                        anchors.setdefault(pair, (ts, item))
                    if pair in anchors and pair not in observed:
                        origin, original = anchors[pair]
                        if 30 * DAY <= ts-origin < 37 * DAY and item != original:
                            observed[pair] = y
        return {"status": "active", "window_days": days, "objective_n": n, "by_source": sources,
                "accuracy": correct/n if n else None, "confidence_n": count,
                "brier": loss/count if count else None, "eligible_pairs": len(anchors),
                "retested_pairs": len(observed), "missing_pairs": len(anchors)-len(observed),
                "delayed_accuracy": sum(observed.values())/len(observed) if observed else None}


def store():
    key = os.getenv("PAEG_EVIDENCE_KEY", "").encode()
    if len(key) >= 32:
        path = os.getenv("PAEG_EVIDENCE_DB") or Path(__file__).resolve().parents[1]/"data"/"quiz_evidence.sqlite3"
        return Evidence(path, key)


def report(days):
    try:
        db = store()
        return db.summary(days) if db else {"status": "disabled"}
    except (OSError, sqlite3.Error, ValueError):
        return {"status": "unavailable"}
