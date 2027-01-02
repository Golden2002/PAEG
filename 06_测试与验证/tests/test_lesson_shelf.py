"""Browser persistence checks. Use disposable contexts and synthetic classroom events."""
import unittest
import test_classroom_interaction as classroom
import test_reading_room as rr


@unittest.skipUnless(rr.sync_playwright, "请安装 Python Playwright")
class LessonShelf(unittest.TestCase):
    setUp = classroom.ClassroomInteraction.setUp
    load = classroom.ClassroomInteraction.load
    setUpClass = rr.ReadingRoomTests.setUpClass
    tearDownClass = rr.ReadingRoomTests.tearDownClass

    def tearDown(self):
        self.page.wait_for_load_state("networkidle")

    def refresh(self):
        self.page.reload()
        self.page.wait_for_function("document.documentElement.dataset.account==='member' && !LessonShelf.loading")

    def test_reload_read_and_continue_same_lesson(self):
        p = self.load()
        question = "请解释 <img src=x onerror=alert(1)> 与公式的区别"
        self.content = r"设 $x=1$。<script>window.unsafe=true</script>"
        self.fixture.send(question)
        lesson = self.fixture.turns[-1]["lesson"]
        self.assertFalse(p.is_visible("#rr-index"))
        p.fill("#question-input", "不保存的草稿")
        self.refresh()
        self.assertEqual(p.locator(".msg.user").count(), 1)
        self.assertIn(question, p.inner_text(".msg.user"))
        self.assertTrue(p.is_visible(".msg.paeg .katex"))
        self.assertFalse(p.evaluate("!!window.unsafe"))
        self.assertFalse(p.input_value("#question-input"))
        self.assertEqual(len(self.fixture.turns), 1)
        p.press("#question-input", "ArrowUp")
        self.assertEqual(question, p.input_value("#question-input"))
        self.fixture.send("换一个例子。")
        self.assertEqual(lesson, self.fixture.turns[-1]["lesson"])
        self.refresh()
        self.assertEqual(2, p.locator("#rr-index li").count())
        self.assertEqual(2, p.locator(".msg.paeg").count())
        self.assertEqual(2, len(self.fixture.turns))

    def test_mobile_find_rename_switch_and_delete(self):
        p = self.load()
        self.content = "甲乙两种语言的词序不同"
        self.fixture.send("比较语序")
        first = self.fixture.turns[0]["lesson"]
        p.click("#new-lesson")
        self.refresh()
        self.assertFalse(p.locator(".msg.user").count())
        self.content = "惯性与质量"
        self.fixture.send("物理")
        self.assertNotEqual(first, self.fixture.turns[-1]["lesson"])
        p.set_viewport_size({"width": 360, "height": 780})
        p.click("#profile-menu")
        p.click("#shelf-search")
        p.fill("#shelf-find", "甲乙")
        self.assertEqual(p.locator(".shelf-go").count(), 1)
        p.click(".shelf-more")
        p.fill("#shelf-name", "中法语序")
        p.click("#shelf-save")
        p.click(".shelf-go")
        self.assertFalse(p.is_visible("#rr-side"))
        self.assertIn("甲乙", p.inner_text(".msg.paeg"))
        self.refresh()
        self.assertEqual(first, p.evaluate("LessonShelf.lesson"))
        p.click("#profile-menu")
        self.assertIn("中法语序", p.inner_text(".shelf-go[aria-current]"))
        p.click(".shelf-go[aria-current]+button")
        p.once("dialog", lambda d: d.accept())
        p.click("#shelf-delete")
        p.wait_for_selector("#shelf-editor", state="hidden")
        self.refresh()
        self.assertEqual(1, p.locator(".shelf-go").count())
        self.assertFalse(p.locator(".msg").count())
        self.assertEqual(2, len(self.fixture.turns))

    def test_rejected_and_resubmitted_without_duplicate(self):
        p = self.load()
        self.receipt = dict(status="failed", error="本轮回答未能通过证据复核，已停止发送。")
        self.content = "未核对的内容"
        q = "我想学习假设检验"
        for _ in range(2):
            self.fixture.send(q)
            self.assertEqual(1, p.locator(".msg.user").count())
            self.assertEqual(1, p.locator(".shelf-interrupted").count())
            self.assertNotIn(self.content, p.inner_text("#chat-window"))
        self.refresh()
        self.assertNotIn(self.content, p.inner_text("#chat-window"))
        p.click(".shelf-interrupted button")
        self.assertEqual(q, p.input_value("#question-input"))
        self.receipt = {}
        self.content = "原假设是待检验的命题。"
        self.fixture.send(q)
        self.refresh()
        self.assertEqual(1, p.locator(".msg.user").count())
        self.assertEqual(1, p.locator(".msg.paeg").count())
        self.assertFalse(p.locator(".shelf-interrupted").count())
        self.assertIn(self.content, p.inner_text(".msg.paeg"))
        self.assertEqual(len(self.fixture.turns), 3)

    def test_disable_and_clear(self):
        p = self.load()
        self.fixture.send("先前的问题")
        p.click("#shelf-settings")
        p.uncheck("#shelf-keep")
        p.once("dialog", lambda d: d.accept())
        p.click("#shelf-save")
        p.wait_for_selector("#shelf-editor", state="hidden")
        self.fixture.send("仅在本页显示")
        self.refresh()
        self.assertIn("仅在当前页面", p.inner_text("#shelf-notice"))
        self.assertFalse(p.locator(".msg").count())
        p.click("#shelf-settings")
        p.check("#shelf-keep")
        p.click("#shelf-save")
        p.wait_for_selector("#shelf-editor", state="hidden")
        self.fixture.send("新的问题")
        self.refresh()
        self.assertEqual(1, p.locator(".shelf-go").count())
        p.click("#shelf-settings")
        p.once("dialog", lambda d: d.accept())
        p.click("#shelf-delete")
        p.wait_for_selector("#shelf-editor", state="hidden")
        self.refresh()
        self.assertFalse(p.locator(".shelf-go").count())

    def test_storage_denied(self):
        self.page.add_init_script("Object.defineProperty(window,'indexedDB',{get(){throw Error()}})")
        p = self.load()
        self.fixture.send("可以继续上课吗？")
        self.assertIn("存储不可用", p.inner_text("#shelf-notice"))
        self.assertTrue(p.is_visible(".msg.paeg"))
        self.refresh()
        self.assertFalse(p.locator(".msg").count())

    def test_tab_and_logout(self):
        context = self.fixture.browser.new_context()
        self.addCleanup(context.close)
        context.route("**/*", self.fixture.serve)
        self.fixture.member = True
        p = context.new_page()
        p.set_default_timeout(9000)
        p.goto(rr.HOME)
        p.wait_for_selector("#lesson-shelf")
        p.fill("#question-input", "甲的课堂")
        p.click("#ask-btn")
        p.wait_for_selector("#ask-btn:not([data-generating])")
        tab = p.context.new_page()
        tab.set_default_timeout(9000)
        tab.goto(rr.HOME)
        tab.wait_for_selector(".shelf-go")
        self.assertFalse(tab.locator(".msg").count())
        tab.click(".shelf-go")
        self.assertIn("甲的课堂", tab.inner_text(".msg.user"))
        p.fill("#question-input", "补充一句")
        p.click("#ask-btn")
        tab.wait_for_selector(":nth-match(.msg.paeg, 2)")
        self.assertEqual(2, len(self.fixture.turns))
        p.evaluate("ReadingRoom.setSession({accounts:true,learner_session:'web_guest'})")
        tab.wait_for_selector("html[data-account=guest]")
        self.assertNotIn("甲的课堂", tab.inner_text("body"))
        tab.wait_for_load_state("networkidle")
        tab.close()
        p.reload()
        p.wait_for_function("document.documentElement.dataset.account==='member' && !LessonShelf.loading")
        self.assertFalse(p.locator(".shelf-go").count())
        p.wait_for_load_state("networkidle")

    def test_subject_and_chat_are_restored(self):
        p = self.load()
        p.select_option("#subject-select", "french")
        self.fixture.send("这句话的时态对吗？")
        self.refresh()
        self.assertEqual("french", p.input_value("#subject-select"))
        p.click("#tools-btn")
        p.click('[data-aux="chat"]')
        self.fixture.send("你最喜欢哪首诗？")
        self.refresh()
        self.assertEqual("chat", p.get_attribute("html", "data-mode"))
        self.assertEqual(2, p.locator(".msg.paeg").count())

    def test_refresh_during_request_never_resends(self):
        p = self.load()
        held = []
        p.route("**/api/teach/stream", lambda route: held.append(route))
        with p.expect_request("**/api/teach/stream"):
            p.fill("#question-input", "还没有回答的问题")
            p.click("#ask-btn")
        self.refresh()
        self.assertEqual(1, len(held))
        held[0].abort("aborted")
        self.assertIn("还没有回答的问题", p.inner_text(".msg.user"))
        self.assertTrue(p.is_visible(".shelf-interrupted"))
        self.assertFalse(p.locator(".msg.paeg").count())

    def test_explicit_exclusion_and_new_login_scope(self):
        p = self.load()
        p.evaluate("window.PAEG_NO_STORAGE = /不要保存/")
        self.fixture.send("不要保存这一问")
        self.assertFalse(p.locator(".shelf-go").count())
        self.fixture.send("普通提问")
        self.refresh()
        self.assertEqual(1, p.locator(".msg.user").count())
        self.assertNotIn("不要保存", p.inner_text("#chat-window"))
        p.evaluate("""ReadingRoom.setSession({accounts:true,learner_session:STATE.learnerId,
            shelf_scope:'new-session'})""")
        p.wait_for_function("!LessonShelf.loading")
        self.assertFalse(p.locator(".msg").count())
        self.assertFalse(p.locator(".shelf-go").count())

    def test_capacity_and_expiration(self):
        p = self.load()
        p.wait_for_function("!LessonShelf.loading")
        # Populate through the same API as a successful stream. Avoid 140 network round trips.
        p.evaluate("""async () => {
          const push = async text => {
            const journal = LessonShelf.begin(text, 'teach', false);
            await journal.complete('已完成', {}, document.createElement('div'), {});
          };
          for (let n = 0; n < 41; n++) {
            LessonShelf.create();
            await push('会话 ' + n);
          }
          for (let n = 1; n <= 100; n++) await push('追问 ' + n);
        }""")
        self.assertEqual(40, p.locator('.shelf-go').count())
        self.assertIn("100 轮", p.inner_text(".shelf-go[aria-current]"))
        self.assertIn("会话 40", p.inner_text(".shelf-go[aria-current]"))
        self.assertNotIn("会话 0", p.inner_text("#shelf-items"))
        p.evaluate("""async () => {
          const db = await new Promise(resolve=>{
            const r=indexedDB.open('paeg-classroom-v1');r.onsuccess=()=>resolve(r.result);
          });
          await new Promise(resolve=>{
            const tx=db.transaction('lessons','readwrite');
            const t=tx.objectStore('lessons');
            const r=t.get(['test-login',LessonShelf.lesson]);
            r.onsuccess=()=>t.put({...r.result,expires:Date.now()-100});
            tx.oncomplete=resolve;
          });
          db.close();
        }""")
        self.refresh()
        self.assertEqual(39, p.locator('.shelf-go').count())
        self.assertNotIn("会话 40", p.inner_text("#shelf-items"))
        self.assertFalse(p.locator(".msg").count())
