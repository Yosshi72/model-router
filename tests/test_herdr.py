import subprocess
import unittest
from unittest.mock import patch

from model_router.herdr import HerdrReporter


class HerdrReporterTests(unittest.TestCase):
    def test_disabled_without_herdr_environment(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(HerdrReporter.from_env())

    def test_enabled_only_with_pane_context(self):
        values = {"HERDR_ENV": "1", "HERDR_BIN_PATH": "/bin/herdr",
                  "HERDR_PANE_ID": "w1:p2"}
        with patch.dict("os.environ", values, clear=True):
            reporter = HerdrReporter.from_env()
        self.assertEqual((reporter.binary, reporter.pane), ("/bin/herdr", "w1:p2"))

    def test_reports_lifecycle_notifications_and_release(self):
        reporter = HerdrReporter("/bin/herdr", "w1:p2")
        with patch("model_router.herdr.subprocess.run") as run:
            reporter.report("working")
            reporter.report("blocked", "承認が必要です")
            reporter.notify("Model Router", "入力待ちです", "done")
            reporter.release()

        calls = [call.args[0] for call in run.call_args_list]
        self.assertEqual(calls[0][:5], ["/bin/herdr", "pane", "report-agent", "w1:p2", "--source"])
        self.assertIn("--state", calls[0])
        self.assertEqual(calls[0][calls[0].index("--state") + 1], "working")
        self.assertIn("承認が必要です", calls[1])
        self.assertEqual(calls[2], ["/bin/herdr", "notification", "show", "Model Router",
                                    "--body", "入力待ちです", "--sound", "done"])
        self.assertEqual(calls[3][1:3], ["pane", "release-agent"])
        self.assertEqual([c.kwargs["timeout"] for c in run.call_args_list], [0.75] * 4)

    def test_reporting_failure_is_ignored(self):
        reporter = HerdrReporter("/bin/herdr", "w1:p2")
        with patch("model_router.herdr.subprocess.run", side_effect=subprocess.TimeoutExpired("herdr", 1)):
            reporter.report("idle")


if __name__ == "__main__":
    unittest.main()
