"""用合成回执检查课堂留白、主动小测和复盘信息边界，不访问公网。"""
import unittest

import test_classroom_interaction as live
import test_reading_room as rr


@unittest.skipUnless(rr.sync_playwright, "需安装 Playwright 和 Chromium")
class TurnDecisionUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        live.ClassroomInteraction.setUpClass()

    @classmethod
    def tearDownClass(cls):
        live.ClassroomInteraction.tearDownClass()

    def setUp(self):
        self.room = live.ClassroomInteraction()
        self.room.setUp()
        self.addCleanup(self.room.fixture.tearDown)
        self.page = self.room.load()

    def test_leave_space_without_disabling_voluntary_quiz(self):
        p = self.page
        turns = []
        def reply(route):
            turns.append(route.request.post_data_json)
            done = dict(model="fixture", status="completed", learning_intent="explain",
                        checkpoint_pending=True, grade_blocked=True, required_grade="high_school",
                        teaching_decision=self.decision, scaffold="hint")
            return route.fulfill(content_type="text/event-stream", body=(
                rr.frame("presentation", {"content":"你可以先想一想。"}) +
                rr.frame("checkpoint", {"question":"额外的检查题", "checkpoint_id":"stale"}) +
                rr.frame("done", done)))
        p.route("**/api/teach/stream", reply)
        cases = [
            ("assent", "probe", "none", "只问一个问题"),
            ("stuck", "bridge", "retry_with_example", "换一种方式解释"),
            ("reason", "release", "reduce_support", "你说明了自己的理由"),
            ("pause", "wait", "none", "暂停讲解"),
            ("unknown", "clarify", "none", "先确认"),
        ]
        for i, (signal, move, reflection, message) in enumerate(cases):
            if i == 2:
                p.set_viewport_size({"width":390, "height":844})
            self.decision = dict(signal=signal, move=move, previous="probe", reflection=reflection)
            self.room.fixture.send("请看我的思路")
            panel = p.locator(".study-sources").last
            panel.locator("summary").click()
            text = panel.inner_text()
            self.assertIn(message, text)
            self.assertIn("不能据此判断你是否已经掌握", text)
            self.assertNotIn("只给一条提示", text)
            self.assertNotIn(reflection, text)
            self.assertNotIn("额外的检查题", p.inner_text("#chat-window"))
            self.assertNotIn("更适合", p.inner_text("#chat-window"))
            self.assertFalse(p.is_disabled("#interactive"))
            self.assertNotIn("checkpoint_id", turns[-1])
            self.assertFalse(p.evaluate("document.documentElement.scrollWidth > innerWidth"))
        self.assertEqual(len(turns), len(cases))
        self.assertNotIn("/api/teach/quiz/next", self.room.fixture.requests)
        p.route("**/api/teach/quiz/next", lambda route: route.fulfill(
            json=dict(quiz_id="choice", options=["甲","乙"], stem="选一个。")))
        p.locator(".rr-quiz").last.click()
        p.wait_for_selector("#quiz-overlay")

    def test_only_fixed_copy_is_shown(self):
        for signal, move, message in [
            ("revision", "normal", "调整了原来的想法"),
            ("transfer", "release", "用于新情境"),
            ("attempt", "probe", "自己的尝试"),
            ("unknown", "normal", None),
            ("PRIVATE_MARKER", "normal", None),
            ("reason", "__proto__", None),
            ("constructor", "wait", None),
        ]:
            self.room.receipt = dict(teaching_decision=dict(signal=signal, move=move,
                previous="PRIVATE_MARKER", reflection="PRIVATE_MARKER", note="PRIVATE_MARKER"))
            self.room.fixture.send("请看看这一步。")
            panel = self.page.locator(".study-sources").last
            panel.locator("summary").click()
            text = panel.inner_text()
            self.assertNotIn("PRIVATE_MARKER", text)
            self.assertEqual(panel.locator("button").count(), 0)
            if message:
                self.assertIn(message, text)
            else:
                self.assertNotIn("不能据此判断", text)

    def test_rejection_refreshes_only_confirmed_student_record(self):
        p = self.page
        p.wait_for_function("document.querySelector('#study-state').textContent.includes('未开启')")
        self.room.study = {"enabled":True,"notes":[dict(id=9,subject="math",
            note="学生提交（答复未送达，待核实）：仅管理界面可见",at=1600000000000)]}
        def reply(route):
            done = dict(status="failed", rejection="format", memory_source="student_only",
                        memory_saved=True, error="已按你的设置保留本轮提交的学习资料。")
            route.fulfill(content_type="text/event-stream",body=rr.frame("done",done))
        p.route("**/api/teach/stream",reply)
        self.room.fixture.send("补充条件是两个角相等。")
        p.wait_for_function("document.querySelector('#study-state').textContent.includes('1 条')")
        self.assertIn("保留本轮",p.inner_text("#chat-window"))
        self.assertNotIn("仅管理界面可见",p.inner_text("body"))
        self.assertEqual(p.locator(".study-sources").count(),0)

    def test_provisional_judgment_uses_fixed_copy_only(self):
        for code, expected in [("reproduction","仅凭复述"), ("transfer_candidate","条件的变化"),
                               ("conflict","分别核对"), ("__proto__",None)]:
            self.room.receipt = dict(educator=dict(judgment=code,evidence="PRIVATE_MARKER"),
                                     teaching_decision=dict(signal="unknown",move="normal"))
            self.room.fixture.send("请核对这一步。")
            panel = self.page.locator(".study-sources").last
            panel.locator("summary").click()
            text = panel.inner_text()
            self.assertNotIn("PRIVATE_MARKER", text)
            self.assertNotIn(code, text)
            if expected:
                self.assertIn(expected,text)
