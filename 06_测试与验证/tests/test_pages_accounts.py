"""Pages 账户回归。默认跳过。仅对显式指定的测试站创建和删除随机化名账户。

运行本文件并提供 --url 与测试站根地址。PAEG_CHROMIUM 指定浏览器。
仅当 Chromium 无法访问测试站时可加 --forward-https，通过 requests 同源转发。
"""
import argparse
import os
from pathlib import Path
import re
import secrets
import sys
import unittest
from urllib.parse import urlsplit

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


ORIGIN = None
FORWARD = False
CHOICES = (("grade_level", "高中"), ("cognitive_style", "阅读型"),
           ("weak_subjects", "物理"), ("weak_subjects", "数学"))


def origin(value):
    parsed = urlsplit(value)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not parsed.hostname or parsed.scheme != "https" and not (local and parsed.scheme == "http")
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise argparse.ArgumentTypeError("请指定不含凭据和路径的 HTTPS 测试站根地址")
    return f"{parsed.scheme}://{parsed.netloc}"


@unittest.skipUnless(sync_playwright, "账户回归需要 Python Playwright 与 Chromium")
class PagesAccounts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ORIGIN:
            raise unittest.SkipTest("仅在显式提供 --url 时运行 Pages 账户回归")
        cls.public = {}
        if FORWARD:
            # Cache only public page assets in memory. Account pages and all API
            # calls, including reloads, always reach the specified site.
            from concurrent.futures import ThreadPoolExecutor
            cls.pool = ThreadPoolExecutor(max_workers=6)
            cls.addClassCleanup(cls.pool.shutdown)
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        executable = os.environ.get("PAEG_CHROMIUM") or cls.pw.chromium.executable_path
        if not Path(executable).is_file():
            raise unittest.SkipTest("请安装 Chromium 或设置 PAEG_CHROMIUM")
        cls.browser = cls.pw.chromium.launch(executable_path=executable)
        cls.addClassCleanup(cls.browser.close)

    def route(self, route):
        req = route.request
        url = urlsplit(req.url)
        if (f"{url.scheme}://{url.netloc}" != ORIGIN or url.path.startswith("/uploads/")
                or url.path.startswith("/api/") and "upload" in url.path):
            return route.abort()
        if req.method not in {"GET", "HEAD"}:
            allowed = {("POST", "/api/register"), ("POST", "/api/login"), ("POST", "/api/logout"), ("POST", "/api/history")}
            if self.uid:
                allowed.update({("PUT", self.profile), ("POST", self.profile + "/questionnaire"),
                                ("DELETE", self.profile)})
            if (req.method, url.path) not in allowed:
                return route.abort()
        if not FORWARD:
            return route.continue_()
        # Preserve the test browser's own session and Origin. Never follow a redirect
        # with credentials, print a request, save a cookie jar or disable TLS checks.
        import requests
        try:
            if req.method == "GET" and req.url in self.public:
                snapshot = self.public[req.url].result()
                if snapshot:
                    return route.fulfill(**snapshot)
            headers = {k: v for k, v in req.all_headers().items()
                       if k.lower() not in {"content-length", "accept-encoding", "connection", "host"}}
            with requests.request(req.method, req.url, headers=headers, data=req.post_data_buffer,
                                  allow_redirects=False, auth=lambda req: req, timeout=60) as r:
                safe = {k: v for k, v in r.headers.items() if k.lower() not in {
                    "content-encoding", "content-length", "transfer-encoding", "connection"}}
                if url.path == "/" and r.status_code == 200 and not self.public:
                    markup = r.content.decode("utf8", errors="replace")
                    head, _, body = markup.partition("<body")
                    paths = re.findall(r'(?:src|href)="(/?assets/[A-Za-z0-9_./-]+)"',
                                       head + body.partition("<script")[0])
                    for path in set(paths + (["online.js"] if "/online.js" in head else ["trial.js", "courses.json"])):
                        if ".." not in path:
                            target = ORIGIN + "/" + path.lstrip("/")
                            self.public[target] = self.pool.submit(self.static_asset, target)
                return route.fulfill(status=r.status_code, headers=safe, body=r.content)
        except Exception:
            return route.abort()

    @staticmethod
    def static_asset(url):
        import requests
        try:
            with requests.request("GET", url, headers={}, data=None, allow_redirects=False,
                                  auth=lambda req: req, timeout=45) as response:
                if response.status_code == 200 and "Set-Cookie" not in response.headers:
                    return dict(content_type=response.headers["Content-Type"], body=response.content)
        except Exception:
            return None

    @property
    def profile(self):
        return "/api/profile/" + self.uid

    def account(self, state):
        self.page.wait_for_selector(f'html[data-account="{state}"]', state="attached")

    def submit(self, selector, path, method="POST"):
        with self.page.expect_response(lambda r: r.url == ORIGIN + path
                                       and r.request.method == method) as response:
            self.page.click(selector)
        result = response.value
        if not result.ok:
            raise AssertionError("HTTP " + str(result.status))
        payload = result.json()
        self.assertIs(payload.get("ok"), True)
        return payload

    def enter(self, register=False):
        p = self.page
        p.click("#user-btn")
        p.wait_for_selector("#auth-modal")
        self.assertTrue(all(p.locator(s).is_visible() for s in ("#tab-login", "#tab-register")))
        p.click("#tab-register" if register else "#tab-login")
        p.fill("#auth-identifier", self.alias)
        p.fill("#auth-password", self.password)
        if register:
            p.fill("#auth-nickname", self.nickname)
        data = self.submit("#auth-submit", "/api/register" if register else "/api/login")
        uid = data.get("user_id")
        self.assertTrue(isinstance(uid, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", uid)))
        if register:
            self.uid = uid
        else:
            self.assertTrue(uid == self.uid)
        self.account("member")
        p.wait_for_selector("#auth-modal", state="hidden")

    def save(self):
        p = self.page
        self.phase = "主动打开并保存选填问卷"
        if p.evaluate("Boolean(window.PAEG_EDGE)"):
            self.assertFalse(p.locator("#questionnaire-modal").is_visible())
            p.click("#profile-entry")
            p.click("#questionnaire-status-btn")
        p.wait_for_selector("#questionnaire-modal")
        for field, choice in CHOICES:
            p.locator(f'#questionnaire-form label:has(input[name="{field}"][value="{choice}"])').click()
        self.submit("#questionnaire-save", self.profile + "/questionnaire")
        p.wait_for_selector("#questionnaire-modal", state="hidden")
        self.phase = "保存画像描述、昵称和学段"
        p.click("#profile-entry")
        p.fill("#desc-textarea", self.description)
        p.fill("#profile-nickname", self.revised)
        p.select_option("#profile-grade", "high_school")
        self.submit("#desc-save", self.profile, "PUT")
        p.locator("#profile-status").filter(has_text="已保存").wait_for()

    def verify_profile(self):
        p = self.page
        self.account("member")
        p.click("#profile-entry")
        p.wait_for_selector("#desc-textarea")
        p.wait_for_function("v => document.querySelector('#desc-textarea').value === v",
                            arg=self.description)
        self.assertTrue(p.input_value("#profile-nickname") == self.revised)
        self.assertEqual(p.input_value("#profile-grade"), "high_school")
        p.click("#questionnaire-status-btn")
        p.wait_for_selector("#questionnaire-modal")
        self.assertEqual(p.locator("#questionnaire-form input:checked").count(), len(CHOICES))
        for field, choice in CHOICES:
            self.assertTrue(p.is_checked(f'#questionnaire-form input[name="{field}"][value="{choice}"]'))
        p.click("#questionnaire-skip")
        if p.locator("#rr-side[open]").count():
            p.click("#rr-side [data-dismiss]")

    def guest(self):
        self.account("guest")
        p = self.page
        self.assertTrue(p.evaluate("""markers => {
          const blank = ids => ids.every(id => !document.getElementById(id).value);
          const stored = JSON.stringify([localStorage, sessionStorage]);
          return blank(['desc-textarea','auth-password','auth-identifier','profile-nickname'])
            && !document.querySelector('#questionnaire-form input:checked')
            && markers.every(s => !document.body.textContent.includes(s) && !stored.includes(s));
        }""", [self.description, self.revised, self.alias, self.uid]))
        self.assertIn(self.profile_status(), (401, 403, 404))

    def profile_status(self):
        return self.page.evaluate("""async path => (await fetch(path, {
          cache:'no-store', redirect:'error'})).status""", self.profile)

    def remove(self):
        if not self.uid:
            return
        # If a prior check failed while logged out, reauthenticate through the UI
        # with the newly generated alias only. Never take a deletion ID from the DOM.
        if self.profile_status() in (401, 403, 404):
            self.page.goto(ORIGIN + "/")
            self.account("guest")
            self.enter()
        removed = self.page.evaluate("""async path => {
          const r = await fetch(path, {method:'DELETE', redirect:'error',
            headers:{'Content-Type':'application/json'},body:JSON.stringify({confirm:true})});
          return r.ok && (await r.json()).ok === true;
        }""", self.profile)
        self.assertTrue(removed)
        self.assertIn(self.profile_status(), (401, 403, 404))
        self.uid = None

    def exercise(self, width, height, mobile):
        self.uid = None
        self.alias = "qa" + secrets.token_hex(8)
        self.password = "Aa7!" + secrets.token_urlsafe(20)
        self.nickname = "试用" + secrets.token_hex(3)
        self.revised = "测验" + secrets.token_hex(3)
        self.description = "比较两种解法并说明理由。" + secrets.token_hex(4)
        context = self.browser.new_context(viewport=dict(width=width, height=height),
                                           is_mobile=mobile, has_touch=mobile, service_workers="block")
        self.addCleanup(context.close)
        context.route("**/*", self.route)
        p = self.page = context.new_page()
        p.set_default_timeout(120000 if FORWARD else 30000)
        self.phase = "首页与天气入口"
        failure = ""
        try:
            p.goto(ORIGIN + "/")
            self.account("guest")
            self.assertTrue(p.evaluate("document.body.scrollWidth <= innerWidth"))
            for selector in ("#user-btn", "#profile-entry", "#windy-entry", "#enter-studio"):
                p.locator(selector).click(trial=True)
            windy = p.locator("#windy-entry")
            self.assertEqual(windy.get_attribute("href"), "https://www.windy.com/")
            self.assertEqual(windy.get_attribute("target"), "_blank")
            self.assertTrue({"noopener", "noreferrer"} <= set(windy.get_attribute("rel").split()))
            self.phase = "注册"
            self.enter(register=True)
            self.save()
            self.phase = "刷新后恢复画像和问卷"
            p.reload()
            self.verify_profile()
            self.phase = "退出后清空页面并阻止读取"
            self.submit("#user-btn", "/api/logout")
            self.guest()
            self.phase = "刷新后保持退出"
            p.reload()
            self.guest()
            self.phase = "重新登录后恢复画像和问卷"
            self.enter()
            self.verify_profile()
        except Exception as exc:
            # Playwright exceptions can include form values. Keep only a bounded label.
            failure = self.phase + "未通过（" + type(exc).__name__ + "）"
        finally:
            try:
                self.remove()
            except Exception:
                failure += " 未能确认临时账户删除与会话失效。"
            self.password = ""
        if failure:
            self.fail(failure)

    def test_desktop(self):
        self.exercise(1366, 820, False)

    def test_mobile(self):
        self.exercise(390, 844, True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--url", type=origin)
    parser.add_argument("--forward-https", action="store_true")
    options, rest = parser.parse_known_args()
    ORIGIN, FORWARD = options.url, options.forward_https
    if FORWARD and (not ORIGIN or not ORIGIN.startswith("https://")):
        parser.error("--forward-https 需要 HTTPS 测试站根地址")
    unittest.main(argv=[sys.argv[0], *rest])
