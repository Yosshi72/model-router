import io
import unittest
from unittest.mock import patch

from model_router import cli
from model_router.routing import RULES, classify, resolve


class RoutingTests(unittest.TestCase):
    def test_rules_list_classifier_order_and_optional_patterns_without_loading_config(self):
        for args in ([], ["--patterns"]):
            with self.subTest(args=args), patch("sys.stdout", new_callable=io.StringIO) as stdout, \
                    patch.object(cli, "load_config", side_effect=AssertionError("Unexpected config read")):
                self.assertEqual(cli.main(["rules", *args]), 0)
            output = stdout.getvalue()
            rule_lines = [line for line in output.splitlines() if line.startswith(("  light [", "  deep [", "  standard ["))]
            expected = [f"  {profile} [{rule}] {reason}" for profile, rule, reason, _ in RULES]
            self.assertEqual(rule_lines[:len(expected)], expected)
            self.assertIn("[fallback]", output)
            for _, _, _, pattern in RULES:
                self.assertEqual(f"    {pattern}\n" in output, bool(args))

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


GIT_REPORT = """このようなエラーが出た．原因を分析して．

   hint: You have divergent branches and need to specify how to reconcile them.
   hint: You can do so by running one of the following commands sometime before
   hint: your next pull:
   hint:
   hint:   git config pull.rebase false  # merge
   hint:   git config pull.rebase true   # rebase
   hint:   git config pull.ff only       # fast-forward only
   hint:
   hint: You can replace "git config" with "git config --global" to set a default
   hint: preference for all repositories. You can also pass --rebase, --no-rebase,
   hint: or --ff-only on the command line to override the configured default per
   hint: invocation.
   fatal: Need to specify how to reconcile divergent branches.
   user@host social-downloader %"""


def test_git_diagnosis_preserves_prompt():
    assert classify(GIT_REPORT).rule == "diagnosis"
    assert classify(GIT_REPORT, explicit="light").profile == "light"
    with patch("model_router.cli.subprocess.run") as run:
        run.return_value.returncode = 0
        assert cli.main(["run", GIT_REPORT]) == 0
        args = run.call_args.args[0]
        assert args[-1] == GIT_REPORT
        assert 'model_reasoning_effort="medium"' in args


def test_diagnosis_and_recurrence():
    for prompt in ("エラーが出た", "エラーが起きた", "エラーが表示された", "エラーが出ました",
                   "原因を分析して", "原因を調査して", "原因を特定して", "エラーログを解析して",
                   "git pull でエラーが出る", "Analyze this error"):
        assert classify(prompt).profile == "standard", prompt
    for prompt in ("修正したが同じエラーが出る", "エラーがまた再発した", "まだ直らない", "再発したバグを直して", "エラーが直りません",
                   "エラーが断続的に発生する", "エラーの根本原因を調査して", "認証の原因を分析して"):
        assert classify(prompt).profile == "deep", prompt


def test_error_markers_and_quoted_material():
    for line in ("fatal: git", "Traceback (most recent call last):", "Exception: security",
                 "ERROR: README", "[ERROR] 認証", "Segmentation fault", "Permission denied",
                 "ModuleNotFoundError: security", "TypeError: README", "ValueError: git",
                 "2026-12-30 10:11:12 [ERROR] security"):
        assert classify(line).profile == "standard", line
        assert classify(line + "\nこの意味を簡単に説明して").profile == "light", line
    trace = 'Traceback (most recent call last):\n  File "security.py", line 3\n    security()\nTypeError: git'
    assert classify(trace + "\nこれを直して").profile == "standard"
    assert classify(trace + "\n認証機能を修正して").profile == "deep"
    assert classify("ボタンを追加して\n```python\n# 認証 README\n```").profile == "standard"
    assert classify("> security\nREADMEの誤字を修正して").profile == "light"
    assert classify("こんにちは\n[ERROR] security").reply == ""


def test_goal_and_development_wording():
    for prompt in ("mrのzsh completionを作成して", "アプリを開発して", "UIを改善して",
                   "ルーターを改良して", "Linuxにも対応して", "ボタンを追加して",
                   "/goal phase1を進めて", "/goal v0.18.0まですべて実装してほしい"):
        assert classify(prompt).profile == "standard", prompt
    assert classify("/goal 認証基盤を再設計して").profile == "deep"
    for prompt in ("READMEを作成して", "コマンドを作成して", "エラーの意味を教えて",
                   "エラーの意味を簡単に説明して", "/goal READMEの誤字を修正して"):
        assert classify(prompt).profile == "light", prompt
