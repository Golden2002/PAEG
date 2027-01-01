"""Cross-session tests with disposable signed cookies only."""
from flask import Flask, request, session
from services.learner_identity import principal, signed_in, authorize_learner


def test_production_session():
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test-only", PAEG_BIND_LEARNER=True)
    app.before_request(authorize_learner)

    @app.get("/api/health")
    def health():
        return {"learner_session": principal()}

    @app.post("/api/teach/quiz/answer")
    def quiz():
        return request.get_json(force=True)

    @app.get("/api/profile/<learner_id>")
    def profile(learner_id):
        return {"profile": learner_id}

    @app.post("/api/login")
    def login():
        signed_in("u123")
        return health()

    @app.post("/api/logout")
    def logout():
        session.clear()
        return health()

    a, b = app.test_client(), app.test_client()
    first = a.get("/api/health").json["learner_session"]
    second = b.get("/api/health").json["learner_session"]
    path = "/api/teach/quiz/answer"
    assert first != second
    assert a.post(path, json={}).json["learner_id"] == first
    assert a.get("/api/profile/" + first).status_code == 200
    assert b.get("/api/profile/" + first).status_code == 403
    assert b.post(path, json={"learner_id": first}).status_code == 403
    assert b.post(path, data="{}", content_type="text/plain").status_code == 415
    assert b.get("/api/library-file", query_string={"learner_id": first}).status_code == 403
    assert b.get("/uploads/" + first + "/a.png").status_code == 403
    assert b.post("/api/upload", data={"learner_id": first}).status_code == 403
    assert a.post("/api/login", json={}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert a.post("/api/login", json={}).json["learner_session"] == "u123"
    assert a.post(path, json={}).json["learner_id"] == "u123"
    assert a.post("/api/logout", json={}).json["learner_session"] not in (first, second, "u123")
    assert a.get("/api/profile/u123").status_code == 403
