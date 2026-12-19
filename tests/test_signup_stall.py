"""Reproduction tests for the auto sign-up stall (Milestone M1).

Every test here pins one concrete blocking condition that used to make the
farmer hang forever at the signup step. They are deterministic: no browser, no
network, no real Gmail, no proxy. Run with:

    engine\\python\\python.exe -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
FARMER = ROOT / "engine" / "farmer"
WB = ROOT / "engine" / "wb"
for p in (str(FARMER), str(WB)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pyotp  # noqa: E402

from src import browser as browser_mod  # noqa: E402
from src import cookies as cookies_mod  # noqa: E402
from src import fastlogin as fastlogin_mod  # noqa: E402
from src import google_auth  # noqa: E402
from src import main as main_mod  # noqa: E402
from src import mailbuy as mailbuy_mod  # noqa: E402
from src import runner as runner_mod  # noqa: E402
from src import stealth as stealth_mod  # noqa: E402
from src import store as store_mod  # noqa: E402
from src.store import Account  # noqa: E402
from src.workbuddy import WorkBuddy  # noqa: E402

import wb_autorenew  # noqa: E402


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
class ShiftedClock:
    """`time.time()` stand-in that advances with real elapsed monotonic time."""

    def __init__(self, offset: float):
        self.offset = offset
        self._t0 = time.monotonic()

    def time(self) -> float:
        return self.offset + (time.monotonic() - self._t0)

    def jump(self, seconds: float) -> None:
        self.offset += seconds
        self._t0 = time.monotonic()


class NullLog:
    def info(self, *_a, **_k):
        pass

    def warning(self, *_a, **_k):
        pass

    def error(self, *_a, **_k):
        pass

    def exception(self, *_a, **_k):
        pass


class FakeLocator:
    def __init__(self, page, sel: str):
        self.page = page
        self.sel = sel

    # playwright surface used by dom.first_visible / click_any
    def _visible(self) -> bool:
        return self.page.selector_visible(self.sel)

    async def count(self) -> int:
        return 1 if self._visible() else 0

    async def is_visible(self) -> bool:
        return self._visible()

    async def scroll_into_view_if_needed(self, timeout: int | None = None) -> None:
        return None

    async def click(self, timeout: int | None = None, force: bool = False) -> None:
        if not self._visible():
            raise RuntimeError("not visible")
        self.page.on_click(self.sel)

    async def fill(self, value: str) -> None:
        self.page.fills.append((self.sel, value))

    async def type(self, value: str, delay: int = 0) -> None:
        self.page.on_type(self.sel, value)

    async def get_attribute(self, name: str) -> str:
        return ""


class FakeLocatorGroup:
    def __init__(self, page, sel: str):
        self.page = page
        self.sel = sel

    @property
    def first(self) -> FakeLocator:
        return FakeLocator(self.page, self.sel)


class FakeKeyboard:
    def __init__(self, page):
        self.page = page

    async def press(self, key: str) -> None:
        self.page.keys.append(key)


class FakePage:
    """Minimal Google sign-in page driven by a stage machine.

    stage "pwd"  -> only the password field is on screen, no email field. This
                    is the exact situation that used to stall: the old code
                    required `email_done` before it would touch the password.
    stage "totp" -> only the TOTP field is on screen.
    stage "totp_bad" -> TOTP field plus Google's "Wrong code" banner.
    """

    def __init__(self, start_url: str, accept_totp: bool, clock: ShiftedClock | None = None):
        self.url = start_url
        self.accept_totp = accept_totp
        self.clock = clock
        self.stage = "pwd" if "/challenge/pwd" in start_url else "totp"
        self.body = ""
        self.typed: list[tuple[str, str]] = []
        self.fills: list[tuple[str, str]] = []
        self.keys: list[str] = []
        self.password_typed = ""
        self.totp_codes: list[str] = []

    # ---- playwright surface ------------------------------------------------
    def locator(self, sel: str) -> FakeLocatorGroup:
        return FakeLocatorGroup(self, sel)

    @property
    def keyboard(self) -> FakeKeyboard:
        return FakeKeyboard(self)

    async def evaluate(self, _js: str) -> str:
        return self.body

    # ---- page state --------------------------------------------------------
    def selector_visible(self, sel: str) -> bool:
        low = sel.lower()
        is_totp = "totppin" in low or "one-time-code" in low
        is_pass = "passwd" in low or 'input[type="password"]' in low
        is_email = 'type="email"' in low or 'name="identifier"' in low or "identifierid" in low
        is_next = "next" in low or "verify" in low or "xác minh" in low or "tiếp theo" in low
        if is_email:
            return False  # never offered: this is the stall we reproduce
        if is_totp:
            return self.stage in ("totp", "totp_bad")
        if is_pass:
            return self.stage == "pwd"
        if is_next:
            return self.stage in ("pwd", "totp", "totp_bad")
        return False

    def on_click(self, sel: str) -> None:
        low = sel.lower()
        if "next" not in low and "verify" not in low and "xác minh" not in low and "tiếp theo" not in low:
            return
        if self.stage == "pwd":
            self.stage = "totp"
            self.url = "https://accounts.google.com/v3/signin/challenge/totp"
            self.body = ""
            return
        if self.stage in ("totp", "totp_bad"):
            if self.accept_totp:
                self.url = "https://workbuddy.ai/app"
                self.body = ""
            else:
                self.stage = "totp_bad"
                self.body = "Wrong code. Try again."
                if self.clock is not None:
                    self.clock.jump(31)  # next 30s TOTP window, no real wait

    def on_type(self, sel: str, value: str) -> None:
        self.typed.append((sel, value))
        low = sel.lower()
        if "passwd" in low or 'type="password"' in low:
            self.password_typed = value
        elif "totppin" in low or "one-time-code" in low:
            self.totp_codes.append(value)


def _run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# 1. google_auth: password step no longer gated on email_done
# --------------------------------------------------------------------------- #
class GoogleAuthStallTests(unittest.TestCase):
    def test_password_entered_when_google_skips_email_step(self):
        """Regression: entering straight at /challenge/pwd used to hang for 300s."""
        secret = pyotp.random_base32()
        page = FakePage("https://accounts.google.com/v3/signin/challenge/pwd", accept_totp=True)
        _run(google_auth.login(page, "user@gmail.com", "s3cret", secret, log=NullLog(), timeout_ms=8000))
        self.assertEqual(page.password_typed, "s3cret", "password step never ran")
        self.assertEqual(len(page.totp_codes), 1, "TOTP step never ran")
        self.assertEqual(page.totp_codes[0], pyotp.TOTP(secret).at(int(time.time())))

    def test_wrong_totp_fails_fast_with_permanent_error(self):
        """Two rejected codes must end the attempt, not spin until the 300s deadline."""
        secret = pyotp.random_base32()
        clock = ShiftedClock(time.time())
        original = google_auth.time
        google_auth.time = clock  # type: ignore[assignment]
        try:
            page = FakePage("https://accounts.google.com/v3/signin/challenge/totp",
                            accept_totp=False, clock=clock)
            started = time.monotonic()
            with self.assertRaises(google_auth.GoogleInvalidCreds) as ctx:
                _run(google_auth.login(page, "user@gmail.com", "s3cret", secret,
                                       log=NullLog(), timeout_ms=60000))
            elapsed = time.monotonic() - started
        finally:
            google_auth.time = original  # type: ignore[assignment]

        self.assertEqual(len(page.totp_codes), 2, "expected exactly two TOTP attempts")
        self.assertNotEqual(page.totp_codes[0], page.totp_codes[1],
                            "second attempt reused the same 30s window")
        self.assertIn("TOTP", str(ctx.exception))
        self.assertLess(elapsed, 20, f"fail-fast took {elapsed:.1f}s")

    def test_totp_waits_for_next_window_when_code_expires(self):
        """A code generated <3s before the boundary is replaced by the next window's code."""
        secret = pyotp.random_base32()
        window = int(time.time()) // 30
        # 2.5s before the window rolls over -> rem < 3 triggers the boundary wait.
        clock = ShiftedClock(window * 30 + 27.5)
        original = google_auth.time
        google_auth.time = clock  # type: ignore[assignment]
        try:
            page = FakePage("https://accounts.google.com/v3/signin/challenge/totp", accept_totp=True)
            _run(google_auth.login(page, "user@gmail.com", "s3cret", secret,
                                   log=NullLog(), timeout_ms=20000))
        finally:
            google_auth.time = original  # type: ignore[assignment]

        self.assertEqual(len(page.totp_codes), 1)
        old_window_code = pyotp.TOTP(secret).at(window * 30 + 28)
        new_window_code = pyotp.TOTP(secret).at(window * 30 + 31)
        if old_window_code != new_window_code:
            self.assertEqual(page.totp_codes[0], new_window_code,
                             "used a code from the expiring window")

    def test_invalid_creds_is_permanent_auth_failure(self):
        self.assertTrue(issubclass(google_auth.GoogleInvalidCreds, google_auth.GoogleAuthFailed))
        for marker in ("wrong code", "sai mã", "invalid code"):
            self.assertIn(marker, google_auth.WRONG_TOTP_MARKERS)
        for marker in ("wrong password", "sai mật khẩu"):
            self.assertIn(marker, google_auth.WRONG_CRED_MARKERS)

    def test_chooser_badge_on_consent_page_does_not_loop(self):
        """Regression: a logged-in email pill on consent/oauth pages must not trigger chooser loop."""

        class _ConsentWithBadgePage(FakePage):
            def __init__(self):
                super().__init__("https://accounts.google.com/signin/oauth/v3/consent", accept_totp=True)
                self.stage = "consent"
                self.badge_clicks = 0
                self.consent_clicks = 0

            def selector_visible(self, sel: str) -> bool:
                if self.stage != "consent":
                    return False
                if "data-identifier" in sel or "data-email" in sel or "data-authuser" in sel:
                    return True
                if 'button:has-text("Continue")' in sel:
                    return True
                return False

            def on_click(self, sel: str) -> None:
                if "data-identifier" in sel or "data-email" in sel or "data-authuser" in sel:
                    self.badge_clicks += 1
                    return
                if 'button:has-text("Continue")' in sel:
                    self.consent_clicks += 1
                    self.stage = "done"
                    self.url = "https://workbuddy.ai/app"

        page = _ConsentWithBadgePage()
        _run(google_auth.login(page, "user@gmail.com", "s3cret", log=NullLog(), timeout_ms=15000))
        self.assertEqual(page.badge_clicks, 0, "should not click email badge on consent URL")
        self.assertEqual(page.consent_clicks, 1, "consent Continue was never clicked")

    def test_stuck_chooser_tile_is_bounded_and_falls_through(self):
        """Even on accountchooser URL, repeated clicks on a stuck tile must be bounded."""

        class _StuckChooserPage(FakePage):
            def __init__(self):
                super().__init__("https://accounts.google.com/v3/signin/accountchooser", accept_totp=True)
                self.stage = "chooser"
                self.tile_clicks = 0

            def selector_visible(self, sel: str) -> bool:
                if self.stage != "chooser":
                    return False
                if 'div[role="link"][data-identifier="user@gmail.com"]' == sel:
                    return True
                if 'input[type="password"]' == sel:
                    return True
                if 'button:has-text("Next")' == sel:
                    return True
                return False

            def on_click(self, sel: str) -> None:
                if "data-identifier" in sel:
                    self.tile_clicks += 1
                    return
                if 'button:has-text("Next")' == sel:
                    self.stage = "done"
                    self.url = "https://workbuddy.ai/app"

        page = _StuckChooserPage()
        _run(google_auth.login(page, "user@gmail.com", "s3cret", log=NullLog(), timeout_ms=20000))
        self.assertEqual(page.tile_clicks, 3)
        self.assertEqual(page.password_typed, "s3cret")


# --------------------------------------------------------------------------- #
# 2. runner: no retry on permanent credential errors, hard attempt cap
# --------------------------------------------------------------------------- #
class _Store:
    def __init__(self):
        self.rows = []

    def is_done(self, email):
        return False

    async def record(self, *args, **kwargs):
        self.rows.append((args, kwargs))


def _runner(tmpdir: str) -> runner_mod.Runner:
    cfg = {
        "_root": tmpdir,
        "run": {"max_attempts": 3, "output_dir": "out", "profiles_dir": "profiles"},
        "proxy": {"enabled": False},
    }
    return runner_mod.Runner(cfg, None, _Store(), NullLog())


class RunnerRetryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.runner = _runner(self._tmp.name)
        self._uni = runner_mod.random.uniform
        runner_mod.random.uniform = lambda a, b: 0  # no backoff sleeps
        self.acc = Account(email="user@gmail.com", password="s3cret")

    def tearDown(self):
        runner_mod.random.uniform = self._uni
        self._tmp.cleanup()

    def test_permanent_auth_error_is_not_retried(self):
        calls = []

        async def attempt(acc, ref, proxy):
            calls.append(1)
            return "FAIL_GOOGLE_AUTH", "permanent: Google từ chối mã TOTP sau 2 lần thử: wrong code", None

        self.runner._attempt = attempt  # type: ignore[assignment]
        out = _run(self.runner.run_one(self.acc, "https://workbuddy.ai/invite?code=X"))
        self.assertEqual(len(calls), 1, "permanent credential failure was retried")
        self.assertEqual(out["status"], "FAIL_GOOGLE_AUTH")

    def test_transient_error_still_retries(self):
        calls = []

        async def attempt(acc, ref, proxy):
            calls.append(1)
            return "FAIL_EXCEPTION", "ConnectionResetError: boom", None

        self.runner._attempt = attempt  # type: ignore[assignment]
        out = _run(self.runner.run_one(self.acc, "https://workbuddy.ai/invite?code=X"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(out["status"], "FAIL_EXCEPTION")

    def test_attempt_is_capped_by_wait_for(self):
        self.runner.cfg["run"]["attempt_timeout_s"] = 0.2
        calls = []

        async def attempt(acc, ref, proxy):
            calls.append(1)
            await asyncio.sleep(30)
            return "OK_ACTIVATED", "", None

        self.runner._attempt = attempt  # type: ignore[assignment]
        started = time.monotonic()
        out = _run(self.runner.run_one(self.acc, "https://workbuddy.ai/invite?code=X"))
        elapsed = time.monotonic() - started
        self.assertEqual(out["status"], "FAIL_TIMEOUT")
        self.assertLess(elapsed, 5, f"attempt cap did not fire ({elapsed:.1f}s)")
        self.assertEqual(len(calls), 3)


# --------------------------------------------------------------------------- #
# 3. wb_autorenew: subprocess timeout, pool quarantine
# --------------------------------------------------------------------------- #
class AutorenewStreamTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.farmer = pathlib.Path(self._tmp.name)
        (self.farmer / "data").mkdir(parents=True, exist_ok=True)
        self.cfg = {"farmer_dir": str(self.farmer)}

    def tearDown(self):
        self._tmp.cleanup()

    def test_silent_child_hits_timeout_instead_of_hanging(self):
        """The old reader loop blocked on `for line in proc.stdout:` forever."""
        started = time.monotonic()
        proc = wb_autorenew._run_stream(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            str(self.farmer), 2,
        )
        elapsed = time.monotonic() - started
        self.assertEqual(proc.returncode, 124, "timeout must not be masked as exit 0")
        self.assertIn("quá thời gian", proc.stdout)
        self.assertLess(elapsed, 15, f"_run_stream blocked for {elapsed:.1f}s")

    def test_child_output_is_forwarded_and_exit_code_kept(self):
        proc = wb_autorenew._run_stream(
            [sys.executable, "-c", "print('line-a'); print('line-b')"],
            str(self.farmer), 30,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("line-a", proc.stdout)
        self.assertIn("line-b", proc.stdout)

    def test_failure_status_is_extracted_from_tail(self):
        self.assertEqual(wb_autorenew.extract_failure_status("noise\nFAIL_NEED_PASSWORD x"),
                         "FAIL_NEED_PASSWORD")
        self.assertEqual(wb_autorenew.extract_failure_status("OK_ACTIVATED"), "")

    def test_ref_signup_passes_rotating_ref_link(self):
        import subprocess

        calls = []

        def fake_run(cmd, cwd, timeout):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "ref gắn OK\nOK_ACTIVATED\n", "")

        cfg = dict(self.cfg, farmer_python=sys.executable)
        link = "https://workbuddy.ai/invite?code=CODEAAAA"
        with mock.patch.object(wb_autorenew, "_run_stream", side_effect=fake_run):
            ok, tail = wb_autorenew.ref_signup(
                cfg, "user@gmail.com", "pw", "", "", "", link)
        self.assertTrue(ok)
        self.assertIn("ref gắn OK", tail)
        run_cmd = [c for c in calls if "run" in c][-1]
        self.assertIn("--ref", run_cmd)
        self.assertEqual(run_cmd[run_cmd.index("--ref") + 1], link)

    def test_failing_gmail_is_quarantined_out_of_the_pool(self):
        pool = self.farmer / "data" / "gmail_pool.txt"
        pool.write_text("bad@gmail.com|pw|SECRET\n"
                        "good@gmail.com|pw|SECRET\n", encoding="utf-8")
        ok = wb_autorenew.quarantine_pool_line(
            self.cfg, "bad@gmail.com", "FAIL_NEED_PASSWORD", "Google đòi mật khẩu")
        self.assertTrue(ok)
        remaining = pool.read_text(encoding="utf-8")
        self.assertNotIn("bad@gmail.com", remaining)
        self.assertIn("good@gmail.com", remaining)
        failed = (self.farmer / "data" / "gmail_pool_failed.txt").read_text(encoding="utf-8")
        self.assertIn("bad@gmail.com", failed)
        self.assertIn("FAIL_NEED_PASSWORD", failed)

    def test_consuming_the_last_pool_line_leaves_an_empty_file(self):
        pool = self.farmer / "data" / "gmail_pool.txt"
        pool.write_text("only@gmail.com|pw|SECRET\n", encoding="utf-8")
        wb_autorenew.consume_pool_line(self.cfg, "only@gmail.com")
        self.assertEqual(pool.read_text(encoding="utf-8").strip(), "")

    def test_fastlogin_url_pool_entry_is_picked_written_and_consumed(self):
        url = "https://api999api.com/fast-login/?uid=deadbeef"
        pool = self.farmer / "data" / "gmail_pool.txt"
        pool.write_text(url + "\n", encoding="utf-8")
        email, pw, totp, ck, link = wb_autorenew.next_account(self.cfg)
        self.assertTrue(store_mod.is_synthetic_email(email))
        self.assertEqual(pw, "")
        self.assertEqual(totp, "")
        self.assertEqual(ck, "")
        self.assertEqual(link, url)

        acc_file = self.farmer / "data" / "accounts_auto.txt"
        wb_autorenew.write_account_file(str(acc_file), email, pw, totp, link)
        loaded = store_mod.load_accounts(acc_file)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].email, email)
        self.assertEqual(loaded[0].login_url, url)

        wb_autorenew.consume_pool_line(self.cfg, email, link)
        self.assertEqual(pool.read_text(encoding="utf-8").strip(), "")

    def test_mailbuy_acc_link_pool_line_roundtrip(self):
        """api999api gmail_v3 (format=acc_link) -> email||||link, đọc lại đúng email + link."""
        url = "https://api999api.com/fast-login/?uid=abc"
        resp = {"success": True, "accounts": [
            {"acc": "user@gmail.com", "link": url, "formatted": f"user@gmail.com|{url}"},
        ]}
        rows = mailbuy_mod.parse_accounts(resp)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["email"], "user@gmail.com")
        self.assertEqual(rows[0]["link"], url)
        line = mailbuy_mod.pool_line(rows[0])
        self.assertEqual(line, f"user@gmail.com||||{url}")
        parsed = wb_autorenew._parse_pool_line(line)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0], "user@gmail.com")
        self.assertEqual(parsed[1], "")
        self.assertEqual(parsed[3], "")
        self.assertEqual(parsed[4], url)

    def test_mailbuy_link_only_writes_and_dedups_pool(self):
        """format=link (không có acc) -> ghi nguyên URL; gọi lần 2 không thêm trùng."""
        url = "https://api999api.com/fast-login/?uid=xyz466"
        resp = {"success": True, "quantity": 1, "cost_per_account": 700, "total_cost": 700,
                "remaining_balance": 9300, "linked_app": "workbuddy.ai", "linked_app_id": 466,
                "accounts": [{"link": url, "formatted": url}]}
        pool = self.farmer / "data" / "gmail_pool.txt"
        with mock.patch.object(mailbuy_mod, "app_info",
                               return_value={"id": 466, "name": "workbuddy.ai", "price": 700,
                                             "available": 100, "status": "active"}), \
             mock.patch.object(mailbuy_mod, "rent", return_value=resp):
            res1 = mailbuy_mod.buy_to_pool(pool, "466", 1, log=lambda *_: None)
            self.assertEqual(res1["added"], 1)
            self.assertEqual(res1["cost"], 700)
            res2 = mailbuy_mod.buy_to_pool(pool, "466", 1, log=lambda *_: None)
            self.assertEqual(res2["added"], 0)

        lines = [l for l in pool.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
        self.assertEqual(lines, [url])
        parsed = wb_autorenew._parse_pool_line(lines[0])
        self.assertIsNotNone(parsed)
        self.assertTrue(store_mod.is_synthetic_email(parsed[0]))
        self.assertEqual(parsed[4], url)

    def test_mailbuy_rent_posts_to_gmail_v3_api(self):
        """Kiểm tra request thật gửi đi: POST form key/qty/linked_app_id/format."""
        seen = {}

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"success": true, "accounts": []}'

        def fake_urlopen(req, timeout=0):
            seen["url"] = req.full_url
            seen["method"] = req.get_method()
            seen["body"] = req.data.decode()
            return _Resp()

        with mock.patch.dict("os.environ", {"API999_KEY": "k-test"}), \
             mock.patch.object(mailbuy_mod.urllib.request, "urlopen", side_effect=fake_urlopen):
            mailbuy_mod.rent("466", 2, fmt="acc_link")
        self.assertEqual(seen["url"], "https://api999api.com/gmail_v3/api.php")
        self.assertEqual(seen["method"], "POST")
        body = seen["body"]
        for part in ("key=k-test", "qty=2", "linked_app_id=466", "format=acc_link"):
            self.assertIn(part, body)

    def test_mailbuy_error_body_is_reported(self):
        class _ErrResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"success": false, "error": "API Key not found"}'

            def close(self):
                return None

        import urllib.error

        def fake_urlopen(req, timeout=0):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, _ErrResp())

        with mock.patch.dict("os.environ", {"API999_KEY": "bad"}), \
             mock.patch.object(mailbuy_mod.urllib.request, "urlopen", side_effect=fake_urlopen):
            with self.assertRaises(mailbuy_mod.MailBuyError) as ctx:
                mailbuy_mod.rent("466", 1)
        self.assertIn("API Key not found", str(ctx.exception))

    def test_cookie_payload_accepts_html_escaped_json(self):
        text = '[{&quot;domain&quot;:&quot;.google.com&quot;,&quot;name&quot;:&quot;SID&quot;,&quot;value&quot;:&quot;x&quot;}]'
        parsed = cookies_mod.parse_cookie_payload(text)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["name"], "SID")

    def test_ref_signup_imports_cookie_even_with_fastlogin_link(self):
        import base64
        import json
        import subprocess

        calls = []

        def fake_run(cmd, cwd, timeout):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "OK_ACTIVATED\n", "")

        cookie = json.dumps([{"name": "SID", "value": "v", "domain": ".google.com"}])
        b64 = base64.b64encode(cookie.encode()).decode()
        cfg = dict(self.cfg, farmer_python=sys.executable)
        with mock.patch.object(wb_autorenew, "_run_stream", side_effect=fake_run):
            ok, _tail = wb_autorenew.ref_signup(
                cfg, "user@gmail.com", "pw", "", b64,
                "https://api999api.com/fast-login/?uid=1")
        self.assertTrue(ok)
        self.assertTrue(any("import-cookies" in c for c in calls),
                        f"cookie không được nạp: {calls}")
        self.assertTrue((self.farmer / "data" / "cookie_import.json").exists())

    def test_pool_with_only_used_link_does_not_auto_buy(self):
        """Pool còn dòng nhưng bị bỏ qua (đã dùng) -> báo lỗi, KHÔNG tự mua acc mới."""
        import subprocess

        pool = self.farmer / "data" / "gmail_pool.txt"
        url = "https://api999api.com/fast-login/?uid=used1"
        pool.write_text(f"used@gmail.com||||{url}\n", encoding="utf-8")
        (self.farmer / "data" / "accounts_link.txt").write_text(
            "used@gmail.com||||https://www.workbuddy.ai/login?state=x\n", encoding="utf-8")
        called = []

        def fake_run(cmd, cwd, timeout):
            called.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        cfg = dict(self.cfg, farmer_python=sys.executable)
        with mock.patch.object(wb_autorenew, "_run", side_effect=fake_run):
            with self.assertRaises(RuntimeError) as ctx:
                wb_autorenew.next_account(cfg)
        self.assertEqual(called, [], "không được tự mua thêm khi pool có link bị bỏ qua")
        self.assertIn("bỏ qua", str(ctx.exception))

    def test_pool_line_acc_link_is_parsed(self):
        parsed = wb_autorenew._parse_pool_line(
            "user@gmail.com|https://api999api.com/fast-login/?uid=1")
        self.assertEqual(parsed[0], "user@gmail.com")
        self.assertEqual(parsed[1], "")
        self.assertEqual(parsed[4], "https://api999api.com/fast-login/?uid=1")

    def test_clean_chrome_launch_args_have_no_bot_flags_when_stealth_off(self):
        args = stealth_mod.launch_args(headless=False, stealth=False)
        joined = " ".join(args)
        self.assertNotIn("--password-store=basic", joined)
        self.assertNotIn("--use-mock-keychain", joined)
        self.assertNotIn("AutomationControlled", joined)
        self.assertIn("--window-size=1280,860", joined)

    def test_fastlogin_fails_when_accounts_google_drops_sid(self):
        class FakePage:
            def __init__(self):
                self.url = "https://myaccount.google.com/?pli=1"

            async def goto(self, url, **_kw):
                if "accounts.google.com" in url:
                    self.url = "https://accounts.google.com/v3/signin/accountchooser"

            async def evaluate(self, _expr):
                if "accountchooser" in self.url:
                    return "Chọn tài khoản\nuser@gmail.com\nNhập mật khẩu"
                return "user@gmail.com"

        class FakeCtx:
            def __init__(self):
                self.pages = [FakePage()]
                self._calls = 0

            async def cookies(self):
                self._calls += 1
                if self._calls == 1:
                    return [{"name": "SID", "domain": ".google.com"}]
                return [{"name": "OSID", "domain": "myaccount.google.com"}]

        ok, email, detail = asyncio.run(
            fastlogin_mod.consume(FakeCtx(), "https://api999api.com/fast-login/?uid=test")
        )
        self.assertFalse(ok)
        self.assertEqual(email, "user@gmail.com")
        self.assertIn("thiếu SID", detail)

    def test_ensure_chrome_signin_disabled_preserves_existing_preferences(self):
        import json
        pdir = self.farmer / "profiles" / "p1"
        (pdir / "Default").mkdir(parents=True, exist_ok=True)
        prefs = pdir / "Default" / "Preferences"
        prefs.write_text(json.dumps({"browser": {"show_home_button": True}, "signin": {"x": 1}}), encoding="utf-8")
        browser_mod._ensure_chrome_signin_disabled(pdir)
        out = json.loads(prefs.read_text(encoding="utf-8"))
        self.assertTrue(out["browser"]["show_home_button"])
        self.assertEqual(out["signin"]["x"], 1)
        self.assertIs(out["signin"]["allowed"], False)
        self.assertIs(out["signin"]["allowed_on_next_startup"], False)


# --------------------------------------------------------------------------- #
# 4. workbuddy: redirect / early-completion detection
# --------------------------------------------------------------------------- #
class WorkbuddyRedirectTests(unittest.TestCase):
    def setUp(self):
        self.wb = WorkBuddy.__new__(WorkBuddy)  # no browser needed
        self.wb.base = "https://www.workbuddy.ai"
        self.wb.page = None
        self.wb.log = NullLog()
        self.wb.wb = {"base_url": self.wb.base}

    def test_apex_domain_return_url_is_detected(self):
        """Old check only matched self.base ("www.") and missed the apex host."""
        for url in (
            "https://workbuddy.ai/app",
            "https://workbuddy.ai/login/started",
            "https://www.workbuddy.ai/dashboard",
            "https://workbuddy.ai/workspace",
        ):
            self.assertTrue(self.wb._is_app_return_url(url), url)

    def test_keycloak_and_google_urls_are_not_completion(self):
        for url in (
            "https://accounts.google.com/o/oauth2/v2/auth?client_id=x",
            "https://auth.workbuddy.ai/realms/wb/protocol/openid-connect/auth?x=1",
            "https://www.workbuddy.ai/login",
            "https://workbuddy.ai/first-broker-login",
        ):
            self.assertFalse(self.wb._is_app_return_url(url), url)
            self.assertFalse(self.wb._is_early_auth_complete_url(url), url)

    def test_invite_page_is_return_but_not_completion(self):
        self.assertTrue(self.wb._is_app_return_url("https://workbuddy.ai/invite?code=ABC"))
        self.assertFalse(self.wb._is_early_auth_complete_url("https://workbuddy.ai/invite?code=ABC"))


class _ModalLocator:
    def __init__(self, scope, sel: str):
        self.scope = scope
        self.sel = sel

    def _visible(self) -> bool:
        return self.scope.is_sel_visible(self.sel)

    async def count(self) -> int:
        return 1 if self._visible() else 0

    async def is_visible(self) -> bool:
        return self._visible()

    async def is_checked(self) -> bool:
        return self.scope.checked.get(self.sel, False)

    async def check(self, force: bool = False) -> None:
        self.scope.checked[self.sel] = True

    async def scroll_into_view_if_needed(self, timeout: int | None = None) -> None:
        return None

    async def click(self, timeout: int | None = None, force: bool = False) -> None:
        if not self._visible():
            raise RuntimeError("not visible")
        self.scope.on_click(self.sel)


class _ModalLocatorGroup:
    def __init__(self, scope, sel: str):
        self.scope = scope
        self.sel = sel

    @property
    def first(self) -> _ModalLocator:
        return _ModalLocator(self.scope, self.sel)


class _ModalPage:
    def __init__(self, redirect_on_confirm: bool):
        self.url = "https://www.workbuddy.ai/login/?is_invite=true"
        self.modal_open = False
        self.confirmed = False
        self.redirect_on_confirm = redirect_on_confirm
        self.checked: dict[str, bool] = {}
        self.google_clicks = 0
        self.confirm_clicks = 0

    def is_detached(self) -> bool:
        return False

    def locator(self, sel: str) -> _ModalLocatorGroup:
        return _ModalLocatorGroup(self, sel)

    async def evaluate(self, _js: str, *_args) -> str:
        if self.modal_open:
            return "Service Agreement and Privacy Terms\nConfirm\nCancel"
        return "Sign up with Google"

    def is_sel_visible(self, sel: str) -> bool:
        if sel in ("#agree-policy-account-service", "#agree-policy-account-privacy"):
            return True
        if sel == "#social-google":
            return True
        if "Confirm" in sel:
            return self.modal_open
        return False

    def on_click(self, sel: str) -> None:
        if sel == "#social-google":
            self.google_clicks += 1
            if not self.confirmed:
                self.modal_open = True
            else:
                self.url = "https://accounts.google.com/o/oauth2/v2/auth"
        elif "Confirm" in sel and self.modal_open:
            self.confirm_clicks += 1
            self.confirmed = True
            self.modal_open = False
            if self.redirect_on_confirm:
                self.url = "https://accounts.google.com/o/oauth2/v2/auth"


class WorkbuddyAgreementModalTests(unittest.TestCase):
    def _make_wb(self, page: _ModalPage) -> WorkBuddy:
        wb = WorkBuddy.__new__(WorkBuddy)
        wb.base = "https://www.workbuddy.ai"
        wb.page = page  # type: ignore[assignment]
        wb.log = NullLog()
        wb.wb = {"base_url": wb.base}
        wb.sel = {"google_signup_button": ["#social-google"]}
        return wb

    def test_agreement_modal_confirm_redirects_to_google(self):
        page = _ModalPage(redirect_on_confirm=True)
        wb = self._make_wb(page)
        ok = _run(wb.start_google_signup(page))  # type: ignore[arg-type]
        self.assertTrue(ok)
        self.assertEqual(page.confirm_clicks, 1)
        self.assertIn("accounts.google.com", page.url)

    def test_agreement_modal_confirm_then_reclicks_google_button(self):
        page = _ModalPage(redirect_on_confirm=False)
        wb = self._make_wb(page)
        ok = _run(wb.start_google_signup(page))  # type: ignore[arg-type]
        self.assertTrue(ok)
        self.assertEqual(page.confirm_clicks, 1)
        self.assertEqual(page.google_clicks, 2)
        self.assertIn("accounts.google.com", page.url)


class LoginCallbackTests(unittest.TestCase):
    class _Page:
        def __init__(self, url):
            self.url = url
            self.handlers = {}

        def on(self, event, cb):
            self.handlers[event] = cb

    class _Resp:
        def __init__(self, url, status, body="", location=""):
            self.url = url
            self.status = status
            self.headers = {"location": location} if location else {}
            self._body = body

        async def text(self):
            return self._body

    def _feed(self, resp):
        page = self._Page("https://www.workbuddy.ai/login/started?platform=CLI&state=abc")
        watcher = main_mod.LoginCallbackWatcher(page)

        async def scenario():
            page.handlers["response"](resp)
            await asyncio.sleep(0.05)
            return watcher

        return _run(scenario())

    def test_enterprise_bind_marks_done(self):
        w = self._feed(self._Resp(
            "https://www.workbuddy.ai/console/login/enterprise?state=abc", 200, '{"code":0}'))
        self.assertTrue(w.enterprise_ok)

    def test_auth_login_ok_marks_done(self):
        w = self._feed(self._Resp(
            "https://www.workbuddy.ai/console/auth/login?platform=CLI&state=abc", 200, '{"code":0}'))
        self.assertTrue(w.auth_login_ok)

    def test_auth_login_302_back_to_login_with_state_is_bound(self):
        loc = "https://www.workbuddy.ai/login?force_login_type=&platform=CLI&state=abc"
        w = self._feed(self._Resp(
            "https://www.workbuddy.ai/console/auth/login?platform=CLI&state=abc", 302, location=loc))
        self.assertTrue(w.auth_login_ok)
        self.assertFalse(w.auth_login_failed)
        self.assertEqual(w.auth_login_redirect, "")

    def test_auth_login_other_redirect_is_followed(self):
        loc = "https://www.workbuddy.ai/no-permission?errCode=1"
        w = self._feed(self._Resp(
            "https://www.workbuddy.ai/console/auth/login?platform=CLI&state=abc", 302, location=loc))
        self.assertFalse(w.auth_login_ok)
        self.assertEqual(w.auth_login_redirect, loc)

    def test_auth_login_business_error_is_not_done(self):
        w = self._feed(self._Resp(
            "https://www.workbuddy.ai/console/auth/login?platform=CLI&state=abc", 200,
            '{"code":40001,"msg":"bad state"}'))
        self.assertFalse(w.auth_login_ok)
        self.assertTrue(w.auth_login_failed)
        self.assertEqual(w.auth_login_redirect, "")

    def test_headless_ua_has_no_headless_marker(self):
        ua = browser_mod._clean_headless_ua()
        self.assertIn("Chrome/", ua)
        self.assertNotIn("Headless", ua)


class CreditRefreshTests(unittest.TestCase):
    """Credits phải tươi và autorenew phải tự chạy khi cạn credit."""

    class _Acc:
        def __init__(self, uid, remain=0.0, parked=0.0, updated=None):
            self.uid = uid
            self.enabled = True
            self.access_token = "tok"
            self.account_banned = False
            self.realm = "intl"
            self.balance_until = parked
            self.credits = {"remain": remain, "updated_at": updated if updated is not None else 0.0}
            self.calls = 0

        def fetch_credits(self):
            self.calls += 1
            self.credits = {"remain": 100.0, "updated_at": time.time()}
            return {"ok": True, "credits": self.credits}

    class _Pool:
        def __init__(self, accounts, directory):
            self.accounts = accounts
            self._lock = threading.RLock()
            self.dir = directory

        def count_ready(self, realm=None, refresh=True):
            return sum(1 for a in self.accounts
                       if a.enabled and not a.account_banned and not a.balance_until)

    def test_stalest_account_skips_balance_parked(self):
        import wb_accounts
        now = time.time()
        parked = self._Acc("parked", parked=now + 3600)
        stale = self._Acc("stale", updated=now - 7200)
        with tempfile.TemporaryDirectory() as td:
            pool = self._Pool([parked, stale], td)
            r = wb_accounts.CreditsRefresher(pool, interval_seconds=60, warm_start=False)
            self.assertIs(r.stalest_account(3600, now=now), stale)

    def test_sweep_refreshes_parked_account(self):
        import wb_accounts
        now = time.time()
        parked = self._Acc("parked", parked=now + 3600)
        with tempfile.TemporaryDirectory() as td:
            pool = self._Pool([parked], td)
            r = wb_accounts.CreditsRefresher(pool, interval_seconds=60, warm_start=False, warm_gap=0)
            self.assertEqual(r.sweep([parked]), 1)
            self.assertEqual(parked.calls, 1)
            self.assertEqual(parked.credits["remain"], 100.0)

    def test_repark_empty_balance_and_revive(self):
        import wb_accounts
        now = time.time()
        acc = wb_accounts.Account.__new__(wb_accounts.Account)
        acc._throttle_lock = threading.Lock()
        acc._balance_lock = threading.Lock()
        acc._save_lock = threading.Lock()
        acc._credit_save_at = 0.0
        acc.path = ""
        acc.credits = {"remain": 0.0}
        acc.balance_until = now - 10
        self.assertTrue(acc._repark_empty_balance_if_due(now=now))
        self.assertGreater(acc.balance_until, now)
        acc.credits = {"remain": 50.0}
        acc.balance_until = now - 10
        self.assertTrue(acc.revive_balance_cooldown())
        self.assertEqual(acc.balance_until, 0.0)

    def test_consume_credit_saves_debounced_and_at_zero(self):
        import wb_accounts
        acc = wb_accounts.Account.__new__(wb_accounts.Account)
        acc._balance_lock = threading.Lock()
        acc._save_lock = threading.Lock()
        acc._credit_save_at = 0.0
        acc.credits = {"remain": 100.0, "used": 0.0, "size": 200.0}
        acc.path = "dummy.json"
        saved = []

        def fake_save(_d):
            saved.append(acc.credits["remain"])

        acc.save = fake_save
        acc.consume_credit(10)
        self.assertEqual(acc.credits["remain"], 90.0)
        self.assertEqual(saved, [90.0])
        acc.consume_credit(5)
        self.assertEqual(saved, [90.0])          # trong 2s -> gộp
        acc.consume_credit(85)
        self.assertEqual(acc.credits["remain"], 0.0)
        self.assertEqual(saved, [90.0, 0.0])     # chạm 0 -> ghi ngay

    def test_autorenewer_spawns_only_below_threshold(self):
        now = time.time()
        hi = self._Acc("hi", remain=350.0)
        lo = self._Acc("lo", remain=0.0, parked=now + 3600)
        with tempfile.TemporaryDirectory() as td:
            pool = self._Pool([hi, lo], td)
            ar = wb_autorenew.AutoRenewer(pool, lambda: "intl", td, log=lambda _m: None)
            with open(os.path.join(td, "autorenew.json"), "w", encoding="utf-8") as fh:
                json.dump({"enabled": True, "min_credits": 300}, fh)
            with mock.patch.object(wb_autorenew.subprocess, "Popen") as popen:
                try:
                    ar._tick()
                    self.assertEqual(popen.call_count, 0)   # còn 350 >= 300
                    hi.credits["remain"] = 100.0
                    ar._tick()
                    self.assertEqual(popen.call_count, 1)   # 100 < 300 -> đăng ký
                finally:
                    ar._close_log()


    def test_total_credit_excludes_banned_and_disabled(self):
        rows = [
            {"enabled": True, "banned": False, "remain": 120.0, "restricted_until": 0},
            {"enabled": True, "banned": True, "remain": 500.0, "restricted_until": 0},
            {"enabled": False, "banned": False, "remain": 300.0, "restricted_until": 0},
            {"enabled": True, "banned": False, "remain": 80.0, "restricted_until": 0},
        ]
        self.assertEqual(wb_autorenew.total_credit(rows), 200.0)
        self.assertEqual(wb_autorenew.total_credit([]), 0.0)

    def test_autorenewer_uses_total_credit_not_max(self):
        a = self._Acc("a", remain=200.0)
        b = self._Acc("b", remain=200.0)
        with tempfile.TemporaryDirectory() as td:
            pool = self._Pool([a, b], td)
            ar = wb_autorenew.AutoRenewer(pool, lambda: "intl", td, log=lambda _m: None)
            with open(os.path.join(td, "autorenew.json"), "w", encoding="utf-8") as fh:
                json.dump({"enabled": True, "min_credits": 300}, fh)
            with mock.patch.object(wb_autorenew.subprocess, "Popen") as popen:
                try:
                    ar._tick()
                    self.assertEqual(popen.call_count, 0)  # tổng 400 >= 300 (max chỉ 200)
                    a.credits["remain"] = 50.0
                    b.credits["remain"] = 50.0
                    ar._tick()
                    self.assertEqual(popen.call_count, 1)  # tổng 100 < 300
                finally:
                    ar._close_log()


class RefRotationTests(unittest.TestCase):
    """Ref code xoay vòng theo acc cũ status ON, tối đa 5 lần/acc."""

    def test_choose_ref_rotates_after_five_and_only_enabled(self):
        with tempfile.TemporaryDirectory() as td:
            def mk(uid, enabled=True, banned=False, added=0):
                data = {"uid": uid, "nickname": uid + "@gmail.com", "enabled": enabled,
                        "accountBanned": banned, "accessToken": "tok", "addedAt": added}
                with open(os.path.join(td, uid + ".json"), "w", encoding="utf-8") as fh:
                    json.dump(data, fh)

            mk("u1", added=1)
            mk("u2", added=2)
            mk("u3", enabled=False, added=3)
            mk("u4", banned=True, added=4)
            codes = {"u1": "CODEAAAA", "u2": "CODEBBBB", "u3": "CODECCCC", "u4": "CODEDDDD"}
            with mock.patch.object(wb_autorenew, "ACCOUNTS_DIR", td), \
                 mock.patch.object(wb_autorenew, "fetch_invite_code",
                                   side_effect=lambda acc, token="": codes[acc["uid"]]):
                cfg = {"ref_max_uses": 5}
                uid, code, link = wb_autorenew.choose_ref(cfg)
                self.assertEqual((uid, code), ("u1", "CODEAAAA"))
                self.assertEqual(link, "https://workbuddy.ai/invite?code=CODEAAAA")
                for _ in range(5):
                    wb_autorenew.mark_ref_used(uid, code)
                uid2, code2, _ = wb_autorenew.choose_ref(cfg)
                self.assertEqual((uid2, code2), ("u2", "CODEBBBB"))
                for _ in range(5):
                    wb_autorenew.mark_ref_used(uid2, code2)
                uid3, code3, _ = wb_autorenew.choose_ref(cfg)
                self.assertEqual((uid3, code3), ("", ""))
                # acc tắt / banned không bao giờ được chọn
                state = wb_autorenew._load_ref_state()
                self.assertNotIn("u3", state["accounts"])
                self.assertNotIn("u4", state["accounts"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
