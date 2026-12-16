import unittest
from unittest.mock import patch

from noisy import Crawler, HostPaused
from test_http_policies import local_site


class StaticAssetsTest(unittest.TestCase):
    def setUp(self):
        self.crawler = Crawler()
        self.crawler.session.trust_env = False
        self.crawler.set_config(dict(load_static_assets=True, blacklisted_urls=[], user_agents=["test"],
                                     min_sleep=0, max_sleep=0))
        self.addCleanup(self.crawler.session.close)

    def test_selects_two_same_origin_assets_and_preserves_navigation(self):
        paths = []
        def respond(req):
            paths.append(req.path)
            if req.path == "/":
                html = (b'<base href="/static/"><a href="/news">news</a><script src="/code.js"></script>'
                        b'<img src="https://elsewhere.invalid/banner"><link rel="STYLESHEET" href="style">'
                        b'<link rel="stylesheet" href="extra"><img src="icon"><img src="again">')
                return 200, {"Content-Type": "text/html"}, html
            if req.path == "/static/style":
                return 200, {"Content-Type": "text/css"}, b"body{}"
            return 200, {"Content-Type": "image/png"}, b"picture"

        with local_site(respond) as base, self.assertLogs(level="INFO") as logs:
            self.assertEqual(self.crawler._page_links(base), [base + "/news"])
        self.assertEqual(paths, ["/", "/static/style", "/static/icon"])
        self.assertTrue(any("asset=image HTTP 200 bytes=7" in line for line in logs.output))

    def test_total_read_budget(self):
        def respond(req):
            if req.path == "/":
                return 200, {"Content-Type": "text/html"}, b'<link rel="stylesheet" href="/s"><img src="/i">'
            return 200, {"Content-Type": "text/css" if req.path == "/s" else "image/png"}, b"1234567"

        with local_site(respond) as base, patch("noisy.MAX_ASSET_BYTES", 10), self.assertLogs(level="INFO") as logs:
            self.crawler._page_links(base)
        self.assertTrue(any("asset=css HTTP 200 bytes=7" in line for line in logs.output))
        self.assertTrue(any("asset=image HTTP 200 bytes=3" in line for line in logs.output))

    def test_asset_redirect_is_not_followed_and_429_pauses_host(self):
        paths = []
        def respond(req):
            paths.append(req.path)
            if req.path == "/":
                return 200, {"Content-Type": "text/html"}, b'<link rel="stylesheet" href="/s"><img src="/i">'
            if req.path == "/s":
                return 302, {"Location": "/unexpected"}, b""
            return 429, {"Retry-After": "120"}, b""

        with local_site(respond) as base:
            self.crawler._page_links(base)
            with self.assertRaises(HostPaused):
                self.crawler._page_links(base)
        self.assertEqual(paths, ["/", "/s", "/i"])

    def test_disabled_profile_keeps_existing_link_behavior(self):
        paths = []
        def respond(req):
            paths.append(req.path)
            return 200, {"Content-Type": "text/html"}, b'<link rel="stylesheet" href="/s"><img src="/i">'
        self.crawler.set_option("load_static_assets", False)
        with local_site(respond) as base:
            self.assertEqual(self.crawler._page_links(base), [base + "/s"])
        self.assertEqual(paths, ["/"])
