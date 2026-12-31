import unittest
from unittest.mock import patch

from src import digest_assembly


class AssembleDigestTest(unittest.TestCase):
    def assemble(self, **sections):
        values = {"news": "## 2. 뉴스", "suits": "## 3. 신규", "status": "## 🧬 현황", **sections}

        def render(data, for_email=False, issue_url=None):
            return f"{values['news']} {'email ' + str(issue_url) if for_email else 'github'}"

        with patch.object(digest_assembly, "collect_daily_news") as collect, \
                patch.object(digest_assembly, "render_daily_news_section", side_effect=render), \
                patch.object(digest_assembly, "build_new_lawsuits_section", return_value=values["suits"]) as suits, \
                patch.object(digest_assembly, "build_dataset_status_section", return_value=values["status"]):
            result = digest_assembly.assemble_digest("## 1. 요약", issue_url="URL", hits=[], failed_queries=2)
        collect.assert_called_once()
        self.assertEqual(suits.call_args.kwargs["failed_queries"], 2)
        return result

    def test_section_order_and_email_variant(self):
        github, email = self.assemble()
        sep = "\n\n---\n\n"
        self.assertEqual(github.split(sep), ["## 🧬 현황", "## 1. 요약", "## 2. 뉴스 github", "## 3. 신규"])
        self.assertEqual(email.split(sep), ["## 🧬 현황", "## 1. 요약", "## 2. 뉴스 email URL", "## 3. 신규"])

    def test_empty_section_leaves_no_dangling_separator(self):
        github, _ = self.assemble(status="", suits=" ")
        self.assertEqual(github, "## 1. 요약\n\n---\n\n## 2. 뉴스 github")


if __name__ == "__main__":
    unittest.main()
