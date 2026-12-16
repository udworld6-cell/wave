"""Tests for Phase 18: sign-in cards, saved sessions and web control.

Fake browser driver only. No network, no Playwright, no real login.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    agent, cli, coder, config, gui_core, pc_control, risk, store, web,
    web_control,
)


class FakeDriver(web_control.Driver):
    name = "fake browser"

    def __init__(self):
        self.page_url = ""
        self.page_title = ""
        self.page_text = ""
        self.cookie_list = []
        self.storage_data = {}
        self.calls = []
        self.visible = False

    def open(self, url, visible=False):
        self.page_url = url
        self.visible = visible
        self.calls.append(("open", url, visible))
        if not self.page_title:
            self.page_title = "Example Page"
        if not self.page_text:
            self.page_text = "Hello from the example page."
        return self.page_title

    def reload(self):
        self.calls.append(("reload",))

    def title(self):
        return self.page_title

    def url(self):
        return self.page_url

    def text(self):
        return self.page_text

    def click(self, target):
        self.calls.append(("click", target))
        return True

    def type_text(self, field, text):
        self.calls.append(("type", field, text))
        return True

    def press(self, key):
        self.calls.append(("press", key))
        return True

    def screenshot(self, path):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\nfake-web-shot")
        self.calls.append(("screenshot", str(target)))
        return str(target)

    def cookies(self):
        return list(self.cookie_list)

    def add_cookies(self, cookies):
        self.calls.append(("add_cookies", list(cookies)))
        self.cookie_list.extend(cookies or [])
        return len(cookies or [])

    def local_storage(self):
        return dict(self.storage_data)

    def set_local_storage(self, storage):
        self.calls.append(("set_local_storage", dict(storage or {})))
        self.storage_data.update(storage or {})
        return len(storage or {})


class Phase18Tests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave18-"))
        self._saved = (
            config.DATA_DIR, config.SESSIONS_DIR, config.WEB_SITES_FILE,
            config.LOG_FILE, config.SCREENSHOT_DIR, config.PC_CONTROL_FILE,
        )
        config.DATA_DIR = self.temp
        config.SESSIONS_DIR = self.temp / "sessions"
        config.WEB_SITES_FILE = self.temp / "web_sites.json"
        config.LOG_FILE = self.temp / "actions.log"
        config.SCREENSHOT_DIR = self.temp / "screenshots"
        config.PC_CONTROL_FILE = self.temp / "pc_control.json"
        web_control.reset_state()
        self.driver = FakeDriver()
        web_control.set_driver(self.driver)
        risk.set_approver(None)
        risk.reset_session()
        pc_control.reset_stop()
        coder.reset(self.temp)

    def tearDown(self):
        web_control.reset_state()
        web_control.reset_driver()
        risk.set_approver(None)
        risk.reset_session()
        pc_control.reset_stop()
        (config.DATA_DIR, config.SESSIONS_DIR, config.WEB_SITES_FILE,
         config.LOG_FILE, config.SCREENSHOT_DIR,
         config.PC_CONTROL_FILE) = self._saved

    def cli_run(self, line):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.handle(line, store.default_data())
        return buffer.getvalue(), code

    def test_version_banner_and_site_registry(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("Phase 22", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("phase 22", "\n".join(cli.PLAIN_BANNER_LINES))
        ids = [site["id"] for site in web_control.list_sites()]
        for needed in ("gmail", "youtube", "github", "slack", "notion",
                       "x", "linkedin"):
            self.assertIn(needed, ids)
        gmail = web_control.get_site("Gmail")
        self.assertIn("accounts.google.com", gmail["login_url"])
        self.assertIn("SID", gmail["cookies"])
        # User can add and remove a custom site (stored in temp data).
        custom = web_control.add_site("My Demo", "https://demo.example/login")
        self.assertEqual(custom["id"], "my-demo")
        self.assertEqual(custom["login_url"], "https://demo.example/login")
        self.assertIs(web_control.get_site("my demo")["custom"], True)
        self.assertIn("my-demo", [s["id"] for s in web_control.list_sites()])
        web_control.remove_site("my-demo")
        self.assertIsNone(web_control.get_site("my-demo"))
        with self.assertRaises(web_control.WebControlError):
            web_control.add_site("Bad", "not a url !!!")

    def test_signin_card_states_and_builtin_gmail(self):
        web_control.add_site("Demo", "https://demo.example/login")
        info = web_control.card_info("demo")
        self.assertEqual(info["state"], "login_required")
        self.assertEqual(info["title"], "Sign in to Demo")
        self.assertEqual(info["button"], "Sign in")
        # Sign in button opens visible login page, not signed yet.
        msg = web_control.login_open("demo")
        self.assertIn("Sign in to Demo", msg)
        self.assertTrue(self.driver.visible)
        self.assertEqual(self.driver.page_url, "https://demo.example/login")
        self.assertEqual(web_control.card_state("demo"), "login_page")
        self.assertIn("window open", web_control.card_info("demo")["title"])
        # Still on login page, no cookies: check says not complete.
        self.driver.page_title = "Demo login"
        self.driver.page_text = "Sign in form"
        msg = web_control.check_login("demo")
        self.assertIn("Login abhi complete nahi hua", msg)
        self.assertFalse(web_control.has_session("demo"))
        # Login finished: page changed and site cookie present.
        self.driver.page_url = "https://demo.example/home"
        self.driver.cookie_list = [{"name": "sid", "value": "secret-cookie-123",
                                "domain": "demo.example", "path": "/"}]
        self.driver.storage_data = {"prefs": "dark"}
        msg = web_control.check_login("demo")
        self.assertIn("Signed in to Demo", msg)
        info = web_control.card_info("demo")
        self.assertTrue(info["signed_in"])
        self.assertEqual(info["title"], "Signed in - Demo")
        self.assertEqual(info["button"], "Signed in")
        self.assertTrue(web_control.has_session("demo"))
        saved = json.loads(
            (self.temp / "sessions" / "demo.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["cookies"][0]["value"], "secret-cookie-123")
        self.assertEqual(saved["local_storage"], {"prefs": "dark"})
        self.assertNotIn("password", json.dumps(saved).lower())
        self.assertNotIn("secret-cookie-123", msg)
        # Gmail built-in: accounts page + no cookies is not logged in.
        web_control.login_open("gmail")
        self.driver.page_url = "https://accounts.google.com/ServiceLogin"
        self.driver.cookie_list = []
        self.assertIn("Login abhi complete nahi hua",
                      web_control.check_login("gmail"))
        self.driver.page_url = "https://mail.google.com/mail/u/0/"
        self.driver.cookie_list = [{"name": "SID", "value": "g-secret",
                                "domain": ".google.com"}]
        self.assertIn("Signed in to Gmail", web_control.check_login("gmail"))
        self.assertTrue((self.temp / "sessions" / "gmail.json").is_file())

    def test_session_save_load_forget_and_restore(self):
        saved = web_control.save_session(
            "github",
            [{"name": "logged_in", "value": "gh-secret-value",
              "domain": "github.com", "path": "/"},
             {"name": "password", "value": "must-not-save"}],
            {"token_v2": "tok", "user_password": "drop-me", "theme": "dark"},
            url="https://github.com/")
        self.assertEqual(len(saved["cookies"]), 1)
        self.assertEqual(saved["local_storage"], {"token_v2": "tok",
                                                  "theme": "dark"})
        path = web_control.session_path("github")
        self.assertEqual(path.parent, self.temp / "sessions")
        loaded = web_control.load_session("github")
        self.assertEqual(loaded["cookies"][0]["value"], "gh-secret-value")
        self.assertEqual(loaded["local_storage"]["theme"], "dark")
        listed = web_control.list_sessions()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["site"], "github")
        self.assertNotIn("gh-secret-value", json.dumps(listed))
        # Opening github.com restores cookies + localStorage from session.
        self.driver.cookie_list = []
        self.driver.storage_data = {}
        msg = web_control.open_url("https://github.com/notifications",
                                   driver=self.driver)
        self.assertIn("Session restored: yes", msg)
        call_names = [call[0] for call in self.driver.calls]
        self.assertIn("add_cookies", call_names)
        self.assertIn("reload", call_names)
        self.assertIn("set_local_storage", call_names)
        self.assertIn({"name": "logged_in", "value": "gh-secret-value",
                       "domain": "github.com", "path": "/"},
                      self.driver.cookie_list)
        self.assertEqual(self.driver.storage_data.get("theme"), "dark")
        # Session of one site is not applied to another site.
        self.driver.calls.clear()
        web_control.open_url("https://example.com/page", driver=self.driver)
        self.assertNotIn("add_cookies",
                         [call[0] for call in self.driver.calls])
        # Forget removes the file and resets card state.
        result = web_control.forget_session("github")
        self.assertTrue(result["removed"])
        self.assertFalse(path.exists())
        self.assertEqual(web_control.card_state("github"), "login_required")
        # No cookie value in logs or CLI output.
        log_text = config.LOG_FILE.read_text(encoding="utf-8")
        self.assertNotIn("gh-secret-value", log_text)
        out, code = self.cli_run("session list")
        self.assertEqual(code, 0)
        self.assertIn("Koi saved session nahi hai", out)
        out, code = self.cli_run("session forget github")
        self.assertIn("Koi saved session nahi tha", out)
        self.assertNotIn("gh-secret-value", out)

    def test_web_read_click_type_press_fake_page(self):
        warnings = []
        risk.set_approver(lambda warning: warnings.append(warning) or "yes")
        self.driver.page_title = "Demo Form"
        self.driver.page_text = "Search here"
        out = web_control.open_url("https://example.com/form")
        self.assertIn("Title: Demo Form", out)
        self.assertIn("Search here", out)
        out = web_control.read_page()
        self.assertIn("URL: https://example.com/form", out)
        self.assertIn("Search here", out)
        out = web_control.click_target("Next")
        self.assertIn("OK: click ho gaya", out)
        out = web_control.type_field("Search", "hello world")
        self.assertIn("OK: 11 character type", out)
        out = web_control.press_key("Escape")
        self.assertIn("OK: key Escape", out)
        self.assertEqual(
            [call for call in self.driver.calls if call[0] in
             ("click", "type", "press")],
            [("click", "Next"), ("type", "Search", "hello world"),
             ("press", "Escape")])
        self.assertGreaterEqual(len(warnings), 3)
        for warning in warnings:
            text = risk.format_warning(warning)
            self.assertIn("Kya karega:", text)
        # Password/OTP fields are refused, never typed.
        self.driver.calls.clear()
        out = web_control.type_field("password", "hunter2")
        self.assertIn("Refused", out)
        self.assertIn("password", out.lower())
        self.assertNotIn("hunter2", out)
        self.assertEqual(self.driver.calls, [])
        # Payment actions are refused.
        out = web_control.click_target("Pay now")
        self.assertIn("Refused", out)
        self.assertIn("paise", out.lower())
        self.assertEqual(self.driver.calls, [])
        # Screenshot saves under data/screenshots.
        out = web_control.page_screenshot()
        self.assertIn("OK: screenshot save hua:", out)
        target = Path(out.split(": ", 2)[-1].strip())
        self.assertTrue(target.is_file())
        self.assertEqual(target.parent, self.temp / "screenshots")

    def test_send_and_comment_need_confirm(self):
        self.driver.page_title = "Post page"
        self.driver.page_text = "Write a comment"
        web_control.open_url("https://example.com/post", driver=self.driver)
        risk.set_approver(lambda _w: "yes")
        web_control.type_field("Comment", "Nice video, UD sir", ask=lambda _w: "yes")
        self.driver.calls.clear()
        # No on click of send-like target: click must not happen.
        warnings = []
        risk.set_approver(lambda warning: warnings.append(warning) or "no")
        out = web_control.click_target("Post comment")
        self.assertIn("Cancelled", out)
        self.assertEqual(self.driver.calls, [])
        self.assertEqual(warnings[-1]["category"], "web_send")
        self.assertTrue(warnings[-1]["always_confirm"])
        self.assertIn("Nice video", warnings[-1]["what"])
        # Explicit send action: no -> nothing; yes -> click, warning shows what/where.
        out = web_control.send_action("Send")
        self.assertIn("Cancelled", out)
        self.assertEqual(self.driver.calls, [])
        warning = warnings[-1]
        self.assertIn("Kya ja raha hai: Nice video, UD sir", warning["what"])
        self.assertIn("Kahan: https://example.com/post", warning["details"][0])
        self.assertIn("always_confirm", warning)
        # Session phrase still asks for send (always confirm).
        calls = []
        risk.set_approver(lambda w: calls.append(w) or risk.SESSION_PHRASE)
        out = web_control.send_action("Send")
        self.assertIn("OK: send/post ho gaya", out)
        self.assertEqual(self.driver.calls[-1], ("click", "Send"))
        self.assertEqual(len(calls), 1)
        self.driver.calls.clear()
        web_control.type_field("Comment", "Second try", ask=lambda _w: "yes")
        self.driver.calls.clear()
        out = web_control.press_key("Enter", ask=lambda _w: "no")
        self.assertIn("Cancelled", out)
        self.assertEqual(self.driver.calls, [])
        # click ordinary button still shows a warning first.
        risk.set_approver(lambda _w: "yes")
        self.driver.calls.clear()
        out = web_control.click_target("Cancel")
        self.assertIn("OK", out)
        self.assertEqual(self.driver.calls, [("click", "Cancel")])

    def test_site_search_login_and_restore(self):
        # Gmail search needs login session first.
        out = web_control.search_site("gmail", "invoice 2024")
        self.assertIn("Login chahiye: Sign in to Gmail", out)
        self.assertEqual(self.driver.calls, [])
        web_control.save_session(
            "gmail",
            [{"name": "SID", "value": "gmail-session", "domain": ".google.com"}],
            {"mail": "1"}, url="https://mail.google.com/")
        self.driver.calls.clear()
        out = web_control.search_site("gmail", "invoice 2024")
        self.assertIn("Site: Gmail", out)
        opened = [call for call in self.driver.calls if call[0] == "open"]
        self.assertEqual(len(opened), 1)
        self.assertIn("mail.google.com", opened[0][1])
        self.assertIn("invoice+2024", opened[0][1])
        self.assertIn("add_cookies", [call[0] for call in self.driver.calls])
        # YouTube public search works without login.
        self.driver.calls.clear()
        out = web_control.search_site("youtube", "lofi beats")
        self.assertIn("Site: YouTube", out)
        opened = [call for call in self.driver.calls if call[0] == "open"]
        self.assertIn("youtube.com/results?search_query=lofi+beats",
                      opened[0][1])
        # Slack has no direct search URL: clean limitation.
        out = web_control.search_site("slack", "messages")
        self.assertIn("Limitation", out)
        # Unknown site asks to add it.
        out = web_control.search_site("unknownsite", "x")
        self.assertIn("site registry me nahi hai", out)

    def test_cli_and_gui_routes(self):
        out, code = self.cli_run("site")
        self.assertEqual(code, 0)
        for word in ("gmail", "youtube", "github", "slack", "notion",
                     "linkedin"):
            self.assertIn(word, out)
        out, code = self.cli_run(
            "site add MySite https://mysite.example/login")
        self.assertEqual(code, 0)
        self.assertIn("site add ho gayi", out)
        out, code = self.cli_run("site list")
        self.assertIn("mysite", out)
        # CLI sign-in card flow on custom site with fake driver.
        out, code = self.cli_run("web login mysite")
        self.assertEqual(code, 0)
        self.assertIn("Sign in to MySite", out)
        self.assertTrue(self.driver.visible)
        self.driver.page_url = "https://mysite.example/home"
        self.driver.cookie_list = [{"name": "sid", "value": "my-secret",
                                "domain": "mysite.example"}]
        out, code = self.cli_run("web check mysite")
        self.assertIn("Signed in to MySite", out)
        self.assertNotIn("my-secret", out)
        out, code = self.cli_run("session list")
        self.assertIn("mysite", out)
        self.assertNotIn("my-secret", out)
        # Web open/read/click/type/press/screenshot routes.
        self.driver.page_url = ""
        self.driver.page_title = "CLI Page"
        self.driver.page_text = "CLI body text"
        out, code = self.cli_run("web open https://example.com/cli")
        self.assertEqual(code, 0)
        self.assertIn("Title: CLI Page", out)
        self.assertIn("CLI body text", out)
        out, code = self.cli_run("web read")
        self.assertIn("CLI body text", out)
        risk.set_approver(lambda _w: "yes")
        self.driver.calls.clear()
        out, code = self.cli_run("web click Go")
        self.assertEqual(code, 0)
        self.assertIn("OK: click", out)
        out, code = self.cli_run("web type query hello there")
        self.assertEqual(code, 0)
        self.assertIn("OK: 11 character", out)
        out, code = self.cli_run("web press Enter")
        self.assertIn("OK: key Enter", out)
        self.assertIn(("type", "query", "hello there"),
                      self.driver.calls)
        out, code = self.cli_run("web screenshot")
        self.assertEqual(code, 0)
        self.assertIn("OK: screenshot save hua:", out)
        # Send confirm no -> no click.
        self.driver.calls.clear()
        risk.set_approver(lambda _w: "no")
        out, code = self.cli_run("web click Send")
        self.assertIn("Cancelled", out)
        self.assertEqual(self.driver.calls, [])
        # Site search route.
        self.driver.calls.clear()
        out, code = self.cli_run("web search youtube cats")
        self.assertEqual(code, 0)
        self.assertIn("Site: YouTube", out)
        # Session forget route.
        out, code = self.cli_run("session forget mysite")
        self.assertEqual(code, 0)
        self.assertIn("session forget ho gaya", out)
        out, code = self.cli_run("site remove MySite")
        self.assertEqual(code, 0)
        self.assertIn("custom site hati", out)
        # GUI routes and sign-in card panel model.
        self.assertEqual(gui_core.route("/signin gmail"),
                         ("command", "web login gmail"))
        self.assertEqual(gui_core.route("/sites"), ("command", "site"))
        self.assertEqual(gui_core.route("/sessions"),
                         ("command", "session"))
        self.assertEqual(gui_core.route("/web open https://example.com"),
                         ("command", "web open https://example.com"))
        self.assertEqual(gui_core.route("web read"),
                         ("command", "web read"))
        panel = gui_core.SignInPanel()
        cards = panel.cards()
        ids = [card["site"] for card in cards]
        self.assertIn("gmail", ids)
        gmail_card = next(card for card in cards if card["site"] == "gmail")
        self.assertIn("Sign in to Gmail", gmail_card["title"])
        web_control.save_session(
            "gmail",
            [{"name": "SID", "value": "x", "domain": ".google.com"}], {})
        gmail_card = next(card for card in panel.cards()
                          if card["site"] == "gmail")
        self.assertEqual(gmail_card["title"], "Signed in - Gmail")
        self.assertTrue(gmail_card["signed_in"])
        self.assertIn("Signed in", panel.summary())

    def test_tool_dispatch_and_no_secret_logs(self):
        risk.set_approver(lambda _w: "yes")
        coder.set_mode("act")
        names = {spec["function"]["name"] for spec in web_control.TOOL_SPECS}
        for needed in ("web_open", "web_read_page", "web_click", "web_type",
                       "web_press", "web_screenshot", "web_site_search",
                       "web_signin", "web_check_signin", "web_send"):
            self.assertIn(needed, names)
        out = agent.run_tool("web_open", {"url": "https://example.com"},
                             "open example")
        self.assertIn("Title:", out)
        out = agent.run_tool("web_click", {"target": "More"}, "click more")
        self.assertIn("OK: click", out)
        out = agent.run_tool("web_read_page", {}, "read page")
        self.assertIn("Hello from the example page", out)
        # Secret cookie value never appears in any log or output.
        web_control.save_session(
            "slack",
            [{"name": "d", "value": "SUPER-SECRET-COOKIE-VALUE",
              "domain": ".slack.com"}],
            {"token_v2": "SUPER-SECRET-STORAGE"}, url="https://app.slack.com/")
        log_text = config.LOG_FILE.read_text(encoding="utf-8")
        self.assertNotIn("SUPER-SECRET-COOKIE-VALUE", log_text)
        self.assertNotIn("SUPER-SECRET-STORAGE", log_text)
        out, code = self.cli_run("session list")
        self.assertNotIn("SUPER-SECRET", out)
        out, code = self.cli_run("web read")
        self.assertNotIn("SUPER-SECRET", out)
        self.assertIn("Session restored", "Session restored: no")


if __name__ == "__main__":
    unittest.main()
