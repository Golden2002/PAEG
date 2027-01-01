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
        if n == 3:
            now[0] += cp.WINDOW / 2
        p.decide(i,"observe",f"audit-{n%2}",source=f"pretest-{n}",before=.2,after=.7)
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


def _support(policy, pid):
    for n in range(3):
        policy.decide(pid, "support", f"reviewer-{n}", source=f"{pid}-{n}", confidence=.95)


def _pairs(policy, pid, now):
    for n in range(5):
        if n == 3:
            now[0] += cp.WINDOW / 2
        policy.decide(pid, "observe", f"auditor-{n%2}", source=f"pair-{pid}-{n}", before=.4, after=.7)


def test_canonical_independence_including_launch_reviewer(env):
    policy, _, _ = env
    pid = policy.propose(SUBJECT, "请分别辨认两种过程。", actor="Author")
    with pytest.raises(ValueError):
        policy.decide(pid, "support", "Ａｕｔｈｏｒ", source="trial-a", confidence=1)
    policy.decide(pid, "support", "Reader1", source="trial-a", confidence=1)
    for person, origin in (("read\u200ber1", "trial-b"), ("r2", "ＴＲＩＡＬ－Ａ"),
                           ("r3", "trial-\u200ba"), ("r4", "a b c")):
        with pytest.raises(ValueError):
            policy.decide(pid, "support", person, source=origin, confidence=1)
    for n in (2, 3):
        policy.decide(pid, "support", f"reader{n}", source=f"item-{n}", confidence=.8)
    for person in ("author", "reader1", "READER2"):
        with pytest.raises(ValueError):
            policy.decide(pid, "start", person)
    policy.decide(pid, "start", "chair")
    for person in ("aUthor", "Reader2", "ＣＨＡＩＲ"):
        with pytest.raises(ValueError):
            policy.decide(pid, "observe", person, source="new-trial", before=.4, after=.8)
    assert policy.records(SUBJECT)[0]["paired_count"] == 0


@pytest.mark.parametrize("reader_first", [False, True])
def test_safety_report_at_deadline_and_after_promotion(env, reader_first):
    policy, now, _ = env
    pid = start(policy)
    _pairs(policy, pid, now)
    now[0] += cp.WINDOW
    if reader_first:
        assert policy.active(SUBJECT)["state"] == "stable"
    policy.decide(pid, "observe", "independent", source="safety-incident", unsafe=True)
    assert policy.active(SUBJECT) is None
    row = policy.records(SUBJECT)[0]
    assert row["state"] == "reverted" and row["reason"] == "安全事件"
    assert row["paired_count"] == 5 and row["paired_gain"] == pytest.approx(.3)
    with policy.tx() as db:
        decisions = [r[0] for r in db.execute("SELECT action FROM audit WHERE id=? ORDER BY seq", (pid,))]
    assert decisions.count("promoted") == int(reader_first)
    assert decisions.count("rolled_back") == 1


def test_api_rejects_ambiguous_scope_and_cross_subject(env):
    policy, _, client = env
    def propose(**scope):
        return client.post("/api/strategy/biology", headers={"X-Course-Key":"x"*32},
                           json={"action":"propose", "text":"请核对细胞的两种反应。", **scope})
    for invalid in ({"grade_level": ""}, {"course_id": None}, {"course_id": "math.slope"},
                    {"course_id": BIO["id"], "grade_level": "middle_school"},
                    {"course_id": "absent"}, {"grade_level": "unknown"}):
        assert propose(**invalid).status_code in (400, 409)
    assert policy.records(SUBJECT) == []
    record = propose(course_id=BIO["id"]).json["records"][0]
    assert (record["grade_level"], record["course_id"], record["course_revision"]) == (
        "high_school", BIO["id"], BIO["revision"])
    _support(policy, record["id"])
    with pytest.raises(ValueError):
        policy.decide(record["id"], "start", "chair")
    assert policy.active(SUBJECT, grade_level="high_school", course_id=BIO["id"]) is None


@pytest.mark.parametrize("end", ["unsafe", "withdrawal", "revision", "timeout"])
def test_physics_trial_does_not_displace_unrelated_teaching(env, monkeypatch, end):
    policy, now, _ = env
    monkeypatch.setattr(cp, "Policy", lambda: policy)
    topic = cp.CATALOG["physics.force"]
    name = topic["title"]
    def launch(text, **scope):
        pid = policy.propose("physics", text, "author", **scope)
        _support(policy, pid)
        policy.decide(pid, "start", "chair")
        return pid
    def stabilize(pid):
        _pairs(policy, pid, now)
        now[0] += cp.WINDOW
        policy.tick()
    def guide(concept=name, grade="high_school"):
        return cp.guidance("physics", concept, grade)
    baseline = "请先选定研究对象。"
    secondary = "请先标出坐标轴。"
    trial = "请分别判断合力与速度的方向。"
    stabilize(launch(baseline))
    stabilize(launch(secondary, grade_level="高中"))
    policy.review(topic["id"], topic["revision"], "synthetic", True, "隔离库中测试版本绑定")
    pid = launch(trial, course_id=topic["id"])
    assert trial in guide() and secondary not in guide()
    assert secondary in guide("光的折射") and trial not in guide("光的折射")
    assert baseline in guide(grade="undergraduate") and trial not in guide(grade="undergraduate")
    assert not cp.guidance("biology", name, "high_school")
    with pytest.raises(ValueError):
        launch("试用中不得启动另一学段试验。", grade_level="middle_school")
    if end == "unsafe":
        policy.decide(pid, "observe", "independent", source="incident-sample", unsafe=True)
    elif end == "withdrawal":
        policy.review(topic["id"], topic["revision"], "synthetic", False, "模拟撤回教师核准")
        policy.review(topic["id"], topic["revision"], "synthetic", True, "重新核准不能自动重启")
    elif end == "revision":
        monkeypatch.setitem(cp.CATALOG, topic["id"], dict(topic, revision="different"))
        policy.tick()
    else:
        now[0] += cp.WINDOW
    assert trial not in guide() and secondary in guide()
    records = {r["id"]: r for r in policy.records("physics")}
    assert records[pid]["state"] == "reverted"
    assert sum(r["state"] == "stable" for r in records.values()) == 2


def test_legacy_subject_policy_survives_scope_migration(env):
    import sqlite3
    from contextlib import closing
    policy, _, _ = env
    old = "先注明观察单位。"
    pid = cp.digest([SUBJECT, old])
    with closing(sqlite3.connect(policy.path)) as db, db:
        db.executescript("""
            CREATE TABLE proposal(id TEXT PRIMARY KEY, subject TEXT NOT NULL, text TEXT NOT NULL,
                state TEXT NOT NULL, parent TEXT, opened REAL, decided REAL, reason TEXT);
            CREATE UNIQUE INDEX current_policy ON proposal(subject) WHERE state IN ('observing','stable');
        """)
        db.execute("INSERT INTO proposal(id,subject,text,state) VALUES(?,?,?,'stable')", (pid,SUBJECT,old))
    assert policy.propose(SUBJECT, old) == pid
    assert policy.active(SUBJECT)["id"] == pid
    scoped = policy.propose(SUBJECT, old, grade_level="high_school")
    assert scoped != pid
    _support(policy, scoped)
    policy.decide(scoped, "start", "chair")
    assert policy.active(SUBJECT, grade_level="高中")["id"] == scoped
    assert policy.active(SUBJECT, grade_level="middle_school")["id"] == pid
    assert len(policy.records(SUBJECT)) == 2


def test_scoped_http_lifecycle_uses_server_identities_and_unscored_alarm(env, monkeypatch):
    policy, _, client = env
    staff = {name: {"subjects": ["physics"], "key": letter * 32}
             for name, letter in zip(("writer", "first", "second", "third", "chair", "observer"), "abcdef")}
    monkeypatch.setenv("PAEG_REVIEWERS", json.dumps(staff))
    topic = cp.CATALOG["physics.force"]
    policy.review(topic["id"], topic["revision"], "fixture", True, "仅在临时库中模拟课程已审")
    def send(person, action, **data):
        return client.post("/api/strategy/physics", json={"action":action, **data},
                           headers={"X-Course-Key":staff[person]["key"]})
    instruction = "请先比较速度方向和加速度方向。"
    res = send("writer", "propose", text=instruction, grade_level="高中", course_id=topic["id"])
    assert res.status_code == 200
    pid = res.json["records"][0]["id"]
    for person in ("first", "second", "third"):
        assert send(person, "support", id=pid, source="lab-" + person, confidence=.9).status_code == 200
    assert send("first", "start", id=pid, actor="chair").status_code == 409
    assert send("chair", "start", id=pid).status_code == 200
    assert instruction in cp.guidance("physics", topic["title"], "high_school")
    assert instruction not in cp.guidance("physics", topic["title"], "undergraduate")
    assert instruction not in cp.guidance("physics", "平面镜成像", "high_school")
    assert send("chair", "observe", id=pid, actor="observer", source="lab-4",
                before=.1, after=.8).status_code == 409
    stopped = send("observer", "observe", id=pid, source="lab-emergency", unsafe=True)
    assert stopped.status_code == 200
    row = stopped.json["records"][0]
    assert row["state"] == "reverted" and row["paired_count"] == 0 and row["paired_gain"] is None
    assert instruction not in cp.guidance("physics", topic["title"], "high_school")

@pytest.mark.parametrize("single", [True,False])
def test_positive_scores_require_two_observers_across_both_halves(env,single):
    p, now, _ = env
    pid=start(p)
    for n in range(5):
        if single and n == 3:
            now[0] += cp.WINDOW / 2
        reviewer = ("Ａudit" if n%2 else "audit") if single else f"auditor-{n%2}"
        p.decide(pid,"observe",reviewer,source=f"sample-{n}",before=.2,after=.95)
    row = p.records(SUBJECT)[0]
    assert row["observer_count"] == (1 if single else 2)
    assert row["windows_covered"] == (2 if single else 1)
    assert row["deadline"] == row["opened"]+cp.WINDOW
    now[0] += cp.WINDOW
    assert not p.active(SUBJECT)
    assert "观察期前后" in p.records(SUBJECT)[0]["reason"]
