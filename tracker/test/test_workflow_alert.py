import os
import unittest
from unittest.mock import patch

from src import workflow_alert as wa


class WorkflowAlertTest(unittest.TestCase):
    def alert(self, conclusion="failure", history=(), jobs=(), history_error=False):
        def get(path, token, **params):
            if path.endswith("/jobs"):
                return {"jobs": list(jobs)}
            if history_error:
                raise OSError("api down")
            return {"workflow_runs": [{"id": 100 - i, "conclusion": c} for i, c in enumerate(history)]}

        env = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "RUN_ID": "100", "RUN_NAME": "analyzer",
               "RUN_CONCLUSION": conclusion, "WORKFLOW_ID": "1", "RUN_URL": "https://run",
               "SLACK_WEBHOOK_URL": "https://slack"}
        with patch.dict(os.environ, env), patch.object(wa, "_get", side_effect=get), \
                patch.object(wa, "post_to_slack") as post:
            self.assertEqual(wa.main(), 0)
        return [c.args[1] for c in post.call_args_list]

    def test_first_failure_is_reported_with_link(self):
        message, = self.alert(history=["failure", "success", "failure"])
        self.assertIn("analyzer", message)
        self.assertIn("https://run", message)
        self.assertNotIn("연속", message)

    def test_repeated_failures_are_throttled(self):
        self.assertEqual(self.alert(history=["failure", "failure", "success"]), [])
        self.assertIn("연속 3회", self.alert(history=["failure", "cancelled", "failure", "failure", "success"])[0])
        self.assertEqual(self.alert(history=["failure"] * 4), [])
        self.assertEqual(len(self.alert(history=["failure"] * 10)), 1)

    def test_only_long_running_cancellation_is_reported(self):
        def job(minutes, conclusion="cancelled"):
            return {"conclusion": conclusion, "started_at": "2026-12-31T00:00:00Z",
                    "completed_at": f"2026-12-31T00:{minutes:02d}:00Z"}

        self.assertEqual(self.alert("cancelled"), [])
        self.assertEqual(self.alert("cancelled", jobs=[job(1)]), [])
        self.assertEqual(self.alert("cancelled", jobs=[job(50, "success"), job(0)]), [])
        self.assertEqual(len(self.alert("cancelled", jobs=[job(15)])), 1)

    def test_history_lookup_failure_still_alerts(self):
        self.assertEqual(len(self.alert(history_error=True)), 1)


if __name__ == "__main__":
    unittest.main()
