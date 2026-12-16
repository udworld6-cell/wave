"""Tests for Phase 15: free OSINT add-ons (theHarvester + SpiderFoot ports,
self-check username/email, options, licensing and routes).

No network and no display. All probes, fetchers and module dependencies are
fake.
"""

import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    cli, config, gui_core, osint, osint_addons,
)
from wave.third_party.spiderfoot import modules as sf  # noqa: E402
from wave.third_party.theharvester import sources as th  # noqa: E402


def fake_lookup(domain, timeout):
    return {
        "domain": domain,
        "records": {
            "A": ["93.184.216.34"],
            "NS": ["ns1.example.com"],
            "MX": ["10 mail.example.com"],
            "TXT": ["v=spf1 include:spf.example.com -all"],
        },
        "errors": {},
        "link": "https://dns.google/query?name=" + domain,
    }


def fake_fetcher(url, timeout):
    if "crt.sh" in url:
        return {"status": 200, "text": json.dumps([
            {"name_value": "www.example.com\n*.api.example.com\nevil.com"},
            {"name_value": "blog.example.com\nexample.com"},
        ]), "url": url, "error": ""}
    if "certspotter" in url:
        return {"status": 200, "text": json.dumps([
            {"dns_names": ["api.example.com", "*.cert.example.com",
                           "other.com"]},
        ]), "url": url, "error": ""}
    if "collinfo.json" in url:
        return {"status": 200, "text": json.dumps([
            {"id": "CC-MAIN-2024-10",
             "cdx-api": "https://index.commoncrawl.org/"
                        "CC-MAIN-2024-10-index"},
        ]), "url": url, "error": ""}
    if "index.commoncrawl.org/CC-MAIN" in url:
        return {"status": 200, "text": "\n".join([
            json.dumps({"url": "https://cdn.example.com/a"}),
            json.dumps({"url": "https://other.com/b"}),
        ]), "url": url, "error": ""}
    if "hackertarget" in url:
        return {"status": 200,
                "text": "mail.example.com,93.184.216.34\n"
                        "other.com,1.1.1.1\n", "url": url, "error": ""}
    if "web.archive.org" in url:
        return {"status": 200, "text": "https://old.example.com/x\n"
                                       "https://other.com/y\n",
                "url": url, "error": ""}
    if "freeapi.robtex.com" in url:
        return {"status": 200,
                "text": json.dumps({"rrtype": "A",
                                    "rrdata": "93.184.216.34"}) + "\n",
                "url": url, "error": ""}
    if "api.duckduckgo.com" in url:
        return {"status": 200, "text": json.dumps({
            "RelatedTopics": [{"FirstURL": "https://search.example.com/x",
                               "Text": "search.example.com"}]}),
            "url": url, "error": ""}
    if "mojeek.com" in url:
        return {"status": 200,
                "text": "<a href='https://mojeek.example.com/x'>x</a>",
                "url": url, "error": ""}
    return {"status": 404, "text": "", "url": url, "error": "HTTP 404"}


def fake_search(query, count):
    return {"results": [
        {"title": "Example home", "url": "https://example.com/about",
         "snippet": "About example"},
        {"title": "Example docs", "url": "https://docs.example.com/start",
         "snippet": "Docs"},
    ]}


def fake_module_deps():
    return {
        "whois_lookup": lambda d, t: {
            "fields": {"registrar": "Example Registrar"},
            "link": "https://lookup.icann.org/en/lookup?q=" + d},
        "cert_lookup": lambda d, t: {
            "subject": {"commonName": d}, "issuer": {},
            "link": "https://{0}/".format(d)},
        "robots_lookup": lambda u, t: {
            "found": True, "text": "User-agent: *\nDisallow: /private\n",
            "disallow": ["/private"], "allow": [], "sitemaps": [],
            "link": u + "robots.txt"},
        "sitemap_lookup": lambda u, t: {
            "found": True, "urls": ["https://example.com/"],
            "link": u + "sitemap.xml"},
        "headers_lookup": lambda u, t: {
            "status": 200, "security": {"x-frame-options": "DENY"},
            "selected": {"server": "ExampleServer"},
            "headers": [("Server", "ExampleServer"), ("X-Weird", "1")],
            "link": u},
        "page_fetcher": lambda u, t: {
            "status": 200, "final_url": u,
            "text": "<title>Example</title>"
                    "<meta name='description' content='Desc'>"
                    "<form method='post'><input type='password'></form>"
                    "<script src='https://cdn.example.com/a.js'></script>"},
        "email_fetcher": lambda u, t: {
            "status": 200,
            "text": "john.doe@example.com info@example.com"},
        "resolver": lambda ip: "host.example.com",
        "searcher": fake_search,
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave15-"))
        self._saved = (
            config.DATA_DIR, config.DATA_FILE, config.LOG_FILE,
            config.REPORTS_DIR, config.GLOBAL_RULES_FILE,
            config.OSINT_TIMEOUT, config.OSINT_HARVEST_LIMIT,
            config.OSINT_HARVEST_MAX_LIMIT, config.OSINT_DELAY,
            config.OSINT_SELF_LIMIT, config.OSINT_SELF_MAX_LIMIT,
            config.OSINT_SELF_DELAY, config.SELF,
        )
        config.DATA_DIR = self.temp / "data"
        config.DATA_DIR.mkdir()
        config.DATA_FILE = config.DATA_DIR / "wave_data.json"
        config.LOG_FILE = config.DATA_DIR / "actions.log"
        config.REPORTS_DIR = self.temp / "reports"
        config.GLOBAL_RULES_FILE = self.temp / "WAVE_RULES.md"
        config.OSINT_TIMEOUT = 1
        config.OSINT_HARVEST_LIMIT = 50
        config.OSINT_HARVEST_MAX_LIMIT = 500
        config.OSINT_DELAY = 0
        config.OSINT_SELF_LIMIT = 10
        config.OSINT_SELF_MAX_LIMIT = 100
        config.OSINT_SELF_DELAY = 0
        config.SELF = []
        osint_addons.set_stream(None)

    def tearDown(self):
        (config.DATA_DIR, config.DATA_FILE, config.LOG_FILE,
         config.REPORTS_DIR, config.GLOBAL_RULES_FILE,
         config.OSINT_TIMEOUT, config.OSINT_HARVEST_LIMIT,
         config.OSINT_HARVEST_MAX_LIMIT, config.OSINT_DELAY,
         config.OSINT_SELF_LIMIT, config.OSINT_SELF_MAX_LIMIT,
         config.OSINT_SELF_DELAY, config.SELF) = self._saved
        osint_addons.set_stream(None)
        shutil.rmtree(self.temp, ignore_errors=True)

    def capture(self, func):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            result = func()
        return buffer.getvalue(), result


# ============================================================ 1. Licenses
class LicenseTests(Base):
    def test_license_files_and_notice_exist(self):
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        for word in ("theHarvester", "SpiderFoot", "GPL-2.0", "MIT",
                     "https://github.com/laramies/theHarvester",
                     "https://github.com/smicallef/spiderfoot"):
            self.assertIn(word, notice)
        gpl = (ROOT / "wave" / "third_party" / "theharvester" /
               "LICENSE").read_text(encoding="utf-8")
        self.assertIn("GNU GENERAL PUBLIC LICENSE", gpl)
        self.assertIn("Version 2", gpl)
        mit = (ROOT / "wave" / "third_party" / "spiderfoot" /
               "LICENSE").read_text(encoding="utf-8")
        self.assertIn("Permission is hereby granted", mit)
        self.assertIn("Steve Micallef", mit)
        th_text = (ROOT / "wave" / "third_party" / "theharvester" /
                   "sources.py").read_text(encoding="utf-8")
        self.assertIn("theHarvester", th_text)
        self.assertIn("GPL", th_text)
        sf_text = (ROOT / "wave" / "third_party" / "spiderfoot" /
                   "modules.py").read_text(encoding="utf-8")
        self.assertIn("SpiderFoot", sf_text)
        self.assertIn("MIT", sf_text)

    def test_free_source_filter_never_runs_key_sources(self):
        free = th.free_sources()
        self.assertIn("crtsh", free)
        self.assertIn("certspotter", free)
        self.assertIn("dns", free)
        self.assertIn("duckduckgo", free)
        self.assertIn("mojeek", free)
        for key_source in ("shodan", "censys", "hunter",
                           "securitytrails", "virustotal"):
            self.assertNotIn(key_source, free)
            self.assertIn(key_source, th.KEY_SOURCES)
            with self.assertRaises(th.SourceError):
                th.filter_sources([key_source])
        self.assertEqual(set(th._FETCHERS), set(th.FREE_SOURCES))
        called = []

        def fetcher(url, timeout):
            called.append(url)
            return {"status": 200, "text": "", "error": ""}

        with self.assertRaises(osint.OsintError) as ctx:
            th.run_harvest("example.com", sources=["shodan"],
                           fetcher=fetcher, lookup=fake_lookup, delay=0,
                           limit=5)
        self.assertIn("Key wala source band hai", str(ctx.exception))
        self.assertEqual(called, [])


# ====================================================== 2. Harvest parsing
class HarvestParsingTests(Base):
    def test_parsers_with_fake_data(self):
        crt = th.parse_crtsh(json.dumps([
            {"name_value": "www.example.com\n*.api.example.com\nevil.com"},
        ]), "example.com")
        self.assertEqual(crt, ["api.example.com", "www.example.com"])
        cert = th.parse_certspotter(json.dumps([
            {"dns_names": ["a.example.com", "*.b.example.com", "other.com"]},
        ]), "example.com")
        self.assertEqual(cert, ["a.example.com", "b.example.com"])
        self.assertEqual(
            th.parse_commoncrawl(
                json.dumps({"url": "https://cdn.example.com/a"}) + "\n"
                + "not json\n", "example.com"),
            ["cdn.example.com"])
        self.assertEqual(
            th.parse_hackertarget(
                "mail.example.com,93.184.216.34\nother.com,1.1.1.1\n",
                "example.com"),
            ["mail.example.com"])
        self.assertEqual(
            th.parse_wayback(
                "https://old.example.com/x\nhttps://other.com/y\n",
                "example.com"),
            ["old.example.com"])
        self.assertEqual(
            th.parse_robtex(
                '{"rrtype":"A","rrdata":"93.184.216.34"}\n',
                "example.com"),
            ["93.184.216.34"])
        self.assertEqual(
            th.parse_duckduckgo(json.dumps({
                "RelatedTopics": [{
                    "FirstURL": "https://search.example.com/x",
                    "Text": "search.example.com"}]}), "example.com"),
            ["search.example.com"])
        self.assertEqual(
            th.parse_mojeek(
                "<a href='https://mojeek.example.com/x'>x</a>",
                "example.com"),
            ["mojeek.example.com"])

    def test_dns_source_extracts_hosts_and_records(self):
        result = th.fetch_dns("example.com", timeout=2,
                              lookup=fake_lookup)
        self.assertEqual(result["status"], "ok")
        self.assertIn("ns1.example.com", result["hosts"])
        self.assertIn("mail.example.com", result["hosts"])
        self.assertIn("spf.example.com", result["hosts"])
        self.assertEqual(result["records"]["A"], ["93.184.216.34"])
        self.assertIn("dns.google", result["link"])

    def test_subdomains_aggregates_links_limit_delay_timeout(self):
        lines = []
        sleeps = []
        seen_timeouts = []

        def fetcher(url, timeout):
            seen_timeouts.append(timeout)
            return fake_fetcher(url, timeout)

        def lookup(domain, timeout):
            seen_timeouts.append(timeout)
            return fake_lookup(domain, timeout)

        result = osint_addons.run_subdomains(
            "example.com", limit=50, delay=0.5, timeout=3,
            fetcher=fetcher, lookup=lookup,
            sleeper=sleeps.append, stream=lines.append)
        hosts = {item["host"] for item in result["hosts"]}
        for host in ("www.example.com", "api.example.com",
                     "cert.example.com", "cdn.example.com",
                     "mail.example.com", "old.example.com",
                     "search.example.com", "mojeek.example.com",
                     "ns1.example.com", "spf.example.com"):
            self.assertIn(host, hosts)
        self.assertEqual(result["kind"], "osint-subdomains")
        self.assertIn("Free source: crtsh", "\n".join(lines))
        for item in result["hosts"]:
            self.assertTrue(item["link"].startswith("http"))
            self.assertTrue(item["sources"])
        for source in result["sources"]:
            self.assertTrue(source["link"].startswith("http"))
            self.assertIn(source["status"], ("ok", "not found", "error",
                                             "blocked", "rate-limited"))
        # 9 free sources -> 8 sleeps when delay is on.
        self.assertEqual(len(sleeps), len(th.FREE_SOURCES) - 1)
        self.assertTrue(all(value == 0.5 for value in sleeps))
        self.assertTrue(seen_timeouts)
        self.assertTrue(all(value == 3.0 for value in seen_timeouts))

    def test_limit_caps_results(self):
        result = osint_addons.run_subdomains(
            "example.com", limit=2, delay=0, timeout=2,
            fetcher=fake_fetcher, lookup=fake_lookup,
            sleeper=lambda _s: None, stream=lambda _l: None)
        self.assertEqual(len(result["hosts"]), 2)
        for source in result["sources"]:
            self.assertLessEqual(len(source["hosts"]), 2)

    def test_harvest_adds_pages_and_spiderfoot_modules(self):
        result = osint_addons.run_harvest(
            "example.com", limit=5, delay=0, timeout=2,
            fetcher=fake_fetcher, lookup=fake_lookup,
            searcher=fake_search, sleeper=lambda _s: None,
            stream=lambda _l: None, module_deps=fake_module_deps())
        self.assertTrue(result["pages"])
        for page in result["pages"]:
            self.assertTrue(page["link"].startswith("http"))
        modules = result["modules"]
        for name in ("dns_resolve", "reverse_dns", "whois", "ssl_cert",
                     "page_title_meta", "page_info", "robots", "sitemap",
                     "http_headers", "email_format", "search_results"):
            self.assertIn(name, modules)
            self.assertTrue(modules[name]["link"].startswith("http"))
        text = osint_addons.format_harvest(result)
        self.assertIn("SpiderFoot free modules", text)
        self.assertIn("Public pages", text)
        self.assertIn("https://example.com/about", text)

    def test_spiderfoot_module_helpers(self):
        info = sf.page_info(
            "<form method='post'><input type='password'>"
            "<script src='https://cdn.example.com/a.js'></script>")
        self.assertIn("URL_FORM", info["types"])
        self.assertIn("URL_PASSWORD", info["types"])
        self.assertIn("URL_JAVASCRIPT", info["types"])
        self.assertEqual(info["external_js"], ["https://cdn.example.com/a.js"])
        self.assertEqual(
            sf.strange_headers([("Server", "x"), ("X-Weird", "1")]),
            [{"header": "X-Weird", "value": "1"}])
        self.assertEqual(sf.extract_robots_disallow(
            "User-agent: *\nDisallow: /private\n"), ["/private"])
        hints = sf.email_format_hints(
            "example.com", fetcher=lambda _u, _t: {
                "status": 200,
                "text": "John.Doe@example.com info@example.com"})
        self.assertEqual(hints["status"], "found")
        self.assertEqual(hints["patterns"],
                         ["first.last", "generic"])
        self.assertNotIn("john.doe", json.dumps(hints).lower())
        self.assertIn("email-format.com", hints["link"])


# ========================================================= 3. Self-check
class SelfCheckTests(Base):
    def test_refuses_non_self_before_any_probe(self):
        calls = []

        def probe(url, timeout):
            calls.append(url)
            return {"status": 200, "text": "", "error": ""}

        with self.assertRaises(osint.OsintError) as ctx:
            osint_addons.run_self_username(
                "someone_else", confirm=lambda _q: True, probe=probe)
        self.assertIn("sirf apna data", str(ctx.exception))
        with self.assertRaises(osint.OsintError) as ctx:
            osint_addons.run_self_email(
                "other@example.com", confirm=lambda _q: True, probe=probe)
        self.assertIn("sirf apna data", str(ctx.exception))
        self.assertEqual(calls, [])

        config.SELF = ["myuser", "me@example.com"]
        with self.assertRaises(osint.OsintError):
            osint_addons.run_self_username(
                "not_me", confirm=lambda _q: True, probe=probe)
        with self.assertRaises(osint.OsintError):
            osint_addons.run_self_email(
                "not_me@example.com", confirm=lambda _q: True, probe=probe)
        self.assertEqual(calls, [])

    def test_asks_own_data_question_and_cancel(self):
        config.SELF = ["myuser"]
        asked = []

        def confirm(question):
            asked.append(question)
            return True

        osint_addons.run_self_username(
            "myuser", confirm=confirm, limit=1,
            probe=lambda _u, _t: {"status": 404, "text": "", "error": ""})
        self.assertIn("Ye tumhara apna username hai", asked[0])
        with self.assertRaises(osint.OsintError) as ctx:
            osint_addons.run_self_username(
                "myuser", confirm=lambda _q: False, limit=1,
                probe=lambda _u, _t: {"status": 404, "text": "",
                                      "error": ""})
        self.assertIn("sirf apna data", str(ctx.exception).lower())

    def test_username_statuses_links_delay_limit_timeout(self):
        config.SELF = ["myuser"]
        seen = []
        timeouts = []
        sleeps = []

        def probe(url, timeout):
            seen.append(url)
            timeouts.append(timeout)
            if "github.com" in url:
                return {"status": 200, "text": "myuser profile", "error": ""}
            if "gitlab.com" in url:
                return {"status": 404, "text": "Page not found",
                        "error": "HTTP 404"}
            if "reddit.com" in url:
                return {"status": 200, "text": "{\"name\":\"myuser\"}",
                        "error": ""}
            if "keybase.io" in url:
                return {"status": 200, "text": "myuser", "error": ""}
            if "dev.to" in url:
                return {"status": 404, "text": "", "error": "HTTP 404"}
            if "news.ycombinator.com" in url:
                return {"status": 200, "text": "No such user.", "error": ""}
            if "medium.com" in url:
                return {"status": 200,
                        "text": "Please complete the captcha", "error": ""}
            if "mastodon.social" in url:
                return {"status": 0, "text": "", "error": "timeout"}
            if "about.me" in url:
                return {"status": 200, "text": "myuser", "error": ""}
            if "instagram.com" in url:
                return {"status": 200,
                        "text": "Please sign in to continue", "error": ""}
            return {"status": 404, "text": "", "error": ""}

        result = osint_addons.run_self_username(
            "myuser", confirmed=True, limit=10, delay=0.2, timeout=4,
            probe=probe, sleeper=sleeps.append,
            stream=lambda _l: None)
        self.assertEqual(result["kind"], "self-username")
        self.assertEqual(result["checked"], 10)
        statuses = {item["site"]: item["status"]
                    for item in result["results"]}
        self.assertEqual(statuses["GitHub"], "found")
        self.assertEqual(statuses["GitLab"], "not found")
        self.assertEqual(statuses["Reddit"], "found")
        self.assertEqual(statuses["Hacker News"], "not found")
        self.assertEqual(statuses["Medium"], "blocked")
        self.assertEqual(statuses["Mastodon"], "unknown")
        self.assertEqual(statuses["About.me"], "found")
        self.assertEqual(statuses["Instagram"], "blocked")
        for item in result["results"]:
            self.assertTrue(item["link"].startswith("http"))
        self.assertEqual(len(sleeps), 9)
        self.assertTrue(all(value == 0.2 for value in sleeps))
        self.assertTrue(all(value == 4.0 for value in timeouts))
        self.assertEqual(result["found_count"], 4)
        self.assertEqual(result["blocked_count"], 2)

        seen[:] = []
        limited = osint_addons.run_self_username(
            "myuser", confirmed=True, limit=2, delay=0, timeout=2,
            probe=probe, sleeper=lambda _s: None, stream=lambda _l: None)
        self.assertEqual(limited["checked"], 2)
        self.assertEqual(len(seen), 2)

    def test_email_found_not_found_captcha_and_hash(self):
        config.SELF = ["me@example.com"]
        digest = hashlib.md5(b"me@example.com").hexdigest()
        seen = []

        def probe(url, timeout):
            seen.append(url)
            if "gravatar.com" in url:
                return {"status": 200, "text": "{}", "error": ""}
            if "keybase.io" in url:
                return {"status": 200,
                        "text": "{\"them\":[{\"username\":\"me\"}]}",
                        "error": ""}
            if "github.com" in url:
                return {"status": 200,
                        "text": "Email is already taken", "error": ""}
            return {"status": 404, "text": "", "error": ""}

        result = osint_addons.run_self_email(
            "me@example.com", confirmed=True, limit=3, delay=0,
            timeout=2, probe=probe, sleeper=lambda _s: None,
            stream=lambda _l: None)
        self.assertTrue(any(digest in url for url in seen))
        statuses = {item["site"]: item["status"]
                    for item in result["results"]}
        self.assertEqual(statuses, {"Gravatar": "found",
                                    "Keybase": "found",
                                    "GitHub signup": "found"})
        self.assertEqual(result["found_count"], 3)
        for item in result["results"]:
            self.assertTrue(item["link"].startswith("http"))

        def absent(url, timeout):
            if "gravatar.com" in url:
                return {"status": 404, "text": "", "error": "HTTP 404"}
            if "keybase.io" in url:
                return {"status": 200, "text": "{\"them\":[]}",
                        "error": ""}
            return {"status": 200, "text": "Email is available",
                    "error": ""}

        absent_result = osint_addons.run_self_email(
            "me@example.com", confirmed=True, limit=3, delay=0,
            timeout=2, probe=absent, sleeper=lambda _s: None,
            stream=lambda _l: None)
        self.assertEqual(absent_result["found_count"], 0)
        self.assertEqual(absent_result["not_found_count"], 3)

        def captcha(url, timeout):
            if "gravatar.com" in url:
                return {"status": 200, "text": "captcha", "error": ""}
            return {"status": 404, "text": "", "error": "HTTP 404"}

        blocked = osint_addons.run_self_email(
            "me@example.com", confirmed=True, limit=3, delay=0,
            timeout=2, probe=captcha, sleeper=lambda _s: None,
            stream=lambda _l: None)
        self.assertEqual(blocked["results"][0]["status"], "blocked")
        self.assertEqual(blocked["checked"], 3)


# ============================================ 4. Options, CLI, GUI, JSON
class RouteTests(Base):
    def test_options_parse_and_errors(self):
        words, options = osint_addons.parse_options(
            "example.com --limit 5 --delay 0 --timeout 2 --json")
        self.assertEqual(words, ["example.com"])
        self.assertEqual(options["limit"], 5)
        self.assertEqual(options["delay"], 0.0)
        self.assertEqual(options["timeout"], 2.0)
        self.assertTrue(options["json"])
        for bad in ("example.com --limit 0", "example.com --delay -1",
                    "example.com --timeout 0", "example.com --bad",
                    "example.com --limit"):
            with self.subTest(bad=bad):
                with self.assertRaises(osint.OsintError):
                    osint_addons.parse_options(bad)

    def test_json_shape_and_format(self):
        result = osint_addons.run_subdomains(
            "example.com", limit=2, delay=0, timeout=2,
            fetcher=fake_fetcher, lookup=fake_lookup,
            sleeper=lambda _s: None, stream=lambda _l: None)
        payload = osint_addons.to_json(result)
        parsed = json.loads(payload)
        self.assertEqual(parsed["kind"], "osint-subdomains")
        self.assertEqual(parsed["domain"], "example.com")
        self.assertIn("options", parsed)
        self.assertIn("sources", parsed)
        self.assertIn("hosts", parsed)
        for item in parsed["hosts"]:
            self.assertIn("link", item)
        text = osint_addons.format_subdomains(result)
        self.assertIn("OSINT subdomains: example.com", text)
        self.assertIn("Found:", text)

    def test_cli_routes_and_json(self):
        fake_result = {
            "kind": "osint-subdomains", "domain": "example.com",
            "sources": [], "hosts": [], "ips": [], "pages": [],
            "modules": {},
        }
        with mock.patch.object(cli.osint_addons, "run_subdomains",
                               return_value=fake_result) as run:
            output, code = self.capture(lambda: cli.handle(
                "osint subdomains example.com --limit 2 --delay 0 "
                "--timeout 2 --json", {}))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["domain"], "example.com")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["limit"], 2)
        self.assertEqual(kwargs["delay"], 0.0)
        self.assertEqual(kwargs["timeout"], 2.0)
        run.assert_called_once()

        with mock.patch.object(cli.osint_addons, "run_harvest",
                               return_value=dict(fake_result,
                                                 kind="osint-harvest")):
            output, code = self.capture(
                lambda: cli.handle("osint harvest example.com", {}))
        self.assertIn("OSINT subdomains", output)
        self.assertEqual(code, 0)

        self_result = {
            "kind": "self-username", "username": "myuser",
            "checked": 1, "limit": 1,
            "results": [{"site": "GitHub", "status": "found",
                         "link": "https://github.com/myuser"}],
            "found": [{"site": "GitHub", "status": "found",
                       "link": "https://github.com/myuser"}],
            "found_count": 1, "not_found_count": 0, "blocked_count": 0,
            "unknown_count": 0,
        }
        with mock.patch.object(cli.osint_addons, "run_self_username",
                               return_value=self_result) as run:
            output, code = self.capture(lambda: cli.handle(
                "osint self check-username myuser --confirm", {}))
        self.assertIn("Self-check username", output)
        self.assertTrue(run.call_args.kwargs["confirmed"])
        self.assertEqual(code, 0)

        email_result = dict(self_result, kind="self-email",
                            email="me@example.com")
        with mock.patch.object(cli.osint_addons, "run_self_email",
                               return_value=email_result) as run:
            output, code = self.capture(lambda: cli.handle(
                "osint self check-email me@example.com --confirm --json",
                {}))
        self.assertEqual(json.loads(output)["kind"], "self-email")
        self.assertEqual(code, 0)

    def test_help_version_banner_and_self_help(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        output, _ = self.capture(lambda: cli.handle("help", {}))
        for word in ("osint subdomains", "osint harvest",
                     "check-username", "check-email"):
            self.assertIn(word, output)
        output, _ = self.capture(lambda: cli.handle("osint", {}))
        self.assertIn("crt.sh", output)
        self.assertIn("config.SELF", output)
        output, _ = self.capture(lambda: cli.handle("osint self", {}))
        self.assertIn("sirf apna data", output)

    def test_gui_routes_panel_and_stream_hook(self):
        self.assertEqual(
            gui_core.route("/osint subdomains example.com"),
            ("command", "osint subdomains example.com"))
        panel = gui_core.OsintPanel()
        self.assertIn("No OSINT result", panel.format(None))
        text = panel.format({
            "kind": "osint-subdomains", "domain": "example.com",
            "hosts": [{"host": "www.example.com",
                       "link": "https://crt.sh/?q=example.com"}],
            "ips": [], "pages": [], "modules": {},
        })
        self.assertIn("example.com", text)
        self.assertIn("www.example.com", text)
        self.assertIn("crt.sh", text)
        self_text = panel.format({
            "kind": "self-email", "email": "me@example.com",
            "checked": 1, "found_count": 1, "blocked_count": 0,
            "results": [{"site": "Gravatar", "status": "found",
                         "link": "https://en.gravatar.com/x.json"}],
        })
        self.assertIn("Self-check email", self_text)
        self.assertIn("Gravatar", self_text)

        engine = gui_core.GuiEngine({}, "pw", interactive=True)
        callback = osint_addons._STREAM["callback"]
        self.assertIs(callback.__self__, engine)
        engine.stop()
        self.assertIsNone(osint_addons._STREAM["callback"])


if __name__ == "__main__":
    unittest.main()
