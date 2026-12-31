import json
import unittest
from pathlib import Path

from src.email_sender import _resolve_receivers

EMAIL_JSON = Path(__file__).parents[1] / "data" / "email.json"


class ResolveReceiversTest(unittest.TestCase):
    CONFIG = {
        "receivers": ["a@x.com", " b@x.com "],
        "receivers_by_type": {"morning": ["c@x.com", "A@X.com", ""], "evening": []},
    }

    def test_type_receivers_are_added_to_common_without_duplicates(self):
        self.assertEqual(_resolve_receivers(self.CONFIG, "morning"), ["a@x.com", "b@x.com", "c@x.com"])

    def test_empty_or_missing_type_uses_common(self):
        for report_type in ("evening", "consolidated", None):
            self.assertEqual(_resolve_receivers(self.CONFIG, report_type), ["a@x.com", "b@x.com"])

    def test_config_without_types_is_supported(self):
        self.assertEqual(_resolve_receivers({"receivers": ["a@x.com"]}, "morning"), ["a@x.com"])

    def test_repository_email_json_is_valid_for_every_report(self):
        config = json.loads(EMAIL_JSON.read_text(encoding="utf-8"))
        self.assertTrue(config.get("sender"))
        for report_type in ("morning", "evening", "consolidated"):
            receivers = _resolve_receivers(config, report_type)
            self.assertTrue(receivers)
            self.assertTrue(all("@" in r for r in receivers))


if __name__ == "__main__":
    unittest.main()
