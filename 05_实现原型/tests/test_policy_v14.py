"""Synthetic identities and an isolated database. Never approve the actual catalogue."""
from types import SimpleNamespace
import json
import pytest
from flask import Flask
from services import course_policy as cp, course_api, quiz_service
from services.learning_evidence import Evidence

BIO = cp.CATALOG["bio.resp"]
SUBJECT = "biology"


@pytest.fixture
def env(monkeypatch, tmp_path):
    now = [1800000000.0]
    monkeypatch.setenv("PAEG_POLICY_DB", str(tmp_path / "changes.db"))
    monkeypatch.setenv("PAEG_EVIDENCE_DB", str(tmp_path / "scores.db"))
    monkeypatch.setenv("PAEG_EVIDENCE_KEY", "e" * 32)
    monkeypatch.delenv("PAEG_POLICIES_OFF", raising=False)
    monkeypatch.setenv("PAEG_REVIEWERS", json.dumps({
        "fixture": {"key": "x"*32, "subjects": [SUBJECT]}}))
    app = Flask(__name__)
    app.register_blueprint(course_api.bp)
    return cp.Policy(clock=lambda: now[0]), now, app.test_client()


def test_pending_by_default(env):
    p, _, client = env
    assert len(cp.CATALOG) == 6
    assert sum(len(row["items"]) for row in cp.CATALOG.values()) == 18
    assert all(not row["approved"] for row in client.get("/api/courses").json["courses"])
    assert not p.path.exists()
    assert not cp.guidance(SUBJECT, "细胞呼吸", "高中")
    assert not cp.locate("math", "细胞呼吸", "高中")
    assert not cp.locate(SUBJECT, "细胞呼吸", "初中")
    assert not cp.locate(SUBJECT, "细胞呼吸与光合作用", "高中")
    assert b"X-Course-Key" in client.get("/review/").data
    assert b"/studio/assets/" in client.get("/studio/").data
    assert client.get("/studio/../server.py").status_code == 404


def test_bad_item(tmp_path):
    doc = json.loads(cp.SOURCE.read_text(encoding="utf-8"))
    doc["courses"][1]["items"][0]["answer"] = True
    file = tmp_path / "bad.json"
    file.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        cp.read_catalog(file)


def test_signing_and_revocation(env, monkeypatch):
    p, _, client = env
    data = dict(id=BIO["id"], revision=BIO["revision"], source_checked=True,
                scope_checked=True, questions_checked=True, approved=True, note="仅为自动化测试")
    def post(signed=True, **kw):
        return client.post("/api/courses/decision", json={**data, **kw},
                           headers={"X-Course-Key": "x"*32} if signed else {})
    assert post(False, actor="fixture").status_code == 403
    assert post(id="math.slope").status_code == 403
    assert post(scope_checked="yes").status_code == 400
    assert post(revision="old").status_code == 409
    assert post().status_code == 200 and p.approved(BIO)
    assert BIO["goal"] in cp.guidance(SUBJECT, BIO["title"], "high_school")
    learner = SimpleNamespace(id="stub", subjects_mastery={})
    def issue():
        return quiz_service.generate_choice(learner, SUBJECT, BIO["title"])
    q = issue()
    assert q["source"] == "teacher_reviewed" and "correct_idx" not in q
    assert quiz_service.grade_answer(learner, q["quiz_id"], 1)["correct"]
    q2 = issue()
    assert q2["stem"] == BIO["items"][1]["stem"]
    assert post(approved=False).status_code == 200 and not p.approved(BIO)
    assert quiz_service.grade_answer(learner, q2["quiz_id"], 0)["error"] == "quiz_expired"
    assert not cp.guidance(SUBJECT, BIO["title"], "高中")


def test_delayed_eligibility(env, tmp_path):
    _, t, _ = env
    db = Evidence(tmp_path / "test.db", b"k"*32)
    def add(i, day, correct):
        q = dict(quiz_id=str(i), kind="objective", subject=SUBJECT, evidence_topic=BIO["revision"],
                 concept=BIO["title"], source="teacher_reviewed", stem=BIO["items"][i]["stem"])
        assert db.record("user", q, correct, 0.8, t[0]+cp.DAY*day)
    add(0, 0, True)
    add(1, 2, False)
    assert db.stage("user", BIO, t[0]+29*cp.DAY) == 1
    assert db.stage("user", BIO, t[0]+30*cp.DAY) == 2
    assert db.stage("other", BIO, t[0]+30*cp.DAY) == 0
    assert db.stage("user", dict(BIO, revision="changed"), t[0]+30*cp.DAY) == 0
    add(2, 33, False)
    assert db.stage("user", BIO, t[0]+34*cp.DAY) == 1
    stats = db.summary(40, t[0]+38*cp.DAY, reviewed_only=True)
    assert stats["retested_pairs"] == 1 and stats["delayed_accuracy"] == 0
    assert stats["brier"] == pytest.approx((.04+.64+.64)/3)
    db.erase("user")
    assert db.summary(40, t[0]+38*cp.DAY)["objective_n"] == 0


def start(p, msg="请先核对研究对象"):
    i = p.propose(SUBJECT, msg)
    for n in range(3):
        p.decide(i, "support", f"r{n}", source=f"report-{n}", confidence=.85)
    p.decide(i, "start", "chair")
    return i


def test_distinct_sources_and_people(env):
    p, _, client = env
    assert client.post("/api/strategy/biology", json={}).status_code == 403
    i = p.propose(SUBJECT, "请描述两个过程", actor="author")
    assert not p.active(SUBJECT)
    def endorse(actor, source, confidence=.9):
        p.decide(i, "support", actor, source=source, confidence=confidence)
    for a, ref, conf in (("author","task-a",1), ("amy","task-a",.799), ("amy","task-a",float("nan"))):
        with pytest.raises(ValueError):
            endorse(a, ref, conf)
    endorse("amy","task-a")
    with pytest.raises(ValueError):
        endorse("amy","task-b")
    with pytest.raises(ValueError):
        endorse("sam","Task-A ")
    with pytest.raises(ValueError):
        p.decide(i, "start", "chair")
    p.decide(i, "reject", "chair")
    assert not p.active(SUBJECT)


@pytest.mark.parametrize("why", ["timeout","regression","unsafe","manual","late_loss"])
def test_rollback(env, why):
    p, now, _ = env
    i = start(p)
    with pytest.raises(ValueError):
        p.decide(i,"observe","r1",source="other-ref",before=.2,after=.7)
    with pytest.raises(ValueError):
        p.decide(i,"observe","audit",source="report-0",before=.2,after=.7)
    for n in range(5):
        p.decide(i,"observe","audit",source=f"pretest-{n}",before=.2,after=.7)
    assert p.active(SUBJECT)["state"] == "observing"
    now[0] += cp.WINDOW
    p.tick()
    assert p.active(SUBJECT)["state"] == "stable"
    other = start(p, "请解释你的图示")
    if why == "unsafe":
        p.decide(other,"observe","audit",source="danger",before=.2,after=.7,unsafe=True)
    elif why == "manual":
        p.decide(other,"rollback","chair")
    elif why != "timeout":
        for n in range(5):
            p.decide(other,"observe","audit",source=f"test-{n}",before=.6,
                     after=.2 if why == "regression" else .57)
    if why in ("timeout","late_loss"):
        now[0] += cp.WINDOW
    assert p.active(SUBJECT)["id"] == i
    assert next(r for r in p.records(SUBJECT) if r["id"] == other)["state"] == "reverted"
    with pytest.raises(ValueError):
        p.decide(other,"start","chair")


def test_review_keys_private_and_no_storage_session(env, monkeypatch):
    p, _, client = env
    monkeypatch.delenv("PAEG_EVIDENCE_KEY")
    public = client.get("/api/courses").json["courses"]
    assert all("items" not in c for c in public)
    private = client.get("/api/courses", headers={"X-Course-Key":"x"*32})
    assert "no-store" in private.headers["Cache-Control"]
    for c in private.json["courses"]:
        assert ("items" in c) == (c["subject"] == SUBJECT)
    p.review(BIO["id"],BIO["revision"],"fixture",True,"测试限定版本")
    learner = SimpleNamespace(id="test-ephemeral", subjects_mastery={})
    def issue(issuer):
        return quiz_service.generate_choice(learner,SUBJECT,BIO["title"],issuer=issuer)
    q = issue("first")
    result = quiz_service.grade_answer(learner,q["quiz_id"],1,issuer="first")
    assert result["reviewed"] and result["mastery_delta"] > 0
    assert issue("first")["stem"] == BIO["items"][1]["stem"]
    assert issue("other")["stem"] == BIO["items"][0]["stem"]
