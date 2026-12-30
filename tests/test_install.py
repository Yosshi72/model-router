import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path


class InstallTests(unittest.TestCase):
    def test_uv_tool(self):
        root = Path(__file__).resolve().parents[1]
        version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
        self.assertEqual((root / "config.example.toml").read_bytes(),
                         (root / "model_router/config.example.toml").read_bytes())
        for mode in (["-e"], []):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(dir=root) as tmp:
                env = dict(os.environ, UV_TOOL_DIR=f"{tmp}/tools", UV_TOOL_BIN_DIR=f"{tmp}/bin",
                           UV_OFFLINE="1")
                subprocess.run(["uv", "tool", "install", *mode, str(root)], cwd=tmp,
                               env=env, check=True, capture_output=True)
                def invoke(*args):
                    return subprocess.check_output([f"{tmp}/bin/mr", *args], cwd=tmp,
                                                   env=env, text=True).strip()

                self.assertEqual(invoke("--version"), version)
                self.assertIn("compdef _mr mr", invoke("completion", "zsh"))
                self.assertIn("推論:", invoke("plan", "README"))
                self.assertIn("推論:", invoke("chat", "--dry-run"))

    def test_zsh_interactive(self):
        import pty
        import shutil

        zsh = shutil.which("zsh")
        if not zsh:
            self.skipTest("zsh unavailable")
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            for name in ("mr", "codex"):
                executable = Path(tmp) / name
                executable.write_text('#!/bin/sh\necho "' + name + ' $*"\n')
                executable.chmod(0o755)
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            self.addCleanup(os.close, slave)
            script = 'source "$1"; codex; codex --version; codex exec test; codex </dev/null'
            subprocess.run([zsh, "-f", "-c", script, "test", str(root / "shell/model-router.zsh")],
                           env=dict(os.environ, PATH=tmp), stdin=slave, stdout=slave, check=True)
            self.assertEqual(os.read(master, 4096).decode().splitlines(),
                             ["mr chat", "codex --version", "codex exec test", "codex "])
