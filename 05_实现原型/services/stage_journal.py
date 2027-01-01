"""Replay execution metadata only. Never replay model calls, side effects or learner data."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import logging
import math
import os
import sqlite3
import time
import uuid

from services.turn_runtime import current, receipts

_PATH = Path(__file__).resolve().parents[1] / "evolve_data" / "teaching-journal.sqlite3"
_CHANNELS = {"sync", "stream", "workflow", "live_sync", "live_stream"}
_END = {"completed", "waiting", "cancelled", "failed", "degraded"}
_KEEP = 2000
_SCHEMA = """CREATE TABLE IF NOT EXISTS events (
    run TEXT NOT NULL, seq INTEGER NOT NULL, channel TEXT NOT NULL,
    stage TEXT NOT NULL, status TEXT NOT NULL, ms INTEGER NOT NULL,
    calls INTEGER NOT NULL, tokens INTEGER NOT NULL, measured INTEGER NOT NULL, PRIMARY KEY(run, seq))"""
log = logging.getLogger("paeg")


def _path():
    return Path(os.environ.get("PAEG_STAGE_DB") or _PATH)


def _append(row):
    path = _path()
    path.parent.mkdir(exist_ok=True, parents=True)
    # A telemetry lock must not hold up teaching for SQLite's default five seconds.
    with closing(sqlite3.connect(path, timeout=.025)) as db, db:
        db.execute(_SCHEMA)
        cursor = db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)", row)
        if cursor.lastrowid % 256 == 0:
            db.execute("""DELETE FROM events WHERE run IN (
                SELECT run FROM events GROUP BY run ORDER BY MAX(rowid) DESC LIMIT -1 OFFSET ?
            )""", (_KEEP,))


class Journal:
    """One per invocation, even on resume. Terminal transitions are idempotent."""

    def __init__(self, channel="sync"):
        self.channel = channel if channel in _CHANNELS else "sync"
        self.run = uuid.uuid4().hex
        self.started = time.monotonic()
        self.seq = 0
        self.closed = False
        self.dropped = False
        self.offset = len(receipts.get() or ())
        turn = current.get()
        if turn and self.channel in {"stream", "sync", "workflow"}:
            turn.journal = self

    def _write(self, stage, status, elapsed):
        if self.closed:
            return
        self.seq += 1
        try:
            calls = (receipts.get() or ())[self.offset:]
            tokens = sum(c["tokens"] for c in calls if type(c.get("tokens")) is int and c["tokens"] > 0)
            self.offset += len(calls)
            _append((self.run, self.seq, self.channel, stage, status,
                     max(0, round(elapsed)), sum(bool(c.get("model")) for c in calls), tokens,
                     int(receipts.get() is not None and all(
                         c.get("model") and type(c.get("tokens")) is int and c["tokens"] > 0 for c in calls))))
        except Exception as exc:
            if not self.dropped:
                log.warning("教学阶段记录不完整 %s", type(exc).__name__)
            self.dropped = True

    def record(self, event, elapsed_ms):
        from services.teaching_kernel import STAGES
        stage, status = event.get("stage"), event.get("status")
        if stage in STAGES and status in ("success", "failed"):
            self._write(stage, status, elapsed_ms)

    def note(self, status):
        # Only the edge knows whether consent still holds at commit time.
        if status in ("proposed", "empty"):
            self._write("note", status, 0)

    def finish(self, status):
        self._write("end", status if status in _END else "failed",
                    (time.monotonic() - self.started) * 1000)
        self.closed = True


def replay(limit=200):
    """Read a consistent window of whole traces. Missing rows never imply completion."""
    path = _path()
    if not path.is_file():
        return {}
    sql = """WITH recent AS (
        SELECT run, MAX(rowid) AS last FROM events GROUP BY run ORDER BY last DESC LIMIT ?
    ) SELECT e.* FROM events e JOIN recent USING(run) ORDER BY recent.last DESC, seq"""
    traces = defaultdict(list)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute(sql, (max(1, min(_KEEP, int(limit))),)):
            traces[row["run"]].append(dict(row))
    return dict(traces)


def summary(limit=200):
    """Count attempts including missing terminals. Latency uses observed terminals only."""
    try:
        traces = replay(limit)
    except (OSError, sqlite3.Error):
        return {"available": False}
    by_channel = defaultdict(list)
    for rows in traces.values():
        by_channel[rows[0]["channel"]].append(rows)
    report = {}
    for channel, runs in by_channel.items():
        status, notes, failures = Counter(), Counter(), Counter()
        durations, calls, tokens, presented, metered = [], 0, 0, 0, 0
        for rows in runs:
            last = rows[-1]
            if last["stage"] == "end" and last["seq"] == len(rows):
                status[last["status"]] += 1
                durations.append(last["ms"])
                metered += all(r["measured"] for r in rows)
            else:
                status["incomplete"] += 1
            presented += any(r["stage"] == "presenter" and r["status"] == "success" for r in rows)
            for r in rows:
                calls += r["calls"]
                tokens += r["tokens"]
                if r["stage"] == "note":
                    notes[r["status"]] += 1
                elif r["stage"] != "end" and r["status"] == "failed":
                    failures[r["stage"]] += 1
        report[channel] = {
            "attempts": len(runs), "outcomes": dict(status), "presenter_success": presented,
            "failed_stages": dict(failures), "notes": dict(notes),
            "metered_runs": metered, "unmetered_or_partial": len(runs) - metered,
            "observed_calls": calls if metered or calls else None,
            "observed_tokens": tokens if metered or tokens else None,
            "failure_rate": round(status["failed"] / len(runs), 4),
            "timed": len(durations),
            "p95_ms": sorted(durations)[math.ceil(.95 * len(durations)) - 1] if durations else None,
        }
    return {"available": True, "channels": report}
