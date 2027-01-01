"""Acceptance of replay, partial accounting and safe failure independent of model behavior."""
import sqlite3

import pytest

from services import stage_journal as journal
from services.turn_runtime import receipts


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    path = tmp_path / "private.sqlite3"
    monkeypatch.setenv("PAEG_STAGE_DB", str(path))
    yield path


def test_replay_is_read_only_and_counts_every_outcome(isolated_store):
    calls = []
    token = receipts.set(calls)
    try:
        run = journal.Journal("live_stream")
        calls.append({"model":"private-marker","tokens":123})
        run.record({"stage":"presenter","status":"success","prompt_trace":{"student":"private-marker"}}, 300)
        run.record({"stage":"evaluator","status":"failed","error":"private-marker"}, 2)
        calls.append({"model":"private-marker","tokens":13})
        run.note("proposed")
        run.finish("degraded")
        run.finish("completed")
        run.record({"stage":"reflection","status":"success"}, 1)
        failed = journal.Journal("live_stream")
        calls.append({"error":503})
        failed.record({"stage":"planner","status":"failed"}, 1)
        failed.finish("failed")
    finally:
        receipts.reset(token)
    interrupted = journal.Journal("live_stream")
    interrupted.record({"stage":"planner","status":"success"}, 2)
    local = journal.Journal()
    local.finish("completed")
    before = isolated_store.read_bytes()
    assert b"private-marker" not in before
    assert journal.replay() == journal.replay()
    result = journal.summary()["channels"]
    assert before == isolated_store.read_bytes()
    assert result["sync"]["observed_tokens"] is None
    metric = result["live_stream"]
    assert metric["attempts"] == 3 and metric["timed"] == 2
    assert metric["metered_runs"] == 1 and metric["unmetered_or_partial"] == 2
    assert metric["outcomes"] == {"failed":1, "incomplete":1, "degraded":1}
    assert metric["notes"] == {"proposed":1}
    assert metric["observed_calls"] == 2 and metric["observed_tokens"] == 136
    assert metric["failed_stages"] == {"planner":1, "evaluator":1}


def test_telemetry_write_loss_cannot_be_counted_as_complete(monkeypatch):
    run = journal.Journal()
    with monkeypatch.context() as patch:
        def busy(row):
            raise sqlite3.OperationalError("sensitive")
        patch.setattr(journal, "_append", busy)
        run.record({"stage":"planner","status":"success"}, 8)
    run.finish("completed")
    assert journal.summary()["channels"]["sync"]["outcomes"] == {"incomplete":1}


def test_nearest_rank_and_whole_attempt_window(monkeypatch):
    tick = [0]
    monkeypatch.setattr(journal, "time", type("Clock", (), {"monotonic":lambda:tick[0]}))
    for ms in range(1, 21):
        tick[0] = 0
        run = journal.Journal()
        run.record({"stage":"presenter","status":"success"}, 1)
        tick[0] = ms / 1000
        run.finish("completed")
    assert journal.summary()["channels"]["sync"]["p95_ms"] == 19
    assert [len(rows) for rows in journal.replay(3).values()] == [2, 2, 2]


def test_two_learners_alternate_without_sharing_receipts_or_locks(monkeypatch):
    from infra import runtime
    from services import live_classroom as classroom
    from services.turn_runtime import receipts

    first, second = "synthetic-alice", "synthetic-bob"
    monkeypatch.setattr(runtime, "get_paeg", lambda: object())
    # Deliberately alternate in one thread, where a ContextVar left set during
    # yield would make the other student inherit a private receipt.
    def exercise(core, data):
        token_count = 13 if data["learner_id"] == first else 29
        trace = journal.Journal("live_stream")
        assert receipts.get() == []
        receipts.get().append({"model":"fixture", "tokens":token_count})
        trace.record({"stage":"planner","status":"success"}, 1)
        try:
            yield "plan", {"status":"processing"}
            assert [r["tokens"] for r in receipts.get()] == [token_count]
            trace.finish("completed")
            yield "done", {"status":"completed"}
        finally:
            trace.finish("cancelled")
    monkeypatch.setattr(classroom, "events", exercise)
    def start(uid):
        return classroom.stream({"learner_id":uid})
    a, b = start(first), start(second)
    outer = receipts.set([{"model":"outer", "tokens":90}])
    try:
        assert "plan" in next(a) and "plan" in next(b)
        assert "failed" in next(start(first))
        a.close()
        assert "completed" in list(b)[-1]
        assert "completed" in list(start(first))[-1]
        assert receipts.get() == [{"model":"outer","tokens":90}]
        assert not {first,second} & classroom._busy
        metric = journal.summary()["channels"]["live_stream"]
        assert metric["observed_tokens"] == 55 and metric["observed_calls"] == 3
        assert metric["outcomes"] == {"completed":2, "cancelled":1}
    finally:
        a.close()
        b.close()
        receipts.reset(outer)
