"""Exercise the real inline editor without starting Codex or using an account."""
import os
import pty
import select
import signal
import subprocess
import sys
import termios
import time
import unittest

from wcwidth import wcswidth

from model_router.composer import status_line

LOCAL = """
from model_router.chat import interact
result = interact(None, lambda text, prev: {"reply": "RESULT=" + repr(text)}, None, "test")
print("DONE", result, flush=True)
"""

STREAM = """
import time
from contextlib import contextmanager
from model_router import chat, cli

def events():
    def event(method, **values):
        return dict(method=method, params=dict(threadId="thread", turnId="turn", **values))
    yield event("item/agentMessage/delta", itemId="a", delta="preview")
    time.sleep(0.7)
    yield dict(event("item/commandExecution/requestApproval", command="test"), id=91)
    yield event("item/completed", item=dict(id="a", type="agentMessage", text="**final**"))
    yield event("turn/completed", turn=dict(id="turn", status="completed", durationMs=17000))

@contextmanager
def fake(version, resume_id=None, ui=None, herdr=None, slack=None):
    server = chat.Server(None, ui, herdr, slack)
    server.thread = "thread"
    server.request = lambda method, params: {"turn": {"id": "turn"}}
    server.receive = events().__next__
    server.send = lambda msg: print("RPC", msg, flush=True)
    yield server

chat.session = fake
print("DONE", cli.main(["chat", "--local", "README"]), flush=True)
"""


class EditingTests(unittest.TestCase):
    def start(self, script):
        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        termios.tcsetwinsize(self.slave, (24, 78))
        self.before = termios.tcgetattr(self.slave)
        self.data = b""
        self.proc = subprocess.Popen(
            [sys.executable, "-c", script], stdin=self.slave, stdout=self.slave,
            stderr=self.slave, env=dict(os.environ, TERM="xterm-256color", NO_COLOR="1"))
        self.addCleanup(self.stop)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=4)

    def expect(self, text):
        marker = text.encode()
        deadline = time.monotonic() + 5
        while marker not in self.data:
            if not select.select([self.master], [], [], max(0, deadline - time.monotonic()))[0]:
                self.fail(repr(self.data[-2000:]))
            self.data += os.read(self.master, 4096)
        before, self.data = self.data.split(marker, 1)
        return before

    def type(self, text):
        os.write(self.master, text.encode())

    def finish(self, code=0):
        self.expect(f"DONE {code}")
        self.assertEqual(self.proc.wait(timeout=4), 0)
        after = termios.tcgetattr(self.slave)
        # macOS can set the transient PENDIN bit on return to canonical mode.
        for attrs in (after, self.before):
            attrs[3] &= ~getattr(termios, "PENDIN", 0)
        self.assertEqual(self.before, after)

    def test_dumb_terminal_exit(self):
        self.start("import os; os.environ['TERM'] = 'dumb'\n" + LOCAL)
        self.expect("› ")
        self.type("/exit\r")
        self.finish()

    def test_terminal_editing(self):
        self.start(LOCAL)
        for seq, result in [
            ("本語あ\x7f\x01日\x05!\x1b[D?", "日本語?!"),
            ("abc\x02\x02\x06!\x1b[C?", "ab!c?"),
            ("foo bar\x17baz", "foo baz"),
            ("old新尾\x02\x02\x15前\x06\x0b", "前新"),
            ("上\x1b\r下\x1b[A1\x1b[B\x05!", "上1\n下!"),
            ("\x1b[A", "上1\n下!"),
            ("\x1b[200~a\nb\nc\x1b[201~", "a\nb\nc"),
        ]:
            self.expect("入力")
            self.type(seq + "\r")
            self.expect("RESULT=" + repr(result))
        self.expect("入力")
        self.type("/exit\r")
        self.finish()

    def test_resize_paste_cancel_and_submit(self):
        self.start(LOCAL)
        self.expect("入力")
        self.type("/paste\r")
        self.expect("貼付")
        self.type("cancel\x03")
        self.expect("取り消し")
        self.expect("入力")
        termios.tcsetwinsize(self.slave, (12, 22))
        self.proc.send_signal(signal.SIGWINCH)
        self.type("/paste\r")
        self.expect("貼付")
        self.type("test\r/exit\ry\r\x04")
        self.expect("RESULT=" + repr("test\n/exit\ny"))
        self.expect("入力")
        self.type("\x04")
        self.finish()

    def test_draft_survives_approval_and_stream(self):
        self.start(STREAM)
        self.expect("Router: light")
        self.expect("preview")
        self.type("y\r")
        self.expect("[y/N]")
        self.type("n\r")
        self.expect("'decision': 'decline'")
        self.expect("final")
        self.expect("作業時間 17秒")
        self.expect("\a")
        self.expect("入力")
        self.type("\x01thank \x05ou\r")
        self.expect(" › thank you")
        self.expect("You're welcome!")
        self.expect("入力")
        self.type("/exit\r")
        self.finish()

    def test_rpc_error_restores_terminal(self):
        self.start(STREAM.replace("time.sleep(0.7)", 'raise chat.ChatError("接続エラー")'))
        self.expect("接続エラー")
        self.finish(1)

    def test_interrupt_during_stream(self):
        self.start(STREAM)
        self.expect("preview")
        self.type("\x03")
        self.expect("turn/interrupt")
        self.finish(130)

    def test_status_width(self):
        for width in (12, 30, 100):
            line = status_line(width, "入力", "日本語", "再開", "model", "使用枠 不明")
            self.assertLessEqual(wcswidth(line), width)
            self.assertIn("/help", line)
        self.assertIn("再開", line)
        self.assertIn("使用枠 不明", line)

    def test_waiting_status_is_explicit(self):
        line = status_line(100, "入力待ち · Enterで送信", "project", "新規", "model", "使用枠 不明")
        self.assertIn("入力待ち", line)
        self.assertIn("Enterで送信", line)
