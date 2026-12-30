import io
import os
import pty
import re
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from model_router import display

ROOT = Path(__file__).resolve().parents[1]


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, TERM="xterm-256color"))
        os.environ.pop("NO_COLOR", None)

    def render(self, source, columns=60, color=False):
        env = {} if color else {"NO_COLOR": "1"}
        with patch.dict(os.environ, env), patch("sys.stdout.isatty", return_value=True):
            return display.markdown(source, columns)

    def test_markdown(self):
        source = """# 見出し
**強調** *斜体* `mr` [サイト](https://example.org)

- 箇条書き

1. 手順

> 引用

---

```python
print(123)
```"""
        output = self.render(source, color=True)
        plain = re.sub(r"\x1b\[[0-9;]+m", "", output)
        for literal in ("**", "# ", "*斜体", "`", "[サイト]", "> "):
            self.assertNotIn(literal, plain)
        for text in ("見出し", "強調 斜体 mr", "サイト (https://example.org)", "• 箇条書き",
                     "1 手順", "▌ 引用", "-" * 60, "print(123)"):
            self.assertIn(text, plain)
        for code in ("1;4", "1", "3", "36", "4;36"):
            self.assertIn(f"\033[{code}m", output)
        self.assertRegex(output, r"print\x1b\[")
        self.assertNotIn("\033", self.render(source))

    def test_path_display_only(self):
        absolute = str(ROOT / "docs/ROADMAP.md")
        source = f"本文 {absolute}\n\n`{absolute}`\n\n[計画]({absolute}#L2)"
        with patch.object(Path, "cwd", return_value=ROOT):
            result = self.render(source)
            self.assertNotIn(str(ROOT), result)
            self.assertEqual(result.count("docs/ROADMAP.md"), 3)
            self.assertIn("計画 (docs/ROADMAP.md#L2)", result)
            self.assertIn("資料 (docs/ROADMAP.md)", self.render(f"[資料](file://{absolute})"))
            self.assertEqual(display.shorten("対象は" + absolute), "対象はdocs/ROADMAP.md")
            self.assertIn(absolute, self.render(f"```sh\ncat {absolute}\n```", 120))
            for other in (f"{ROOT}-other/a", f"https://host{absolute}", f"{ROOT}/../b"):
                self.assertEqual(display.shorten(other), other)
        self.assertIn(absolute, source)

    def test_table_and_fallback(self):
        from wcwidth import wcswidth
        table = "| 名前 | 数 | 種別 |\n|---|---|---|\n| 日本語 | 12 | 短い |\n| ab | 34 | 長い |"
        rows = self.render(table, 50).splitlines()
        offsets = [wcswidth(row[:row.index(value)]) for row in rows
                   for value in ("12", "34") if value in row]
        self.assertEqual(len(offsets), 2)
        self.assertEqual(offsets[0], offsets[1])
        narrow = self.render(table, 16)
        self.assertIn("名前  日本語", narrow)
        self.assertIn("種別  長い", narrow)
        self.assertTrue(all(wcswidth(line) <= 16 for line in narrow.splitlines()))

    def test_table_wraps_without_losing_long_cells(self):
        from wcwidth import wcswidth
        table = ("| プロファイル | 推論 | 用途 |\n|---|---|---|\n"
                 "| light | low | 短い説明 |\n| standard | medium | 機能追加や回帰テスト |")
        result = self.render(table, 28)
        self.assertNotIn("…", result)
        self.assertIn("プロファイル", "".join(result.split()))
        self.assertIn("機能追加や回帰テスト", "".join(result.split()))
        self.assertTrue(all(wcswidth(line) <= 28 for line in result.splitlines()))

    def test_width_change_and_input_background(self):
        from wcwidth import wcswidth
        source = "日本語の折り返し" * 4
        with patch("sys.stdout.isatty", return_value=True):
            for columns in (18, 44):
                with patch("shutil.get_terminal_size", return_value=os.terminal_size((columns, 24))):
                    output = self.render(source, display.width())
                self.assertEqual("".join(output.split()), source)
                self.assertTrue(all(wcswidth(row) <= columns for row in output.splitlines()))
                block = display.user_block(source + "\n\n末尾", columns)
                for row in block.splitlines():
                    self.assertTrue(row.startswith("\033[97;100m"))
                    self.assertEqual(wcswidth(re.sub(r"\x1b\[[0-9;]+m", "", row)), columns)
                self.assertEqual(block.count("›"), 1)

    def test_escapes_are_inert(self):
        self.assertNotIn("\033", self.render("\033[2J **本文** [a](/%1B%5B2J)"))

    def test_plain(self):
        with patch("sys.stdout", io.StringIO()):
            self.assertEqual(display.markdown("**plain**"), "**plain**")
        for env in ({"NO_COLOR": "1"}, {"TERM": "dumb"}):
            with patch.dict(os.environ, env), patch("sys.stdout.isatty", return_value=True):
                self.assertEqual(display.style("test", "prompt"), "test")

    def test_terminal(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        for cmd, colored in (("chat", True), ("plan", False)):
            args = ["mr.py", cmd]
            if colored:
                args.append("--dry-run")
            import sys
            subprocess.run([sys.executable, *args, "Hello"], cwd=ROOT, stdout=slave, check=True)
            import select
            self.assertTrue(select.select([master], [], [], 2)[0], "プレビューが無出力です")
            result = os.read(master, 4096)
            self.assertEqual(b"\033[" in result, colored)
