import argparse
import json
import logging
import random
import socket
import time
from collections import deque
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import LocationParseError, NameResolutionError, ReadTimeoutError

MAX_BODY = 2 * 1024 * 1024
MAX_LINKS = 2048


class PageLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if len(self.links) < MAX_LINKS:
            for name, value in attrs:
                if name == "href" and value and len(value) <= 8192 and not value.startswith("#"):
                    self.links.append(value)
                    break


class DisallowedDestination(requests.RequestException):
    """An outbound request was rejected by the configured host policy."""


def log_request_error(url, error):
    request = getattr(error, "request", None)
    host = urlsplit(request.url if request is not None else url).hostname
    reason = type(error).__name__
    # Requests wraps urllib3 errors. Keep diagnostics free of paths and query strings.
    cause = error
    while cause is not None:
        if isinstance(cause, (NameResolutionError, socket.gaierror)):
            reason = "DNS resolution failed"
            break
        if isinstance(cause, ReadTimeoutError):
            reason = "ReadTimeout"
            break
        cause = cause.__cause__ or cause.__context__
    logging.warning("%s while visiting %s", reason, host)


class CrawlAdapter(HTTPAdapter):
    def __init__(self, crawler):
        super().__init__()
        self.crawler = crawler
        self.next_request = 0

    def send(self, request, **kwargs):
        if not self.crawler._allowed_destination(request.url):
            raise DisallowedDestination(urlsplit(request.url).hostname, request=request)
        self.crawler._wait_until(self.next_request)
        try:
            return super().send(request, **kwargs)
        finally:
            config = self.crawler._config
            self.next_request = time.monotonic() + random.uniform(config["min_sleep"], config["max_sleep"])


class Crawler:
    def __init__(self):
        """
        Initializes the Crawl class
        """
        self._allowed_hosts = None
        self._config = {}
        self._links = []
        self._deadline = None
        self._dead_links = deque(maxlen=1024)
        self.session = requests.Session()
        adapter = CrawlAdapter(self)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    class CrawlerTimedOut(Exception):
        """
        Raised when the specified timeout is exceeded
        """
        pass

    def _request(self, url):
        """Open a streaming GET. The caller owns the response."""
        random_user_agent = random.choice(self._config["user_agents"])
        headers = {'user-agent': random_user_agent}

        return self.session.get(url, headers=headers, timeout=5, stream=True,
                                hooks={"response": self._handle_redirect})

    @staticmethod
    def _handle_redirect(response, **kwargs):
        if response.is_redirect:
            # Requests otherwise buffers the entire intermediate body in resolve_redirects.
            response.close()
            response._content = b""
            try:
                target = urlsplit(urljoin(response.url, response.headers["Location"])).hostname
            except ValueError:
                raise requests.exceptions.InvalidURL("invalid redirect destination")
            logging.info("HTTP %s redirect from %s to %s", response.status_code,
                         urlsplit(response.url).hostname, target)

    def _allowed_destination(self, url):
        try:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
                return False
            if self._allowed_hosts is not None:
                return parts.scheme == "https" and parts.port in (None, 443) and parts.hostname in self._allowed_hosts
            return True
        except ValueError:
            return False

    def _should_accept_url(self, url):
        return (self._allowed_destination(url) and url not in self._dead_links and
                not any(entry in url for entry in self._config["blacklisted_urls"]))

    def _extract_urls(self, body, root_url):
        parser = PageLinks()
        parser.feed(body)
        parser.close()
        urls = []
        for link in parser.links:
            try:
                url = urljoin(root_url, link)
            except ValueError:
                continue
            if self._should_accept_url(url):
                urls.append(url)
        return urls

    def _page_links(self, url):
        with self._request(url) as response:
            logging.info("%s HTTP %d", urlsplit(response.url).hostname, response.status_code)
            content_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            if content_type not in ("text/html", "application/xhtml+xml"):
                return []
            body = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                if self._is_timeout_reached():
                    raise self.CrawlerTimedOut
                if len(body) + len(chunk) > MAX_BODY:
                    logging.info("Skipping oversized HTML from %s", urlsplit(response.url).hostname)
                    return []
                body.extend(chunk)
            try:
                text = body.decode(response.encoding or "utf-8", errors="replace")
            except (LookupError, UnicodeError):
                text = body.decode("utf-8", errors="replace")
            return self._extract_urls(text, response.url)

    def _browse_from_links(self):
        for _ in range(self._config["max_depth"]):
            if not self._links:
                return
            link = random.choice(self._links)
            try:
                new_links = self._page_links(link)
            except (requests.RequestException, LocationParseError, ValueError) as error:
                log_request_error(link, error)
                new_links = []
            if len(new_links) > 1:
                self._links = new_links
            else:
                self._dead_links.append(link)
                self._links.remove(link)

    def load_config_file(self, file_path):
        """
        Loads and decodes a JSON config file, sets the config of the crawler instance
        to the loaded one
        :param file_path: path of the config file
        :return:
        """
        with open(file_path, 'r') as config_file:
            config = json.load(config_file)
            self.set_config(config)

    def set_config(self, config):
        """
        Sets the config of the crawler instance to the provided dict
        :param config: dict of configuration options, for example:
        {
            "root_urls": [],
            "blacklisted_urls": [],
            "click_depth": 5
            ...
        }
        """
        self._config = config
        hosts = config.get("allowed_hosts")
        self._allowed_hosts = {host.lower() for host in hosts} if hosts is not None else None

    def set_option(self, option, value):
        """
        Sets a specific key in the config dict
        :param option: the option key in the config, for example: "max_depth"
        :param value: value for the option
        """
        self.set_config({**self._config, option: value})

    def _is_timeout_reached(self):
        """
        Determines whether the specified timeout has reached, if no timeout
        is specified then return false
        :return: boolean indicating whether the timeout has reached
        """
        return self._deadline is not None and time.monotonic() >= self._deadline

    def _wait_until(self, when):
        if self._deadline is not None:
            when = min(when, self._deadline)
        delay = when - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        if self._is_timeout_reached():
            raise self.CrawlerTimedOut

    def crawl(self):
        timeout = self._config["timeout"]
        self._deadline = None if timeout is False else time.monotonic() + timeout
        roots = [url for url in self._config["root_urls"] if self._allowed_destination(url)]
        if not roots:
            raise ValueError("config must contain at least one permitted root URL")
        try:
            while not self._is_timeout_reached():
                self.session.cookies.clear()
                url = random.choice(roots)
                try:
                    self._links = self._page_links(url)
                    self._browse_from_links()
                except (requests.RequestException, LocationParseError, ValueError) as error:
                    log_request_error(url, error)
                    # Some errors occur before the transport is reached (e.g. invalid URLs).
                    self._wait_until(time.monotonic() + self._config["min_sleep"])
        except self.CrawlerTimedOut:
            logging.info("Timeout reached")
        finally:
            self.session.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('-l', '--log', metavar='LEVEL', type=str, help='logging level', default='info')
    parser.add_argument('-c', '--config', metavar='FILE', required=True, type=str, help='config file')
    parser.add_argument('-t', '--timeout', metavar='SECONDS', required=False, type=int,
                        help='for how long the crawler should be running, in seconds', default=False)
    args = parser.parse_args()

    level = getattr(logging, args.log.upper())
    logging.basicConfig(level=level)

    crawler = Crawler()
    crawler.load_config_file(args.config)

    if args.timeout:
        crawler.set_option('timeout', args.timeout)

    crawler.crawl()


if __name__ == '__main__':
    main()
