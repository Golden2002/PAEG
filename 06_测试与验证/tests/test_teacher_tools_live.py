"""Exercise the live bundle with synthetic teacher data and no model credentials."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit
import test_reading_room as rr


@unittest.skipUnless(rr.sync_playwright, "需要 Playwright")
class TeacherTools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rr.ReadingRoomTests.setUpClass()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)/"public"
        subprocess.run([sys.executable, "-B", "deploy/public_trial/build.py", str(cls.root), "--live"],
                       cwd=rr.ROOT, check=True)

    @classmethod
    def tearDownClass(cls):
        rr.ReadingRoomTests.tearDownClass()
        cls.tmp.cleanup()

    def setUp(self):
        self.page = rr.ReadingRoomTests.browser.new_page(viewport={"width":390,"height":830})
        self.page.set_default_timeout(6000)
        self.errors, self.posts = [], []
        self.page.on("pageerror",lambda e:self.errors.append(str(e)))
        self.page.on("dialog",lambda dialog:dialog.accept())
        self.page.route("**/*", self.serve)

    def tearDown(self):
        self.page.close()
        self.assertFalse(self.errors)

    def serve(self,route):
        path=urlsplit(route.request.url).path
        if path in ("/review/","/materials/"):
            return route.fulfill(path=self.root/path.strip("/")/"index.html")
        self.posts.append(route.request.post_data_json)
        if path=="/api/lesson_prep/generate":
            return route.fulfill(json={"classroom":self.offer,"model":"fixture"})
        return route.abort()

    def test_unsigned_review_is_local_and_independent(self):
        p=self.page
        p.goto(rr.HOME+"review/")
        self.assertEqual(p.locator("#nav button").count(),6)
        self.assertFalse(p.locator("#unlock").is_visible())
        self.assertFalse(p.locator("#full").is_visible())
        self.assertEqual(p.locator("#summary details").count(),3)
        q=p.locator("#summary details").first
        self.assertFalse(q.locator("p.blue").is_visible())
        self.assertTrue(q.locator("button").is_disabled())
        q.locator("select").select_option("2")
        q.locator("button").click()
        self.assertTrue(q.locator("p.blue").is_visible())
        q.locator("textarea").fill("请核对适用条件。")
        p.locator("#nav button").nth(1).click()
        p.locator("#nav button").first.click()
        with p.expect_download() as download:
            p.click("#download")
        record=json.loads(download.value.path().read_text())
        self.assertEqual(record["authorization"],"not_signed")
        self.assertEqual(record["item_checks"][0]["choice"],2)
        self.assertEqual(record["item_checks"][0]["comment"],"请核对适用条件。")
        self.assertFalse(self.posts)

    def test_accept_undo_and_stale_proposal(self):
        p=self.page
        p.goto(rr.HOME+"materials/")
        before=p.evaluate("d")
        self.offer={**before,"origin":"model"}
        self.offer["activities"][0]["title"]="比较两个观察条件"
        # Save a fresh copy of the unmodified draft.
        before=p.evaluate("d")
        p.click("#suggest")
        p.wait_for_selector("#candidate")
        self.assertEqual(set(self.posts[-1]),{"topic","subject","grade","duration_min"})
        self.assertEqual(p.evaluate("d"),before)
        p.get_by_text("采用并编辑",exact=True).click()
        self.assertEqual(p.evaluate("d.origin"),"model")
        p.click("#undo-suggestion")
        self.assertEqual(p.evaluate("d"),before)
        p.check("#send-goals")
        p.click("#suggest")
        p.wait_for_selector("#candidate")
        self.assertIn("objectives",self.posts[-1])
        p.locator("#meta input").first.fill("重新拟定的课题")
        p.get_by_text("采用并编辑",exact=True).click()
        self.assertIn("已经变化",p.locator("#model-state").inner_text())
        self.assertEqual(p.evaluate("d.topic"),"重新拟定的课题")
        self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth"))


if __name__=="__main__":
    unittest.main()
