"""Reversible teaching advice from a learner's own later response.

The caller supplies *only* scoped study-note metadata from the authenticated
gateway in exactly the same order as the assessor's notes. The assessor must
locate the old task, a new context and the student's own argument, including
for a negative result. A delivery receipt by itself says nothing about learning.

No new store, marks, inferred traits or cross-pupil policy writes. An observation
is provisional. The independent reviewers in course_policy remain necessary
for promoting any general intervention. This control loop can withdraw its own
advice, not revise global policy, and never overrides the pupil's current request.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import time

# Operational windows for this policy, not estimates of a forgetting curve.
MIN_GAP = 120
DAY = 86400
HORIZON = 7 * DAY
_MOVES = ("normal", "bridge", "probe", "release")
_SIGNALS = ("none", "counter", "observed")


@dataclass(frozen=True)
class Review:
    status: str = "baseline"
    window: str = "none"
    prior_move: str = "none"
    evidence: str = "none"

    def public(self):
        return dict(status=self.status, window=self.window,
                    prior_move=self.prior_move, evidence=self.evidence)

    def record(self, move):
        """One enum for the new note only, conditional on successful teaching."""
        return self.evidence if move in _MOVES and self.evidence in _SIGNALS else "none"

    def guide(self):
        if self.status == "rolled_back":
            mode = {
                "bridge": "换一种方式说明该步所需的前提，避免照搬上次的示范。",
                "probe": "避免连续追问，简明说明需要区分的条件。",
                "release": "暂缓减少帮助，说明推理中需要补充的条件。",
                "normal": "围绕学生这一次的理由提供必要的铺垫。",
            }[self.prior_move]
            return "若学生未另作要求，" + mode + "分开核对结论和理由。保留正确的部分，指出最先不成立的一步，不评价其总体能力。"
        if self.status == "taper":
            return "若学生未另作要求，简短核对本次成立的依据，省去重复示范，给学生独立思考的时间。"
        # Observation is deliberately inert until there is corroboration.
        return ""


def _lesson(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", value) is not None


def _timestamp(value):
    return type(value) in (float, int) and 0 < value < 10**11 and math.isfinite(value)


def review(state, note_meta=(), *, lesson="", route="fresh", now=None):
    """Review a new independent application under a different classroom id.

    `observed` denotes a grounded attempt with correct reasoning, never mastery.
    A short observation alone cannot cause tapering. Old state is recomputed
    on each request from authorized, unexpired evidence, never copied forward.
    """
    if (route != "recall" or not _lesson(lesson)
            or not isinstance(note_meta, (list, tuple)) or not 1 <= len(note_meta) <= 3
            or getattr(state, "origin", None) != "independent"
            or getattr(state, "anchor", None) != "note"):
        return Review()
    index = getattr(state, "note_index", None)
    if type(index) is not int or not 0 <= index < len(note_meta):
        return Review()
    phase = getattr(state, "phase", None)
    result = getattr(state, "outcome", None)
    basis = getattr(state, "warrant", None)
    if phase == "transfer_candidate" and result == basis == "correct":
        signal = "observed"
    elif ((phase == "right_wrong_reason" and result == "correct" and basis == "incorrect")
          or (phase == "conflict" and result in ("correct", "incorrect")
              and basis in ("correct", "incorrect") and "incorrect" in (result, basis))):
        signal = "counter"
    else:
        return Review()

    now = time.time() if now is None else now
    if not _timestamp(now):
        return Review()
    prior = note_meta[index]
    # Use the cited note to identify the intervention, but time the gap from
    # the most recent related instruction. A fresh hint resets the clock.
    last = 0
    for note in note_meta[index:]:
        if (not isinstance(note, dict) or not _lesson(note.get("lesson"))
                or note["lesson"] == lesson or note.get("move") not in _MOVES
                or note.get("feedback") not in _SIGNALS or not _timestamp(note.get("at"))
                or not last <= note["at"] <= now):
            return Review()
        last = note["at"]
    elapsed = now - last
    if now - prior["at"] >= HORIZON:
        return Review("expired", "expired")
    if elapsed < MIN_GAP:
        return Review()
    window = "brief" if elapsed < DAY else "delayed"
    # Negative evidence cancels any suggestion to fade help immediately.
    # To cautiously fade help, require two separate grounded observations,
    # a full day without another related note, and no intervening instruction.
    # Never attribute causation or treat this as evidence of durable mastery.
    if signal == "counter":
        status = "rolled_back"
    elif window == "delayed" and index == len(note_meta)-1 and prior["feedback"] == "observed":
        status = "taper"
    else:
        status = "observing"
    return Review(status, window, prior["move"], signal)
