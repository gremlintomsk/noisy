import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from noisy import Crawler, main


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ru-top50.json"


class ExampleTest(unittest.TestCase):
    def test_cli_loads_restricted_ru_profile(self):
        def check_profile(crawler):
            config = crawler._config
            roots = config["root_urls"]
            domains = {urlsplit(url).hostname for url in roots}
            self.assertEqual(len(roots), 50)
            self.assertEqual(len(domains), 50)
            self.assertTrue({"rbc.ru", "gosuslugi.ru"} <= domains)
            self.assertTrue(all(host.endswith(".ru") for host in domains))
            self.assertEqual(set(config["allowed_hosts"]), domains | {"www." + host for host in domains})
            self.assertTrue(all(crawler._allowed_destination(url) for url in roots))
            self.assertFalse(crawler._allowed_destination("https://example.org/"))
            self.assertEqual((config["min_sleep"], config["max_sleep"], config["max_depth"]), (60, 180, 1))
            self.assertEqual(config["timeout"], 5)
            self.assertEqual(len(config["user_agents"]), 1)
            self.assertIn("YaBrowser/25.12.0.0", config["user_agents"][0])
            crawler.session.close()

        with (
            patch.object(sys, "argv", ["noisy", "-c", str(EXAMPLE), "-t", "5", "-l", "debug"]),
            patch.object(Crawler, "crawl", autospec=True, side_effect=check_profile) as crawl,
        ):
            main()
        crawl.assert_called_once()
