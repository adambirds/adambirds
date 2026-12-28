import io
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from email.message import Message
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import stats  # noqa: E402

TODAY = date(2026, 12, 28)


def days(*counts: int) -> dict[date, int]:
    """Map counts to consecutive days ending today."""
    first = TODAY - timedelta(days=len(counts) - 1)
    return {first + timedelta(days=i): count for i, count in enumerate(counts)}


class StreakTests(unittest.TestCase):
    def test_empty_today_keeps_current_streak(self) -> None:
        current, longest = stats.streaks(days(1, 1, 1, 0, 2, 2, 0), TODAY)
        self.assertEqual((current.length, longest.length), (2, 3))
        self.assertEqual(current.end, TODAY - timedelta(days=1))

    def test_missed_yesterday_ends_current_streak(self) -> None:
        current, longest = stats.streaks(days(1, 1, 0, 0), TODAY)
        self.assertEqual((current.length, longest.length), (0, 2))


class CalculationTests(unittest.TestCase):
    def test_weekly_totals_end_today(self) -> None:
        weeks = stats.weekly_totals(days(*[1] * 400), TODAY)
        self.assertEqual(len(weeks), 52)
        self.assertEqual({total for _, total in weeks}, {7})
        self.assertEqual(weeks[-1][0], TODAY - timedelta(days=6))

    def test_axis_step_needs_at_most_four_intervals(self) -> None:
        for maximum, step in ((1, 1), (7, 2), (400, 100), (401, 200)):
            self.assertEqual(stats.axis_step(maximum), step)

    def test_language_shares_combine_repos(self) -> None:
        shares = stats.language_shares([{"Python": 10, "Go": 5}, {"Python": 5}, {}])
        self.assertEqual(shares, [("Python", 0.75), ("Go", 0.25)])


class RetryTests(unittest.TestCase):
    def call(self, *results: object) -> int:
        """Return how many requests call_api makes for these results."""
        with (
            mock.patch("urllib.request.urlopen", side_effect=results) as urlopen,
            mock.patch("time.sleep"),
        ):
            try:
                stats.call_api("x", "token")
            except OSError:
                pass
            return urlopen.call_count

    def test_network_errors_are_retried(self) -> None:
        self.assertEqual(self.call(URLError("dns"), io.BytesIO(b"{}")), 2)
        self.assertEqual(self.call(*[URLError("dns")] * 9), stats.ATTEMPTS)

    def test_rejected_requests_are_not_retried(self) -> None:
        self.assertEqual(self.call(HTTPError("x", 401, "no", Message(), None)), 1)


class OutputTests(unittest.TestCase):
    def test_cards_are_valid_xml_even_when_quiet(self) -> None:
        totals = stats.Totals(2015, 1, 0, 0, 0, 0, [("C & <D>", 1.0)])
        for theme in stats.THEMES:
            ET.fromstring(stats.activity_card(days(1, 0, 0, 0), TODAY, theme))
            ET.fromstring(stats.overview_card(totals, theme))
            ET.fromstring(stats.languages_card(totals.languages, theme))

    def test_readme_images_exist_and_are_ours(self) -> None:
        readme = (ROOT / "README.md").read_text()
        raw = "https://raw.githubusercontent.com/adambirds/adambirds/master/"
        sources = re.findall(r'(?:src|srcset)="([^"]+)"', readme)
        self.assertTrue(sources)
        self.assertNotIn("![", readme)
        for source in sources:
            self.assertTrue((ROOT / source.removeprefix(raw)).is_file(), source)


if __name__ == "__main__":
    unittest.main()
