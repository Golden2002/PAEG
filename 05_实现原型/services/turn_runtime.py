"""Request-local teaching policy, stream lifetime and observable termination."""
from __future__ import annotations

import json
import logging
import os
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps

log = logging.getLogger("paeg")


@dataclass
class Turn:
    deep: bool = False
    preset: str | None = None
    pending: dict = field(default_factory=dict)
    status: str = "processing"
    journal: object | None = None


receipts = ContextVar("paeg_model_receipts", default=None)
current: ContextVar[Turn | None] = ContextVar("paeg_turn", default=None)


def reasoning_setting():
    turn = current.get()
    return "on" if turn and turn.deep else os.getenv("PAEG_REASONING", "off").lower()


def isolated(fn):
    """Direct Python calls also start with empty presenter slots."""
    @wraps(fn)
    def run(*args, **kwargs):
        parent = current.get()
        token = current.set(Turn(parent.deep, parent.preset) if parent else Turn())
        turn = current.get()
        try:
            value = fn(*args, **kwargs)
            if turn.journal:
                turn.journal.finish("completed")
            return value
        except BaseException:
            if turn.journal:
                turn.journal.finish("failed")
            raise
        finally:
            current.reset(token)
    return run


class Stream:
    """Bind only during iteration, including close. No second Flask context."""
    def __init__(self, source, turn, finish):
        self.source = iter(source)
        self.turn = turn
        self.finish = finish
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        if self.closed:
            raise StopIteration
        token = current.set(self.turn)
        try:
            return next(self.source)
        except StopIteration:
            self._close(self.turn.status not in {"failed", "cancelled"})
            raise
        except BaseException:
            self._close(False)
            raise
        finally:
            current.reset(token)

    def _close(self, ok):
        if self.closed:
            return
        self.closed = True
        try:
            if hasattr(self.source, "close"):
                self.source.close()
        finally:
            self.finish(ok)

    def close(self):
        token = current.set(self.turn)
        try:
            self._close(self.turn.status == "completed")
        finally:
            current.reset(token)


def install(app, sessions, mode_for):
    from flask import g, request, session
    from services import slo_metrics

    def reset():
        token = g.pop("_turn_token", None)
        if token is not None:
            current.reset(token)

    @app.before_request
    def begin():
        g._turn_start = time.monotonic()
        # Avoid parsing unbounded documents before blueprint size checks.
        if request.path.startswith(("/api/strategy/", "/api/courses/", "/api/lesson_prep/")):
            limit = 192 * 1024 if request.path.startswith("/api/lesson_prep/") else 8192
            if (request.content_length or 0) > limit:
                return {"error": "请求内容过长"}, 413
        data = request.get_json(silent=True) if request.is_json else None
        data = data if isinstance(data, dict) else {}
        learner = str(data.get("learner_id") or request.args.get("learner_id") or "").strip()
        preset = sessions.get("permission_preset_" + learner) if learner else session.get("paeg_preset")
        g._turn_token = current.set(Turn(data.get("deep_think") is True, preset))

    @app.teardown_request
    def teardown(error):
        reset()

    @app.after_request
    def measure(resp):
        turn, start, mode = current.get(), getattr(g, "_turn_start", None), mode_for(request.path)
        reset()
        if start is None:
            return resp
        def finish(ok):
            slo_metrics.record_request(mode, (time.monotonic() - start) * 1000, ok=ok and resp.status_code < 500)
        if resp.mimetype == "text/event-stream" and resp.is_streamed:
            resp.response = Stream(resp.response, turn, finish)
        else:
            finish(True)
        return resp


def teaching_events(factory, data, learner, token):
    """One attempt per actual iteration. Never store raw questions in the new journal."""
    from services.idempotency import begin_attempt, attempt_status, finish_attempt
    from services import rollout
    if not begin_attempt(learner, token, active=True):
        result = {"status": "duplicate_attempt", "attempt_token": token,
                  "prior": attempt_status(learner, token) or "processing",
                  "message": "该请求已提交，未重复执行。"}
        yield "event: done\ndata: " + json.dumps(result, ensure_ascii=False) + "\n\n"
        return
    rid, state, stage = "", "cancelled", "start"
    turn = current.get()
    source = None
    try:
        try:
            rid = rollout.begin_run(learner, "")
        except Exception:
            log.warning("无法启动教学记录")
        source = factory(data, rid)
        for chunk in source:
            name = chunk.partition("\n")[0].removeprefix("event: ").strip()
            if name in {"evaluation", "adjustment", "reflection", "lesson_plan", "checkpoint"}:
                stage = name
                if rid:
                    rollout.record_event(rid, stage, "stage_exit")
            if name == "done":
                payload = json.loads(chunk.partition("data: ")[2])
                state = "failed" if payload.get("error") or payload.get("status") in ("error", "failed") else "completed"
                if payload.get("checkpoint_pending"):
                    stage = "waiting_for_answer"
                if turn:
                    turn.status = state
            yield chunk
        if state == "cancelled":
            state = "failed"
    except Exception:
        state = "failed"
        raise
    finally:
        try:
            if source is not None:
                source.close()
        finally:
            if turn and turn.journal:
                turn.journal.finish("waiting" if stage == "waiting_for_answer" and state == "completed" else state)
            finish_attempt(learner, token, state)
            if turn:
                turn.status = state
            if rid:
                rollout.finish_run(rid, learner, state, stage)
