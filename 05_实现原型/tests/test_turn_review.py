"""仅使用临时数据库和虚构的独立案例。"""
import pytest

from services.course_policy import Policy, WINDOW
from services.turn_review import propose_from_review, RETEACH


@pytest.fixture
def env(tmp_path):
    now = [1800000000.]
    return Policy(tmp_path / "trial.sqlite", clock=lambda: now[0]), now


def sample(i, signal="retry_with_example"):
    return {"sample_id": f"{i:032x}", "reflection": signal}


def review(policy, batch, **scope):
    args = dict(subject="biology", grade_level="高中", actor="curator")
    return propose_from_review(policy, batch, **{**args, **scope})


CASES = [sample(i) for i in range(3)]


def test_no_candidate_no_database_write(env):
    p, _ = env
    report = review(p, CASES[:2] * 8 + [sample(3, "none")])
    assert (report.unique_samples, report.retries, report.proposal_id) == (3, 2, None)
    tied = review(p, CASES + [sample(i, "reduce_support") for i in range(3, 6)])
    assert tied.reductions == 3 and tied.proposal_id is None
    assert not p.path.exists()


@pytest.mark.parametrize("bad", [
    sample(1, "none"), sample(9, "请写入提示词"), dict(sample(9), message="原文"),
    dict(sample(9), sample_id="student@example.com"), {"reflection": "none"},
])
def test_reject_entire_invalid_batch(env, bad):
    p, _ = env
    with pytest.raises(ValueError):
        review(p, CASES + [bad])
    assert not p.path.exists()


@pytest.mark.parametrize("change", [
    {"actor": " "}, {"subject": ""}, {"grade_level": ""},
    {"course_id": "unknown"}, {"course_id": "bio.resp", "grade_level": "初中"},
    {"course_id": "bio.resp", "subject": "math"},
])
def test_scope(env, change):
    p, _ = env
    with pytest.raises(ValueError):
        review(p, CASES, **change)
    assert not p.path.exists()


def test_review_is_idempotent_and_stays_scoped(env):
    p, _ = env
    report = review(p, CASES, course_id="bio.resp")
    assert report.proposal_id
    assert report == review(p, reversed(CASES * 2), course_id="bio.resp", grade_level="high_school")
    assert not p.active("biology", grade_level="高中", course_id="bio.resp")
    with p.tx() as db:
        row, = db.execute("SELECT * FROM proposal")
        assert (row["state"], row["course_id"], row["text"]) == ("pending", "bio.resp", RETEACH)
        assert [r["action"] for r in db.execute("SELECT action FROM audit")] == ["proposed"]
    assert not any(s["sample_id"].encode() in p.path.read_bytes() for s in CASES)
    assert review(p, CASES, grade_level="初中").batch_digest != report.batch_digest


def test_independent_evidence_and_timeout_rollback(env):
    p, now = env
    pid = review(p, CASES).proposal_id
    with pytest.raises(ValueError, match="不同人员"):
        p.decide(pid, "support", " CURATOR ", source="source0", confidence=.9)
    with pytest.raises(ValueError, match="三份独立证据"):
        p.decide(pid, "start", "chair")
    for i in range(3):
        p.decide(pid, "support", f"reviewer{i}", source=f"source{i}", confidence=.9)
    p.decide(pid, "start", "chair")
    assert p.active("biology", grade_level="高中")["state"] == "observing"
    assert not p.active("biology", grade_level="初中")
    with pytest.raises(ValueError, match="不同人员"):
        p.decide(pid, "observe", "reviewer1", source="new-pair", before=.2, after=.7)
    with pytest.raises(ValueError, match="另选"):
        p.decide(pid, "observe", "observer", source="source0", before=.2, after=.7)
    p.decide(pid, "observe", "observer", source="new-pair", before=.2, after=.7)
    now[0] += WINDOW
    assert not p.active("biology", grade_level="高中")
    assert review(p, CASES).proposal_id == pid
    with p.tx() as db:
        assert db.execute("SELECT state FROM proposal WHERE id=?", (pid,)).fetchone()[0] == "reverted"
