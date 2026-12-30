import io
import unittest
from unittest.mock import patch

from model_router import cli as mr


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.run_cli = self.enterContext(patch("model_router.cli.subprocess.run"))
        self.run_cli.return_value.returncode = 0
        self.output = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.enterContext(patch.object(mr.Path, "exists", return_value=False))

    def test_chat_without_prompt(self):
        self.assertEqual(mr.main(["chat", "--native"]), 0)
        self.run_cli.assert_called_once_with(["codex", "--model", "gpt-6-luna", "--config", 'model_reasoning_effort="low"'])

    def test_chat_preview(self):
        self.assertEqual(mr.main(["chat", "--dry-run", "--profile", "deep"]), 0)
        self.assertIn("high", self.output.getvalue())
        self.run_cli.assert_not_called()

    def test_chat_initial_prompt(self):
        self.assertEqual(mr.main(["chat", "--native", "--", "--README"]), 0)
        self.run_cli.assert_called_once_with(
            ["codex", "--model", "gpt-6-luna", "--config", 'model_reasoning_effort="low"', "--", "--README"]
        )

    def test_chat_confirmation(self):
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="n"):
            self.assertEqual(mr.main(["chat", "削除"]), 1)
        self.run_cli.assert_not_called()

    def test_small_talk(self):
        for text in ("こんにちは", "こんにちは！元気ですか？", " ありがとう〜 ", "Hello, HOW ARE YOU?"):
            with self.subTest(text=text):
                self.assertEqual(mr.choose(text, None, "standard")[0], "light")

    def test_small_talk_boundaries(self):
        for text in ("こんにちは、調べて", "こんにちは！テスト追加", "!!", "history"):
            self.assertEqual(mr.choose(text, None, "standard")[0], "standard")
        self.assertEqual(mr.choose("こんにちは、認証の調査", None, "standard")[0], "deep")
        self.assertEqual(mr.choose("こんにちは", "deep", "standard")[0], "deep")
        self.assertEqual(mr.choose("こんにちは", None, "standard", "standard")[0], "light")

    def test_rules(self):
        for prompt, expected in [
            ("READMEの誤字修正", "light"), ("簡単に説明", "light"),
            ("CRUD機能追加", "standard"), ("READMEとテスト", "standard"),
            ("調べて", "standard"), ("DB 移行", "deep"),
            ("認証のテスト", "deep"), ("複雑な障害", "deep"),
            ("広範な設計変更", "deep"),
        ]:
            with self.subTest(prompt=prompt):
                self.assertEqual(mr.choose(prompt, None, "standard")[0], expected)

    def test_preview(self):
        with patch("builtins.input") as ask:
            for args in (["plan"], ["run", "--dry-run"]):
                self.assertEqual(mr.main([*args, "DB移行"]), 0)
            ask.assert_not_called()
        self.run_cli.assert_not_called()
        self.assertIn("gpt-6.3-astra", self.output.getvalue())

    def test_arguments_and_privacy(self):
        secret = "--help ; $(echo PRIVATE)"
        with patch.object(mr.Path, "write_text") as write, patch.object(
            mr.Path, "open", autospec=True, side_effect=mr.Path.open
        ) as opened:
            self.assertEqual(mr.main(["run", "--", secret]), 0)
            write.assert_not_called()
            for call in opened.call_args_list:
                self.assertEqual(call.args[1:], ("rb",))
        self.run_cli.assert_called_once_with(["codex", "--model", "gpt-6-luna", "--config", 'model_reasoning_effort="low"', "--", secret])
        self.assertNotIn("PRIVATE", self.output.getvalue())

    def test_override(self):
        with patch("model_router.cli.load_config", return_value=("deep", {"light": {"model": "mock"}})):
            mr.main(["run", "--profile", "light", "認証"])
        self.run_cli.assert_called_once_with(["codex", "--model", "mock", "--", "認証"])

    def test_invalid_config(self):
        with patch.object(mr.tomllib, "load", side_effect=[
            {"project": {"version": "0.1.0"}}, {"profiles": {"light": {"model": "--help"}}}
        ]):
            self.assertEqual(mr.main(["run", "説明"]), 2)
        self.run_cli.assert_not_called()

    def test_doctor_missing(self):
        with patch("model_router.cli.shutil.which", return_value=None):
            self.assertEqual(mr.main(["doctor"]), 127)
        self.run_cli.assert_not_called()

    def test_missing(self):
        self.run_cli.side_effect = FileNotFoundError
        self.assertEqual(mr.main(["run", "説明"]), 127)

    def test_status(self):
        for status, expected in [(7, 7), (-2, 130)]:
            self.run_cli.return_value.returncode = status
            self.assertEqual(mr.main(["run", "説明"]), expected)

    def test_interrupt(self):
        self.run_cli.side_effect = KeyboardInterrupt
        self.assertEqual(mr.main(["run", "説明"]), 130)

    def test_confirmation(self):
        with patch("builtins.input", side_effect=["", "y"]):
            self.assertEqual(mr.main(["run", "--profile", "light", "削除"]), 1)
            self.run_cli.assert_not_called()
            self.assertEqual(mr.main(["run", "削除"]), 0)
        self.run_cli.assert_called_once()

    def test_precedence(self):
        for prompt, explicit, project, expected in [
            ("認証", "standard", "light", "standard"),
            ("DB移行", None, "light", "deep"),
            ("テスト", None, "light", "standard"),
            ("README", None, "standard", "light"),
            ("README", None, None, "light"),
            ("調べて", None, None, "light"),
        ]:
            with self.subTest(prompt=prompt, project=project):
                self.assertEqual(mr.choose(prompt, explicit, "deep", project)[0], expected)

    def test_efforts(self):
        for prompt, model, level in [("README", "gpt-6-luna", "low"), ("テスト", "gpt-6.2-sol", "medium"),
                                     ("障害", "gpt-6.3-astra", "high")]:
            self.assertEqual(mr.main(["run", prompt]), 0)
            self.run_cli.assert_called_with(
                ["codex", "--model", model, "--config", f'model_reasoning_effort="{level}"', "--", prompt]
            )

    def test_invalid_effort(self):
        for value in ("unknown", False, 2, ["low"]):
            with patch.object(mr.tomllib, "load", side_effect=[
                {"project": {"version": "0.3.0"}}, {"profiles": {"light": {"reasoning": value}}}
            ]):
                self.assertEqual(mr.main(["run", "説明"]), 2)
        self.run_cli.assert_not_called()


class ProjectTests(unittest.TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory
        root = mr.Path(self.enterContext(TemporaryDirectory(dir=mr.ROOT))).resolve()
        self.enterContext(patch.object(mr.Path, "cwd", return_value=root))
        self.enterContext(patch.object(mr, "ROOT", root))
        self.enterContext(patch("model_router.cli.load_version", return_value="0.3.0"))
        self.cli = self.enterContext(patch("model_router.cli.subprocess.run"))
        self.cli.return_value.returncode = 0
        self.out = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.base = root / "config.toml"
        self.base.write_text('[profiles.light]\nmodel="mock"\nreasoning="low"')
        self.local = root / ".model-router.toml"
        self.local.write_text('[project]\ndefault_profile="light"\n[profiles.light]\nreasoning="high"')

    def test_chat_project(self):
        self.assertEqual(mr.main(["chat", "--native"]), 0)
        self.cli.assert_called_once_with(
            ["codex", "--model", "mock", "--config", 'model_reasoning_effort="high"']
        )
        self.assertEqual(mr.main(["chat", "--native", "--profile", "standard"]), 0)
        self.cli.assert_called_with(["codex"])

    def test_partial_override(self):
        self.assertEqual(mr.main(["run", "README"]), 0)
        self.cli.assert_called_once_with(
            ["codex", "--model", "mock", "--config", 'model_reasoning_effort="high"', "--", "README"]
        )

    def test_clear(self):
        self.local.write_text('[profiles.light]\nmodel=""\nreasoning=""')
        self.assertEqual(mr.main(["run", "--profile", "light", "README"]), 0)
        self.cli.assert_called_once_with(["codex", "--", "README"])

    def test_explicit_config(self):
        self.assertEqual(mr.main(["run", "--config", str(self.base), "テスト"]), 0)
        self.cli.assert_called_once_with(["codex", "--model", "gpt-6.2-sol", "--config", 'model_reasoning_effort="medium"', "--", "テスト"])

    def test_bad_project(self):
        self.local.write_text('[project]\ndefault_profile="bad"')
        self.assertEqual(mr.main(["run", "README"]), 2)
        self.cli.assert_not_called()

    def test_preview(self):
        with patch("model_router.cli.shutil.which", return_value="codex"):
            for args in (["doctor"], ["plan", "README"], ["run", "--dry-run", "README"]):
                self.out.seek(0)
                self.out.truncate()
                self.assertEqual(mr.main(args), 0)
                self.assertIn("high", self.out.getvalue())
                self.assertIn("mock", self.out.getvalue())
        self.cli.assert_not_called()

    def test_project_does_not_pin_conversation(self):
        for default in ("standard", "deep"):
            self.local.write_text(f'[project]\ndefault_profile="{default}"\n[profiles.light]\nmodel="gpt-6.3-astra"')
            self.assertEqual(mr.main(["run", "こんにちは"]), 0)
            self.cli.assert_called_with(["codex", "--model", "gpt-6-luna", "--config",
                                         'model_reasoning_effort="low"', "--", "こんにちは"])
