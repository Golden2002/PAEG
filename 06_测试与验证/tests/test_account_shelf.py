"""Use the live account UI against a deterministic disposable transport.
The real Worker, SQL and races are tested separately by test_history.cjs.
"""
import unittest
import test_classroom_interaction as classroom
import test_reading_room as rr


@unittest.skipUnless(rr.sync_playwright, "请安装 Python Playwright")
class AccountShelf(unittest.TestCase):
    setUpClass = rr.ReadingRoomTests.setUpClass
    tearDownClass = rr.ReadingRoomTests.tearDownClass
    setUp = classroom.ClassroomInteraction.setUp
    load = classroom.ClassroomInteraction.load

    def simulate(self):
        self.rows = {}
        self.enabled = True
        self.calls = 0
        self.reader = "school"
        self.page.add_init_script("window.PAEG_ACCOUNT_HISTORY=true")
        self.page.route("**/api/history", self.history)
        self.page.route("**/api/teach/stream", self.teach)

    def history(self, route):
        r = route.request.post_data_json
        self.assertEqual(r["learner_id"], self.fixture.uid)
        op = r["action"]
        output = {"ok":True, "epoch":"test", "enabled":self.enabled}
        if op == "list":
            match = r.get("query", "")
            output["rows"] = [{k:v for k,v in row.items() if k!="turns"}
                              for row in self.rows.values() if match in str(row)]
        elif op == "read":
            output["row"] = self.rows[r["id"]]
        elif op == "delete":
            self.rows.pop(r["id"])
        elif op == "edit":
            row = self.rows[r["id"]]
            row.update(name=r["name"],pinned=r["pinned"],archived=r["archived"],version=row["version"]+"a")
        elif op == "clear":
            self.rows.clear()
        elif op == "policy":
            self.enabled = r["enabled"]
        return route.fulfill(json=output)

    def teach(self,route):
        r = route.request.post_data_json
        self.calls += 1
        concept = r["concept"]
        lesson = r["lesson"]
        done = dict(status="completed",learning_intent="explain",model="fixture")
        if "history" in r:
            self.assertTrue(self.enabled)
            row = self.rows.setdefault(lesson,dict(id=lesson,name=concept,turns=[],version="",at=1,archived=False,pinned=False))
            self.assertEqual(row["version"],r["history"]["base"])
            row["turns"].append(dict(q=concept,a=getattr(self,"content","本次课堂的答复"),mode="teach",grade="high_school"))
            row.update(count=len(row["turns"]),version=str(self.calls),complete=True)
            done["history"] = dict(version=row["version"],complete=True)
        return route.fulfill(content_type="text/event-stream",body=rr.frame("presentation",dict(content=getattr(self,"content","本次课堂的答复")))+rr.frame("done",done))

    def ready(self):
        self.page.wait_for_selector("#lesson-shelf:not([aria-busy])",state="attached")

    def test_account_organize_restore_and_remote_edit(self):
        self.simulate()
        p=self.load()
        self.ready()
        self.fixture.send("怎样分辨主语和宾语？")
        p.wait_for_selector(".shelf-go")
        p.reload()
        self.ready()
        self.assertEqual(1,p.locator(".msg.paeg").count())
        self.assertEqual([],p.evaluate("async()=>await indexedDB.databases()"))
        p.click(".shelf-more")
        p.fill("#shelf-name","法语语法")
        p.check("#shelf-pin")
        p.click("#shelf-save")
        p.wait_for_selector(".shelf-section:text('置顶')")
        p.click(".shelf-more")
        p.check("#shelf-archive")
        p.click("#shelf-save")
        p.wait_for_selector('#shelf-archived[aria-pressed=true]')
        p.click("#new-lesson")
        p.click("#shelf-search")
        p.fill("#shelf-find","宾语")
        p.click(".shelf-go:has-text('法语语法')")
        p.wait_for_selector(".msg.user")
        self.fixture.send("这里为什么要变位？")
        self.assertEqual(1,len(self.rows))
        self.assertEqual(2,self.calls)
        row=next(iter(self.rows.values()))
        row.update(version="other",name="更新后的标题")
        p.fill("#question-input","保留草稿")
        p.click("#shelf-sync")
        p.wait_for_selector(".shelf-go:has-text('更新后的标题')")
        self.assertEqual("保留草稿",p.input_value("#question-input"))
        self.assertEqual(2,self.calls)
        self.rows.clear()
        p.click("#shelf-sync")
        p.wait_for_selector(".msg",state="detached")
        self.assertEqual("保留草稿",p.input_value("#question-input"))

    def test_account_switch_and_pause(self):
        self.simulate()
        p=self.load()
        self.ready()
        self.fixture.send("第一次提问")
        p.click("#shelf-settings")
        p.uncheck("#shelf-keep")
        p.once("dialog",lambda d:d.accept())
        p.click("#shelf-save")
        p.wait_for_selector("#shelf-editor",state="hidden")
        self.ready()
        self.fixture.send("临时提问")
        self.assertEqual(1,len(self.rows))
        self.assertNotIn("临时提问",str(self.rows))
        p.evaluate("ReadingRoom.setSession({accounts:true,learner_session:'web_guest'})")
        self.assertNotIn("第一次提问",p.inner_text("body"))
        p.reload()
        self.ready()
        p.set_viewport_size(dict(width=375,height=812))
        p.click("#profile-menu")
        p.click(".shelf-go")
        p.wait_for_selector(".msg.paeg")
        self.assertNotIn("临时提问",p.inner_text("body"))
        self.assertIn("第一次提问",p.inner_text("body"))
        self.assertFalse(p.is_visible("#rr-side"))

    def test_new_reply_keeps_pinned_lesson_first(self):
        self.simulate()
        p=self.load()
        self.ready()
        self.fixture.send("置顶的课堂")
        p.click(".shelf-more")
        p.check("#shelf-pin")
        p.click("#shelf-save")
        p.wait_for_selector(".shelf-section:has-text('置顶')")
        p.click("#new-lesson")
        self.fixture.send("新课堂")
        self.assertEqual(2,p.locator(".shelf-go").count())
        self.assertIn("置顶的课堂",p.locator(".shelf-go").first.inner_text())
        self.assertIn("新课堂",p.inner_text(".shelf-go[aria-current]"))
