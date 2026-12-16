import argparse
import json
import logging
import random
import socket
import time
from collections import OrderedDict, deque
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import HTTPError as Urllib3Error
from urllib3.exceptions import InvalidHeader, LocationParseError, NameResolutionError, ReadTimeoutError
from urllib3.util.retry import Retry

MAX_BODY = 2 * 1024 * 1024
MAX_ASSET_BYTES = 64 * 1024
MAX_LINKS = 2048
MAX_VALIDATORS = 128
MAX_PAUSED_HOSTS = 256


class PageLinks(HTMLParser):
    def __init__(self, load_assets=False):
        super().__init__()
        self.links = []
        self.assets = []
        self.base_href = None
        self.load_assets = load_assets

    def handle_starttag(self, tag, attrs):
        if self.load_assets:
            fields = dict(attrs)
            if tag == "base" and "href" in fields and self.base_href is None:
                self.base_href = fields["href"] or ""
            kind, value = None, None
            if tag == "img":
                kind, value = "image", fields.get("src")
            elif tag == "link" and "stylesheet" in (fields.get("rel") or "").lower().split():
                kind, value = "css", fields.get("href")
            if kind:
                if value and len(value) <= 8192 and len(self.assets) < MAX_LINKS:
                    self.assets.append((kind, value))
                return
            if tag not in ("a", "area"):
                return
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


class HostPaused(requests.RequestException):
    """No network request was made because the host sent Retry-After."""


class PageValidators:
    """Small in-memory index of validators for anonymous GETs. No page bodies."""

    def __init__(self):
        self.entries = OrderedDict()

    @staticmethod
    def key(request):
        url = request.url.partition("#")[0]
        if len(url) > 8192 or "Cookie" in request.headers or "Authorization" in request.headers:
            return None
        return (url, request.headers.get("User-Agent"), request.headers.get("Accept-Encoding"))

    def prepare(self, request):
        # Requests copies headers when following redirects, even across domains.
        request.headers.pop("If-None-Match", None)
        request.headers.pop("If-Modified-Since", None)
        entry = self.entries.get(self.key(request))
        if entry:
            request.headers.update(entry[0])

    def update(self, response, links):
        key = self.key(response.request)
        if key is None:
            return []
        headers, saved_links = self.entries.pop(key, ({}, ()))
        if response.status_code == 304 and not headers:
            return []
        vary = {field.strip().lower() for field in response.headers.get("Vary", "").split(",") if field.strip()}
        directives = {item.partition("=")[0].strip().lower()
                      for item in response.headers.get("Cache-Control", "").split(",")}
        if ("Set-Cookie" in response.headers or directives & {"no-store", "private"}
                or vary - {"user-agent", "accept-encoding"}):
            return []
        if response.status_code == 200:
            # Keep enough links to navigate a validated page without storing its HTML.
            saved_links = tuple(link for link in links[:8] if len(link) <= 1024)
        for header, condition in (("ETag", "If-None-Match"), ("Last-Modified", "If-Modified-Since")):
            value = response.headers.get(header)
            if value and len(value) <= 1024 and value.isprintable():
                headers[condition] = value
        if headers:
            self.entries[key] = headers, saved_links
            if len(self.entries) > MAX_VALIDATORS:
                self.entries.popitem(last=False)
        return saved_links


class CrawlAdapter(HTTPAdapter):
    def __init__(self, crawler):
        super().__init__()
        self.crawler = crawler
        self.next_request = 0

    def send(self, request, **kwargs):
        if not self.crawler._allowed_destination(request.url):
            raise DisallowedDestination(urlsplit(request.url).hostname, request=request)
        host = urlsplit(request.url).hostname
        if self.crawler._resume_at(host) > time.monotonic():
            raise HostPaused(host, request=request)
        self.crawler._wait_until(self.next_request)
        cache = self.crawler._validators
        cache.prepare(request)
        try:
            response = super().send(request, **kwargs)
            if response.status_code != 304:
                cache.entries.pop(cache.key(request), None)
            if response.status_code == 429:
                self.crawler._record_retry_after(host, response.headers.get("Retry-After"))
            return response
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
        self._validators = PageValidators()
        self._paused_hosts = {}
        self._overflow_until = 0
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

    def _request(self, url, *, follow_redirects=True):
        """Open a streaming GET. The caller owns the response."""
        random_user_agent = random.choice(self._config["user_agents"])
        headers = {'user-agent': random_user_agent}

        return self.session.get(url, headers=headers, timeout=5, stream=True, allow_redirects=follow_redirects,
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

    def _resume_at(self, host):
        return max(self._overflow_until, self._paused_hosts.get(host, 0))

    def _record_retry_after(self, host, value):
        if not value:
            return
        try:
            # Capping the parser at centuries also keeps pathological integers finite.
            delay = Retry(retry_after_max=2**53).parse_retry_after(value)
        except (InvalidHeader, ValueError, OverflowError):
            return
        if delay <= 0:
            return
        now = time.monotonic()
        self._paused_hosts = {name: end for name, end in self._paused_hosts.items() if end > now}
        if len(self._paused_hosts) >= MAX_PAUSED_HOSTS and host not in self._paused_hosts:
            # Honor every deadline with bounded memory even on unrestricted crawls.
            first = min(self._paused_hosts, key=self._paused_hosts.get)
            self._overflow_until = max(self._overflow_until, self._paused_hosts.pop(first))
        self._paused_hosts[host] = now + delay
        logging.info("Pausing %s after HTTP 429 for %.0f seconds", host, delay)

    def _should_accept_url(self, url):
        return (self._allowed_destination(url) and url not in self._dead_links and
                not any(entry in url for entry in self._config["blacklisted_urls"]))

    def _extract_urls(self, links, root_url):
        urls = []
        for link in links:
            try:
                url = urljoin(root_url, link)
            except ValueError:
                continue
            if self._should_accept_url(url):
                urls.append(url)
        return urls

    @staticmethod
    def _origin(url):
        parts = urlsplit(url)
        port = parts.port if parts.port is not None else {"https": 443, "http": 80}.get(parts.scheme)
        return parts.scheme, parts.hostname, port

    def _load_assets(self, page, page_url):
        if len(page.base_href or "") > 8192:
            return
        origin = self._origin(page_url)
        try:
            base = urljoin(page_url, page.base_href or "")
        except ValueError:
            return
        remaining = MAX_ASSET_BYTES
        tried = set()
        for kind, ref in page.assets:
            if remaining == 0 or len(tried) == 2:
                break
            if kind in tried:
                continue
            try:
                url = urljoin(base, ref).partition("#")[0]
                if (url == page_url.partition("#")[0] or self._origin(url) != origin
                        or not self._should_accept_url(url)):
                    continue
            except ValueError:
                continue
            tried.add(kind)
            try:
                with self._request(url, follow_redirects=False) as response:
                    mime = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
                    matches_kind = mime == "text/css" if kind == "css" else mime.startswith("image/")
                    read = 0
                    if response.status_code == 200 and matches_kind:
                        while remaining:
                            if self._is_timeout_reached():
                                raise self.CrawlerTimedOut
                            chunk = response.raw.read(min(8192, remaining), decode_content=False)
                            if not chunk:
                                break
                            read += len(chunk)
                            remaining -= len(chunk)
                    logging.info("%s asset=%s HTTP %d bytes=%d", origin[1], kind, response.status_code, read)
                    if response.status_code == 429:
                        break
            except (requests.RequestException, Urllib3Error, ValueError) as error:
                log_request_error(url, error)
                break

    def _page_links(self, url):
        with self._request(url) as response:
            logging.info("%s HTTP %d", urlsplit(response.url).hostname, response.status_code)
            if response.status_code == 304:
                saved_links = self._validators.update(response, ())
                return [link for link in saved_links if self._should_accept_url(link)]
            if response.status_code == 429:
                return None  # Skip this visit without marking the link dead.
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
            page = PageLinks(self._config.get("load_static_assets", False) and response.status_code == 200)
            page.feed(text)
            page.close()
            links = self._extract_urls(page.links, response.url)
            if response.status_code == 200:
                self._validators.update(response, links)
        if page.assets:
            self._load_assets(page, response.url)
        return links

    def _browse_from_links(self):
        for _ in range(self._config["max_depth"]):
            if not self._links:
                return
            link = random.choice(self._links)
            try:
                new_links = self._page_links(link)
            except HostPaused:
                new_links = None
            except (requests.RequestException, LocationParseError, ValueError) as error:
                log_request_error(link, error)
                new_links = []
            if new_links is None:
                self._links.remove(link)
            elif len(new_links) > 1:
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
                candidates = roots
                if self._paused_hosts:
                    now = time.monotonic()
                    candidates = [url for url in roots if self._resume_at(urlsplit(url).hostname) <= now]
                    if not candidates:
                        earliest = min(self._resume_at(urlsplit(url).hostname) for url in roots)
                        self._wait_until(min(earliest, now + 86400))
                        continue
                url = random.choice(candidates)
                try:
                    self._links = self._page_links(url)
                    self._browse_from_links()
                except HostPaused:
                    continue  # An intermediate redirect led to a paused host.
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
