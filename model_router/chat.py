"""One local Codex App Server process and one thread per chat."""
import json
import os
import re
import subprocess
import sqlite3
import sys
import termios
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path

from .composer import Composer, HELP
from .display import error, fit, markdown, style, user_block, visible, width
from .status import live_chat, status, waiting, remember_thread, disconnected, abandoned, dismiss
from .context import DEFAULT_CONTEXT, HINTS, handover_files, level
from .forecast import observe
from .git_info import show_tree, show_diff, branch_summary
from .history import history, track, statistics
from .usage import describe, DEFAULT_BUDGET, budget_action, automatic_eco, RecoveryMonitor
from .herdr import HerdrReporter
from .tool_log import ToolLog, tool_info


LAST = object()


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
        with waiting(), (slack.approval() if slack else nullcontext()):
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
        self.limits = {}
        self.forecasts = []
        self.monitor = RecoveryMonitor()
        self.connection_lost = False
        self.thread = None
        self.pressure = 0
        self.tokens = {}
        self.turn_count = 0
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
            self.connection_lost = True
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
            limits = self.limits = p.get("rateLimits") or {}
            if p.get("ordinaryUsageAllowed") is False:
                limits = self.limits = dict(limits, unavailable=True)
            self.forecasts = observe(limits)
            self.monitor.update(limits, self.slack)
            if limits.get("rateLimitReachedType"):
                error("使用制限に到達しました")
            primary = limits.get("primary")
            if self.ui:
                other = limits.get("secondary")
                self.ui.secondary = f"副枠 使用 {other['usedPercent']}%" if other else ""
            if self.ui and primary:
                minutes = primary.get("windowDurationMins")
                period = f"{minutes}分枠" if minutes else "主枠"
                self.ui.usage = f"{period} 使用 {primary['usedPercent']}%"
        else:
            return False
        return True

    def initialize(self, version):
        self.request("initialize", {"clientInfo": {"name": "model_router", "version": version}})
        self.send({"method": "initialized", "params": {}})

    def read_limits(self):
        result = self.request("account/rateLimits/read", {})
        if self.ui:
            self.ui.usage = "使用枠 不明"
        self.notice({"method": "account/rateLimits/updated", "params": result})
        return self.limits

    def start(self, version, resume_id=None):
        self.initialize(version)
        self.open_thread(resume_id)

    def open_thread(self, resume_id):
        cwd = str(Path.cwd())
        if resume_id is True or resume_id is LAST:
            resume_id = self.choose_thread(cwd, latest=resume_id is LAST)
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
        self.pressure = 0
        self.tokens = {}
        self.turn_count = 0
        self.opened = time.monotonic()
        self.pending.clear()
        self.tools = ToolLog()
        self.thread = thread["id"]
        self.model = info["model"]
        self.effort = info.get("reasoningEffort")
        self.defaults = {}
        if self.ui:
            self.ui.profile = self.ui.count = self.ui.context = ""
            self.ui.session = "再開" if resume_id else "接続中"
            self.ui.model = "次の依頼で選択"
        remember_thread(None if thread.get("ephemeral") else self.thread)
        if not thread.get("ephemeral"):
            print(style(f"スレッド ID: {visible(self.thread)}", "dim"), flush=True)
        if resume_id is not None:
            self.show_thread_history(thread, cwd)

    def history_pages(self, thread, cwd):
        if turns := thread.get("turns"):
            yield turns
            return
        params = {"threadId": self.thread, "sortDirection": "asc", "itemsView": "full", "limit": 20}
        try:
            page = self.request("thread/turns/list", params)
        except ChatError:
            if self.connection_lost:
                raise
            # Older servers can return history through thread/read.
            stored = self.request("thread/read", {"threadId": self.thread, "includeTurns": True})["thread"]
            self.check_resume(stored, self.thread, cwd)
            yield stored["turns"]
            return
        while True:
            yield page["data"]
            cursor = page.get("nextCursor")
            if not cursor:
                return
            page = self.request("thread/turns/list", dict(params, cursor=cursor))

    def show_thread_history(self, thread, cwd):
        print(style("会話履歴", "dim"), flush=True)
        try:
            for turns in self.history_pages(thread, cwd):
                for turn in turns:
                    for item in turn["items"]:
                        if item["type"] == "userMessage":
                            lines = [part["text"] if part["type"] == "text" else "[画像]"
                                     for part in item["content"] if part["type"] in ("text", "image", "localImage")]
                            if text := "\n".join(lines):
                                print("\n" + user_block(text, width()), flush=True)
                        elif item["type"] == "agentMessage" and item["text"]:
                            print("\n" + markdown(item["text"]), flush=True)
        except ChatError:
            if self.connection_lost:
                raise
            print(style("会話履歴を最後まで取得できませんでした", "warning"), flush=True)

    def context(self):
        last = (self.tokens.get("last") or {}).get("totalTokens")
        maximum = self.tokens.get("modelContextWindow")
        if isinstance(last, int) and maximum:
            return f"Context 約{last/maximum:.0%} ({last}/{maximum})"
        return "Context 不明"

    def advise_context(self, config):
        previous = self.pressure
        self.pressure = level(self.tokens, config)
        if self.ui and self.pressure:
            self.ui.context = "⚠ " + self.context().split(" (")[0]
        if self.pressure > previous:
            print(style(f"{self.context()}  {HINTS[self.pressure]}", "warning"))
            return self.pressure == 2 and config["auto_compact"]
        return False

    def compact(self):
        self.request("thread/compact/start", {"threadId": self.thread})
        self.pressure = 0
        self.tokens = {}
        self.tools = ToolLog()
        self.changes.clear()
        self.test_failed = False
        self.infra_failure = False
        print("会話を圧縮中…", flush=True)
        result = self.follow(None)
        if result["status"] == "interrupted":
            raise KeyboardInterrupt
        if self.ui:
            self.ui.context = self.context().split(" (")[0]
        print("会話を圧縮しました")

    def choose_thread(self, cwd, latest=False):
        params = {
            "cwd": cwd, "modelProviders": ["openai"], "archived": False,
            "sourceKinds": ["appServer", "cli", "vscode", "exec"],
            "sortKey": "updated_at", "sortDirection": "desc", "limit": 10,
        }
        choices = {}
        if not latest:
            print("このディレクトリの会話履歴（更新順）")
        while True:
            page = self.request("thread/list", params)
            for thread in page["data"]:
                try:
                    self.check_resume(thread, thread["id"], cwd)
                except ChatError:
                    continue
                if latest:
                    return thread["id"]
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
        model = self.actual_model = settings.get("model") or self.model
        effort = settings.get("reasoning") or self.default_effort(model)
        self.tools = ToolLog()
        self.changes.clear()
        self.test_failed = False
        self.infra_failure = False
        if self.ui:
            self.ui.profile = settings["profile"]
            self.ui.model = f"{visible(model)} · {visible(effort)}"
            mode = "手動" if settings["manual"] else "自動"
            info = f"Router: {settings['profile']} · {visible(model)} · {effort} · {mode} · {settings['reason']}"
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
        self.turn_count += 1
        if self.ui:
            self.ui.count = f"{self.turn_count}ターン"
            self.ui.context = self.context().split(" (")[0]
            self.ui.branch = branch_summary()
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
            nonlocal turn
            if turn is None and method == "turn/started":
                turn = p["turn"]["id"]
                return True
            if method == "turn/completed":
                return turn is not None and p["turn"]["id"] != turn
            if p.get("turnId") != turn:
                return True
            item = p.get("item", {})
            if method == "thread/tokenUsage/updated":
                self.tokens = p["tokenUsage"]
            elif method == "item/agentMessage/delta" and self.ui:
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
                        if item["type"] == "commandExecution" and re.search(
                                r"\b(pytest|unittest|npm test|cargo test|go test|vitest|jest)\b",
                                item.get("command", "")):
                            self.test_failed = item.get("exitCode") == 1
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
                self.infra_failure = True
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
                target = self.actual_model = visible(p["toModel"])
                if self.ui:
                    self.ui.model = target
                print(style("Codex がモデルを変更しました:", "warning"), target)


@contextmanager
def connection(ui=None, herdr=None, slack=None):
    process = subprocess.Popen(
        ["codex", "app-server", "--forced-login-method", "chatgpt", "--listen", "stdio://"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
    )
    with process:
        server = Server(process, ui, herdr, slack)
        try:
            yield server
        except (BrokenPipeError, json.JSONDecodeError):
            server.connection_lost = True
            raise
        finally:
            if server.thread and server.connection_lost:
                disconnected()
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()


@contextmanager
def session(version, resume_id=None, ui=None, herdr=None, slack=None):
    with connection(ui, herdr, slack) as server:
        server.start(version, resume_id)
        yield server


def show_usage(version, server=None, period="5h"):
    statistics(period)
    try:
        if server:
            limits = server.read_limits()
        else:
            with connection() as temporary:
                temporary.initialize(version)
                limits = temporary.read_limits()
                server = temporary
    except (ChatError, OSError, KeyError, TypeError, ValueError):
        limits = {}
    print(describe(limits))
    if limits:
        for forecast in server.forecasts:
            print(forecast.describe())
        if not server.forecasts:
            print("消費予測は不明です")
    return limits


def watch_usage(version, period, slack):
    monitor = RecoveryMonitor()
    try:
        while True:
            limits = show_usage(version, period=period)
            monitor.update(limits, slack)
            time.sleep(60)
    except KeyboardInterrupt:
        return 0


def economy_check(server, budget, settings, slack):
    if not (budget["enabled"] or budget["auto_eco"]):
        return "allow"
    try:
        limits = server.read_limits()
    except ChatError:
        if server.connection_lost:
            raise
        limits = {}
    if budget["auto_eco"]:
        active = automatic_eco(limits, server.forecasts if limits else [])
        if active != budget.get("active", False):
            print("自動節約モード ON" if active else "通常モードに戻しました")
        budget["active"] = active
    action = budget_action(limits, settings, budget)
    print(describe(limits))
    if action == "unknown":
        print("残量不明のため通常の判定を使用します")
    if action == "stop":
        error("使用枠の上限に達したため送信しません")
    if action == "confirm" and not confirm_once(
            f"残量が少なくなっています。{settings['profile']} で続けますか？ [y/N] ", slack):
        return "stop"
    return action


def recovery_menu(row):
    print("前回の会話が正常終了していません。依頼は再送しません。")
    print(time.strftime("%Y-%m-%d %H:%M", time.localtime(row["updated"])), visible(row["thread"]))
    show_tree()
    while True:
        try:
            choice = input("1 再開 / 2 新規 / 3 履歴 / q 終了 › ").strip().lower()
        except EOFError:
            raise ResumeCancelled from None
        if choice == "1":
            return row["thread"]
        if choice == "2":
            dismiss(row)
            return None
        if choice == "3":
            return True
        if choice == "q":
            raise ResumeCancelled


def interact(initial, route, confirm, version, resume_id=None, slack=None, budget=None, model_command=None, context=None,
             refresh=None):
    context = context or DEFAULT_CONTEXT
    budget = dict(budget or DEFAULT_BUDGET)
    if not sys.stdin.isatty():
        error("mr chat は対話端末で起動してください")
        return 2
    interactive = sys.stdout.isatty() and os.getenv("TERM") != "dumb"
    herdr = HerdrReporter.from_env()
    if herdr:
        herdr.report("idle")
    if not interactive and os.getenv("TERM") != "dumb":
        enable_line_editing()
    print(style("Model Router", "strong"), style(f"v{version} · /help", "dim"), flush=True)
    prompt = initial
    server = None
    previous = None
    can_retry = False
    try:
        with live_chat() as live, ExitStack() as stack:
            ui = Composer(stack.enter_context(ThreadPoolExecutor(max_workers=1))) if interactive else None
            if resume_id is None and initial is None and (row := abandoned()):
                resume_id = recovery_menu(row)
            if resume_id is not None:
                server = stack.enter_context(session(version, resume_id, ui, herdr, slack))
            while True:
                if prompt is None:
                    try:
                        if ui:
                            ui.eco = "ECO" if budget["enabled"] or budget.get("active") else (
                                "ECO自動待機" if budget["auto_eco"] else "")
                        prompt = ui.read() if ui else input("› ")
                    except EOFError:
                        return 0
                text, prompt = prompt, None
                command = text.strip()
                if command in ("/exit", "/quit"):
                    return 0
                if command in ("/new", "/resume"):
                    target = True if command == "/resume" else None
                    try:
                        if server:
                            server.open_thread(target)
                        else:
                            server = stack.enter_context(session(version, target, ui, herdr, slack))
                    except ResumeCancelled:
                        continue
                    live.set("入力待ち", "")
                    previous = None
                    can_retry = False
                    print("会話を切り替えました")
                    continue
                if command == "/diff":
                    show_diff()
                    if ui:
                        ui.branch = branch_summary()
                    continue
                if command == "/clear":
                    if interactive:
                        print("\033[2J\033[H", end="", flush=True)
                    continue
                words = command.split()
                if words[:1] == ["/model"] and model_command:
                    if refresh and not refresh(budget, context):
                        continue
                    model_command(words[1:])
                    if ui:
                        ui.profile = ""
                        ui.model = "次の依頼で選択"
                    if len(words) > 1:
                        can_retry = False
                    continue
                if command == "/eco auto":
                    budget.update(auto_eco=True, enabled=False, active=False, manual_mode=True)
                    print("自動節約モードを有効にしました")
                    continue
                if len(words) > 1 and words[0] in (
                        "/eco", "/new", "/resume", "/history", "/usage", "/status", "/diff",
                        "/context", "/retry", "/compact", "/summary", "/handover", "/migrate", "/clear", "/tools", "/exit", "/quit", "/paste", "/help"):
                    print("このコマンドは引数を取りません。/help で使い方を確認してください")
                    continue
                if command == "/eco":
                    enabled = not (budget["auto_eco"] or budget["enabled"])
                    budget.update(enabled=enabled, auto_eco=False, active=False, manual_mode=True)
                    print("節約モード", "ON" if budget["enabled"] else "OFF")
                    continue
                if command == "/context":
                    if server:
                        elapsed = int(time.monotonic() - server.opened)
                        print(f"{server.context()} · 今回 {server.turn_count}ターン · {elapsed}秒")
                    else:
                        print("会話は未開始です")
                    continue
                if command == "/compact":
                    if refresh and not refresh(budget, context):
                        continue
                    if not server:
                        print("会話は未開始です")
                    elif confirm_once("使用枠を消費する可能性があります。会話を圧縮しますか？ [y/N] ", slack):
                        if economy_check(server, budget, {"profile": "deep", "rule": "compact",
                                                          "manual": False}, slack) != "stop":
                            live.set("圧縮中")
                            server.compact()
                            live.set("入力待ち")
                    continue
                retry = command == "/retry"
                if command in ("/handover", "/summary", "/migrate"):
                    if not server:
                        print("会話は未開始です")
                        continue
                    text = "この会話の目的、差分、テスト結果、未解決事項、次の作業を秘密情報を除いて日本語で要約してください。"
                    if command == "/migrate":
                        before = handover_files()
                    if command != "/summary":
                        text += ("既存内容を保持し、既存の docs/HANDOVER.md またはルートの HANDOVER.md に追記し、"
                                 "どちらもない場合は docs/HANDOVER.md を作成してください。他のファイルは変更しないでください。")
                    else:
                        text += "ファイルは変更しないでください。"
                    print(text)
                    if not confirm_once("Codex に依頼しますか？ [y/N] ", slack):
                        continue
                elif retry:
                    if not can_retry:
                        print("昇格できる直前の依頼がありません")
                        continue
                    text = ("直前の依頼が未解決です。現在の差分と失敗原因を確認してから、"
                            "未完了の部分だけを再調査してください。既に行った操作を繰り返さないでください。")
                elif command == "/paste":
                    try:
                        text = ui.read(paste=True) if ui else read_paste()
                    except KeyboardInterrupt:
                        print(style("複数行入力を取り消しました", "dim"))
                        continue
                elif command in ("/usage", "/history", "/status"):
                    try:
                        if command == "/status":
                            status()
                        elif command == "/usage":
                            show_usage(version, server)
                        else:
                            history()
                    except (OSError, sqlite3.Error):
                        error("履歴を取得できません")
                    continue
                elif command == "/tools":
                    entries = server.tools.entries if server else []
                    print(style("\n".join(entries) or "操作記録はありません", "dim"))
                    continue
                elif command.startswith("/") and len(words) == 1:
                    print(style(HELP, "dim"))
                    continue
                if not text.strip() or "\0" in text:
                    continue
                try:
                    text.encode("utf-8")
                except UnicodeEncodeError:
                    error("入力に不正な Unicode 文字があります。送信せずに破棄しました。再入力してください")
                    continue
                if refresh and not refresh(budget, context):
                    continue
                unresolved = can_retry and re.fullmatch(
                    r"(?:まだ直らない|まだ直っていない|同じエラー|解決していない)[。！!]*", command)
                escalate = retry or unresolved
                if escalate:
                    show_tree()
                    if not confirm_once("deep で直前の問題を再調査しますか？ [y/N] ", slack):
                        continue
                if ui:
                    ui.buffer.history.append_string(text)
                    print("\n" + user_block(text, width()) + "\n", flush=True)
                settings = route(text, previous, escalate=True) if escalate else route(text, previous)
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
                action = economy_check(server, budget, settings, slack)
                if action == "stop":
                    continue
                if action == "light":
                    settings = route(text, previous, economy=True)
                    print("節約モードで light を選択しました")
                live.set("実行中", settings["profile"])
                with track(settings, "chat") as run:
                    try:
                        server.turn(text, settings)
                        run["model"] = server.actual_model
                        if server.test_failed:
                            run.update(completed=False, outcome="テスト失敗")
                    except ChatError as exc:
                        run["outcome"] = next((label for label in ERROR_LABELS.values()
                                               if label in str(exc)), "失敗")
                        raise
                live.set("入力待ち")
                can_retry = (not settings["manual"] and settings["profile"] != "deep"
                             and settings["rule"] != "conversation" and not server.infra_failure)
                if server.advise_context(context) and command not in ("/handover", "/migrate"):
                    prompt = "/compact"
                if can_retry and server.test_failed:
                    print("テスト失敗を検出しました。")
                    prompt = "/retry"
                if slack:
                    slack.send("タスクが完了しました。次の入力を待っています。")
                if settings["rule"] != "conversation":
                    previous = settings["profile"]
                if command == "/migrate":
                    updated = [name for name, stamp in handover_files().items()
                               if before.get(name) != stamp]
                    if not updated or server.test_failed or server.infra_failure:
                        print("引き継ぎの完了を確認できないため現在の会話を維持します")
                    elif confirm_once(f"{updated[0]} の更新を検出しました。新規会話で AGENTS.md と"
                                      "引き継ぎ文書の確認を Codex に依頼しますか？ [y/N] ", slack):
                        server.open_thread(None)
                        previous = None
                        can_retry = False
                        live.set("入力待ち", "")
                        prompt = (f"AGENTS.md と {updated[0]} を読んで作業状況と次の候補を報告してください。"
                                  "ファイル変更や前回の作業の実行はせず、入力を待ってください。")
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
