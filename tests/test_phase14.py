"""Tests for Phase 14: Deep Research + OSINT public records.

No network and no display. WHOIS, DNS, headers, certificate, robots and
sitemap parsing use fake data. Research uses a fake searcher and reader.
"""

import io
import json
import re
import shutil
import socket
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    cli, config, gui_core, osint, research,
)

PAGES = {
    "https://a.example.com/page":
        "Example Topic 3.12 is the latest stable release. "
        "Example Topic is a public project.",
    "https://b.example.com/page":
        "Example Topic 3.12 is the latest stable release. "
        "Example Topic is a public project.",
    "https://c.example.com/page":
        "Example Topic 2.7 is the latest stable release. "
        "Example Topic is a public project.",
}


def fake_searcher(_query, _count):
    return {"results": [
        {"title": "Page " + url, "url": url,
         "snippet": "Example Topic public project"}
        for url in PAGES
    ]}


def fake_reader(url):
    text = PAGES.get(url, "Example Topic is a public project.")
    return {"title": "Page " + url, "url": url, "final_url": url,
            "text": text, "via": "fake"}


def dns_response(qtype, value, txid=0x1234):
    header = struct.pack(">HHHHHH", txid, 0x8180, 1, 1, 0, 0)
    question = osint._encode_name("example.com") + struct.pack(">HH", qtype, 1)
    answer_name = b"\xc0\x0c"
    if qtype == 1:
        rdata = socket.inet_aton(value)
    elif qtype == 28:
        rdata = socket.inet_pton(socket.AF_INET6, value)
    elif qtype in (2, 5):
        rdata = osint._encode_name(value)
    elif qtype == 15:
        rdata = struct.pack(">H", 10) + osint._encode_name(value)
    elif qtype == 16:
        rdata = bytes([len(value)]) + value.encode("utf-8")
    else:
        raise ValueError("unsupported qtype")
    answer = (answer_name + struct.pack(">HHIH", qtype, 1, 300, len(rdata))
              + rdata)
    return header + question + answer


class FakeHeaders:
    def __init__(self, pairs):
        self._pairs = pairs

    def items(self):
        return list(self._pairs)


class FakeReply:
    status = 200

    def __init__(self, url, pairs):
        self._url = url
        self.headers = FakeHeaders(pairs)

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave14-"))
        self._saved = (
            config.DATA_DIR, config.DATA_FILE, config.LOG_FILE,
            config.REPORTS_DIR, config.GLOBAL_RULES_FILE,
            config.OSINT_TIMEOUT, config.RESEARCH_HOST_DELAY,
            config.RESEARCH_MAX_PER_HOST,
        )
        config.DATA_DIR = self.temp / "data"
        config.DATA_DIR.mkdir()
        config.DATA_FILE = config.DATA_DIR / "wave_data.json"
        config.LOG_FILE = config.DATA_DIR / "actions.log"
        config.REPORTS_DIR = self.temp / "reports"
        config.GLOBAL_RULES_FILE = self.temp / "WAVE_RULES.md"
        config.OSINT_TIMEOUT = 1
        config.RESEARCH_HOST_DELAY = 0
        config.RESEARCH_MAX_PER_HOST = 3
        research.set_stream(None)

    def tearDown(self):
        (config.DATA_DIR, config.DATA_FILE, config.LOG_FILE,
         config.REPORTS_DIR, config.GLOBAL_RULES_FILE,
         config.OSINT_TIMEOUT, config.RESEARCH_HOST_DELAY,
         config.RESEARCH_MAX_PER_HOST) = self._saved
        research.set_stream(None)
        shutil.rmtree(self.temp, ignore_errors=True)

    def run_research(self, topic="Example Topic", **kwargs):
        kwargs.setdefault("searcher", fake_searcher)
        kwargs.setdefault("reader", fake_reader)
        kwargs.setdefault("robots_checker", lambda _url: True)
        kwargs.setdefault("host_delay", 0)
        kwargs.setdefault("sleeper", lambda _seconds: None)
        kwargs.setdefault("report_dir", self.temp / "reports")
        return research.run(topic, **kwargs)

    def capture(self, func):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            result = func()
        return buffer.getvalue(), result


# ============================================================ 1. Safety
class SafetyTests(Base):
    def test_research_refuses_non_public_topics(self):
        topics = [
            "leaked database dump of example.com",
            "pastebin dump of passwords",
            "breach data for example.com",
            "private profile of John",
            "home address of John",
            "phone number of John",
            "email of John",
            "doxx John",
        ]
        for topic in topics:
            with self.subTest(topic=topic):
                with self.assertRaises(research.ResearchError) as ctx:
                    research.run(topic, searcher=fake_searcher,
                                 reader=fake_reader, save=False)
                self.assertIn("public sources only",
                              str(ctx.exception).lower())

    def test_public_professional_topic_is_allowed(self):
        self.assertEqual(
            research.check_topic("public profile of OpenAI CEO"),
            "public profile of OpenAI CEO")

    def test_osint_refuses_personal_and_private_targets(self):
        for target in ("john@example.com", "leaked database",
                       "private profile"):
            with self.subTest(target=target):
                with self.assertRaises(osint.OsintError) as ctx:
                    osint.check_public_request(target)
                self.assertIn("public sources only",
                              str(ctx.exception).lower())
        with self.assertRaises(osint.OsintError):
            osint.normalise_domain("127.0.0.1")
        with self.assertRaises(osint.OsintError):
            osint.normalise_url("http://localhost/private")
        with self.assertRaises(osint.OsintError):
            osint.normalise_url("http://192.168.1.5/")

    def test_whois_drops_personal_contact_fields(self):
        text = "\n".join([
            "Registrar: Example Registrar",
            "Creation Date: 1995-08-14",
            "Registry Expiry Date: 2030-08-13",
            "Name Server: NS1.EXAMPLE.COM",
            "Name Server: NS2.EXAMPLE.COM",
            "Domain Status: clientTransferProhibited https://icann.org/epp",
            "Registrant Organization: Example Org",
            "Registrant Country: US",
            "Registrant Name: Private Person",
            "Registrant Street: 123 Secret Road",
            "Registrant Email: secret@example.com",
            "Registrant Phone: +1 555 123 4567",
        ])
        fields = osint.parse_whois(text)
        self.assertEqual(fields["registrar"], "Example Registrar")
        self.assertEqual(fields["created"], "1995-08-14")
        self.assertEqual(fields["expires"], "2030-08-13")
        self.assertEqual(fields["name_servers"],
                         ["ns1.example.com", "ns2.example.com"])
        self.assertIn("CLIENTTRANSFERPROHIBITED", fields["statuses"])
        self.assertEqual(fields["registrant_org"], "Example Org")
        self.assertEqual(fields["country"], "US")
        dumped = json.dumps(fields)
        self.assertNotIn("secret@example.com", dumped)
        self.assertNotIn("555 123 4567", dumped)
        self.assertNotIn("Secret Road", dumped)

    def test_personal_details_are_redacted_from_report(self):
        page = ("Example Topic contact john@example.com or "
                "+1 555 123 4567 for details.")
        report = self.run_research(
            sources=1,
            searcher=lambda _q, _c: {"results": [
                {"title": "Contact", "url": "https://a.example.com/page"}]},
            reader=lambda _url: {"title": "Contact",
                                 "url": "https://a.example.com/page",
                                 "final_url": "https://a.example.com/page",
                                 "text": page})
        text = Path(report["report_path"]).read_text(encoding="utf-8")
        self.assertNotIn("john@example.com", text)
        self.assertNotIn("555 123 4567", text)
        self.assertIn("[redacted]", text)


# ============================================================ 2. OSINT parsing
class OsintParsingTests(Base):
    def test_whois_referral_and_parse(self):
        calls = []

        def fake_query(server, domain, _timeout):
            calls.append((server, domain))
            if server == "whois.iana.org":
                return "refer: whois.example.test\n"
            return ("Registrar: Example Registrar\n"
                    "Creation Date: 1995-08-14\n"
                    "Name Server: NS1.EXAMPLE.COM\n")

        data = osint.whois("example.com", query=fake_query)
        self.assertEqual(data["server"], "whois.example.test")
        self.assertEqual(data["domain"], "example.com")
        self.assertEqual(data["fields"]["registrar"], "Example Registrar")
        self.assertEqual(data["fields"]["name_servers"],
                         ["ns1.example.com"])
        self.assertEqual(calls[0][0], "whois.iana.org")
        self.assertIn("lookup.icann.org", data["link"])

    def test_dns_parse_and_lookup(self):
        values = {
            1: "93.184.216.34",
            28: "2606:2800:220:1:248:1893:25c8:1946",
            2: "ns1.example.com",
            5: "example.com",
            15: "mail.example.com",
            16: "v=spf1 -all",
        }
        for qtype, value in values.items():
            with self.subTest(qtype=qtype):
                parsed = osint.parse_dns_response(
                    dns_response(qtype, value))
                self.assertEqual(parsed["rcode"], 0)
                self.assertEqual(len(parsed["answers"]), 1)
                expected = ("10 " + value) if qtype == 15 else value
                self.assertEqual(parsed["answers"][0]["value"], expected)

        def fake_exchange(_server, packet, _timeout):
            qtype = struct.unpack(">H", packet[-4:-2])[0]
            txid = struct.unpack(">H", packet[:2])[0]
            return dns_response(qtype, values[qtype], txid)

        data = osint.dns_lookup("example.com", exchange=fake_exchange)
        self.assertEqual(data["records"]["A"], ["93.184.216.34"])
        self.assertEqual(data["records"]["MX"], ["10 mail.example.com"])
        self.assertEqual(data["records"]["TXT"], ["v=spf1 -all"])
        self.assertIn("dns.google", data["link"])

    def test_headers_summary_and_http(self):
        pairs = [
            ("Server", "ExampleServer"),
            ("Content-Type", "text/html"),
            ("Strict-Transport-Security", "max-age=31536000"),
            ("X-Frame-Options", "DENY"),
        ]
        summary = osint.summarise_headers(pairs)
        self.assertEqual(summary["count"], 4)
        self.assertEqual(summary["selected"]["server"], "ExampleServer")
        self.assertIn("strict-transport-security", summary["security"])
        self.assertIn("content-security-policy",
                      summary["missing_security"])

        reply = FakeReply("https://example.com/", pairs)
        with mock.patch.object(osint.urllib.request, "urlopen",
                               return_value=reply):
            data = osint.http_headers("https://example.com/")
        self.assertEqual(data["status"], 200)
        self.assertEqual(data["final_url"], "https://example.com/")
        self.assertEqual(data["security"]["x-frame-options"], "DENY")
        self.assertEqual(data["link"], "https://example.com/")

    def test_certificate_parse_and_fetch(self):
        cert = {
            "subject": ((("commonName", "example.com"),),),
            "issuer": ((("organizationName", "Example CA"),),
                       (("commonName", "Example CA Root"),)),
            "notBefore": "Jan  1 00:00:00 2025 GMT",
            "notAfter": "Jan  1 00:00:00 2030 GMT",
            "subjectAltName": (("DNS", "example.com"),
                               ("DNS", "www.example.com")),
            "serialNumber": "ABC123",
        }
        info = osint.parse_cert_info(cert)
        self.assertEqual(info["subject"]["commonName"], "example.com")
        self.assertEqual(info["issuer"]["organizationName"], "Example CA")
        self.assertEqual(info["san"], ["DNS:example.com",
                                       "DNS:www.example.com"])
        self.assertGreater(info["days_left"], 0)

        data = osint.certificate(
            "example.com", fetcher=lambda _host, _port, _timeout: cert)
        self.assertEqual(data["domain"], "example.com")
        self.assertEqual(data["link"], "https://example.com/")
        self.assertEqual(data["serial"], "ABC123")

    def test_robots_sitemap_and_meta_parse(self):
        robots_text = "\n".join([
            "User-agent: *",
            "Disallow: /private",
            "Allow: /public",
            "Sitemap: https://example.com/sitemap.xml",
            "Crawl-delay: 2",
        ])
        parsed = osint.parse_robots(robots_text)
        self.assertEqual(parsed["disallow"], ["/private"])
        self.assertEqual(parsed["allow"], ["/public"])
        self.assertEqual(parsed["sitemaps"],
                         ["https://example.com/sitemap.xml"])
        self.assertEqual(parsed["crawl_delay"], 2.0)
        self.assertTrue(osint.robots_allowed(
            robots_text, "https://example.com/public/page"))
        self.assertFalse(osint.robots_allowed(
            robots_text, "https://example.com/private/page"))

        xml = """<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://example.com/</loc></url>
          <url><loc>https://example.com/about</loc></url>
        </urlset>"""
        self.assertEqual(osint.parse_sitemap(xml),
                         ["https://example.com/",
                          "https://example.com/about"])

        html = """<html><head><title>Example Page</title>
        <meta name="description" content="Public description">
        <meta property="og:title" content="OG title">
        <meta property="og:site_name" content="Example">
        <link rel="canonical" href="https://example.com/">
        </head><body>Hello</body></html>"""
        meta = osint.parse_meta(html)
        self.assertEqual(meta["title"], "Example Page")
        self.assertEqual(meta["description"], "Public description")
        self.assertEqual(meta["og_title"], "OG title")
        self.assertEqual(meta["og_site_name"], "Example")
        self.assertEqual(meta["canonical"], "https://example.com/")


# ============================================================ 3. Research
class ResearchTests(Base):
    def test_plan_questions_and_source_count(self):
        plan = research.make_plan("Example Topic", deep=False, sources=2)
        self.assertEqual(plan["sources"], 2)
        self.assertEqual(len(plan["questions"]), 4)
        self.assertEqual(plan["domain"], "")
        deep = research.make_plan("Example Topic", deep=True)
        self.assertEqual(deep["sources"], config.RESEARCH_DEEP_SOURCES)
        self.assertEqual(len(deep["questions"]), 7)
        domain = research.make_plan("example.com", sources=3)
        self.assertEqual(domain["domain"], "example.com")
        self.assertIn("WHOIS", " ".join(domain["questions"]))
        self.assertIn("example.com", domain["search_queries"])

    def test_parse_args(self):
        options = research.parse_args(
            "Example Topic --deep --sources 3")
        self.assertEqual(options["topic"], "Example Topic")
        self.assertTrue(options["deep"])
        self.assertEqual(options["sources"], 3)
        with self.assertRaises(research.ResearchError):
            research.parse_args("Example Topic --sources")
        with self.assertRaises(research.ResearchError):
            research.parse_args("Example Topic --bad")

    def test_report_has_questions_sources_and_claim_links(self):
        report = self.run_research(sources=2)
        self.assertEqual(report["kind"], "research")
        self.assertEqual(report["topic"], "Example Topic")
        self.assertEqual(len(report["sources"]), 2)
        self.assertTrue(report["questions"])
        self.assertTrue(report["claims"])
        for source in report["sources"]:
            self.assertTrue(source["link"].startswith("http"))
        for claim in report["claims"]:
            self.assertTrue(claim["link"].startswith("http"))
            self.assertIn(claim["source_id"], [
                item["id"] for item in report["sources"]])

        text = Path(report["report_path"]).read_text(encoding="utf-8")
        self.assertIn("# Research report: Example Topic", text)
        self.assertIn("## Plan", text)
        self.assertIn("### Questions", text)
        self.assertIn("## Sources", text)
        self.assertIn("## Findings", text)
        self.assertIn("## Match aur Mismatch", text)
        self.assertIn("## Conclusion", text)
        for claim in report["claims"]:
            self.assertIn(
                "Source: [{0}]({1})".format(claim["source_id"],
                                            claim["link"]), text)

    def test_match_and_mismatch(self):
        report = self.run_research(sources=3)
        self.assertTrue(report["matches"])
        self.assertTrue(report["mismatches"])
        text = Path(report["report_path"]).read_text(encoding="utf-8")
        self.assertIn("Sources agree on:", text)
        self.assertIn("Sources me farak:", text)
        self.assertIn("Mismatch:", " ".join(report["conclusion"]))
        self.assertIn("3.12", text)
        self.assertIn("2.7", text)

    def test_source_count_option_limits_pages(self):
        report = self.run_research(sources=2)
        pages = [item for item in report["sources"]
                 if item["kind"] == "page"]
        self.assertEqual(len(pages), 2)
        self.assertEqual(report["sources_wanted"], 2)

    def test_deep_mode_uses_more_questions(self):
        report = self.run_research(deep=True, sources=3)
        self.assertTrue(report["deep"])
        self.assertEqual(len(report["questions"]), 7)
        self.assertEqual(report["sources_wanted"], 3)

    def test_report_file_and_memory_note(self):
        with mock.patch.object(research.memory, "safe_add",
                               return_value=42) as add:
            report = self.run_research(sources=2)
        path = Path(report["report_path"])
        self.assertTrue(path.exists())
        self.assertRegex(path.name,
                         r"^research-example-topic-\d{8}\.md$")
        self.assertTrue(Path(report["json_path"]).exists())
        latest = research.latest_report()
        self.assertEqual(latest["topic"], "Example Topic")
        add.assert_called_once()
        _args, kwargs = add.call_args
        self.assertEqual(kwargs["kind"], "note")
        self.assertEqual(kwargs["source"], "research")
        self.assertIn("Example Topic", _args[0])
        self.assertIn(str(path), _args[0])

    def test_live_progress_stream(self):
        lines = []
        report = self.run_research(sources=2, stream=lines.append)
        self.assertTrue(report["sources"])
        joined = "\n".join(lines)
        self.assertIn("Research plan ready", joined)
        self.assertIn("Page khol raha hoon", joined)
        self.assertIn("Mila:", joined)
        self.assertIn("Report saved", joined)

    def test_captcha_stops_site_without_solving(self):
        calls = []

        def reader(url):
            calls.append(url)
            if "captcha" in url:
                return {"title": "Captcha", "url": url, "final_url": url,
                        "text": "Please complete the captcha to continue."}
            return fake_reader(url)

        def searcher(_query, _count):
            return {"results": [
                {"title": "Captcha", "url":
                 "https://captcha.example.com/page"},
                {"title": "Good", "url": "https://good.example.com/page"},
            ]}

        report = self.run_research(
            sources=2, searcher=searcher, reader=reader)
        self.assertEqual(len(report["sources"]), 1)
        self.assertEqual(calls.count("https://captcha.example.com/page"), 1)
        self.assertIn("CAPTCHA", " ".join(report["notes"]))
        self.assertIn("solve nahi", " ".join(report["notes"]))

    def test_robots_block_is_respected(self):
        def searcher(_query, _count):
            return {"results": [
                {"title": "Blocked", "url":
                 "https://blocked.example.com/page"},
                {"title": "Good", "url": "https://good.example.com/page"},
            ]}

        report = self.run_research(
            sources=2, searcher=searcher,
            robots_checker=lambda url: "blocked" not in url)
        self.assertEqual(len(report["sources"]), 1)
        self.assertIn("robots.txt ne mana",
                      " ".join(report["notes"]))

    def test_login_wall_page_is_skipped(self):
        def reader(url):
            if "login" in url:
                return {"title": "Login", "url": url, "final_url": url,
                        "text": "Please sign in to continue to view this page."}
            return fake_reader(url)

        def searcher(_query, _count):
            return {"results": [
                {"title": "Login", "url":
                 "https://login.example.com/page"},
                {"title": "Good", "url": "https://good.example.com/page"},
            ]}

        report = self.run_research(
            sources=2, searcher=searcher, reader=reader)
        self.assertEqual(len(report["sources"]), 1)
        self.assertIn("Login ke peeche", " ".join(report["notes"]))

    def test_rate_limit_per_host(self):
        def searcher(_query, _count):
            return {"results": [
                {"title": "One", "url": "https://same.example.com/one"},
                {"title": "Two", "url": "https://same.example.com/two"},
            ]}

        report = self.run_research(
            sources=2, searcher=searcher, max_per_host=1)
        self.assertEqual(len(report["sources"]), 1)
        self.assertIn("Rate limit", " ".join(report["notes"]))

    def test_no_sources_raises_clean_error(self):
        with self.assertRaises(research.ResearchError) as ctx:
            self.run_research(
                sources=2, searcher=lambda _q, _c: {"results": []})
        self.assertIn("Koi public source nahi mila", str(ctx.exception))

    def test_domain_topic_collects_public_records(self):
        records = {
            "whois": {
                "fields": {"registrar": "Example Registrar",
                           "created": "1995-08-14",
                           "expires": "2030-08-13",
                           "name_servers": ["ns1.example.com"],
                           "statuses": ["CLIENTTRANSFERPROHIBITED"],
                           "registrant_org": "Example Org",
                           "country": "US"},
                "link": "https://lookup.icann.org/en/lookup?q=example.com",
            },
            "dns": {
                "records": {"A": ["93.184.216.34"],
                            "MX": ["10 mail.example.com"]},
                "link": "https://dns.google/query?name=example.com",
            },
            "headers": {
                "status": 200,
                "final_url": "https://example.com/",
                "selected": {"server": "ExampleServer"},
                "security": {"strict-transport-security": "max-age=1"},
                "link": "https://example.com/",
            },
            "cert": {
                "subject": {"commonName": "example.com"},
                "issuer": {"organizationName": "Example CA"},
                "valid_to": "Jan  1 00:00:00 2030 GMT",
                "days_left": 100,
                "san": ["DNS:example.com"],
                "link": "https://example.com/",
            },
            "robots": {
                "found": True,
                "disallow": ["/private"],
                "sitemaps": ["https://example.com/sitemap.xml"],
                "url": "https://example.com/robots.txt",
                "link": "https://example.com/robots.txt",
            },
            "sitemap": {
                "found": True,
                "urls": ["https://example.com/"],
                "link": "https://example.com/sitemap.xml",
            },
        }

        def searcher(_query, _count):
            return {"results": [
                {"title": "Example", "url": "https://example.com/about"}]}

        report = self.run_research(
            "example.com", sources=1, searcher=searcher,
            osint_runner=lambda _domain: records)
        kinds = [item["kind"] for item in report["sources"]]
        for kind in ("whois", "dns", "headers", "cert", "robots",
                     "sitemap", "page"):
            self.assertIn(kind, kinds)
        self.assertEqual(report["domain"], "example.com")
        text = Path(report["report_path"]).read_text(encoding="utf-8")
        self.assertIn("WHOIS:", text)
        self.assertIn("DNS records:", text)
        self.assertIn("SSL certificate:", text)
        self.assertIn("robots.txt:", text)
        self.assertIn("sitemap.xml", text)


# ============================================================ 4. CLI + GUI
class RouteTests(Base):
    def test_version_banner_and_help(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        output, _result = self.capture(lambda: cli.handle("help", {}))
        self.assertIn("research", output)
        self.assertIn("osint", output)

    def test_cli_research_route(self):
        fake_report = {"sources": [{"id": "S1"}],
                       "report_path": "reports/x.md"}
        with mock.patch.object(cli.research, "run",
                               return_value=fake_report) as run:
            output, result = self.capture(
                lambda: cli.handle(
                    "research Example Topic --deep --sources 2", {}))
        run.assert_called_once_with("Example Topic", deep=True, sources=2)
        self.assertIn("Research done", output)
        self.assertIn("reports/x.md", output)
        self.assertEqual(result, 0)

    def test_cli_osint_route_and_help(self):
        data = {
            "domain": "example.com",
            "server": "whois.example.test",
            "fields": {"registrar": "Example Registrar",
                       "created": "1995-08-14", "expires": "2030-08-13",
                       "name_servers": ["ns1.example.com"],
                       "statuses": ["OK"], "registrant_org": "Example Org",
                       "country": "US"},
            "link": "https://lookup.icann.org/en/lookup?q=example.com",
        }
        with mock.patch.object(cli.osint, "whois", return_value=data):
            output, result = self.capture(
                lambda: cli.handle("osint whois example.com", {}))
        self.assertIn("WHOIS", output)
        self.assertIn("Example Registrar", output)
        self.assertEqual(result, 0)

        output, _result = self.capture(lambda: cli.handle("osint", {}))
        self.assertIn("public sources only", output)
        self.assertIn("osint dns", output)

    def test_gui_routes_and_panel(self):
        self.assertEqual(gui_core.route("/research Example Topic"),
                         ("command", "research Example Topic"))
        self.assertEqual(gui_core.route("/osint whois example.com"),
                         ("command", "osint whois example.com"))
        panel = gui_core.ResearchPanel()
        report = {
            "topic": "Example Topic", "date": "2026-12-15 10:00:00",
            "deep": True, "sources": [{"id": "S1"}],
            "questions": ["What is Example Topic?"],
            "conclusion": ["Main point (Source: [S1](https://x))"],
            "report_path": "reports/research-example-topic-20261215.md",
        }
        text = panel.format(report)
        self.assertIn("Example Topic", text)
        self.assertIn("Sources: 1", text)
        self.assertIn("deep", text)
        self.assertIn("reports/research-example-topic", text)
        self.assertIn("No research yet", panel.format(None))

    def test_gui_interactive_sets_and_clears_research_stream(self):
        engine = gui_core.GuiEngine({}, "pw", interactive=True)
        callback = research._STREAM["callback"]
        self.assertIs(callback.__self__, engine)
        self.assertEqual(callback.__func__, engine._stream_line.__func__)
        engine.stop()
        self.assertIsNone(research._STREAM["callback"])


if __name__ == "__main__":
    unittest.main()
