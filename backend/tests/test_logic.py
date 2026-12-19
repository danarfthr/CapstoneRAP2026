import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402


class DashboardLogicTests(unittest.TestCase):
    def test_pick_filters_and_defaults(self):
        allowed = ("pltu", "pltn")
        self.assertEqual(main._pick("pltu,PLTN,unknown", allowed), ["pltu", "pltn"])
        self.assertEqual(main._pick("", allowed), ["pltu", "pltn"])
        self.assertEqual(main._pick("unknown", allowed), ["pltu", "pltn"])

    def test_dist_percentages(self):
        out = main._dist({"positive": 3, "negative": 1}, ("positive", "negative", "neutral"))
        self.assertEqual(out["total"], 4)
        self.assertEqual(out["positive"], {"count": 3, "percentage": 75.0})
        self.assertEqual(out["neutral"], {"count": 0, "percentage": 0.0})

    def test_score_label_thresholds(self):
        self.assertEqual(main._score_label(0.2, "positive", "negative"), "positive")
        self.assertEqual(main._score_label(-0.2, "positive", "negative"), "negative")
        self.assertEqual(main._score_label(0.0, "positive", "negative"), "neutral")
        self.assertIsNone(main._score_label(None, "positive", "negative"))

    def test_clip_shortens_whitespace(self):
        self.assertEqual(main._clip("  a   b  ", 10), "a b")
        clipped = main._clip("abcdefghijklmnop", 10)
        self.assertLessEqual(len(clipped), 10)
        self.assertTrue(clipped.endswith("..."))

    def test_metrics_skips_missing_and_computes_accuracy(self):
        result = main._metrics(
            [("support", "support"), ("oppose", "support"), ("neutral", None)],
            ("support", "neutral", "oppose"),
        )
        self.assertEqual(result["n"], 2)
        self.assertEqual(result["accuracy"], 0.5)
        self.assertEqual(result["confusion"]["support"]["support"], 1)
        self.assertEqual(result["confusion"]["support"]["oppose"], 1)
        self.assertIsNone(main._metrics([], ("a",)))

    def test_resolve_dates_rolls_back_month_clamp(self):
        with patch.object(main, "query", return_value=[{"d": date(2020, 5, 31)}]):
            start, end = main._resolve_dates("3m", None, None, {"youtube": "y", "news": "n"})
        self.assertEqual(start, date(2020, 2, 29))
        self.assertEqual(end, date(2020, 5, 31))

    def test_resolve_dates_explicit_wins_and_checks_order(self):
        self.assertEqual(
            main._resolve_dates("3m", date(2024, 1, 1), date(2024, 2, 1), {"youtube": "y", "news": "n"}),
            (date(2024, 1, 1), date(2024, 2, 1)),
        )
        with self.assertRaises(HTTPException):
            main._resolve_dates(None, date(2024, 2, 1), date(2024, 1, 1), {"youtube": "y", "news": "n"})

    def test_resolve_labelers_fetches_defaults_once(self):
        with patch.object(
            main,
            "_app_settings",
            return_value={"default_labeler_youtube": "yt-default", "default_labeler_news": "news-default"},
        ) as settings, patch.object(main, "query", return_value=[]):
            got = main.resolve_labelers(None, "custom-yt", None)
        self.assertEqual(got, {"youtube": "custom-yt", "news": "news-default"})
        self.assertEqual(settings.call_count, 1)

    def test_public_model_never_exposes_key_fragments(self):
        public = main._public({"display_name": "x", "api_key": "secret-1234567890"})
        self.assertTrue(public["has_api_key"])
        self.assertNotIn("api_key", public)
        self.assertNotIn("api_key_masked", public)


if __name__ == "__main__":
    unittest.main()
