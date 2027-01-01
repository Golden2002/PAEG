"""PAEG 界面回归。只在隔离浏览器中使用本地静态文件和合成 SSE，不启动生产服务。"""
import json
import os
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


ROOT = Path(__file__).resolve().parents[2]
GUI = ROOT / "09_GUI前端"
APP = ROOT / "05_实现原型"
HOME = "http://localhost:42363/"


def frame(name, payload):
    return f"event: {name}\r\ndata: {json.dumps(payload, ensure_ascii=False)}\r\n\r\n"


@unittest.skipUnless(sync_playwright, "可选的界面回归需要 Python Playwright 与 Chromium")
class ReadingRoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        executable = os.environ.get('PAEG_CHROMIUM') or cls.playwright.chromium.executable_path
        if not Path(executable).is_file():
            cls.playwright.stop()
            raise unittest.SkipTest("请安装 Chromium 或设置 PAEG_CHROMIUM")
        cls.browser = cls.playwright.chromium.launch(executable_path=executable)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page(viewport=dict(width=1366, height=820))
        self.page.set_default_timeout(10000)
        self.errors, self.requests, self.turns = [], [], []
        self.preview = self.accounts = self.member = False
        self.stored = {"nickname":"观察员","self_description":"","questionnaire_answers":{}}
        self.uid = "u" + "5" * 32
        self.page.route("**/*", self.serve)
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.errors, [])

    def serve(self, route):
        parsed = urlsplit(route.request.url)
        if parsed.netloc != "localhost:42363":
            self.errors.append("意外请求到外站")
            return route.abort()
        uri = unquote(parsed.path)
        self.requests.append(uri)
        if uri == "/api/health":
            health = {"preview": self.preview, "status":"ok"}
            if self.accounts:
                health.update(accounts=True, learner_session=self.uid if self.member else f"web_{len(self.requests)}")
            return route.fulfill(json=health)
        if self.accounts and uri in ("/api/login", "/api/register"):
            self.member = True
            return route.fulfill(json={"user_id":self.uid,"nickname":self.stored["nickname"],"ok":True})
        if self.accounts and (uri == "/api/logout" or route.request.method == "DELETE"):
            if route.request.method == "DELETE":
                self.assertEqual(route.request.post_data_json, {"confirm":True})
                self.stored.clear()
            self.member = False
            return route.fulfill(json={"ok":True,"learner_session":"web_new"})
        if self.accounts and not self.preview and uri.startswith("/api/profile/web_"):
            return route.fulfill(json={})
        if self.accounts and uri.startswith("/api/profile/"):
            self.assertTrue(self.member)
            self.assertIn(self.uid, uri)
            if route.request.method == "GET":
                return route.fulfill(json=self.stored)
            payload = route.request.post_data_json
            if uri.endswith("questionnaire"):
                self.stored["questionnaire_answers"] = payload["answers"]
            else:
                self.stored.update(payload)
            return route.fulfill(json={"ok":True})
        if uri == "/api/quote":
            return route.fulfill(json={"text":"先观察，再解释。", "author":"课堂提示"})
        if uri == "/api/teach/stream":
            request = route.request.post_data_json
            self.turns.append(request)
            content = frame("presentation", {"content": "**观察叶片**　<em>解释</em>"})
            done = {"status": "completed", "subject_detected": "biology"}
            if request["concept"].startswith("我要备课"):
                raw = (APP / "services/material_editor.html").read_text(encoding="utf8")
                lesson = json.JSONDecoder().raw_decode(raw.split("const examples = ", 1)[1])[0][0]
                lesson["topic"] = "课堂草案导入测试"
                content = frame("lesson_plan", {"classroom":lesson})
            elif request["concept"] == "中断":
                done = {"status":"failed", "error":"检查点已失效"}
            elif request.get("interactive") and not request.get("checkpoint_id"):
                content += frame("checkpoint", {"question":"你如何判断？", "checkpoint_id":"cp1"})
                done.update(checkpoint_pending=True, checkpoint_id="cp1")
            return route.fulfill(content_type="text/event-stream", body=content+frame("done",done))
        if uri == "/api/lesson_prep/export":
            self.assertEqual(route.request.post_data_json["format"], "bundle")
            return route.fulfill(content_type="application/zip", body="test document")
        if uri.startswith("/api/"):
            return route.fulfill(json={})
        if uri.startswith("/studio/"):
            path = APP / "studio_web" / uri.removeprefix("/studio/")
        elif uri == "/materials/":
            path = APP / "services/material_editor.html"
        else:
            path = GUI / uri.lstrip("/")
        if path.is_dir():
            path = path / "index.html"
        if path.resolve().is_relative_to(ROOT) and path.is_file():
            return route.fulfill(path=path)
        return route.fulfill(status=404, body="not found")

    def load(self):
        self.page.goto(HOME)
        mode = "preview" if self.preview else "full"
        self.page.wait_for_selector("html[data-access=" + mode + "]")

    def send(self, text):
        self.page.fill("#question-input", text)
        self.page.click("#ask-btn")
        self.page.wait_for_selector("#ask-btn:not([data-generating])")

    def test_checkpoint_and_failure(self):
        self.load()
        p = self.page
        p.check("#interactive")
        self.send("晴天叶片进行细胞呼吸吗？")
        p.wait_for_selector(".checkpoint-hint")
        self.assertTrue(p.locator("#interactive").is_disabled())
        self.send("叶片一直需要能量")
        first, second = self.turns
        self.assertTrue(first["interactive"] and second["interactive"])
        self.assertEqual(second["concept"], "叶片一直需要能量")
        self.assertEqual(second["subject"], "biology")
        self.assertEqual(second["checkpoint_id"], "cp1")
        self.assertEqual(second["grade_level"], first["grade_level"])
        self.assertEqual(second["learner_id"], first["learner_id"])
        self.assertFalse(p.locator("#interactive").is_disabled())
        self.send("中断")
        self.assertIn("检查点已失效", p.inner_text("#chat-window"))

    def test_mobile_preview(self):
        p = self.page
        self.preview = True
        p.emulate_media(color_scheme="dark")
        p.set_viewport_size(dict(width=390, height=844))
        self.load()
        p.click("#theme-btn")
        self.assertEqual(p.locator("html").get_attribute("data-theme"), "light")
        for width, height in [(320,568),(390,844),(820,980),(1366,820)]:
            p.set_viewport_size(dict(width=width, height=height))
            self.assertTrue(p.evaluate("document.body.scrollWidth <= innerWidth"))
            self.assertTrue(p.evaluate("document.querySelector('#ask-btn').getBoundingClientRect().bottom <= innerHeight"))
            for selector in ["#windy-entry","#user-btn","#profile-entry","#enter-studio"]:
                self.assertTrue(p.locator(selector).is_visible())
                bounds = p.locator(selector).bounding_box()
                self.assertLessEqual(bounds["x"] + bounds["width"], width)
            self.assertTrue(p.locator(".rr-public").is_visible() or p.locator(".rr-topics").is_visible())
        p.set_viewport_size(dict(width=390, height=844))
        self.assertEqual(p.locator("#windy-entry").get_attribute("href"), "https://www.windy.com/")
        self.assertEqual(p.locator("#windy-entry").get_attribute("target"), "_blank")
        p.click("#user-btn")
        self.assertIn("未连接",p.inner_text("#account-notice"))
        self.assertTrue(p.locator("#account-live").is_visible())
        self.assertEqual(p.locator("#account-live").get_attribute("href"), "https://paeg-teaching-lab.pages.dev/")
        self.assertFalse(p.locator("#auth-password").is_visible())
        p.click("#auth-close")
        p.click("#profile-menu")
        self.assertEqual(p.locator(".topic-index button").count(), 6)
        p.locator(".topic-index button").nth(2).click()
        p.click("#rr-start")
        self.assertTrue(p.input_value("#question-input").startswith("渗透作用"))
        self.assertFalse(self.turns)
        p.click("#ask-btn")
        p.wait_for_selector(".msg.paeg")
        for selector in ["#act-reexplain","#interactive","#voice-btn","#rr-make"]:
            self.assertFalse(p.locator(selector).is_visible())
        self.assertFalse(p.evaluate("localStorage.getItem('paeg-user')"))
        self.assertTrue(set(uri for uri in self.requests if uri.startswith("/api/"))
                        <= {"/api/health","/api/quote","/api/subject-tree","/api/teach/stream"})

    def test_full_service_account_and_modes(self):
        self.accounts = True
        self.load()
        p = self.page
        p.wait_for_selector("html[data-account=full]")
        p.click("#user-btn")
        self.assertEqual(p.locator("#auth-identifier").get_attribute("placeholder"),"邮箱或手机号")
        p.click("#tab-register")
        p.fill("#auth-identifier","demo@example.com")
        p.fill("#auth-password","fixture-only-1234")
        p.click("#auth-submit")
        p.wait_for_selector("#questionnaire-modal.open")
        p.check('input[name="grade_level"][value="高中"]')
        p.click("#questionnaire-save")
        p.wait_for_selector("#questionnaire-modal", state="hidden")
        p.click("#profile-entry")
        p.fill("#desc-textarea", "例题偏好")
        p.click("#desc-save")
        p.wait_for_function("document.querySelector('#profile-status').textContent==='画像已保存'")
        self.assertEqual(self.stored["self_description"],"例题偏好")
        self.assertEqual(p.locator('a[href="/weather.html"]').count(), 1)
        self.assertEqual(p.locator('.mode-btn:visible').count(), 6)
        p.click("#user-btn")
        p.wait_for_function("document.querySelector('#user-btn').textContent.includes('注册')")
        self.assertFalse(p.input_value("#desc-textarea"))

    def test_online_account_and_profile(self):
        self.preview = self.accounts = True
        p = self.page
        p.set_viewport_size(dict(width=390,height=844))
        self.load()
        p.fill("#question-input","临时草稿")
        p.evaluate("checkHealth()")
        self.assertEqual(p.input_value("#question-input"), "临时草稿")
        p.click("#profile-entry")
        p.click("#profile-login")
        p.click("#tab-register")
        p.fill("#auth-identifier","课堂观察测试")
        p.fill("#auth-password","example-only-123")
        p.click("#auth-submit")
        p.wait_for_selector("#questionnaire-modal.open")
        p.check('input[name="grade_level"][value="高中"]')
        p.click("#questionnaire-save")
        p.wait_for_selector("#questionnaire-modal",state="hidden")
        self.assertEqual(self.stored["questionnaire_answers"], {"grade_level":"高中"})
        p.click("#profile-entry")
        p.fill("#desc-textarea","希望通过图形学习")
        p.click("#desc-save")
        p.wait_for_function("document.querySelector('#profile-status').textContent==='画像已保存'")
        p.click("#questionnaire-status-btn")
        self.assertTrue(p.is_checked('input[name="grade_level"][value="高中"]'))
        p.check('input[name="study_goal"][value="自我提升"]')
        p.click("#questionnaire-save")
        p.wait_for_selector("#questionnaire-modal",state="hidden")
        self.assertEqual(self.stored["questionnaire_answers"]["study_goal"], "自我提升")
        p.reload()
        p.wait_for_selector("html[data-account=member]")
        p.click("#profile-entry")
        self.assertEqual(p.input_value("#desc-textarea"), "希望通过图形学习")
        p.keyboard.press("Escape")
        p.click("#user-btn")
        p.wait_for_selector("html[data-account=guest]")
        for selector in ["#auth-password","#auth-identifier","#desc-textarea","#profile-nickname"]:
            self.assertEqual(p.input_value(selector), "")
        self.assertEqual(p.locator("#questionnaire-form input:checked").count(),0)
        self.assertEqual(p.text_content("#user-badge"), "")
        p.click("#user-btn")
        p.fill("#auth-identifier","课堂观察测试")
        p.fill("#auth-password","example-only-123")
        p.click("#auth-submit")
        p.wait_for_selector("html[data-account=member]")
        p.click("#profile-entry")
        p.click("#delete-account")
        p.click("#account-deletion [data-dismiss]")
        self.assertTrue(self.member)
        p.click("#delete-account")
        p.click("#confirm-delete")
        p.wait_for_selector("html[data-account=guest]")
        self.assertEqual(self.stored,{})

    def test_explicit_studio_transfer(self):
        self.load()
        p = self.page
        p.fill("#question-input", "可以编辑的草稿")
        p.click("#enter-studio")
        studio = p.frame_locator("#workbench iframe")
        studio.locator("#root > *").first.wait_for()
        p.click("#studio-transfer")
        self.assertEqual(p.input_value("[name=draft]"), "")
        p.fill("#rr-consent [name=topic]", "叶片的呼吸")
        p.click("#rr-use-input")
        p.click("#rr-consent button[type=submit]")
        p.wait_for_function("document.querySelector('#rr-status').innerText.includes('已送达')")
        self.assertEqual(studio.locator('input').evaluate_all("nodes=>nodes.some(n=>n.value==='叶片的呼吸')"), True)
        self.assertTrue(studio.locator("textarea").evaluate_all("ns=>ns.some(n=>n.value==='可以编辑的草稿')"))
        p.click("#return-from-studio")
        self.assertEqual(p.input_value("#question-input"), "可以编辑的草稿")
        self.assertFalse(self.turns)

    def test_lesson_plan_and_editor(self):
        self.load()
        p = self.page
        p.fill("#question-input", "高中生物，细胞呼吸，45 分钟")
        for key in ["ppt", "lesson"]:
            p.click("#rr-make")
            p.click("#cmd-trigger-" + key)
        self.assertEqual(p.input_value("#question-input"), "我要备课：高中生物，细胞呼吸，45 分钟")
        self.assertFalse(self.turns)
        p.click("#ask-btn")
        p.wait_for_selector(".rr-export")
        self.assertIn("待教师核对", p.inner_text(".rr-asset"))
        with p.expect_download() as dl:
            p.get_by_text("整套下载", exact=True).click()
        self.assertTrue(dl.value.suggested_filename.endswith(".zip"))
        p.get_by_text("修订草案", exact=True).click()
        editor = p.frame_locator("#workbench iframe")
        editor.get_by_label("课题", exact=True).wait_for()
        self.assertEqual(editor.get_by_label("课题", exact=True).input_value(), "课堂草案导入测试")
        self.assertIsNone(p.evaluate("sessionStorage.getItem('paeg.materials.transfer.v1')"))
        editor.locator("#back").click()
        p.wait_for_selector("#workbench", state="hidden")

    def test_text_and_keyboard(self):
        self.load()
        p = self.page
        p.fill("#question-input","<b>这是正文</b>")
        p.locator("#question-input").dispatch_event("keydown", {"key":"Enter", "isComposing":True})
        self.assertFalse(self.turns)
        p.press("#question-input", "Enter")
        p.wait_for_selector(".msg.paeg .md-content")
        self.assertEqual(p.locator(".msg.user b").count(), 0)
        self.assertIn("<b>这是正文</b>", p.inner_text(".msg.user"))
        self.assertEqual(p.locator(".msg.paeg .md-content strong").inner_text(), "观察叶片")


if __name__ == "__main__":
    unittest.main()
