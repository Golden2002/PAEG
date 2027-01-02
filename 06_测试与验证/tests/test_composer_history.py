"""在隔离浏览器中回放线上课堂的输入流程，所有请求均由本地夹具响应。"""
import unittest

import test_classroom_interaction as classroom
import test_reading_room as rr


@unittest.skipUnless(rr.sync_playwright, "请安装 Python Playwright")
class ComposerHistory(unittest.TestCase):
    # Reuse the live-UI fixture without inheriting its test methods.
    setUp = classroom.ClassroomInteraction.setUp
    load = classroom.ClassroomInteraction.load
    setUpClass = rr.ReadingRoomTests.setUpClass
    tearDownClass = rr.ReadingRoomTests.tearDownClass
    box = "#question-input"

    def test_order_draft_cursor_cancel_edit_and_send(self):
        p = self.load()
        self.fixture.send("先画受力图")
        self.fixture.send("第二次提问")
        self.fixture.send("第二次提问")
        draft = "  还有一点\n没想明白  "
        p.fill(self.box, draft)
        p.locator(self.box).evaluate("el => el.setSelectionRange(3,3)")
        for key, text in [("ArrowUp", "第二次提问"), ("ArrowUp", "先画受力图"),
                          ("ArrowDown", "第二次提问"), ("ArrowDown", draft)]:
            p.keyboard.press(key)
            self.assertEqual(p.input_value(self.box), text)
        self.assertEqual(p.locator(self.box).evaluate("el => el.selectionStart"), 3)
        p.keyboard.press("ArrowUp")
        p.keyboard.insert_text("，暂时不改了")
        p.keyboard.press("Escape")
        self.assertEqual(p.input_value(self.box), draft)
        p.keyboard.press("ArrowUp")
        p.keyboard.insert_text("，我想改一下")
        p.keyboard.press("ArrowUp")
        self.assertEqual(p.input_value(self.box), "第二次提问")
        p.keyboard.press("ArrowDown")
        self.assertEqual(p.input_value(self.box), "第二次提问，我想改一下")
        self.assertEqual(len(self.fixture.turns), 3)
        p.keyboard.press("Enter")
        p.wait_for_selector("#ask-btn:not([data-generating])")
        self.assertEqual(self.fixture.turns[-1]["concept"], "第二次提问，我想改一下")
        self.assertEqual(len(self.fixture.turns), 4)
        self.assertEqual(p.input_value(self.box), "")

    def test_multiline_native_movement_selection_and_soft_wrap(self):
        p = self.load()
        self.fixture.send("第一条")
        sent = "第二条\n第二行\n第三行"
        self.fixture.send(sent)
        p.fill(self.box, "下一条")
        p.keyboard.press("ArrowUp")
        self.assertEqual(p.input_value(self.box), sent)
        self.assertGreater(p.locator(self.box).bounding_box()["height"], 50)
        p.keyboard.press("ArrowUp")
        p.keyboard.press("ArrowDown")
        self.assertEqual(p.input_value(self.box), sent)
        p.keyboard.press("ArrowDown")
        self.assertEqual(p.input_value(self.box), "下一条")
        p.set_viewport_size({"width": 390, "height": 844})
        wrapped = "请保留我在输入框里自行检查每一行的机会。" * 5
        p.fill(self.box, wrapped)
        p.keyboard.press("ArrowUp")
        self.assertEqual(p.input_value(self.box), wrapped)
        self.assertLess(p.locator(self.box).evaluate("el => el.selectionStart"), len(wrapped))
        p.locator(self.box).evaluate("el => el.setSelectionRange(2,2)")
        p.keyboard.press("ArrowUp")
        self.assertEqual(p.input_value(self.box), sent)
        p.keyboard.press("Escape")
        self.assertEqual(p.input_value(self.box), wrapped)
        p.locator(self.box).evaluate("el => el.setSelectionRange(0,4)")
        p.keyboard.press("ArrowUp")
        self.assertEqual(p.input_value(self.box), wrapped)
        p.keyboard.press("Shift+ArrowDown")
        self.assertEqual(p.input_value(self.box), wrapped)

    def test_ime_empty_input_repeat_and_line_break(self):
        p = self.load()
        p.fill(self.box, " \n  ")
        p.keyboard.press("Enter")
        self.assertTrue(p.locator("#history-nav").is_hidden())
        self.assertFalse(self.fixture.turns)
        self.fixture.send("先前的问题")
        p.fill(self.box, "候选文字")
        q = p.locator(self.box)
        q.dispatch_event("compositionstart")
        for key in ("ArrowUp", "ArrowDown", "Enter"):
            q.dispatch_event("keydown", {"key": key})
        q.dispatch_event("compositionend")
        for key in ("ArrowUp", "Enter"):
            for guard in ({"isComposing": True}, {"keyCode": 229}):
                q.dispatch_event("keydown", {"key": key, **guard})
        q.dispatch_event("keydown", {"key":"Enter", "repeat":True})
        self.assertEqual(p.input_value(self.box), "候选文字")
        p.keyboard.press("Shift+Enter")
        p.keyboard.insert_text("第二行")
        self.assertEqual(p.input_value(self.box), "候选文字\n第二行")
        self.assertEqual(len(self.fixture.turns), 1)
        p.keyboard.press("Enter")
        p.wait_for_selector("#ask-btn:not([data-generating])")
        self.assertEqual(self.fixture.turns[-1]["concept"], "候选文字\n第二行")
        self.assertEqual(len(self.fixture.turns), 2)

    def test_failure_recovers_only_an_untouched_draft(self):
        self.receipt = {"status":"failed", "error":"本轮未能完成"}
        p = self.load()
        original = "  条件一\n条件二  "
        self.fixture.send(original)
        self.assertEqual(p.input_value(self.box), original)
        self.assertIn("已恢复", p.inner_text("#history-status"))
        self.assertEqual(len(self.fixture.turns), 1)
        requests = []
        p.route("**/api/teach/stream", lambda route: requests.append(route))
        with p.expect_request("**/api/teach/stream"):
            p.keyboard.press("Enter")
        p.wait_for_selector("#ask-btn[data-generating]")
        p.fill(self.box, "我正在补充条件")
        p.keyboard.press("Enter")
        self.assertTrue(p.locator("#ask-btn[data-generating]").is_visible())
        self.assertIn("尚未完成", p.inner_text("#history-status"))
        self.assertEqual(len(requests), 1)
        requests[0].fulfill(status=503, json={"error":"请稍后重试。"})
        p.wait_for_selector("#ask-btn:not([data-generating])")
        self.assertNotIn("尚未完成", p.inner_text("#history-status"))
        self.assertEqual(p.input_value(self.box), "我正在补充条件")
        p.keyboard.press("ArrowUp")
        self.assertEqual(p.input_value(self.box), original)
        p.keyboard.press("Escape")
        self.assertEqual(p.input_value(self.box), "我正在补充条件")

    def test_stop_preserves_new_question_and_never_auto_sends(self):
        p = self.load()
        requests = []
        p.route("**/api/teach/stream", lambda route: requests.append(route))
        p.fill(self.box, "第一条")
        with p.expect_request("**/api/teach/stream"):
            p.keyboard.press("Enter")
        p.fill(self.box, "下一条")
        p.click("#ask-btn[data-generating]")
        p.wait_for_function("!window._genAbort")
        self.assertEqual(p.input_value(self.box), "下一条")
        self.assertEqual(len(requests), 1)
        requests[0].abort("aborted")

    def test_support_text_never_becomes_a_previous_question(self):
        p = self.load()
        self.fixture.send("此前的问题")
        p.click("#rr-mode-affection")
        self.assertTrue(p.locator("#history-nav").is_hidden())
        p.press(self.box, "ArrowUp")
        self.assertEqual(p.input_value(self.box), "")
        p.route("**/api/affection", lambda route: route.fulfill(
            json={"presentations": [{"content": "我在听。"}]}))
        self.fixture.send("不应归入课堂问题的倾诉")
        self.assertTrue(p.locator("#history-nav").is_hidden())
        p.click("#rr-mode-teach")
        p.press(self.box, "ArrowUp")
        self.assertEqual(p.input_value(self.box), "此前的问题")
        p.reload()
        p.wait_for_selector(".shelf-go")
        self.assertEqual(1, p.locator(".msg.user").count())
        self.assertNotIn("不应归入课堂问题的倾诉", p.inner_text("body"))

    def test_touch_controls_and_session_boundaries(self):
        p = self.load()
        secret = "本次课堂专用草稿"
        p.set_viewport_size({"width": 320, "height": 568})
        self.fixture.send(secret)
        p.fill(self.box, "手写草稿")
        for width in (320, 390, 768, 1366):
            p.set_viewport_size({"width":width, "height":568})
            for key in ("#history-older", "#history-newer", "#ask-btn", "#image-pick"):
                r = p.locator(key).bounding_box()
                self.assertGreaterEqual(r["height"], 38, key)
                self.assertLessEqual(r["x"] + r["width"], width, key)
                self.assertLessEqual(r["y"] + r["height"], 568, key)
            self.assertTrue(p.evaluate("document.body.scrollWidth <= innerWidth"))
        p.click("#history-older")
        self.assertEqual(p.input_value(self.box), secret)
        p.click("#history-newer")
        self.assertEqual(p.input_value(self.box), "手写草稿")
        self.assertNotIn(secret, p.evaluate("JSON.stringify([localStorage, sessionStorage])"))
        p.once("dialog", lambda d: d.dismiss())
        p.click("#new-lesson")
        self.assertEqual(p.input_value(self.box), "手写草稿")
        p.once("dialog", lambda d: d.accept())
        p.click("#new-lesson")
        p.press(self.box, "ArrowUp")
        self.assertEqual(p.input_value(self.box), "")
        self.assertTrue(p.locator("#history-nav").is_hidden())
        self.fixture.send(secret)
        p.fill(self.box, "账号专用内容")
        p.keyboard.press("ArrowUp")
        p.click("#user-btn")
        p.wait_for_selector("html[data-account=guest]")
        p.press(self.box, "ArrowUp")
        p.keyboard.press("Escape")
        p.keyboard.press("Control+z")
        self.assertEqual(p.input_value(self.box), "")
        self.assertTrue(p.locator("#history-nav").is_hidden())
        self.assertNotIn(secret, p.inner_text("body"))


if __name__ == "__main__":
    unittest.main()
