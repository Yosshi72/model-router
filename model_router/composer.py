"""Inline editor and transient progress. Completed blocks use terminal scrollback."""
import asyncio
import os
import sys
import time
from pathlib import Path

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.output.vt100 import Vt100_Output
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.text import Text
from wcwidth import wcswidth

from .git_info import branch_summary
from .display import enabled, fit, shorten, visible

HELP = """Enter 送信   Alt+Enter 改行   ↑↓ 行移動・履歴   Ctrl+C 中断
Ctrl+A/E 行頭・行末   Ctrl+B/F 左右   Ctrl+W 単語削除   Ctrl+U/K 行頭・行末まで削除
/new 新規会話   /resume 履歴から再開   /retry deep で再調査
/history 実行履歴   /usage 使用量   /eco 節約切替   /eco auto 自動節約   /status 稼働状況
/context 使用状況   /compact 圧縮   /summary 要約   /handover 引き継ぎ   /migrate 新規会話へ引き継ぎ
/diff Git差分   /model [auto|light|standard|deep]   /clear 画面消去
/paste 複数行を Ctrl+D で送信   /tools 直近の操作   /exit /quit 終了"""


def status_line(columns, state, project, session, model, usage, extra=()):
    fields = [state, "/help"]
    for part in (project, *extra, model, session, usage):
        if part and wcswidth(" · ".join([*fields, part])) <= columns:
            fields.insert(-1, part)
    return fit(" · ".join(fields), columns)


class Composer:
    def __init__(self, reader):
        self.reader = reader
        self.project = visible(Path.cwd().name)
        self.branch = branch_summary()
        self.profile = ""
        self.context = ""
        self.count = ""
        self.eco = ""
        self.secondary = ""
        self.session = "新規"
        self.model = ""
        self.usage = "使用枠 不明"
        self.started = None
        self.activity = ""
        self.preview = ""
        self.paste = False
        self.buffer = Buffer(multiline=True)
        output = Vt100_Output.from_pty(sys.stdout, term=os.getenv("TERM"))
        # Don't request cursor reports in multiplexers which may never reply.
        output.enable_cpr = False
        self.size = output.get_size
        editor = Window(
            BufferControl(buffer=self.buffer), wrap_lines=True, dont_extend_height=True,
            height=Dimension(min=1, max=10), style="class:input",
            get_line_prefix=lambda row, wrap: [("class:prompt", " › " if row == wrap == 0 else "   ")],
        )
        progress = ConditionalContainer(
            Window(FormattedTextControl(self.progress), dont_extend_height=True),
            filter=Condition(lambda: self.started is not None),
        )
        # Keep the conversation in terminal scrollback and push the live composer
        # to the bottom of the current terminal viewport.
        layout = HSplit([
            Window(height=Dimension(min=0, weight=1)),
            progress, editor,
            Window(FormattedTextControl(self.status), height=1, style="class:status"),
        ])
        colors = {"input": "bg:#30343b #f5f5f5", "prompt": "bold #75dcea",
                  "status": "#91a0b4"} if enabled(sys.stdout) else {}
        self.app = Application(
            layout=Layout(layout, focused_element=editor), output=output,
            style=Style.from_dict(colors), key_bindings=self.bindings(),
            erase_when_done=True, min_redraw_interval=0.05,
        )

    def status(self):
        state = "入力待ち · Enterで送信"
        if self.started is not None:
            state = f"作業中 {int(time.monotonic() - self.started)}秒"
        elif self.paste:
            state = "貼付 · Ctrl+D 送信"
        return status_line(self.size().columns, state, self.project, self.session,
                           self.model, self.usage, (self.eco, self.profile, self.branch,
                                                    self.count, self.context, self.secondary))

    def progress(self):
        size = self.size()
        width = max(2, size.columns - 1)
        rows = min(6, max(0, size.rows // 3))
        lines = []
        if self.preview and rows:
            tail = visible(shorten(self.preview[-width * rows:]))
            lines = [row.plain for row in Text(tail).wrap(Console(width=width), width)][-rows:]
        hint = (self.activity or "回答を生成中") + " · 下書き可 · Ctrl+C 中断"
        return [("", "\n".join(lines) + ("\n" if lines else "")),
                ("class:status", fit(hint, width))]

    def bindings(self):
        keys = KeyBindings()

        @keys.add("enter")
        def send(event):
            if self.paste:
                self.buffer.newline(copy_margin=False)
            elif self.started is None:
                event.app.exit(result=self.buffer.text)

        @keys.add("escape", "enter")
        def newline(event):
            self.buffer.newline(copy_margin=False)

        @keys.add("c-d")
        def finish(event):
            if self.paste:
                event.app.exit(result=self.buffer.text.removesuffix("\n"))
            elif self.buffer.text:
                self.buffer.delete()
            elif self.started is None:
                event.app.exit(exception=EOFError)

        @keys.add("c-c")
        @keys.add(Keys.SIGINT)
        def interrupt(event):
            event.app.exit(exception=KeyboardInterrupt)

        @keys.add("c-u")
        def kill_start(event):
            self.buffer.delete_before_cursor(len(self.buffer.document.current_line_before_cursor))

        @keys.add("c-k")
        def kill_end(event):
            self.buffer.delete(len(self.buffer.document.current_line_after_cursor))

        @keys.add("up")
        def up(event):
            self.buffer.auto_up()

        @keys.add("down")
        def down(event):
            self.buffer.auto_down()

        return keys

    def read(self, paste=False):
        self.paste = paste
        try:
            return self.app.run()
        finally:
            self.buffer.reset()
            self.paste = False

    def wait(self, receive, consume):
        """Read RPC off the UI thread. Yield the terminal for prompts or final output."""
        async def pump():
            loop = asyncio.get_running_loop()
            try:
                while True:
                    msg = await loop.run_in_executor(self.reader, receive)
                    if not consume(msg):
                        self.app.exit(result=msg)
                        return
                    self.app.invalidate()
            except Exception as exc:
                self.app.exit(exception=exc)

        self.app.refresh_interval = 0.5
        try:
            return self.app.run(pre_run=lambda: self.app.create_background_task(pump()))
        finally:
            self.app.refresh_interval = None
