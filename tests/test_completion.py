import os
import pty
import select
import shutil
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ZSH = shutil.which("zsh")


@pytest.mark.skipif(not ZSH, reason="zsh unavailable")
@pytest.mark.parametrize("setup", [
    "compinit -D -i; source shell/model-router.zsh",
    'compinit -D -i; eval "$("$MR_PYTHON" -m model_router.cli completion zsh)"',
    "fpath=($PWD/shell $fpath); compinit -D -i",
])
def test_zsh_completion(setup):
    master, slave = pty.openpty()
    termios.tcsetwinsize(slave, (32, 120))
    env = dict(os.environ, MR_PYTHON=sys.executable, TERM="xterm", ZDOTDIR=os.environ["MR_STATE_DIR"],
               HISTFILE="", PS1="", RPS1="")
    shell = subprocess.Popen([ZSH, "-fi"], cwd=ROOT, env=env,
                             stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)

    def exchange(line, marker):
        os.write(master, line.encode())
        data = b""
        end = time.monotonic() + 5
        while marker not in data:
            if not select.select([master], [], [], max(0, end - time.monotonic()))[0]:
                pytest.fail(repr(data[-1200:]))
            data += os.read(master, 4096)
        return data

    try:
        exchange("autoload -Uz compinit; " + setup + "; "
                 "capture_buffer() { print -r -- '<'$BUFFER'>'; BUFFER=''; zle accept-line; }; "
                 "zle -N capture_buffer; bindkey '^X' capture_buffer; bindkey '^I' expand-or-complete; "
                 "print READY$((3+4))\r", b"READY7")
        cases = [
            ("mr ch", "mr chat"), ("mr chat --auto", "mr chat --auto-eco"),
            ("mr chat --profile st", "mr chat --profile standard"),
            ("mr run --profile=de", "mr run --profile=deep"),
            ("mr usage --period we", "mr usage --period week"),
            ("mr status --wa", "mr status --watch"),
            ("mr doctor --config config.ex", "mr doctor --config config.example.toml"),
            ("mr --ver", "mr --version"),
            ("mr chat --eco --auto", "mr chat --eco --auto"),
            ("mr chat --resume some-id --deb", "mr chat --resume some-id --debug"),
            ("mr chat --last --res", "mr chat --last --res"),
            ("mr chat --res", "mr chat --resume"),
            ("mr chat --resume --pr", "mr chat --resume --profile="),
            ("mr mod", "mr models"),
            ("mr config sh", "mr config show"),
            ("mr config set standard.r", "mr config set standard.reasoning"),
            ("mr config set deep.reasoning x", "mr config set deep.reasoning xhigh"),
            ("mr completion z", "mr completion zsh"),
        ]
        for partial, expected in (cases if "source " in setup else cases[:2]):
            result = exchange(partial + "\t\x18", b">")
            assert result.split(b"<")[-1].split(b">")[0].decode().rstrip() == expected, result.decode()
    finally:
        shell.kill()
        shell.wait()
        os.close(master)
