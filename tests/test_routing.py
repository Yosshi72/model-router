import unittest
from unittest.mock import patch

from model_router import cli
from model_router.routing import classify, resolve


class RoutingTests(unittest.TestCase):
    def test_error_log_routing(self):
        report = (
            "tiktokのpick downloadを実行したらエラーになる．[SELECT] 候補 1019件\n"
            "[ERROR] ブラウザ選別が中断されました。--select で再開してください（必要なら --selection-terminal）\n"
            "タスク終了: exit 1\nEnter でダッシュボードへ戻る... これを解決して．"
        )
        unresolved = "エラーが解決されていない．" + report
        self.assertEqual(classify(unresolved).profile, "deep")
        self.assertEqual(classify(unresolved, explicit="light").profile, "light")
        self.assertEqual(classify(report).profile, "standard")
        self.assertEqual(classify("[ERROR] 中断\nexit 1\nこれを解決して").profile, "standard")
        self.assertEqual(classify("エラーの意味を教えて").profile, "light")

    def test_bilingual(self):
        cases = {
            "light": [
                "こんにちは", "ありがとう", "Hello", "Thanks!", "はい", "なるほど", "OK", "Got it.",
                "git pushしたい", "Generate a git push command", "READMEを更新して",
                "Update the README", "Fix the README", "テスト用のコマンドを教えて",
                "次のバージョンの機能を考えて", "Suggest features for the next version",
                "Pythonとは何ですか？", "What is authentication?", "What time is it?",
                "簡単に説明して", "Explain this simply", "続けて", "Continue",
            ],
            "standard": [
                "CRUD機能を追加して", "テストコードを追加して", "バグを修正して",
                "それを実装して", "Implement it", "Add CRUD operations", "Add a feature",
                "Write unit tests", "Fix the bug", "こんにちは、テストコードを追加して",
            ],
            "deep": [
                "複雑なバグの根本原因を調査して", "既存データを保持したままDBを移行して",
                "複雑な設計変更をお願い", "Investigate the root cause of a complex bug",
                "Migrate the database without losing data", "Redesign the architecture",
            ],
        }
        for expected, prompts in cases.items():
            for prompt in prompts:
                with self.subTest(prompt=prompt):
                    result = classify(prompt, default="standard", project="deep", previous=None)
                    self.assertEqual(result.profile, expected)
                    if prompt not in ("続けて", "Continue"):
                        self.assertNotEqual(result.rule, "fallback")

    def test_no_automatic_astra(self):
        profiles = {"standard": {"model": "gpt-6.3-astra"}, "light": {"model": ""}}
        for project in ("deep", "standard", "light", None):
            for prompt in ("xyzzy", "こんにちは", "テスト追加"):
                decision = classify(prompt, default="deep", project=project, previous="deep")
                result = resolve(decision, profiles)
                self.assertNotIn("astra", result["model"])
                self.assertIn(result["reasoning"], ("low", "medium"))

    def test_reference(self):
        for prompt in ("続けて", "それを実装して", "Please continue", "Implement that"):
            self.assertEqual(classify(prompt, previous="deep").profile, "deep")
        self.assertEqual(classify("それを実装して", previous="light").profile, "standard")
        self.assertEqual(classify("続けて", previous="light").profile, "light")
        self.assertEqual(classify("ありがとう、続けて", previous="standard").profile, "standard")

    def test_manual_model(self):
        with patch("model_router.cli.subprocess.run") as run:
            run.return_value.returncode = 0
            self.assertEqual(cli.main(["run", "--model", "manual-id", "こんにちは"]), 0)
            run.assert_called_once_with(["codex", "--model", "manual-id", "--config",
                                         'model_reasoning_effort="low"', "--", "こんにちは"])

    def test_plan_debug(self):
        with patch("subprocess.Popen") as popen, patch("subprocess.run") as run, patch("builtins.print") as log:
            self.assertEqual(cli.main(["plan", "--debug", "ありがとう"]), 0)
            self.assertIn("[conversation]", str(log.call_args_list))
            self.assertIn("[debug]", str(log.call_args_list))
            popen.assert_not_called()
            run.assert_not_called()
