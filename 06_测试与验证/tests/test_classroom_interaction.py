"""以真实的公网脚本配合本机合成回执，核对交互、数据边界与多轮导航。"""
import unittest
from urllib.parse import urlsplit

import test_reading_room as rr


@unittest.skipUnless(rr.sync_playwright, "请安装 Python Playwright")
class ClassroomInteraction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rr.ReadingRoomTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        rr.ReadingRoomTests.tearDownClass()

    def setUp(self):
        fixture = self.fixture = rr.ReadingRoomTests()
        serve = fixture.serve

        def route_local(route):
            uri = urlsplit(route.request.url).path
            if uri == "/":
                page = (rr.GUI / "index.html").read_text(encoding="utf8")
                return route.fulfill(content_type="text/html", body=page.replace(
                    "<head>", '<head><script src="/online.js"></script>', 1))
            if uri == "/online.js":
                return route.fulfill(path=rr.ROOT / "deploy/public_trial/online.js")
            if uri == "/api/health":
                return route.fulfill(json=dict(live=True, accounts=True, connected=True,
                    learner_session=fixture.uid if fixture.member else "web_guest"))
            if uri == "/api/study":
                return route.fulfill(json={"enabled": False, "notes": []})
            if uri == "/api/teach/stream":
                turn = route.request.post_data_json
                fixture.turns.append(turn)
                method = turn.get("learning_mode") == "method"
                done = dict(model="fixture", learning_intent="plan" if method else "language",
                    status="completed", profile_used=not method, memory_used=False,
                    language_control={} if method else dict(checked=True, revised=True, protected=True),
                    prompt_layers=["intent", "teaching_language"], inference_calls=3)
                content = "先写出学习目标。" if method else "Hier, je suis allé au marché."
                return route.fulfill(content_type="text/event-stream", body=rr.frame(
                    "presentation", {"content": content}) + rr.frame("done", done))
            return serve(route)

        fixture.serve = route_local
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.accounts = True
        self.page = fixture.page

    def load(self, member=True):
        self.fixture.member = member
        self.fixture.load()
        self.page.wait_for_selector('html[data-account="%s"]' % ('member' if member else 'guest'))
        return self.page

    def test_french_draft_signin_and_receipt(self):
        p = self.load(False)
        source = "Hier, j’ai allé au marché. Où est l’école ?"
        p.fill("#question-input", source)
        p.click("#rr-language")
        self.assertEqual(p.input_value("[name=sample]"), source)
        p.keyboard.press("Escape")
        self.assertEqual(p.input_value("#question-input"), source)
        p.click("#rr-language")
        p.fill("[name=level]", "A1")
        p.click("#rr-request [type=submit]")
        draft = p.input_value("#question-input")
        self.assertTrue(all(t in draft for t in ["A1", "法语", source]))
        self.assertFalse(self.fixture.turns)
        p.click("#ask-btn")
        p.fill("#auth-identifier", "student15")
        p.fill("#auth-password", "only-testing")
        p.click("#auth-submit")
        p.wait_for_selector("html[data-account=member]")
        self.assertEqual(p.input_value("#question-input"), draft)
        self.assertFalse(self.fixture.turns)
        p.click("#ask-btn")
        p.click(".study-sources summary")
        receipt = p.inner_text(".study-sources")
        self.assertTrue(all(s in receipt for s in ("语言练习", "已校阅并修订", "已保护", "没有保存摘要的回执")))
        self.assertNotIn("已保存本次摘要", receipt)
        self.assertEqual(self.fixture.turns[0]["concept"], draft)
        self.assertEqual(self.fixture.turns[0]["subject"], "general")
        self.assertEqual(p.inner_text(".md-content"), "Hier, je suis allé au marché.")
        self.assertFalse(p.locator('[title="朗读此回复"]').is_visible())
        p.click("#user-btn")
        p.wait_for_selector("html[data-account=guest]")
        self.assertEqual(p.locator("#rr-index li").count(), 0)
        self.assertNotIn(source, p.inner_text("body"))

    def test_keyboard_planning_and_fresh_session(self):
        p = self.load()
        p.focus('[data-mode="answer"].mode-btn')
        p.keyboard.press("ArrowRight")
        self.assertTrue(p.locator('[data-mode="method"].mode-btn').evaluate(
            "t => t === document.activeElement && t.getAttribute('aria-selected')==='true'"))
        p.click("#rr-plan")
        p.fill("[name=goal]", "复习函数")
        p.fill("[name=budget]", "每天 20 分钟")
        p.click("#rr-request [type=submit]")
        self.assertFalse(self.fixture.turns)
        p.keyboard.press("Enter")
        p.click(".study-sources summary")
        self.assertEqual(len(self.fixture.turns), 1)
        request = self.fixture.turns[0]
        self.assertEqual(request["learning_mode"], "method")
        self.assertIn("每天 20 分钟", request["concept"])
        self.assertNotIn("/api/method", self.fixture.requests)
        self.assertNotIn("已校阅", p.inner_text(".study-sources"))
        p.click("#rr-index button")
        self.assertTrue(p.locator(".msg.user").evaluate("el => el===document.activeElement"))
        p.once("dialog", lambda d: d.accept())
        p.click("#new-lesson")
        self.assertFalse(p.locator("#rr-index").is_visible())
        self.assertEqual(p.input_value("#subject-select"), "")
        self.fixture.send("怎么说早上好？")
        self.assertNotEqual(self.fixture.turns[1]["lesson"], request["lesson"])
        self.assertNotIn("learning_mode", self.fixture.turns[1])

    def test_teaching_transfer_scopes_one_response(self):
        p = self.load()
        self.fixture.send("第一轮学生问题")
        p.click('[data-mode="method"].mode-btn')
        self.fixture.send("第二轮学生提问")
        p.fill("#question-input", "尚未发送的个人文字")
        p.locator(".rr-prepare").first.click()
        self.assertEqual(p.input_value("#rr-consent [name=draft]"), "Hier, je suis allé au marché.")
        self.assertEqual(p.input_value("#rr-consent [name=topic]"), "")
        p.keyboard.press("Escape")
        self.assertFalse(p.locator("#workbench").is_visible())
        self.assertNotIn("/studio/", self.fixture.requests)
        p.locator(".rr-prepare").first.click()
        p.fill("#rr-consent [name=topic]", "法语练习")
        p.fill("#rr-consent [name=draft]", "练习复合过去时。")
        p.click("#rr-consent [type=submit]")
        p.wait_for_selector("#rr-status:text('已送达')")
        studio = p.frame_locator('#workbench iframe')
        self.assertTrue(studio.locator('textarea').evaluate_all(
            "ns=>ns.some(n=>n.value==='练习复合过去时。')"))
        p.click("#return-from-studio")
        self.assertEqual(p.input_value("#question-input"), "尚未发送的个人文字")
        self.assertEqual(len(self.fixture.turns), 2)

    def test_mobile_controls_and_sizing(self):
        p = self.load()
        for width,height in ((320,568),(390,844),(768,1024),(820,620),(1366,820)):
            p.set_viewport_size(dict(width=width,height=height))
            with self.subTest(width=width):
                self.assertTrue(p.evaluate("document.body.scrollWidth<=innerWidth"))
                for s in ("#rr-language","#rr-plan","#ask-btn","#new-lesson","#enter-studio",
                          "#user-btn","#windy-entry","#profile-entry"):
                    self.assertTrue(p.locator(s).is_visible(), s)
                    r = p.locator(s).bounding_box()
                    self.assertGreaterEqual(r["height"],32, s)
                    self.assertLessEqual(r["y"]+r["height"],height,s)
                    self.assertLessEqual(r["x"]+r["width"],width,s)


if __name__ == "__main__":
    unittest.main()
