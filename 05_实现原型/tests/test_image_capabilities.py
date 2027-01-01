"""Real JPEGs, a signed Flask session and an in-memory HTTP provider."""
import base64
from email.message import Message
from io import BytesIO
import json
from urllib import request as http
from urllib.response import addinfourl
from types import SimpleNamespace

import pytest
from infra import runtime
from llm_adapter import AdapterLLM
from llm_api import LocalModelAPI, MockModelAPI, OpenAICompatModelAPI
from services import classroom_ocr, ocr_service
from services.turn_runtime import receipts
from test_classroom_ocr import photo


@pytest.fixture
def client(monkeypatch):
    from server import create_app
    monkeypatch.delenv("PAEG_GATEWAY_KEY", raising=False)
    monkeypatch.delenv("PAEG_VISION_ENABLED", raising=False)
    monkeypatch.delenv("PAEG_LOCAL_TOKEN", raising=False)
    monkeypatch.setattr(ocr_service, "is_ocr_available", lambda: True)
    monkeypatch.setattr(runtime, "get_user_store", lambda: SimpleNamespace(get_user=lambda uid: uid == "u12"))
    monkeypatch.setattr(runtime, "get_llm", lambda: pytest.fail("unexpected model loading"))
    app = create_app({"TESTING":True, "SECRET_KEY":"test-only", "PAEG_BIND_LEARNER":True})
    c = app.test_client()
    with c.session_transaction() as login:
        login["paeg_learner"] = "u12"
    return c


@pytest.mark.parametrize("uid", [None, "web_guest", "u13"])
def test_image_actions_require_a_real_account(client, uid):
    with client.session_transaction() as login:
        login["paeg_learner"] = uid
    assert client.get("/api/image-capabilities").status_code == 401
    for path in ("/api/ocr", "/api/diagram"):
        assert client.post(path, json={"image":"anything", "learner_id":"u12"}).status_code == 401


def test_hosted_gateway_precedes_self_hosted_actions(client, monkeypatch):
    monkeypatch.setenv("PAEG_GATEWAY_KEY", "x"*48)
    monkeypatch.setenv("PAEG_VISION_ENABLED", "1")
    assert client.get("/api/image-capabilities").status_code == 403
    for path in ("/api/ocr", "/api/diagram"):
        assert client.post(path, json=photo()).status_code == 403
    seen = []
    monkeypatch.setattr(classroom_ocr, "recognize", lambda data, **kw: seen.append(kw) or {"text":"hosted"})
    h = {"X-Paeg-Service":"x"*48, "X-Paeg-Session":"web_" + "a"*48}
    assert client.post("/api/diagram", json=photo(), headers=h).json == {"text":"hosted"}
    assert seen == [{"vision":True}]


def test_only_explicit_diagram_action_can_ever_use_provider(client, monkeypatch):
    monkeypatch.setattr(classroom_ocr, "_service", lambda: SimpleNamespace(extract_text=lambda raw:"合成文字"))
    cap = client.get("/api/image-capabilities")
    assert cap.json == {"ocr":True, "diagram":False, "provider":"local"}
    assert "no-store" in cap.headers["Cache-Control"]
    assert client.post("/api/diagram", json=photo()).status_code == 403
    monkeypatch.setenv("PAEG_VISION_ENABLED", "1")
    assert client.post("/api/ocr", json=photo()).json == {"engine":"RapidOCR", "text":"合成文字"}
    assert client.post("/api/ocr", json={**photo(), "provider":"custom"}).status_code == 400
    assert client.post("/api/diagram", json={**photo(), "model":"fake"}).status_code == 400
    assert client.post("/api/ocr", json=photo(), headers={"Origin":"https://elsewhere.invalid"}).status_code == 403
    assert client.post("/api/ocr", data=b"x", content_type="image/jpeg").status_code == 415
    assert client.post("/api/diagram", json={"image":"x"*(1280*1024)}).status_code == 413


@pytest.mark.parametrize("endpoint,expected", [
    ("https://api.openai.com/v1","openai"), ("https://api.deepseek.com/v1","deepseek"),
    ("https://custom.invalid/v1","custom"), ("http://custom.invalid/v1",None), (None,None)
])
def test_declaration_does_not_probe_or_disclose_settings(client, monkeypatch, endpoint, expected):
    primary = OpenAICompatModelAPI("fixture", endpoint, "test-model") if endpoint else MockModelAPI()
    adapter = AdapterLLM(candidates=[primary, OpenAICompatModelAPI("other","https://other.invalid/v1","other")])
    monkeypatch.setenv("PAEG_VISION_ENABLED","1")
    monkeypatch.setattr(runtime,"get_llm",lambda:adapter)
    monkeypatch.setattr(ocr_service,"is_ocr_available",lambda:False)
    assert client.get("/api/image-capabilities").json == {
        "ocr":False,"diagram":bool(expected),"provider":expected or "local"}
    if expected is None:
        assert client.post("/api/diagram",json=photo()).status_code == 403


@pytest.mark.parametrize("provider,host", [
    ("local", None), ("custom", "https://custom.invalid/v1"), ("openai", "https://api.openai.com/v1"),
    ("deepseek", "https://api.deepseek.com/v1"),
])
def test_multimodal_payload_no_redirect_failover_or_metadata(client, monkeypatch, provider, host):
    sent = []

    # Preserve urllib's protocol dispatch and redirect handling. Substituting
    # only the HTTP transport lets the test run without a listening socket.
    class Chat(http.HTTPHandler, http.HTTPSHandler):
        status = 200

        def http_open(self, req):
            sent.append((req.selector, json.loads(req.data) if req.data else {}))
            headers = Message()
            if self.status == 302:
                headers["Location"] = "/unexpected"
            message = {"content":"横轴表示时间。", "reasoning_content":"not for display"}
            raw = json.dumps({"choices":[{"message":message}]}).encode()
            response = addinfourl(BytesIO(raw), headers, req.full_url, self.status)
            response.msg = "fixture"
            return response

        https_open = http_open

    endpoint, build = Chat(), http.build_opener
    monkeypatch.setattr(http, "build_opener", lambda *handlers: build(endpoint, *handlers))
    monkeypatch.setenv("PAEG_LOCAL_BASE", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("PAEG_VISION_ENABLED","1")
    primary = (OpenAICompatModelAPI("private-fixture",host,"vision-fixture")
               if host else LocalModelAPI("vision-fixture"))
    adapter = AdapterLLM(candidates=[primary,MockModelAPI()])
    monkeypatch.setattr(adapter,"chat",lambda *a,**k:pytest.fail("text failover chain used"))
    monkeypatch.setattr(runtime,"get_llm",lambda:adapter)
    assert client.get("/api/image-capabilities").json == {"ocr":True,"diagram":True,"provider":provider}
    assert client.post("/api/diagram",json=photo(1801)).status_code == 413
    assert client.post("/api/diagram",json={"image":"https://invalid.example"}).status_code == 400
    assert not sent
    data = photo()
    raw = base64.b64decode(data["image"].split(",")[1])
    comment = b"private metadata"
    raw = raw[:2] + b"\xff\xfe" + (len(comment)+2).to_bytes(2,"big") + comment + raw[2:]
    data["image"] = classroom_ocr._PREFIX + base64.b64encode(raw).decode()
    previous = receipts.get()
    result = client.post("/api/diagram",json=data)
    assert result.json == {"engine":"configured","text":"横轴表示时间。"}
    assert receipts.get() is previous
    (path, payload), = sent
    assert path == "/v1/chat/completions" and payload["model"] == "vision-fixture"
    assert ("thinking" in payload) == (provider == "deepseek")
    assert "tools" not in payload and "private-fixture" not in json.dumps(payload)
    system, user = payload["messages"]
    assert system == {"role":"system","content":classroom_ocr.VISION_PROMPT}
    text, image = user["content"]
    assert "供学习者核对" in text["text"]
    assert comment not in base64.b64decode(image["image_url"]["url"].split(",")[1])
    assert "_send" not in vars(primary)
    endpoint.status = 302
    bad = client.post("/api/diagram",json=data)
    assert bad.status_code == 503 and len(sent) == 2
    assert set(bad.json) == {"error"} and "fixture" not in bad.text
