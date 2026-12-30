"""One local Codex App Server process and one thread per chat."""
import json
import os
import subprocess
import sys
import termios
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path

from .composer import Composer, HELP
from .display import error, fit, markdown, style, user_block, visible, width
from .herdr import HerdrReporter
from .tool_log import ToolLog, tool_info


class ResumeCancelled(Exception):
    pass


class ChatError(Exception):
    pass


ERROR_LABELS = {
    "contextWindowExceeded": "コンテキスト上限",
    "sessionBudgetExceeded": "セッションの使用上限",
    "usageLimitExceeded": "使用制限",
    "rateLimitExceeded": "使用制限",
    "unauthorized": "認証エラー",
    "httpConnectionFailed": "上流サービスへの接続エラー",
    "responseStreamConnectionFailed": "上流サービスへの接続エラー",
    "responseStreamDisconnected": "応答ストリームの切断",
    "responseTooManyFailedAttempts": "上流サービスへのリクエストが繰り返し失敗",
    "internalServerError": "サーバーエラー",
    "serverOverloaded": "サーバーの混雑",
    "modelNotFound": "モデルが見つからない",
    "sandboxError": "サンドボックスエラー",
    "badRequest": "無効なリクエスト",
    "modelProviderMismatch": "モデルプロバイダーの不一致",
    "serverShuttingDown": "App Server の停止",
}


def failure_label(info):
    if isinstance(info, dict) and len(info) == 1:
        info = next(iter(info))
    return ERROR_LABELS.get(info) if isinstance(info, str) else None


def enable_line_editing():
    try:
        import readline
    except ImportError:
        return
    # Keep pasted content and approval answers out of readline history.
    readline.set_auto_history(False)
    if "libedit" in (readline.__doc__ or "") or getattr(readline, "backend", "") == "editline":
        readline.parse_and_bind("bind -e")
    else:
        readline.parse_and_bind("set editing-mode emacs")


def confirm_once(message, slack=None):
    # Input typed during a turn must not answer a later approval.
    if os.isatty(0):
        termios.tcflush(0, termios.TCIFLUSH)
    try:
        with slack.approval() if slack else nullcontext():
            return input(style(message, "warning")).lower() == "y"
    except EOFError:
        return False


def read_paste():
    print(style("複数行を入力してください。最後に Enter、空の行で Ctrl-D で送信、Ctrl-C で取り消し。", "dim"))
    lines = []
    try:
        while True:
            lines.append(input())
    except EOFError:
        return "\n".join(lines)
    except KeyboardInterrupt:
        print(style("\n複数行入力を取り消しました", "dim"))
        return ""


class Server:
    def __init__(self, process, ui=None, herdr=None, slack=None):
        self.ui = ui
        self.herdr = herdr
        self.slack = slack
        self.tools = ToolLog()
        self.process = process
        self.serial = 0
        self.thread = None
        self.pending = []
        self.changes = {}

    def send(self, message):
        payload = json.dumps(message, ensure_ascii=False)
        try:
            payload.encode("utf-8")
        except UnicodeEncodeError:
            raise ChatError("送信データに不正な Unicode 文字があるため送信を中止しました") from None
        print(payload, file=self.process.stdin, flush=True)

    def receive(self):
        line = self.process.stdout.readline()
        if not line:
            raise ChatError("App Server との接続が終了しました")
        return json.loads(line)

    def request(self, method, params):
        self.serial += 1
        self.send(dict(id=self.serial, method=method, params=params))
        while True:
            msg = self.receive()
            if "method" in msg:
                if "id" in msg:
                    self.approve(msg)
                elif self.notice(msg):
                    continue
                elif self.thread:
                    self.pending.append(msg)
            elif msg.get("id") == self.serial:
                if "error" in msg:
                    data = msg["error"].get("data")
                    data = data if isinstance(data, dict) else {}
                    reason = next((label for key in ("codexErrorInfo", "type", "reason")
                                   if (label := failure_label(data.get(key)))), "原因不明")
                    raise ChatError(f"{method} に失敗しました（{reason}）")
                return msg["result"]

    def notice(self, msg):
        method = msg["method"]
        p = msg.get("params", {})
        if p.get("threadId") and self.thread and p["threadId"] != self.thread:
            return False
        if method in ("warning", "guardianWarning", "configWarning"):
            message = "\n".join(visible(p[k]) for k in ("message", "summary", "details", "path") if p.get(k))
            print(style("警告  " + message, "warning"), flush=True)
        elif method == "account/rateLimits/updated":
            limits = p["rateLimits"]
            if limits.get("rateLimitReachedType"):
                error("使用制限に到達しました")
            primary = limits.get("primary")
            if self.ui and primary:
                minutes = primary.get("windowDurationMins")
                period = f"{minutes}分枠" if minutes else "主枠"
                self.ui.usage = f"{period} 使用 {primary['usedPercent']}%"
        else:
            return False
        return True

    def start(self, version, resume_id=None):
        self.request("initialize", {"clientInfo": {"name": "model_router", "version": version}})
        self.send({"method": "initialized", "params": {}})
        cwd = str(Path.cwd())
        if resume_id is True:
            resume_id = self.choose_thread(cwd)
        if resume_id is None:
            info = self.request("thread/start", {"cwd": cwd})
        else:
            thread = self.request("thread/read", {"threadId": resume_id})["thread"]
            self.check_resume(thread, resume_id, cwd)
            info = self.request("thread/resume", {"threadId": resume_id, "excludeTurns": True})
            self.check_resume(info["thread"], resume_id, cwd)
            if info["cwd"] != cwd:
                raise ChatError("再開先の作業ディレクトリが一致しません")
        if info["modelProvider"] != "openai":
            raise ChatError("既定の OpenAI プロバイダーのみ使用できます")
        thread = info["thread"]
        self.thread = thread["id"]
        self.model = info["model"]
        self.effort = info.get("reasoningEffort")
        self.defaults = {}
        if self.ui:
            self.ui.session = "再開" if resume_id else "接続中"
            self.ui.model = visible(self.model)
        if not thread.get("ephemeral"):
            print(style(f"スレッド ID: {visible(self.thread)}", "dim"), flush=True)

    def choose_thread(self, cwd):
        params = {
            "cwd": cwd, "modelProviders": ["openai"], "archived": False,
            "sourceKinds": ["appServer", "cli", "vscode", "exec"],
            "sortKey": "updated_at", "sortDirection": "desc", "limit": 10,
        }
        choices = {}
        print("このディレクトリの会話履歴（更新順）")
        while True:
            page = self.request("thread/list", params)
            for thread in page["data"]:
                try:
                    self.check_resume(thread, thread["id"], cwd)
                except ChatError:
                    continue
                number = str(len(choices) + 1)
                choices[number] = thread["id"]
                title = thread.get("name") or thread.get("preview") or thread["id"]
                date = time.strftime("%Y-%m-%d %H:%M", time.localtime(thread["updatedAt"]))
                print(fit(f"{number:>2}. {date}  {title}", width()))
            cursor = page.get("nextCursor")
            if not choices:
                if cursor:
                    params["cursor"] = cursor
                    continue
                print("再開できる会話がありません")
                raise ResumeCancelled
            more = " / n で続きを表示" if cursor else ""
            while True:
                try:
                    answer = input(f"番号で再開{more} / q で終了 › ").strip().lower()
                except EOFError:
                    raise ResumeCancelled from None
                if answer == "q":
                    raise ResumeCancelled
                if answer in choices:
                    return choices[answer]
                if cursor and answer == "n":
                    params["cursor"] = cursor
                    break
                print("表示された番号またはコマンドを入力してください")

    @staticmethod
    def check_resume(thread, resume_id, cwd):
        if thread["id"] != resume_id or thread["cwd"] != cwd:
            raise ChatError("現在の作業ディレクトリで保存されたスレッドを指定してください")
        if thread["modelProvider"] != "openai":
            raise ChatError("既定の OpenAI プロバイダーのみ使用できます")
        if thread["ephemeral"] or thread["status"]["type"] == "active":
            raise ChatError("実行中または一時スレッドを再開できません")

    def approve(self, msg):
        p = msg["params"]
        method = msg["method"]
        if method == "item/commandExecution/requestApproval":
            details = p.get("command")
        elif method == "item/fileChange/requestApproval":
            details = self.changes.get(p.get("itemId"))
        else:
            error("未対応の承認・入力要求を拒否しました")
            self.send({"id": msg["id"], "error": {"code": -32601, "message": "Unsupported request"}})
            return
        decision = "decline"
        if self.thread and p.get("threadId") == self.thread and details:
            if self.herdr:
                self.herdr.report("blocked", "承認が必要です")
                self.herdr.notify("Model Router", "Codex の承認待ち", "request")
            if self.ui:
                print("\a", end="", flush=True)
            print(style("Codex 承認要求", "warning"))
            for label, value in (("対象", details), ("作業場所", p.get("cwd")), ("理由", p.get("reason")),
                                 ("許可範囲", p.get("grantRoot")), ("通信", p.get("networkApprovalContext"))):
                if value is not None:
                    print(f"  {label}  " + visible(json.dumps(value, ensure_ascii=False)))
            if confirm_once("今回だけ許可しますか？ [y/N] ", self.slack):
                decision = "accept"
            if self.herdr:
                self.herdr.report("working")
        else:
            error("対象を確認できないため拒否しました")
        self.send({"id": msg["id"], "result": {"decision": decision}})

    def default_effort(self, model):
        if self.effort and model == self.model:
            return self.effort
        if model not in self.defaults:
            cursor = None
            while True:
                page = self.request("model/list", {"cursor": cursor})
                for entry in page["data"]:
                    self.defaults[entry["model"]] = entry["defaultReasoningEffort"]
                cursor = page.get("nextCursor")
                if not cursor or model in self.defaults:
                    break
        if model not in self.defaults:
            raise ChatError("既定の推論レベルを取得できません。reasoning を設定してください")
        return self.defaults[model]

    def turn(self, text, settings):
        # Overrides persist on the thread. Restore defaults explicitly on every turn.
        model = settings.get("model") or self.model
        effort = settings.get("reasoning") or self.default_effort(model)
        self.tools = ToolLog()
        self.changes.clear()
        if self.ui:
            self.ui.model = f"{visible(model)} · {visible(effort)}"
            mode = "手動" if settings["manual"] else "自動"
            info = f"Router: {settings['profile']} · {effort} · {mode} · {settings['reason']}"
            print(style(fit(info, width()), "dim"), flush=True)
            self.ui.started = time.monotonic()
        if self.herdr:
            self.herdr.report("working")
        result = self.request("turn/start", {
            "threadId": self.thread, "model": model, "effort": effort,
            "input": [{"type": "text", "text": text}],
        })
        turn = result["turn"]["id"]
        duration = None
        try:
            result = self.follow(turn)
            duration = result.get("durationMs")
        except KeyboardInterrupt:
            # The reader may still be waiting for a notification. Do not retry.
            self.serial += 1
            try:
                self.send(dict(id=self.serial, method="turn/interrupt",
                               params={"threadId": self.thread, "turnId": turn}))
            except BrokenPipeError:
                pass
            raise
        finally:
            if self.ui:
                elapsed = int(time.monotonic() - self.ui.started)
                if isinstance(duration, int):
                    elapsed = duration // 1000
                self.ui.started = None
                self.ui.preview = self.ui.activity = ""
                summary = self.tools.summary()
                if summary:
                    summary += "  /tools · "
                print(style(fit(f"{summary}作業時間 {elapsed}秒", width()), "dim"), flush=True)

        if result["status"] == "interrupted":
            raise KeyboardInterrupt
        if self.ui:
            # Signal that the turn ended and the composer is ready for input.
            print("\a", end="", flush=True)
        if self.herdr:
            self.herdr.report("idle")
            self.herdr.notify("Model Router", "入力待ちです", "done")

    def follow(self, turn):
        reported_failure = None
        completed = set()
        previews = {}

        def receive():
            return self.pending.pop(0) if self.pending else self.receive()

        def consume(msg):
            """Handle ephemeral updates without tearing down the active editor."""
            method = msg.get("method")
            if "id" in msg or method in ("warning", "guardianWarning", "configWarning",
                                         "account/rateLimits/updated"):
                return False
            p = msg.get("params", {})
            if p.get("threadId") != self.thread:
                return True
            if method == "turn/completed":
                return p["turn"]["id"] != turn
            if p.get("turnId") != turn:
                return True
            item = p.get("item", {})
            if method == "item/agentMessage/delta" and self.ui:
                key = p["itemId"]
                if key not in completed:
                    previews[key] = (previews.get(key, "") + p["delta"])[-4096:]
                    self.ui.preview = previews[key]
            elif method in ("item/started", "item/completed"):
                if method == "item/completed" and item.get("type") == "agentMessage":
                    return False
                if info := tool_info(item):
                    label, detail = info
                    if method == "item/started":
                        if item["type"] == "fileChange":
                            self.changes[item["id"]] = item.get("changes")
                        if self.ui:
                            self.ui.activity = f"{label}  {detail}"
                    else:
                        failure = self.tools.record(item, label, detail)
                        if self.ui:
                            self.ui.activity = self.tools.summary()
                        if failure:
                            return False
            elif method in ("error", "model/rerouted"):
                return False
            return True

        while True:
            if self.ui:
                msg = self.ui.wait(receive, consume)
            else:
                msg = receive()
                if consume(msg):
                    continue
            if "id" in msg:
                self.approve(msg)
                continue
            if self.notice(msg):
                continue
            p = msg["params"]
            method = msg["method"]
            if method == "turn/completed":
                status = p["turn"]["status"]
                if status in ("completed", "interrupted"):
                    return p["turn"]
                details = p["turn"].get("error") or {}
                reason = failure_label(details.get("codexErrorInfo")) or reported_failure or "原因不明"
                raise ChatError(f"ターンに失敗しました（{reason}）")
            if method == "error":
                reason = failure_label((p.get("error") or {}).get("codexErrorInfo"))
                if p.get("willRetry") is False:
                    reported_failure = reason or reported_failure
                error(f"Codex エラー（{reason or '原因不明'}）")
            elif method == "item/completed":
                item = p["item"]
                if item["type"] != "agentMessage":
                    error(self.tools.entries[-1])
                    continue
                key = item.get("id")
                if key is not None:
                    if key in completed:
                        continue
                    completed.add(key)
                    previews.pop(key, None)
                if self.ui:
                    self.ui.preview = next(reversed(previews.values()), "")
                print("\n" + markdown(item["text"]), flush=True)
            elif method == "model/rerouted":
                target = visible(p["toModel"])
                if self.ui:
                    self.ui.model = target
                print(style("Codex がモデルを変更しました:", "warning"), target)


@contextmanager
def session(version, resume_id=None, ui=None, herdr=None, slack=None):
    process = subprocess.Popen(
        ["codex", "app-server", "--forced-login-method", "chatgpt", "--listen", "stdio://"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
    )
    with process:
        try:
            server = Server(process, ui, herdr, slack)
            server.start(version, resume_id)
            yield server
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()


def interact(initial, route, confirm, version, resume_id=None, slack=None):
    if not sys.stdin.isatty():
        error("mr chat は対話端末で起動してください")
        return 2
    interactive = sys.stdout.isatty() and os.getenv("TERM") != "dumb"
    herdr = HerdrReporter.from_env()
    if herdr:
        herdr.report("idle")
    if not interactive:
        enable_line_editing()
    print(style("Model Router", "strong"), style(f"v{version} · /help", "dim"), flush=True)
    prompt = initial
    server = None
    previous = None
    try:
        with ExitStack() as stack:
            ui = Composer(stack.enter_context(ThreadPoolExecutor(max_workers=1))) if interactive else None
            if resume_id is not None:
                server = stack.enter_context(session(version, resume_id, ui, herdr, slack))
            while True:
                if prompt is None:
                    try:
                        prompt = ui.read() if ui else input("› ")
                    except EOFError:
                        return 0
                text, prompt = prompt, None
                command = text.strip()
                if command in ("/exit", "/quit"):
                    return 0
                if command == "/paste":
                    try:
                        text = ui.read(paste=True) if ui else read_paste()
                    except KeyboardInterrupt:
                        print(style("複数行入力を取り消しました", "dim"))
                        continue
                elif command == "/tools":
                    entries = server.tools.entries if server else []
                    print(style("\n".join(entries) or "操作記録はありません", "dim"))
                    continue
                elif command.startswith("/") and len(command.split()) == 1:
                    print(style(HELP, "dim"))
                    continue
                if not text.strip() or "\0" in text:
                    continue
                try:
                    text.encode("utf-8")
                except UnicodeEncodeError:
                    error("入力に不正な Unicode 文字があります。送信せずに破棄しました。再入力してください")
                    continue
                if ui:
                    ui.buffer.history.append_string(text)
                    print("\n" + user_block(text, width()) + "\n", flush=True)
                settings = route(text, previous)
                if "reply" in settings:
                    if ui:
                        print(style("ローカル  ", "dim") + visible(settings["reply"]), flush=True)
                    else:
                        print("Local >", settings["reply"])
                    continue
                if not confirm(text):
                    if server is None and initial is not None:
                        return 1
                    continue
                if server is None:
                    server = stack.enter_context(session(version, ui=ui, herdr=herdr, slack=slack))
                server.turn(text, settings)
                if slack:
                    slack.send("タスクが完了しました。次の入力を待っています。")
                if settings["rule"] != "conversation":
                    previous = settings["profile"]
    except ResumeCancelled:
        return 0
    except EOFError:
        error("端末の入力が終了しました")
        return 1
    except FileNotFoundError:
        error("Codex CLI が見つかりません")
        return 127
    except KeyboardInterrupt:
        error("中断しました")
        return 130
    except ChatError as exc:
        error(exc)
        return 1
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError, BrokenPipeError):
        error("App Server の応答を処理できません。再送せず終了します")
        return 1
    finally:
        if herdr:
            herdr.release()
