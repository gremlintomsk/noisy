import io
import unittest
from unittest.mock import patch

from requests import ConnectionError, Response
from requests.adapters import HTTPAdapter
from requests.structures import CaseInsensitiveDict

from noisy import Crawler, DisallowedDestination, MAX_BODY


class TransportBody(io.BytesIO):
    def __init__(self, content=b"", readable=True):
        super().__init__(content)
        self.readable_body = readable

    def read(self, size=-1):
        if not self.readable_body:
            raise AssertionError("this body should be discarded")
        return super().read(size)


class CrawlerTest(unittest.TestCase):
    def setUp(self):
        self.crawler = Crawler()
        self.crawler.set_config(dict(root_urls=["https://example.org"], allowed_hosts=["example.org"],
                                     blacklisted_urls=[], user_agents=["Noisy"], timeout=False,
                                     min_sleep=0, max_sleep=0, max_depth=1))
        self.addCleanup(self.crawler.session.close)

    def serve(self, *replies):
        replies = iter(replies)
        def send(adapter, request, **kwargs):
            self.assertTrue(kwargs["stream"])
            status, headers, raw = next(replies)
            response = Response()
            response.request = request
            response.url = request.url
            response.status_code = status
            response.headers = CaseInsensitiveDict(headers)
            response.raw = raw
            return response
        return patch.object(HTTPAdapter, "send", send)

    def test_allowed_redirect_discards_body_and_uses_final_base(self):
        redirect = TransportBody(readable=False)
        html = TransportBody(b'<a href="next">OK</a><a href="https://elsewhere.org/">X</a>')
        with self.serve((302, {"Location": "/news/"}, redirect),
                        (200, {"Content-Type": "text/html; charset=UTF-8"}, html)):
            self.assertEqual(self.crawler._page_links("https://example.org"), ["https://example.org/news/next"])
        self.assertTrue(redirect.closed)

    def test_external_redirect_is_rejected_before_transport(self):
        with self.serve((301, {"Location": "https://other.example/"}, TransportBody(readable=False))):
            with self.assertRaisesRegex(DisallowedDestination, "other.example"):
                self.crawler._page_links("https://example.org")

    def test_oversized_html_is_skipped(self):
        raw = TransportBody(b'<a href="/news">' + b' ' * MAX_BODY)
        with self.serve((200, {"Content-Type": "text/html"}, raw)):
            self.assertEqual(self.crawler._page_links("https://example.org"), [])
        self.assertTrue(raw.closed)

    def test_non_html_is_not_read(self):
        raw = TransportBody(readable=False)
        with self.serve((200, {"Content-Type": "application/octet-stream"}, raw)):
            self.assertEqual(self.crawler._page_links("https://example.org"), [])
        self.assertTrue(raw.closed)

    def test_outage_waits_and_honors_timeout(self):
        self.crawler.set_option("timeout", 3)
        self.crawler.set_option("min_sleep", 60)
        self.crawler.set_option("max_sleep", 60)
        clock = [100.0]
        def sleep(seconds):
            clock[0] += seconds
        with (
            patch("noisy.time.monotonic", side_effect=lambda: clock[0]),
            patch("noisy.time.sleep", side_effect=sleep),
            patch.object(HTTPAdapter, "send", side_effect=ConnectionError()) as send,
        ):
            self.crawler.crawl()
        self.assertEqual(clock[0], 103)
        send.assert_called_once()
