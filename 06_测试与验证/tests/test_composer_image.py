"""Offline browser coverage. All pages, accounts, OCR and teaching replies are synthetic."""
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import unittest
from urllib.parse import unquote, urlsplit

try:
    from PIL import Image
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[2]
GUI = ROOT / "09_GUI前端"
HOME = "http://localhost:42394/"


def picture(kind="PNG", size=(340, 120), rotated=False):
    data = BytesIO()
    image = Image.new("RGB", size, "white")
    if rotated:
        metadata = image.getexif()
        metadata[274], metadata[270] = 6, "private-camera-message"
        image.save(data, kind, exif=metadata)
    else:
        image.save(data, kind)
    return dict(name="private-filename." + kind.lower(), mimeType="image/" + kind.lower(),
                buffer=data.getvalue())


@unittest.skipUnless(sync_playwright, "图片交互回归需要 Playwright、Chromium 和 Pillow")
class ComposerImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        executable = os.environ.get("PAEG_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            raise unittest.SkipTest("请安装 Chromium 或设置 PAEG_CHROMIUM")
        cls.browser = pw.chromium.launch(executable_path=executable)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 1150, "height": 800})
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(10000)
        self.errors, self.images, self.turns = [], [], []
        self.services = []
        self.local = self.teach_error = False
        self.capabilities = {"ocr": True, "diagram": True, "provider": "custom"}
        self.status, self.reply = 200, {"text": "2x = 6", "engine": "test"}
        self.page.route("**/*", self.route)
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.goto(HOME)
        self.page.wait_for_selector("#image-pick")
        self.question = self.page.locator("#question-input")
        self.send = self.page.locator("#ask-btn")
        self.editor = self.page.locator("#image-text")
        self.question.fill("我想自己解题。")

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def route(self, route):
        req = route.request
        url = urlsplit(req.url)
        path = unquote(url.path)
        if url.netloc != "localhost:42394" or path == "/api/upload":
            self.errors.append("请求意外离开模拟课堂或进入旧版上传流程")
            return route.abort()
        if path == "/":
            body = (GUI / "index.html").read_text(encoding="utf-8")
            meta = ('<head><meta name="paeg-trial" content="1"><meta name="paeg-accounts" content="1">'
                    '<script src="/online.js"></script>')
            return route.fulfill(content_type="text/html", body=body if self.local else body.replace("<head>", meta, 1))
        if path == "/online.js":
            return route.fulfill(path=ROOT / "deploy/public_trial/online.js")
        if path == "/api/health":
            return route.fulfill(json=dict(status="ok", accounts=True, live=True, connected=True,
                                           shelf_scope="image-login", learner_session="u" + "3" * 32, nickname="合成学生"))
        if path == "/api/image-capabilities":
            self.services.append(path)
            return route.fulfill(json=self.capabilities)
        if path in ("/api/ocr", "/api/diagram"):
            self.services.append(path)
            self.images.append((req.method, req.post_data_json))
            return route.fulfill(status=self.status, json=self.reply)
        if path == "/api/teach/stream":
            self.turns.append(req.post_data_json)
            if self.teach_error:
                return route.fulfill(status=503, json={"error": "教师暂时离线。"})
            data = ('event: presentation\ndata: {"content":"好。"}\n\n'
                    'event: done\ndata: {"status":"completed"}\n\n')
            return route.fulfill(content_type="text/event-stream", body=data)
        if path.startswith("/api/"):
            return route.fulfill(json={})
        file = (GUI / path.lstrip("/")).resolve()
        if file.is_relative_to(GUI) and file.is_file():
            return route.fulfill(path=file)
        return route.fulfill(status=404, body="")

    def choose(self, image=None, action="ocr"):
        with self.page.expect_file_chooser() as chooser:
            self.page.click("#image-pick")
        chooser.value.set_files(image or picture())
        self.page.wait_for_function("document.querySelector('#ask-btn').dataset.imageAction === 'ready'")

        if action:
            self.page.select_option("#image-action", action)

    def transfer(self, action):
        data = base64.b64encode(picture()["buffer"]).decode()
        self.question.evaluate("""(el, [action, data]) => {
          const bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0));
          const dt = new DataTransfer();
          dt.items.add(new File([bytes], 'scan.png', {type:'image/png'}));
          const evt = action === 'paste' ?
            new ClipboardEvent(action, {clipboardData:dt, bubbles:true, cancelable:true}) :
            new DragEvent(action, {dataTransfer:dt, bubbles:true, cancelable:true});
          el.dispatchEvent(evt);
        }""", [action, data])
        self.page.wait_for_selector("#image-zoom")

    def test_direct_is_one_turn_and_does_not_replay_image_from_history(self):
        self.assertTrue(self.page.is_visible("#image-policy"))
        for term in ("DeepSeek", "一次教学额度", "图片不会进入历史记录"):
            self.assertIn(term, self.page.inner_text("#image-policy"))
        self.choose(action=None)
        self.assertEqual(self.send.text_content(), "带图提问")
        self.assertIn("原图仅在本轮使用", self.page.inner_text("#image-consent"))
        self.assertFalse(self.services)
        with self.page.expect_response(HOME + "api/teach/stream"):
            self.question.press("Enter")
        self.page.wait_for_function("window.__e2eDone===1")
        self.assertEqual(len(self.turns), 1)
        self.assertTrue(self.turns[0]["image"].startswith("data:image/jpeg;base64,"))
        self.assertEqual(self.page.locator("#shelf-items li").count(), 0)
        self.assertEqual(self.turns[0]["concept"], "我想自己解题。")
        self.assertFalse(self.services)
        self.assertIsNone(self.page.locator("#image-thumb").get_attribute("src"))
        self.assertNotRegex(self.page.evaluate("""() => JSON.stringify([
          localStorage,sessionStorage,STATE,document.querySelector('#chat-window').innerHTML
        ])"""), r"data:image|blob:|private-filename")
        self.page.click("#history-older")
        self.assertEqual(self.question.input_value(), "我想自己解题。")
        with self.page.expect_response(HOME + "api/teach/stream"):
            self.send.click()
        self.assertEqual(len(self.turns), 2)
        self.assertNotIn("image", self.turns[1])

    def test_direct_attachment_cannot_follow_a_mode_change(self):
        self.choose(action=None)
        self.page.click("#rr-mode-affection")
        self.page.wait_for_selector("#image-review", state="hidden")
        self.assertIsNone(self.page.locator("#image-thumb").get_attribute("src"))
        self.assertFalse(self.page.is_visible("#image-pick"))
        self.page.click("#rr-mode-teach")
        self.page.wait_for_selector("#image-pick")
        self.assertFalse(self.turns)
        self.assertFalse(self.services)

    def test_direct_failure_retains_draft_but_drops_picture(self):
        self.teach_error = True
        self.choose(action=None)
        self.send.click()
        self.page.get_by_text("请重新选择图片后再发送", exact=False).wait_for()
        self.assertEqual(self.question.input_value(), "我想自己解题。")
        self.assertIsNone(self.page.locator("#image-thumb").get_attribute("src"))
        self.assertEqual(len(self.turns), 1)
        self.assertFalse(self.services)

    def test_direct_picture_without_description(self):
        self.question.fill("")
        self.transfer("paste")
        with self.page.expect_response(HOME + "api/teach/stream"):
            self.send.click()
        self.assertEqual(self.turns[0]["concept"], "请说明图中的问题。")
        self.assertIn("image", self.turns[0])
        self.assertFalse(self.services)

    def test_independent_installation_uses_capabilities_and_no_public_credits(self):
        self.local = True
        self.page.reload()
        self.page.wait_for_selector("#image-pick")
        self.assertEqual(self.services, ["/api/image-capabilities"])
        self.choose(action=None)
        self.assertEqual(self.page.locator("#image-action option").all_text_contents(), ["提取文字","图文转录"])
        self.page.select_option("#image-action", "diagram")
        self.assertIn("已配置的模型服务", self.page.inner_text("#image-consent"))
        self.assertNotRegex(self.page.inner_text("#image-review"), "DeepSeek|额度")
        self.send.click()
        self.editor.wait_for()
        self.assertEqual(self.services[-1], "/api/diagram")
        self.assertNotIn("额度", self.page.inner_text("#image-review"))
        self.assertFalse(self.turns)

    def test_independent_only_diagram_and_unavailable(self):
        self.local = True
        self.capabilities.update(ocr=False,provider="openai")
        self.page.reload()
        self.page.wait_for_selector("#image-pick")
        self.choose(action=None)
        self.assertEqual(self.send.text_content(), "图文转录")
        self.assertIn("OpenAI", self.page.inner_text("#image-consent"))
        self.assertFalse(self.page.is_visible("#image-action"))
        self.assertFalse(self.turns)
        self.capabilities.update(diagram=False)
        with self.page.expect_response(HOME + "api/image-capabilities"):
            self.page.reload()
        self.assertFalse(self.page.is_visible("#image-pick"))

    def test_orientation_review_then_only_text_in_teaching(self):
        self.choose(picture("JPEG", (2400, 1200), True))
        self.assertEqual(self.images, [])
        self.page.click("#image-zoom")
        self.assertTrue(self.page.is_visible("#image-view"))
        self.page.keyboard.press("Escape")
        self.question.press("Enter")
        self.editor.wait_for()
        self.assertEqual(self.turns, [])
        self.assertEqual(self.question.input_value(), "我想自己解题。")
        self.assertEqual(self.editor.input_value(), "2x = 6")
        method, body = self.images[0]
        self.assertEqual((len(self.images), method, set(body)), (1, "POST", {"image"}))
        self.assertEqual(self.services, ["/api/ocr"])
        prefix, encoded = body["image"].split(",", 1)
        self.assertEqual(prefix, "data:image/jpeg;base64")
        payload = base64.b64decode(encoded, validate=True)
        self.assertLessEqual(len(payload), 900 * 1024)
        with Image.open(BytesIO(payload)) as img:
            self.assertEqual(img.size, (900, 1800))
            self.assertFalse(img.getexif())
        self.editor.fill("3x = 6")
        with self.page.expect_response(HOME + "api/teach/stream"):
            self.send.click()
        self.assertEqual(len(self.turns), 1)
        self.assertEqual(self.turns[0]["concept"], "【图片文字】\n3x = 6\n\n【我的问题】\n我想自己解题。")
        self.assertNotRegex(json.dumps(self.turns), r"data:image|base64|private-filename|2x = 6")
        self.assertFalse(self.page.is_visible("#image-review"))

    def test_diagram_is_explicit_and_only_corrections_are_sent(self):
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.reply = {"text": "图中是一条直线。", "engine": "test"}
        self.choose()
        self.assertFalse(self.services)
        self.assertIn("不扣对话额度", self.page.inner_text("#image-consent"))
        self.page.select_option("#image-action", "diagram")
        self.assertIn("遮住个人信息", self.page.inner_text("#image-consent"))
        for phrase in ("DeepSeek", "1 次试用额度", "另计教学额度"):
            self.assertIn(phrase, self.page.inner_text("#image-consent"))
        box = self.page.locator("#image-action").bounding_box()
        self.assertLessEqual(box["x"] + box["width"], 320)
        self.page.select_option("#image-action", "diagram")
        self.send.click()
        self.editor.wait_for()
        self.assertEqual(self.services, ["/api/diagram"])
        self.assertEqual(set(self.images[0][1]), {"image"})
        self.assertEqual(self.editor.input_value(), "图中是一条直线。")
        self.assertFalse(self.turns)
        self.editor.fill("图中是一条线段。")
        with self.page.expect_response(HOME + "api/teach/stream"):
            self.send.click()
        self.assertEqual(self.turns[0]["concept"], "【图片图文】\n图中是一条线段。\n\n【我的问题】\n我想自己解题。")
        self.assertNotIn("data:image", json.dumps(self.turns))

    def test_diagram_failure_allows_manual_ocr_without_automatic_retries(self):
        self.status = 503
        self.choose()
        self.page.select_option("#image-action", "diagram")
        self.send.click()
        self.page.get_by_text("也可以改用", exact=False).wait_for()
        self.assertEqual(self.services, ["/api/diagram"])
        self.assertEqual(self.question.input_value(), "我想自己解题。")
        self.status = 200
        self.send.click()
        self.editor.wait_for()
        self.assertEqual(self.services, ["/api/diagram", "/api/ocr"])
        self.assertEqual(self.editor.input_value(), "2x = 6")
        self.assertFalse(self.turns)

    def test_paste_drop_remove_and_reset(self):
        self.transfer("paste")
        self.page.click("#image-remove")
        self.assertFalse(self.page.is_visible("#image-review"))
        self.assertEqual(self.question.input_value(), "我想自己解题。")
        self.transfer("drop")
        self.page.evaluate("document.dispatchEvent(new Event('paeg:reset-composer'))")
        self.assertFalse(self.page.is_visible("#image-review"))
        self.assertEqual(self.images, [])
        self.assertEqual(self.turns, [])
        self.page.evaluate("document.documentElement.dataset.account='guest'")
        self.page.wait_for_selector("#image-pick", state="hidden")

    def test_transparent_background_fast_reply_and_account_change(self):
        png = BytesIO()
        Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(png, "PNG")
        self.choose(dict(name="scan.png", mimeType="image/png", buffer=png.getvalue()))
        self.send.click()
        self.editor.wait_for()
        jpeg = base64.b64decode(self.images[0][1]["image"].split(",", 1)[1])
        with Image.open(BytesIO(jpeg)) as img:
            self.assertEqual(img.getpixel((12, 12)), (255, 255, 255))
        self.send.dispatch_event("click", {"detail": 2})
        self.assertFalse(self.turns)
        self.assertTrue(self.editor.is_visible())
        self.page.evaluate("document.documentElement.dataset.account='guest'")
        self.page.wait_for_selector("#image-review", state="hidden")
        self.assertEqual(self.editor.input_value(), "")
        self.assertIsNone(self.page.locator("#image-thumb").get_attribute("src"))
        self.assertFalse(self.turns)

    def test_cannot_resolve_from_an_earlier_lesson(self):
        self.choose()
        self.page.evaluate("""() => {
          const normal = window.fetch;
          window.fetch = (url, options) => {
            if (url !== '/api/ocr') return normal(url, options);
            window.signal = options.signal;
            return new Promise(resolve => {
              window.resolveOld = () => resolve(Response.json({text:'旧会话的图片'}));
            });
          };
          document.querySelector('#ask-btn').click();
          document.dispatchEvent(new Event('paeg:reset-composer'));
        }""")
        self.assertTrue(self.page.evaluate("window.signal.aborted"))
        self.choose()
        self.page.evaluate("async()=>{window.resolveOld(); await new Promise(r=>setTimeout(r,10));}")
        self.assertEqual(self.send.text_content(), "提取文字")
        self.assertEqual(self.editor.input_value(), "")
        self.assertFalse(self.turns)

    def test_no_text_error_and_retry_without_leaking_server_data(self):
        self.choose()
        self.reply = {"text": "  "}
        self.send.click()
        self.page.get_by_text("未识别出清晰的文字", exact=False).wait_for()
        self.status, self.reply = 503, {"error": "<img src=x onerror=alert(1)>"}
        self.send.click()
        self.page.get_by_text("识别服务暂时不可用", exact=False).wait_for()
        self.assertNotIn("onerror", self.page.inner_text("#image-status"))
        self.assertFalse(self.editor.is_visible())
        self.assertEqual(self.turns, [])
        self.assertEqual(self.question.input_value(), "我想自己解题。")
        self.page.click("#image-remove")
        self.assertEqual(self.send.text_content(), "发送")

    def test_reject_invalid_file_and_protect_long_review(self):
        self.page.set_input_files("#image-input", dict(name="invalid.png", mimeType="image/png",
                                                       buffer=b"<svg/>"))
        self.page.get_by_text("请选择 JPG", exact=False).wait_for()
        self.assertFalse(self.images)
        self.choose()
        self.reply = {"text": "图" * 4001}
        self.send.click()
        self.editor.wait_for()
        self.send.click()
        self.assertTrue(self.editor.is_visible())
        self.assertIn("4000", self.page.inner_text("#image-status"))
        self.assertEqual(len(self.editor.input_value()), 4001)
        self.assertEqual(self.question.input_value(), "我想自己解题。")
        self.assertFalse(self.turns)

    def test_late_result_and_double_click(self):
        self.choose()
        self.page.evaluate("""() => {
          const normal = window.fetch;
          window.ocrCalls = 0;
          window.fetch = (url, options) => {
            if (url !== '/api/ocr') return normal(url, options);
            window.ocrCalls++;
            return new Promise(resolve => {
              window.resolveOCR = () => resolve(Response.json({text:'过期结果'}));
            });
          };
          const ask = document.querySelector('#ask-btn');
          ask.click(); ask.click();
        }""")
        self.assertEqual(self.page.evaluate("window.ocrCalls"), 1)
        self.page.click("#image-remove")
        self.page.evaluate("async()=>{window.resolveOCR(); await new Promise(r=>setTimeout(r,10));}")
        self.assertFalse(self.page.is_visible("#image-review"))
        self.assertEqual(self.editor.input_value(), "")
        self.assertEqual(self.question.input_value(), "我想自己解题。")
        self.assertFalse(self.turns)

    def test_narrow_view_has_editable_review_and_send(self):
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.evaluate("window.ComposerHistory?.sent('之前的问题')")
        self.choose()
        self.send.click()
        self.editor.wait_for()
        self.assertFalse(self.page.is_visible("#image-pick"))
        for selector in ("#image-remove", "#image-text", "#image-zoom", "#ask-btn"):
            box = self.page.locator(selector).bounding_box()
            self.assertIsNotNone(box, selector)
            self.assertGreaterEqual(box["x"], 0)
            self.assertLessEqual(box["x"] + box["width"], 320, selector)
            self.assertLessEqual(box["y"] + box["height"], 640, selector)


if __name__ == "__main__":
    unittest.main()
