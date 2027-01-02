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
                    shelf_scope="test-login" if fixture.member else None,
                    learner_session=fixture.uid if fixture.member else "web_guest"))
            if uri == "/api/study":
                return route.fulfill(json=getattr(self, "study", {"enabled": False, "notes": []}))
            if uri == "/api/teach/stream":
                turn = route.request.post_data_json
                fixture.turns.append(turn)
                intent = getattr(self, "intent", "language")
                method = intent in {"plan", "clarify"}
                done = dict(model="fixture", learning_intent=intent,
                    status="completed", profile_used=not method, memory_used=False,
                    language_control={} if method else dict(checked=True, revised=True, protected=True),
                    prompt_layers=["intent", "teaching_language"], inference_calls=3)
                done.update(getattr(self, "receipt", {}))
                content = "先写出学习目标。" if method else "Hier, je suis allé au marché."
                content = getattr(self, "content", content)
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

    def test_personalization_preserves_privacy_and_does_not_add_steps(self):
        self.study = {"enabled": True, "notes": [dict(id=12,subject="math",note="PRIVATE_MARKER",at=100)]}
        self.receipt = dict(memory_count=1, memory_used=True, scaffold="hint")
        self.intent = "explain"
        p = self.load()
        p.wait_for_function("document.querySelector('#rr-context').textContent.includes('本轮忽略历史')")
        self.assertNotIn("PRIVATE_MARKER", p.inner_text("body"))
        self.assertFalse(self.fixture.turns)
        p.fill("#question-input","上次那里我又算错了吗？")
        p.click("#ask-btn")
        p.click(".study-sources summary")
        text = p.inner_text(".study-sources")
        self.assertIn("只给一条提示", text)
        self.assertIn("提供 1 条学习摘要", text)
        self.assertNotIn("PRIVATE_MARKER", text)
        self.assertEqual(1,len(self.fixture.turns))

    def test_french_draft_signin_and_receipt(self):
        p = self.load(False)
        source = "Hier, j’ai allé au marché. Où est l’école ?"
        p.fill("#question-input", source)
        p.select_option("#subject-select", "french")
        self.assertEqual(p.locator("#rr-language,#rr-language-fields").count(), 0)
        self.assertIn("法语",p.get_attribute("#question-input", "placeholder"))
        draft = p.input_value("#question-input")
        self.assertEqual(draft, source)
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
        self.assertEqual(self.fixture.turns[0]["subject"], "french")
        self.assertEqual(p.inner_text(".md-content"), "Hier, je suis allé au marché.")
        self.assertFalse(p.locator('[title="朗读此回复"]').is_visible())
        p.click("#user-btn")
        p.wait_for_selector("html[data-account=guest]")
        self.assertEqual(p.locator("#rr-index li").count(), 0)
        self.assertNotIn(source, p.inner_text("body"))

    def test_language_is_an_ordinary_subject(self):
        p = self.load()
        p.wait_for_selector("#study-toggle:enabled")
        for key, label in (("german", "德语"), ("japanese", "日语"), ("english", "英语"), ("french", "法语")):
            p.select_option("#subject-select",key)
            self.assertEqual(p.inner_text("#rr-kicker"),label)
            self.assertEqual(p.input_value("#question-input"),"")
            self.assertFalse(p.locator("#rr-request").is_visible())
        p.select_option("#grade-select", "undergraduate")
        self.assertEqual(p.input_value("#subject-select"),"french")
        for i, text in enumerate(("Une baguette, s’il vous plaît.", "Et deux croissants !"),1):
            self.fixture.send(text)
            p.wait_for_selector(f":nth-match(.study-sources, {i})")
            self.assertEqual(self.fixture.turns[-1]["subject"], "french")
            self.assertEqual(self.fixture.turns[-1]["concept"], text)
        p.select_option("#grade-select","high_school")
        p.select_option("#subject-select","physics")
        self.fixture.send("为什么会出现暗纹？")
        self.assertEqual(self.fixture.turns[-1]["subject"], "physics")
        p.once("dialog", lambda dialog: dialog.accept())
        p.click("#new-lesson")
        self.assertEqual(p.input_value("#subject-select"), "")
        self.assertFalse(p.locator("#opening").evaluate("el=>el.hasAttribute('data-subject')"))

    def test_profile_actions_and_optional_intro(self):
        p = self.load()
        p.wait_for_selector("#study-toggle:enabled")
        for key in ("#desc-toggle", "#study-manage", "#questionnaire-status-btn"):
            self.assertTrue(p.locator(key + " svg[aria-hidden=true]").is_visible())
        self.assertEqual(p.inner_text("#profile-intro-label"), "让我更了解你")
        self.assertEqual(p.inner_text("#questionnaire-status-text"), "选填")
        p.get_by_role("button", name="编辑画像").click()
        self.assertEqual(p.get_attribute("#desc-toggle", "aria-expanded"), "true")
        self.assertTrue(p.locator("#desc-editor").is_visible())
        p.get_by_role("button", name="收起编辑").click()
        self.assertEqual(p.get_attribute("#desc-toggle", "aria-expanded"), "false")
        p.set_viewport_size(dict(width=320,height=568))
        p.get_by_role("button", name="展开学习侧栏").click()
        self.assertEqual(p.get_attribute("#profile-menu", "aria-expanded"), "true")
        self.assertTrue(p.locator("#rr-side > button svg[aria-hidden=true]").is_visible())
        p.get_by_role("button", name="管理摘要").click()
        p.click("#study-close")
        p.click("#questionnaire-status-btn")
        self.assertTrue(p.get_by_role("dialog", name="让我更了解你").is_visible())
        for answer in ("大学本科", "视觉型", "深入钻研"):
            p.check(f'#questionnaire-form input[value="{answer}"]')
        p.get_by_role("button", name="保存回答").click()
        p.wait_for_selector("#questionnaire-modal", state="hidden")
        p.click("#profile-menu")
        self.assertEqual(p.inner_text("#questionnaire-action"), "查看或修改")
        self.assertIn("深入钻研", p.inner_text("#questionnaire-status-text"))
        self.assertTrue(p.locator("#questionnaire-status-btn svg").is_visible())
        for width in (320, 390, 850, 851, 1246, 1366):
            p.set_viewport_size(dict(width=width, height=680))
            for key in ("#student-profile", "#questionnaire-status", "#questionnaire-status-text",
                        "#study-manage", "#desc-toggle"):
                self.assertTrue(p.locator(key).evaluate("el=>el.clientWidth>0 && el.scrollWidth<=el.clientWidth"),
                                (width, key))
        p.set_viewport_size(dict(width=390,height=680))
        p.click("#profile-entry")
        self.assertEqual(p.get_attribute("#desc-toggle", "aria-expanded"), "true")
        p.get_by_role("button", name="收起侧栏").click()
        p.wait_for_selector('#profile-menu[aria-expanded="false"]')

    def test_study_book(self):
        p = self.load()
        p.wait_for_selector("#study-toggle:enabled")
        state = {"enabled":False, "notes":[]}
        notes = [dict(subject="french",id=2,at=1700000123,note="复合过去时"),
                 dict(subject="physics",id=1,at=1700000100,note="明暗条纹")]
        def study(route):
            request = route.request
            if request.method != "GET":
                data = request.post_data_json
                self.assertEqual(data["learner_id"], self.fixture.uid)
                if request.method == "PUT":
                    state.update(enabled=data["enabled"], notes=notes.copy() if data["enabled"] else [])
                elif request.method == "PATCH":
                    row = next(x for x in state["notes"] if x["id"]==data["noteId"])
                    self.assertEqual((row["at"],row["note"]), (data["at"],data["before"]))
                    if data["after"] is None and data["confirm"]:
                        state["notes"].remove(row)
                    else:
                        row["note"] = data["after"]
                elif request.method == "DELETE" and data["confirm"]:
                    state["notes"]=[]
            route.fulfill(json=state)
        p.route("**/api/study",study)
        p.click("#study-toggle")
        p.wait_for_selector('#study-state:text("2 条")')
        p.click("#study-manage")
        self.assertTrue(p.is_checked("#study-consent"))
        p.fill("#study-find", "法语")
        self.assertEqual(p.locator("#study-list article").count(),1)
        p.click(".study-actions button:text('更正')")
        p.fill("#study-list textarea","过去分词与主语的配合")
        p.click(".study-actions button:text('保存')")
        p.wait_for_selector("#study-list p:text('过去分词')")
        p.once("dialog", lambda d:d.accept())
        p.click(".study-actions button:text('删除此条')")
        p.wait_for_selector("#study-list:text('没有找到')")
        p.fill("#study-find","")
        self.assertIn("明暗条纹", p.inner_text("#study-list"))
        p.once("dialog", lambda d:d.dismiss())
        p.click("#study-consent")
        self.assertTrue(p.is_checked("#study-consent"))
        p.once("dialog", lambda d:d.accept())
        p.click("#study-clear")
        p.wait_for_selector("#study-list:text('完成教学对话')")
        p.keyboard.press("Escape")
        self.assertTrue(p.is_checked("#study-toggle"))
        self.assertEqual(p.inner_text("#study-state"),"已开启 · 0 条")
        p.set_viewport_size(dict(width=320,height=568))
        p.click("#profile-menu")
        p.click("#study-manage")
        self.assertTrue(p.locator("#study-book").evaluate("x=>x.scrollWidth<=x.clientWidth"))
        p.once("dialog", lambda d:d.accept())
        p.click("#study-consent")
        p.wait_for_selector("#study-list:text('当前未开启')")
        p.click("#study-close")
        self.assertFalse(p.is_checked("#study-toggle"))

    def test_math_inside_punctuation_in_stream_and_history(self):
        self.content = (r"**暗纹条件**（$N$ 为偶数，$N = 2k$，$k = \pm1, \pm2, \dots$）：" + "\n\n"
                        r"$$a\sin\theta=k\lambda$$" + "\n\n"
                        r"**明纹条件**($N$ 为奇数，$N = 2k+1$，$k = \pm1, \pm2, \dots$)" + "\n\n"
                        r"\[a\sin\theta=(k+\tfrac12)\lambda\]" + "\n\n"
                        r"\(x_1 < x_2\)，`$abc$`，arrivé(e) (est-ce) [资料](https://example.org/a-b)")
        p = self.load()
        self.fixture.send("暗纹与明纹")
        p.wait_for_selector(".study-sources")
        p.evaluate("s=>{addMsg('paeg',s)}",self.content)
        for block in p.locator(".msg.paeg .md-content").all():
            self.assertEqual(block.locator(".katex-error").count(),0)
            self.assertEqual(block.locator(".katex").count(),9)
            self.assertEqual(block.locator("code").inner_text(),"$abc$")
            self.assertIn("arrivé(e) (est-ce)",block.inner_text())
            self.assertEqual(block.locator("a").get_attribute("href"),"https://example.org/a-b")
        self.assertEqual(p.locator(".msg.paeg .md-content").count(),2)
        self.assertEqual(p.evaluate("lessonMath('暗纹条件N$ 为偶数，$N=2k$')"), "暗纹条件$N$ 为偶数，$N=2k$")

    def test_live_registration_does_not_interrupt_a_question(self):
        p = self.load(False)
        text = "我只有周末能学，怎么开始？"
        p.fill("#question-input", text)
        p.click("#ask-btn")
        p.click("#tab-register")
        p.fill("#auth-identifier", "triallearner")
        p.fill("#auth-password", "only-testing")
        p.click("#auth-submit")
        p.wait_for_selector("html[data-account=member]")
        self.assertFalse(p.locator("#questionnaire-modal").is_visible())
        self.assertEqual(p.input_value("#question-input"), text)
        self.assertFalse(self.fixture.turns)
        p.click("#questionnaire-status-btn")
        p.wait_for_selector("#questionnaire-modal.open")
        p.click("#questionnaire-skip")
        self.assertEqual(p.input_value("#question-input"), text)
        self.assertFalse(self.fixture.turns)

    def test_free_planning_and_fresh_session(self):
        p = self.load()
        self.assertEqual(p.locator("#rr-request,#rr-plan,#rr-task-tools,#rr-mode-method").count(), 0)
        self.assertEqual(p.locator(".mode-btn:visible").all_text_contents(), ["课堂对话", "知识库", "倾诉"])
        self.assertFalse(self.fixture.turns)
        turns = [
            ("我想安排一下复习，但每天只有二十分钟。", "clarify"),
            ("高数，我想掌握导数。", "plan"),
            ("周四没空了，其他不变。", "plan"),
            ("为什么极值点的导数可能不存在？", "explain"),
        ]
        for i, (text, self.intent) in enumerate(turns, 1):
            p.fill("#question-input", text)
            p.keyboard.press("Enter")
            p.wait_for_selector(f":nth-match(.study-sources, {i})")
            p.wait_for_selector("#ask-btn:not([data-generating])")
            self.assertEqual(len(self.fixture.turns), i)
            request = self.fixture.turns[-1]
            self.assertEqual(request["concept"], text)
            self.assertEqual(request["mode"], "teach")
            self.assertNotIn("learning_mode", request)
            self.assertEqual(request["lesson"], self.fixture.turns[0]["lesson"])
            self.assertFalse(p.locator("#action-bar").is_visible())
            self.assertEqual(p.locator(".rr-quiz").count(), int(i == 4))
        self.assertNotIn("/api/method", self.fixture.requests)
        self.assertNotIn("/api/intent/infer", self.fixture.requests)
        p.locator("#rr-index button").first.click()
        self.assertTrue(p.locator(".msg.user").first.evaluate("el => el===document.activeElement"))
        p.once("dialog", lambda d: d.accept())
        p.click("#new-lesson")
        self.assertFalse(p.locator("#rr-index").is_visible())
        self.assertEqual(p.input_value("#subject-select"), "")
        self.fixture.send("怎么说早上好？")
        self.assertNotEqual(self.fixture.turns[-1]["lesson"], request["lesson"])

    def test_natural_conversation_and_teaching_share_the_live_session(self):
        p = self.load()
        self.intent = "explain"
        for width in (320, 390, 820, 941, 1366):
            p.set_viewport_size(dict(width=width,height=680))
            self.assertIn("爱弥儿", p.inner_text(".brand-name"))
            self.assertEqual(p.inner_text(".brand-name em"), "Émile Novis")
            self.assertTrue(p.locator(".brand-name em").is_visible())
            self.assertTrue(p.evaluate("document.body.scrollWidth<=innerWidth"))
        p.set_viewport_size(dict(width=320,height=640))
        for kind, question in [("introduction","你是谁？"),("capability","你能做什么？"),
                               ("conversation","今天听到一首很喜欢的歌。")]:
            if kind == "conversation":
                p.click("#tools-btn")
                p.click('[data-aux="chat"]')
            self.receipt = dict(conversation=kind,memory_saved=False,checkpoint_pending=True,
                                inference_calls=8)
            self.content = "我是爱弥儿。" if kind == "introduction" else "我们可以聊聊。"
            self.fixture.send(question)
            turn = self.fixture.turns[-1]
            self.assertEqual(turn["concept"], question)
            self.assertEqual(turn["lesson"], self.fixture.turns[0]["lesson"])
            self.assertEqual(turn["mode"], "chat" if kind == "conversation" else "teach")
            self.assertTrue(turn["attempt_token"])
            reply = p.locator(".msg.paeg").last
            self.assertTrue(reply.locator('[title="复制此回复"]').is_visible())
            self.assertIn("本轮对话未保存学习摘要", reply.locator(".conversation-note").inner_text())
            self.assertEqual(reply.locator(".msg-actions .conversation-note").count(), 0)
            self.assertFalse(p.evaluate("Boolean(STATE.checkpoint)"))
            self.assertEqual(reply.locator(".study-sources,.rr-prepare,.rr-quiz").count(), 0)
            self.assertNotIn("模型调用", reply.text_content())
            self.assertTrue(p.evaluate("document.body.scrollWidth<=innerWidth"))
        self.receipt = {}
        self.content = "导数描述函数的局部变化率。"
        self.fixture.send("那你能讲讲导数吗？")
        self.assertEqual(self.fixture.turns[-1]["mode"], "chat")
        self.assertEqual(p.locator(".study-sources").count(), 1)
        self.assertEqual(p.locator(".rr-prepare").count(), 1)
        self.assertEqual(p.locator(".rr-quiz").count(), 1)

    def test_conversation_never_hides_memory_or_failure_notices(self):
        p = self.load()
        self.receipt = dict(conversation="capability",memory_used=True,memory_count=2,
                            memory_saved=True,warnings=["history"])
        self.fixture.send("你能接着上次聊吗？")
        text = p.inner_text(".conversation-note[role=status]")
        self.assertIn("参考了 2 条学习摘要", text)
        self.assertIn("已保存本次摘要", text)
        self.assertIn("本轮对话记录未完成", text)
        self.receipt = dict(conversation="introduction", status="failed",error="未收到完整回答。")
        self.fixture.send("你叫什么名字？")
        self.assertIn("未收到完整回答", p.inner_text("#chat-window"))
        self.assertEqual(p.input_value("#question-input"), "你叫什么名字？")

    def test_optional_examples_and_specialized_tools(self):
        p = self.load()
        p.wait_for_selector("#opening[data-welcome]")
        p.fill("#question-input", "还未表达完整的想法")
        p.click("#rr-start")
        self.assertEqual(p.input_value("#question-input"), "还未表达完整的想法")
        self.assertTrue(p.locator("#rr-next").is_visible())
        p.focus("#rr-mode-teach")
        p.keyboard.press("ArrowRight")
        self.assertTrue(p.locator("#rr-mode-knowledge").evaluate("b=>b===document.activeElement"))
        for mode in ("answer","chat"):
            p.click("#tools-btn")
            p.click(f'[data-aux="{mode}"]')
            self.assertTrue(p.locator(f"#rr-mode-{mode}.active").is_visible())
            p.click("#rr-mode-teach")
            self.assertFalse(p.locator(f"#rr-mode-{mode}").is_visible())
        self.assertEqual(p.input_value("#question-input"), "还未表达完整的想法")
        self.assertFalse(self.fixture.turns)

    def test_teaching_transfer_scopes_one_response(self):
        p = self.load()
        self.fixture.send("第一轮学生问题")
        self.intent = "plan"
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

    def test_profile_heading_clears_sticky_close(self):
        p = self.load()
        p.set_viewport_size(dict(width=320, height=568))
        p.click("#profile-entry")
        p.wait_for_selector("#desc-textarea")
        header = p.locator("#student-profile > h3").bounding_box()
        close = p.locator("#rr-side > button").bounding_box()
        self.assertGreaterEqual(header["y"], close["y"] + close["height"])
        self.assertLess(header["y"] + header["height"], 568)

    def test_type_and_reading_width_across_themes(self):
        p = self.load()
        p.wait_for_function('document.querySelector(".rr-leaves")?.naturalWidth > 0')
        p.evaluate("document.fonts.ready")
        for face in ("NovisTitle", "NovisSignature"):
            self.assertTrue(p.evaluate(
                "family => [...document.fonts].some(f=>f.family===family && f.status==='loaded')", face))
        for width in (320, 390, 768, 850, 940, 1131, 1440):
            with self.subTest(width=width):
                p.set_viewport_size(dict(width=width, height=800))
                self.assertTrue(p.evaluate("""() => {
                    const q = document.querySelector('#rr-question');
                    return document.body.scrollWidth<=innerWidth && q.scrollWidth<=q.clientWidth+1 &&
                       [...document.querySelectorAll('.topbar,.chat-header,.input-bar,.main>.sidebar')]
                           .every(el=>['Top','Right','Bottom','Left'].every(
                               side=>parseFloat(getComputedStyle(el)['border'+side+'Width'])===0));
                }"""))
        self.content = "### 位移与路程\n\n原路返回时，位移为零。\n\n$$v=0$$"
        self.fixture.send("为什么平均速度是零？")
        p.wait_for_selector(".md-content .katex")
        for width in (320, 390, 1366):
            p.set_viewport_size(dict(width=width, height=800))
            for theme in ("dark", "light"):
                with self.subTest(width=width, theme=theme):
                    p.evaluate("t=>document.documentElement.dataset.theme=t", theme)
                    self.assertTrue(p.evaluate("""() => {
                        const md = document.querySelector('.msg.paeg .md-content');
                        const size = s => parseFloat(getComputedStyle(md.querySelector(s)).fontSize);
                        return size('h3')>size('p') && size('p')>=16 &&
                           md.scrollWidth<=md.clientWidth+1 && document.body.scrollWidth<=innerWidth;
                    }"""))

    def test_mobile_controls_and_sizing(self):
        p = self.load()
        for width,height in ((320,568),(390,844),(768,1024),(820,620),(1366,820)):
            p.set_viewport_size(dict(width=width,height=height))
            with self.subTest(width=width):
                self.assertTrue(p.evaluate("document.body.scrollWidth<=innerWidth"))
                for s in ("#subject-select","#grade-select","#ask-btn","#new-lesson","#enter-studio",
                          "#user-btn","#windy-entry","#profile-entry"):
                    self.assertTrue(p.locator(s).is_visible(), s)
                    r = p.locator(s).bounding_box()
                    self.assertGreaterEqual(r["height"],32, s)
                    self.assertLessEqual(r["y"]+r["height"],height,s)
                    self.assertLessEqual(r["x"]+r["width"],width,s)


if __name__ == "__main__":
    unittest.main()
