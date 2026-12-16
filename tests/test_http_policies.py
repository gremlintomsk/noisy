import threading
import time
import unittest
from contextlib import contextmanager
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from noisy import Crawler, HostPaused


@contextmanager
def local_site(respond):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, headers, body = respond(self)
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


class HTTPPolicyTest(unittest.TestCase):
    def setUp(self):
        self.crawler = Crawler()
        self.crawler.session.trust_env = False
        self.crawler.set_config(dict(root_urls=[], blacklisted_urls=[], user_agents=["Noisy"],
                                     timeout=False, min_sleep=0, max_sleep=0, max_depth=0))
        self.addCleanup(self.crawler.session.close)

    def test_revalidates_without_losing_links_and_scopes_headers_on_redirect(self):
        calls = []
        modified = "Wed, 16 Dec 2026 10:00:00 GMT"
        def respond(req):
            calls.append((req.path, req.headers.get("If-None-Match"), req.headers.get("If-Modified-Since")))
            if len(calls) == 1:
                return 200, {"Content-Type": "text/html", "ETag": '"v1"', "Last-Modified": modified}, b'<a href="/news">'
            if len(calls) == 2:
                return 304, {"ETag": '"v2"'}, b""
            if req.path == "/page":
                return 302, {"Location": "/other"}, b""
            return 200, {"Content-Type": "text/html"}, b""
        with local_site(respond) as base:
            self.assertEqual(self.crawler._page_links(base + "/page"), [base + "/news"])
            self.assertEqual(self.crawler._page_links(base + "/page"), [base + "/news"])
            self.crawler._page_links(base + "/page")
        self.assertEqual(calls, [("/page", None, None), ("/page", '"v1"', modified),
                                 ("/page", '"v2"', modified), ("/other", None, None)])

    def test_no_store_clears_previous_validator(self):
        seen = []
        def respond(req):
            seen.append(req.headers.get("If-None-Match"))
            headers = {"Content-Type": "text/html", "ETag": '"v1"'}
            if len(seen) == 2:
                headers["Cache-Control"] = "no-store"
            return 200, headers, b""
        with local_site(respond) as base:
            for _ in range(3):
                self.crawler._page_links(base)
        self.assertEqual(seen, [None, '"v1"', None])

    def test_rate_limit_skips_host_but_other_root_continues(self):
        hosts = []
        def respond(req):
            hostname = req.headers["Host"].split(":")[0]
            hosts.append(hostname)
            if hostname == "127.0.0.1":
                return 429, {"Retry-After": "120"}, b""
            return 429, {"Retry-After": "240"}, b""
        clock = [0]
        def sleep(seconds):
            clock[0] += seconds
        with local_site(respond) as base:
            self.crawler.set_option("root_urls", [base, base.replace("127.0.0.1", "localhost")])
            self.crawler.set_option("timeout", 121)
            with (patch("noisy.time.monotonic", side_effect=lambda: clock[0]),
                  patch("noisy.time.sleep", side_effect=sleep),
                  patch("noisy.random.choice", side_effect=lambda values: values[0])):
                self.crawler.crawl()
        self.assertEqual(hosts, ["127.0.0.1", "localhost", "127.0.0.1"])
        self.assertEqual(clock[0], 121)

    def test_retry_after_date_applies_to_redirects(self):
        paths = []
        def respond(req):
            paths.append(req.path)
            if req.path == "/redirect":
                return 302, {"Location": base + "/later"}, b""
            return 429, {"Retry-After": formatdate(time.time() + 120, usegmt=True)}, b""
        with local_site(respond) as base:
            self.crawler._page_links(base + "/limited")
            with self.assertRaises(HostPaused):
                self.crawler._page_links(base.replace("127.0.0.1", "localhost") + "/redirect")
        self.assertEqual(paths, ["/limited", "/redirect"])
