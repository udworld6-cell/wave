"""Tests for search parsing, page reading, redirects and the cache.

Run:  python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import config, web  # noqa: E402

SIMPLE_PAGE = """<!doctype html>
<html><head><title>Simple Page</title>
<style>body{color:red}</style>
<script>var secret = "chhupa hua";</script>
</head><body>
<nav><a href="/">Menu item</a></nav>
<header>Site header</header>
<main>
  <h1>Hello WAVE</h1>
  <p>Ye simple paragraph hai. Isme asli text hai.</p>
  <p>Dusra paragraph bhi hai.</p>
</main>
<footer>Footer text</footer>
</body></html>"""

HUGE_PAGE = (
    "<html><head><title>Big</title></head><body><p>"
    + ("bada text " * 4000)
    + "</p></body></html>"
)

LOGIN_PAGE = (
    "<html><head><title>Members</title></head><body>"
    "<p>Sign in to continue reading this article.</p></body></html>"
)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/simple":
            self._send(200, SIMPLE_PAGE)
        elif path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/simple")
            self.end_headers()
        elif path == "/js":
            self._send(200, "<html><head><title>App</title><script>"
                            "document.write('x')</script></head><body></body></html>")
        elif path == "/huge":
            self._send(200, HUGE_PAGE)
        elif path == "/login":
            self._send(200, LOGIN_PAGE)
        else:
            self._send(404, "<html><body>nahi mila</body></html>")

    def _send(self, status, body):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-web-"))
        self._data = config.DATA_DIR
        self._cache = config.WEB_CACHE_DIR
        config.DATA_DIR = self.temp
        config.WEB_CACHE_DIR = self.temp / "cache" / "web"

    def tearDown(self):
        config.DATA_DIR = self._data
        config.WEB_CACHE_DIR = self._cache

    def url(self, path):
        return "http://127.0.0.1:{0}{1}".format(self.port, path)

    # -- page reading ------------------------------------------------
    def test_readable_text_and_title(self):
        page = web.fetch(self.url("/simple"))
        self.assertEqual(page["title"], "Simple Page")
        self.assertIn("Hello WAVE", page["text"])
        self.assertIn("asli text", page["text"])

    def test_scripts_styles_and_menus_removed(self):
        page = web.fetch(self.url("/simple"))
        self.assertNotIn("chhupa hua", page["text"])
        self.assertNotIn("color:red", page["text"])
        self.assertNotIn("Menu item", page["text"])
        self.assertNotIn("Footer text", page["text"])

    def test_redirect_final_url(self):
        page = web.fetch(self.url("/redirect"))
        self.assertTrue(page["final_url"].endswith("/simple"))
        self.assertIn("Hello WAVE", page["text"])

    def test_size_cap(self):
        page = web.fetch(self.url("/huge"))
        self.assertLessEqual(len(page["text"]), web.TEXT_LIMIT + 10)
        self.assertIn("kata", page["note"])

    def test_login_page_needs_sign_in(self):
        with self.assertRaises(web.WebError) as caught:
            web.fetch(self.url("/login"))
        self.assertIn("sign-in", str(caught.exception))
        self.assertIn("wave login", caught.exception.fix)

    def test_http_404_clean_message(self):
        with self.assertRaises(web.WebError) as caught:
            web.fetch(self.url("/missing"))
        self.assertIn("404", str(caught.exception))

    # -- cache -------------------------------------------------------
    def test_cache_second_read(self):
        first = web.fetch(self.url("/simple"))
        second = web.fetch(self.url("/simple"))
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(first["text"], second["text"])

    def test_cache_expires(self):
        web.fetch(self.url("/simple"))
        import json
        files = list(config.WEB_CACHE_DIR.glob("*.json"))
        self.assertEqual(len(files), 1)
        entry = json.loads(files[0].read_text(encoding="utf-8"))
        entry["saved"] = 0
        files[0].write_text(json.dumps(entry), encoding="utf-8")
        self.assertIsNone(web._cache_get(self.url("/simple")))

    # -- javascript fallback decision --------------------------------
    def test_needs_js_true_for_empty_script_page(self):
        self.assertTrue(web._needs_js(
            "<html><script>boot()</script><body></body></html>", ""))

    def test_needs_js_false_for_full_text(self):
        self.assertFalse(web._needs_js("<html><body>x</body></html>", "word " * 200))

    # -- search parsing ----------------------------------------------
    def test_parse_duck(self):
        html = (
            '<div class="result"><a class="result__a" '
            'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa">'
            'Alpha result</a><a class="result__snippet">Snippet alpha.</a></div>'
        )
        results = web.parse_duck(html)
        self.assertEqual(results[0]["title"], "Alpha result")
        self.assertEqual(results[0]["url"], "https://example.com/a")
        self.assertEqual(results[0]["snippet"], "Snippet alpha.")

    def test_parse_bing(self):
        html = (
            '<ol><li class="b_algo"><h2><a href="https://example.com/b">'
            'Beta <strong>result</strong></a></h2>'
            '<div class="b_caption"><p>Snippet beta hai.</p></div></li></ol>'
        )
        results = web.parse_bing(html)
        self.assertEqual(results[0]["title"], "Beta result")
        self.assertEqual(results[0]["url"], "https://example.com/b")
        self.assertEqual(results[0]["snippet"], "Snippet beta hai.")

    def test_parse_bing_wrapped_link(self):
        import base64
        real = "https://example.com/deep"
        wrapped = "a1" + base64.urlsafe_b64encode(real.encode()).decode().rstrip("=")
        html = (
            '<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=' + wrapped
            + '">Gamma</a></h2><p>Gamma snippet.</p></li>'
        )
        results = web.parse_bing(html)
        self.assertEqual(results[0]["url"], real)

    def test_search_falls_back_to_bing(self):
        found = [{"title": "One", "url": "https://example.com/1", "snippet": "s"}]
        with mock.patch.object(web, "_search_duck",
                               side_effect=web.WebError("DuckDuckGo: block")), \
                mock.patch.object(web, "_search_bing", return_value=found):
            data = web.search("python", count=5, site="github.com")
        self.assertEqual(data["source"], "Bing")
        self.assertIn("site:github.com", data["query"])
        self.assertEqual(len(data["results"]), 1)

    def test_search_empty_says_nothing_found(self):
        with mock.patch.object(web, "_search_duck", return_value=[]), \
                mock.patch.object(web, "_search_bing", return_value=[]):
            data = web.search("koi cheez nahi")
        text = web.format_results(data)
        self.assertIn("0 results", text)
        self.assertIn("Kuch nahi mila", text)

    def test_result_count_capped(self):
        many = [{"title": str(i), "url": "https://e/{0}".format(i), "snippet": ""}
                for i in range(20)]
        with mock.patch.object(web, "_search_duck", return_value=many):
            data = web.search("x", count=99)
        self.assertEqual(len(data["results"]), web.MAX_RESULTS)

    def test_site_filter_added(self):
        with mock.patch.object(web, "_search_duck", return_value=[]) as duck, \
                mock.patch.object(web, "_search_bing", return_value=[]):
            web.search("asyncio", site="https://github.com/abc")
        self.assertIn("site:github.com", duck.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
