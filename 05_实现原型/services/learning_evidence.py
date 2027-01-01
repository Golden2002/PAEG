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
                   self.tag("topic", q["subject"].strip(), q.get("evidence_topic", q["concept"]).strip()),
                   self.tag("item", "".join(q["stem"].split())), ts, int(correct), confidence, q["source"])
            return db.execute("INSERT OR IGNORE INTO evidence VALUES(?,?,?,?,?,?,?,?)", row).rowcount == 1

    def erase(self, learner):
        if self.path.exists():
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("DELETE FROM evidence WHERE learner=?", (self.tag("learner", learner),))

    def waive(self, learner, course, now=None):
        """Retire this parallel item for the current revision without a grade."""
        now = time.time() if now is None else now
        if self.stage(learner, course, now) != 2:
            return
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute("DELETE FROM evidence WHERE ts < ?", (now - MAX_DAYS * DAY,))
            db.execute("INSERT OR IGNORE INTO evidence VALUES(?,?,?,?,?,?,?,?)", (
                self.tag("waive", learner, course["revision"]), self.tag("learner", learner),
                self.tag("topic", course["subject"], course["revision"]),
                self.tag("item", "".join(course["items"][2]["stem"].split())),
                now, 0, None, "retest_waived"))

    def stage(self, learner, course, now=None):
        """Reserve an unseen parallel item for the delayed assessment, never reuse it early."""
        if not self.path.exists():
            return 0
        now = time.time() if now is None else now
        key = self.tag("topic", course["subject"], course["revision"])
        uid = self.tag("learner", learner)
        with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT ts,correct,item FROM evidence WHERE learner=? AND topic=? "
                              "AND source IN ('teacher_reviewed','retest_waived') AND ts>=? AND ts<=? ORDER BY ts,rowid",
                              (uid, key, now - 120 * DAY, now)).fetchall()
        if not rows:
            return 0
        first = next((t for t,y,_ in rows if y), None)
        if first is not None and 30*DAY <= now-first < 37*DAY:
            parallel = self.tag("item", "".join(course["items"][2]["stem"].split()))
            if not any(item == parallel for _,_,item in rows):
                return 2
        return 1

    def summary(self, days=30, now=None, *, reviewed_only=False):
        days = min(83, max(1, int(days)))
        now = time.time() if now is None else now
        start = now - days * DAY
        anchors, observed, sources, seen = {}, {}, {}, {}
        waived, first_correct = set(), set()
        n = count = correct = 0
        loss = 0.0
        if self.path.exists():
            with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
                rows = db.execute("""SELECT learner, topic, item, ts, correct, confidence, source
                                     FROM evidence WHERE ts >= ? AND ts <= ? ORDER BY ts, rowid""",
                                  (now - MAX_DAYS * DAY, now))
                for uid, topic, item, ts, y, prediction, source in rows:
                    if source == "retest_waived":
                        pair = (uid, topic)
                        if pair in anchors and 30 * DAY <= ts - anchors[pair][0] < 37 * DAY:
                            waived.add(pair)
                        continue
                    if reviewed_only and source != "teacher_reviewed":
                        continue
                    if ts >= start:
                        n += 1
                        correct += y
                        sources[source] = sources.get(source, 0) + 1
                        if prediction is not None:
                            count += 1
                            loss += (prediction - y) ** 2
                    pair = (uid, topic)
                    prior = seen.setdefault(pair, set())
                    fresh = item not in prior
                    prior.add(item)
                    if y and pair not in first_correct:
                        first_correct.add(pair)
                        if start - 37 * DAY <= ts <= now - 37 * DAY:
                            anchors[pair] = (ts, item)
                    if pair in anchors and pair not in observed and pair not in waived:
                        origin, original = anchors[pair]
                        if 30 * DAY <= ts-origin < 37 * DAY and fresh and item != original:
                            observed[pair] = y
        return {"status": "active", "window_days": days, "objective_n": n, "by_source": sources,
                "accuracy": correct/n if n else None, "confidence_n": count,
                "brier": loss/count if count else None, "eligible_pairs": len(anchors),
                "retested_pairs": len(observed), "missing_pairs": len(anchors)-len(observed),
                "waived_pairs": len(waived.difference(observed)),
                "coverage": len(observed)/len(anchors) if anchors else None,
                "delayed_accuracy": sum(observed.values())/len(observed) if observed else None}


def store():
    key = os.getenv("PAEG_EVIDENCE_KEY", "").encode()
    if len(key) >= 32:
        path = os.getenv("PAEG_EVIDENCE_DB") or Path(__file__).resolve().parents[1]/"data"/"quiz_evidence.sqlite3"
        return Evidence(path, key)


def report(days, *, reviewed_only=False):
    try:
        db = store()
        return db.summary(days, reviewed_only=reviewed_only) if db else {"status": "disabled"}
    except (OSError, sqlite3.Error, ValueError):
        return {"status": "unavailable"}
