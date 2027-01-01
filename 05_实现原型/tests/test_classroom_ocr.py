"""The gateway authenticates before image decoding. Synthetic fixtures only."""
import base64
from io import BytesIO
from types import SimpleNamespace
import pytest
from flask import Flask

from services import classroom_ocr as ocr
from services.live_classroom import gateway


@pytest.fixture
def post(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "testing"
    app.before_request(gateway)
    monkeypatch.setenv("PAEG_GATEWAY_KEY", "x"*48)
    headers = {"X-Paeg-Session":"web_"+"1"*48, "X-Paeg-Service":"x"*48}
    return lambda value, auth=True: app.test_client().post(
        "/api/ocr", json=value, headers=headers if auth else {})


def photo(size=500):
    Image = pytest.importorskip("PIL.Image")
    from PIL import ImageDraw, ImageFont
    img = Image.new("RGB", (size, 108), "white")
    ImageDraw.Draw(img).text((24, 16), "PAEG 2027", fill="black", font=ImageFont.load_default(size=54))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return {"image": ocr._PREFIX + base64.b64encode(buf.getvalue()).decode()}


def test_checks_before_loading(post, monkeypatch):
    monkeypatch.setattr(ocr, "_service", lambda: pytest.fail("unexpected inference"))
    assert post({}, False).status_code == 403
    for image in ["https://invalid.example", "file:///photo", ocr._PREFIX+"%%%=", None]:
        assert post(dict(image=image)).status_code == 400
    assert post(dict(image=ocr._PREFIX+"a"*1230000)).status_code == 413
    assert post(photo(1801)).status_code == 413
    assert post({**photo(), "system":"bad"}).status_code == 400


def test_no_text_and_concurrency(post, monkeypatch):
    monkeypatch.setattr(ocr, "_service", lambda: SimpleNamespace(extract_text=lambda x:""))
    assert post(photo()).status_code == 422
    with ocr._SLOT:
        assert post(photo()).status_code == 429
    monkeypatch.setattr(ocr, "_service", lambda: None)
    assert post(photo()).status_code == 503


def test_real_gateway_photo(post):
    pytest.importorskip("rapidocr_onnxruntime")
    result = post(photo())
    assert result.status_code == 200 and set(result.json) == {"engine","text"}
    assert "2027" in result.json["text"].replace(" ","")


def test_separate_explicit_vision_only(monkeypatch):
    from llm_api import OpenAICompatModelAPI
    from services import model_credential
    from services.turn_runtime import receipts
    monkeypatch.setattr(model_credential,"deepseek_key",lambda:"test-fixture")
    def fake(self, **args):
        assert self._base_url == "https://api.deepseek.com/v1" and self._model == "deepseek-flash"
        msg, = args["messages"]
        text, image = msg["content"]
        assert image["image_url"]["url"].startswith(ocr._PREFIX)
        assert "供学习者核对" in text["text"] and "不作答" in args["system"]
        assert receipts.get() == []
        return "矩形的长是12厘米。"
    monkeypatch.setattr(OpenAICompatModelAPI,"chat",fake)
    previous = receipts.get()
    with Flask(__name__).app_context():
        response = ocr.recognize(photo(), vision=True)
        assert response.json == {"text":"矩形的长是12厘米。","engine":"deepseek-flash"}
        assert receipts.get() == previous


from test_live_classroom import edge  # noqa: F401,E402


@pytest.mark.parametrize("path", ["/api/teach", "/api/teach/stream"])
def test_native_vision_enters_only_teacher_and_reviewer(edge, monkeypatch, path):
    from services import live_classroom as live
    import json
    from collections import OrderedDict
    monkeypatch.setattr(live, "_history", OrderedDict())
    client, headers, model = edge
    images = []
    def inspect(req):
        payload = json.loads(req.data)
        content = payload["messages"][-1]["content"]
        assert content[1]["image_url"]["url"].startswith(ocr._PREFIX)
        images.append("课堂证据复核员" in payload["messages"][0]["content"])
        return model._send(req)
    from copy import copy
    visual = copy(model)
    visual._send = inspect
    monkeypatch.setattr(ocr, "_vision_model", lambda: visual)
    body = dict(concept="能否说明图中的条件？",subject="math",_profile={"remember":True})
    assert client.post(path,json={**body,"image":"https://invalid.example"},headers=headers).status_code == 400
    response = client.post(path,json={**body,**photo()},headers=headers)
    data = response.text
    done = response.json if path == "/api/teach" else json.loads(data.strip().split("data: ")[-1])
    assert done["status"] == "completed" and done.get("image_used")
    assert images == [False, True]
    assert "study_note" not in data and ocr._PREFIX not in data + str(live._history)
    assert ocr.current_image.get() is None
    client.post("/api/teach", json=body, headers=headers).get_data()
    assert images == [False, True]
