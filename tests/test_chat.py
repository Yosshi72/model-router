import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from model_router import cli


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.tty = self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.proc = self.enterContext(patch("model_router.chat.subprocess.Popen"))
        self.process = self.proc.return_value
        self.output = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.errors = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.enterContext(patch.object(cli.Path, "exists", return_value=False))
        self.messages = [
            {"id": 1, "result": {}},
            {"id": 2, "result": {"thread": {"id": "same"}, "modelProvider": "openai",
                                 "model": "base", "reasoningEffort": "medium"}},
        ]

    def turn(self, number, status="completed", extra=()):
        turn = {"id": str(number)}
        self.messages.append({"id": number, "result": {"turn": turn}})
        self.messages.extend(extra)
        self.messages.extend([
            {"method": "item/completed", "params": {
                "threadId": "same", "turnId": str(number),
                "item": {"type": "agentMessage", "text": "応答"}}},
            {"method": "turn/completed", "params": {
                "threadId": "same", "turn": dict(turn, status=status)}},
        ])

    def run_chat(self, inputs, *args, code=0):
        self.process.stdout = io.StringIO("".join(json.dumps(m) + "\n" for m in self.messages))
        with patch("builtins.input", side_effect=inputs):
            self.assertEqual(cli.main(["chat", *args]), code)
        return [json.loads(c.args[0]) for c in self.process.stdin.write.call_args_list
                if c.args[0].strip()]

    def test_switch_without_sending(self):
        self.resumed_thread()
        item = dict(self.messages[1]["result"]["thread"], updatedAt=1)
        for msg in self.messages[1:]:
            msg["id"] += 2
        self.messages[1:1] = [
            {"id": 2, "result": {"thread": {"id": "first"}, "modelProvider": "openai", "model": "base"}},
            {"id": 3, "result": {"data": [item]}},
        ]
        sent = self.run_chat(["/new", "/resume", "1", "/exit"])
        self.assertEqual([m["method"] for m in sent[2:]],
                         ["thread/start", "thread/list", "thread/read", "thread/resume"])

    def test_private_history(self):
        from model_router.history import database
        self.turn(3)
        self.run_chat(["README PRIVATE-TEXT", "/history", "/exit"])
        with database() as db:
            rows = db.execute("SELECT * FROM runs").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["outcome"], "成功")
            self.assertNotIn("PRIVATE-TEXT", str(tuple(rows[0])))
        self.assertEqual(cli.main(["history", "--limit", "1"]), 0)
        self.assertIn("成功", self.output.getvalue())

    def test_usage_without_thread(self):
        self.messages[1]["result"] = {"rateLimits": {"primary": {"usedPercent": 40},
                                                     "secondary": {"usedPercent": 70}}}
        sent = self.run_chat(["/usage", "/exit"])
        self.assertEqual([m["method"] for m in sent], ["initialize", "initialized", "account/rateLimits/read"])
        self.assertIn("残り 60%", self.output.getvalue())
        self.assertIn("残り 30%", self.output.getvalue())
        self.assertEqual(cli.main(["usage", "--period", "week"]), 0)
        self.assertIn("168 時間", self.output.getvalue())
        self.assertIn("公式使用枠  不明", self.output.getvalue())

    @patch("model_router.chat.show_tree")
    def test_confirmed_escalation_once(self, tree):
        self.turn(3, extra=[{"method": "item/completed", "params": {
            "threadId": "same", "turnId": "3", "item": {"type": "commandExecution",
            "command": "uv run pytest", "exitCode": 1}}}])
        self.turn(4)
        sent = self.run_chat(["テスト", "y", "/retry", "/exit"])
        self.assertEqual(len([m for m in sent if m["method"] == "turn/start"]), 2)
        self.assertEqual(sent[-1]["params"]["effort"], "high")
        self.assertIn("テスト失敗を検出", self.output.getvalue())
        tree.assert_called_once()

    @patch("model_router.chat.show_tree")
    def test_decline_escalation(self, tree):
        self.turn(3)
        sent = self.run_chat(["テスト", "まだ直らない", "n", "/exit"])
        self.assertEqual(len(sent), 4)
        tree.assert_called_once()

    def test_context_compact(self):
        self.turn(3, extra=[{"method": "thread/tokenUsage/updated", "params": {
            "threadId": "same", "turnId": "3", "tokenUsage": {
                "last": {"totalTokens": 80}, "modelContextWindow": 100}}}])
        self.messages.extend([
            {"method": "turn/started", "params": {"threadId": "same", "turn": {"id": "c"}}},
            {"id": 4, "result": {}},
            {"method": "turn/completed", "params": {"threadId": "same", "turn": {
                "id": "c", "status": "completed"}}},
        ])
        sent = self.run_chat(["テスト", "/context", "/compact", "y", "/context", "/exit"])
        self.assertIn("約80%", self.output.getvalue())
        self.assertIn("Context 不明", self.output.getvalue())
        self.assertEqual(sent[-1]["method"], "thread/compact/start")

    def test_handover_requires_confirmation(self):
        self.resumed_thread()
        self.turn(4)
        sent = self.run_chat(["/summary", "n", "/handover", "y", "/exit"], "--resume", "same")
        self.assertIn("HANDOVER.md", sent[-1]["params"]["input"][0]["text"])

    def test_eco_stops_without_turn(self):
        self.messages.append({"id": 3, "result": {"rateLimits": {
            "primary": {"usedPercent": 2}, "secondary": {"usedPercent": 100}}}})
        sent = self.run_chat(["テスト", "/exit"], "--eco")
        self.assertEqual(sent[-1]["method"], "account/rateLimits/read")

    def test_eco_confirm_and_toggle(self):
        self.messages.append({"id": 3, "result": {"rateLimits": {"primary": {"usedPercent": 92}}}})
        self.turn(4)
        sent = self.run_chat(["/eco", "テスト", "n", "/eco", "テスト", "/exit"])
        self.assertEqual([m["method"] for m in sent[3:]], ["account/rateLimits/read", "turn/start"])

    def test_eco_fallback_only(self):
        self.messages.append({"id": 3, "result": {"rateLimits": {"primary": {"usedPercent": 60}}}})
        self.turn(4)
        with patch.object(cli, "load_config", return_value=("standard", {})):
            sent = self.run_chat(["xyz", "/exit"], "--eco")
        self.assertEqual(sent[-1]["params"]["effort"], "low")

    def test_profile_switch(self):
        self.turn(3)
        self.turn(4)
        sent = self.run_chat(["/model deep", "README", "/model auto", "README", "/exit"])
        self.assertEqual([m["params"]["effort"] for m in sent[-2:]], ["high", "low"])

    def test_missing_limits_keeps_manual_profile(self):
        self.messages.append({"id": 3, "error": {}})
        self.turn(4)
        sent = self.run_chat(["テスト", "/exit"], "--profile", "deep", "--eco")
        self.assertEqual(sent[-1]["params"]["effort"], "high")
        self.assertIn("残量不明", self.output.getvalue())

    def test_cancel_picker_preserves_thread(self):
        self.messages.append({"id": 3, "result": {"data": [
            dict(id="other", cwd=str(Path.cwd()), modelProvider="openai", ephemeral=False,
                 status={"type": "notLoaded"}, updatedAt=10)]}})
        self.turn(4)
        sent = self.run_chat(["/new", "/resume", "q", "README", "/exit"])
        self.assertEqual(sent[-1]["params"]["threadId"], "same")

    @patch("model_router.chat.handover_files", side_effect=[{}, {"docs/HANDOVER.md": (10, 50)}])
    def test_confirmed_migration(self, files):
        self.resumed_thread()
        self.turn(4)
        self.messages.append({"id": 5, "result": {"thread": {"id": "new"}, "modelProvider": "openai",
                                                  "model": "base"}})
        self.turn(6)
        for message in self.messages[-2:]:
            message["params"]["threadId"] = "new"
        sent = self.run_chat(["/migrate", "y", "y", "/exit"], "--resume", "same")
        self.assertEqual(sent[-1]["params"]["threadId"], "new")
        self.assertIn("AGENTS.md", sent[-1]["params"]["input"][0]["text"])

    def test_migrate_requires_changed_file(self):
        self.resumed_thread()
        self.turn(4)
        sent = self.run_chat(["/migrate", "y", "/exit"], "--resume", "same")
        self.assertNotIn("thread/start", [m["method"] for m in sent])
        self.assertIn("現在の会話を維持", self.output.getvalue())

    def test_last_skips_active_and_checks_before_resume(self):
        self.resumed_thread()
        item = self.messages[1]["result"]["thread"]
        for msg in self.messages[1:]:
            msg["id"] += 1
        self.messages.insert(1, {"id": 2, "result": {"data": [
            dict(item, id="busy", status={"type": "active"}), dict(item, cwd="/other"), item]}})
        sent = self.run_chat(["/exit"], "--last")
        self.assertEqual([m["method"] for m in sent[2:]], ["thread/list", "thread/read", "thread/resume"])
        self.assertEqual(sent[-1]["params"]["threadId"], "same")

    def test_last_rejects_arguments(self):
        for option in ["--resume", "--dry-run", "--native", "README"]:
            with self.assertRaises(SystemExit):
                cli.main(["chat", "--last", option])
        self.proc.assert_not_called()

    @patch("model_router.chat.show_tree")
    def test_recovery_never_resends(self, tree):
        from model_router.status import abandoned, registry
        with registry() as db:
            db.execute("INSERT INTO recovery VALUES(?,?,0,1)", (str(Path.cwd()), "same"))
        self.resumed_thread()
        sent = self.run_chat(["1", "/exit"])
        tree.assert_called_once()
        self.assertEqual(sent[-1]["method"], "thread/resume")
        self.assertIsNone(abandoned())

    def test_lost_server_keeps_recovery_marker(self):
        from model_router.status import abandoned
        self.messages.append({"id": 3, "result": {"turn": {"id": "3"}}})
        self.run_chat(["テスト"], code=1)
        self.assertEqual(abandoned()["thread"], "same")

    def test_auto_eco_cli_recovers(self):
        self.messages.append({"id": 3, "result": {"rateLimits": {"primary": {"usedPercent": 65}}}})
        self.turn(4)
        self.messages.append({"id": 5, "result": {"rateLimits": {"primary": {"usedPercent": 10}}}})
        self.turn(6)
        with patch.object(cli, "load_config", return_value=("standard", {})):
            sent = self.run_chat(["xyz", "xyz", "/exit"], "--auto-eco")
        self.assertEqual([m["params"]["effort"] for m in sent if m["method"] == "turn/start"],
                         ["low", "medium"])
        self.assertIn("通常モードに戻しました", self.output.getvalue())

    def test_three_turns(self):
        for i in range(3, 6):
            self.turn(i)
        config = ("standard", {"light": {"model": "small", "reasoning": "low"},
                               "deep": {"model": "large", "reasoning": "high"}})
        with patch.object(cli, "load_config", return_value=config):
            sent = self.run_chat(["認証", "テスト", "/exit"], "README")
        self.proc.assert_called_once()
        self.assertIn("chatgpt", self.proc.call_args.args[0])
        self.assertEqual([m["method"] for m in sent],
                         ["initialize", "initialized", "thread/start"] + ["turn/start"] * 3)
        self.assertEqual([(p["threadId"], p["model"], p["effort"]) for p in
                          (m["params"] for m in sent[3:])],
                         [("same", "small", "low"), ("same", "large", "high"),
                          ("same", "gpt-6.2-sol", "medium")])
        self.assertEqual(self.output.getvalue().count("応答"), 3)

    def test_herdr_state_and_notification_on_prompt_wait(self):
        from unittest.mock import Mock

        self.turn(3)
        reporter = Mock()
        with patch("model_router.chat.HerdrReporter.from_env", return_value=reporter):
            self.run_chat(["テスト", "/exit"])
        self.assertEqual([call.args[0] for call in reporter.report.call_args_list],
                         ["idle", "working", "idle"])
        reporter.notify.assert_called_once_with("Model Router", "入力待ちです", "done")
        reporter.release.assert_called_once_with()

    def test_slack_completion_only_after_successful_codex_turn(self):
        from unittest.mock import MagicMock

        self.turn(3)
        self.turn(4, "failed")
        notifier = MagicMock()
        with patch("model_router.slack.SlackNotifier.from_env", return_value=notifier):
            self.run_chat(["こんにちは", "テスト", "テスト"], "--local", code=1)
        notifier.send.assert_called_once_with("タスクが完了しました。次の入力を待っています。")

    def test_exit_without_launch(self):
        self.run_chat(["", "削除", "n", "/exit"])
        self.proc.assert_not_called()

    def test_profile_pinned(self):
        self.turn(3)
        self.turn(4)
        sent = self.run_chat(["README", "認証", "/quit"], "--profile", "light")
        self.assertEqual([m["params"]["effort"] for m in sent[-2:]], ["low", "low"])

    def test_no_retry(self):
        self.turn(3, "failed")
        sent = self.run_chat(["テスト"], code=1)
        self.assertEqual(len(sent), 4)
        self.process.stdin.close.assert_called()

    def test_paste_is_one_turn_and_cannot_answer_approval(self):
        self.turn(3, extra=[{
            "method": "item/commandExecution/requestApproval", "id": 90,
            "params": {"threadId": "same", "turnId": "3", "command": "test"},
        }])
        lines = ["テストを追加", "", "    expected = 1", "/exit", "y"]
        sent = self.run_chat(["/paste", *lines, EOFError, "n", "/exit"])
        turns = [m for m in sent if m.get("method") == "turn/start"]
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["params"]["input"], [{"type": "text", "text": "\n".join(lines)}])
        self.assertEqual(sent[-1], {"id": 90, "result": {"decision": "decline"}})

    def test_paste_risk_in_later_line_requires_confirmation(self):
        self.run_chat(["/paste", "このログを確認", "削除", "y", EOFError, "n", "/exit"])
        self.proc.assert_not_called()

    def test_cancelled_or_empty_paste_does_not_start_server(self):
        self.run_chat(["/paste", "テスト", KeyboardInterrupt, "/paste", EOFError, "/exit"])
        self.proc.assert_not_called()

    def test_structured_turn_failure_reasons(self):
        for info, label in [
            ("usageLimitExceeded", "使用制限"),
            ("unauthorized", "認証エラー"),
            ({"responseStreamDisconnected": {"httpStatusCode": None}}, "応答ストリームの切断"),
            (None, "原因不明"),
        ]:
            with self.subTest(info=info):
                self.messages = self.messages[:2]
                self.process.stdin.write.reset_mock()
                self.turn(3, "failed")
                self.messages[-1]["params"]["turn"]["error"] = {
                    "codexErrorInfo": info, "message": "raw server detail",
                }
                sent = self.run_chat(["テスト"], code=1)
                self.assertEqual(len(sent), 4)
                self.assertIn(label, self.errors.getvalue())
                self.assertNotIn("raw server detail", self.errors.getvalue())
                self.errors.truncate(0)
                self.errors.seek(0)

    def test_final_error_notification_used_only_for_matching_turn(self):
        notices = []
        for turn, retry, reason in [
            ("3", True, "usageLimitExceeded"),
            ("3", False, "unauthorized"),
            ("4", False, "usageLimitExceeded"),
        ]:
            notices.append({"method": "error", "params": {
                "threadId": "same", "turnId": turn, "willRetry": retry,
                "error": {"codexErrorInfo": reason},
            }})
        self.turn(3, "failed", extra=notices)
        self.run_chat(["テスト"], code=1)
        self.assertIn("認証エラー", self.errors.getvalue())

    def test_interrupted_turn_status(self):
        self.turn(3, "interrupted")
        self.assertEqual(len(self.run_chat(["テスト"], code=130)), 4)
        self.assertIn("中断", self.errors.getvalue())

    def stored_thread(self, **overrides):
        thread = dict(id="same", cwd=str(Path.cwd()), modelProvider="openai",
                      ephemeral=False, status={"type": "notLoaded"})
        thread.update(overrides)
        self.messages[1]["result"] = {"thread": thread}
        return thread

    def resumed_thread(self):
        thread = self.stored_thread()
        self.messages.append({"id": 3, "result": {
            "thread": dict(thread, status={"type": "idle"}), "cwd": thread["cwd"],
            "modelProvider": "openai", "model": "base", "reasoningEffort": "medium",
        }})

    def test_resume_picker_pages_and_rechecks_selection(self):
        self.resumed_thread()
        item = dict(self.messages[1]["result"]["thread"], updatedAt=123, preview="履歴")
        self.messages[1]["id"] = 4
        self.messages[2]["id"] = 5
        self.messages[1:1] = [
            {"id": 2, "result": {"data": [
                dict(item, cwd="/other", name="非表示"),
                dict(item, status={"type": "active"}, name="非表示"),
                dict(item, id="first", name="最初の会話")], "nextCursor": "more"}},
            {"id": 3, "result": {"data": [item], "nextCursor": None}},
        ]
        sent = self.run_chat(["99", "n", "2", "/exit"], "--resume", "--profile", "deep")
        self.assertEqual([m["method"] for m in sent[2:]],
                         ["thread/list", "thread/list", "thread/read", "thread/resume"])
        self.assertEqual(sent[2]["params"]["cwd"], str(Path.cwd()))
        self.assertIn("appServer", sent[2]["params"]["sourceKinds"])
        self.assertEqual(sent[3]["params"]["cursor"], "more")
        self.assertEqual(sent[4]["params"]["threadId"], "same")
        self.assertIn("最初の会話", self.output.getvalue())
        self.assertNotIn("非表示", self.output.getvalue())

    def test_resume_picker_empty(self):
        self.messages[1]["result"] = {"data": []}
        self.assertEqual(self.run_chat([], "--resume")[-1]["method"], "thread/list")
        self.assertIn("再開できる会話がありません", self.output.getvalue())

    def test_resume_picker_cancel(self):
        item = self.stored_thread(updatedAt=123, preview="前回の依頼")
        self.messages[1]["result"] = {"data": [item]}
        self.assertEqual(self.run_chat(["q"], "--resume")[-1]["method"], "thread/list")
        self.assertIn("前回の依頼", self.output.getvalue())

    def test_resume_does_not_send_a_turn_when_exiting(self):
        self.resumed_thread()
        sent = self.run_chat(["/exit"], "--resume", "same")
        self.assertEqual([m["method"] for m in sent],
                         ["initialize", "initialized", "thread/read", "thread/resume"])
        self.assertEqual(sent[-1]["params"], {"threadId": "same", "excludeTurns": True})
        self.assertIn("スレッド ID: same", self.output.getvalue())

    def test_resume_sends_only_the_new_prompt_to_existing_thread(self):
        self.resumed_thread()
        self.turn(4)
        sent = self.run_chat(["変更内容を説明して", "/exit"], "--resume", "same", "--profile", "deep")
        self.assertEqual([m["method"] for m in sent[2:]], ["thread/read", "thread/resume", "turn/start"])
        self.assertEqual(sent[-1]["params"]["threadId"], "same")
        self.assertEqual(sent[-1]["params"]["effort"], "high")
        self.assertEqual(sent[-1]["params"]["input"][0]["text"], "変更内容を説明して")

    def test_resume_refuses_different_directory_or_active_thread(self):
        for overrides in ({"cwd": "/other"}, {"status": {"type": "active"}}):
            with self.subTest(overrides=overrides):
                self.process.stdin.write.reset_mock()
                self.stored_thread(**overrides)
                sent = self.run_chat([], "--resume", "same", code=1)
                self.assertEqual([m["method"] for m in sent], ["initialize", "initialized", "thread/read"])

    def test_resume_rpc_failure_does_not_fall_back_to_new_thread(self):
        self.stored_thread()
        self.messages.append({"id": 3, "error": {
            "code": -32600, "message": "raw server detail",
            "data": {"type": "modelProviderMismatch"},
        }})
        sent = self.run_chat([], "--resume", "same", code=1)
        self.assertEqual(sent[-1]["method"], "thread/resume")
        self.assertIn("モデルプロバイダーの不一致", self.errors.getvalue())

    def test_resume_rejects_incompatible_options_without_launch(self):
        for args in (["--native"], ["--dry-run"], ["テスト"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as exc:
                cli.main(["chat", "--resume", "same", *args])
            self.assertEqual(exc.exception.code, 2)
        self.proc.assert_not_called()

    def test_other_provider(self):
        self.messages[1]["result"]["modelProvider"] = "other"
        self.assertEqual(len(self.run_chat(["説明"], code=1)), 3)

    def test_approval(self):
        self.turn(3, extra=[
            {"method": "item/commandExecution/requestApproval", "id": 90,
             "params": {"threadId": "same", "turnId": "3", "command": "test"}},
            {"method": "item/permissions/requestApproval", "id": 91, "params": {}},
        ])
        sent = self.run_chat(["テスト", "", "/exit"])
        self.assertEqual(sent[-2]["result"]["decision"], "decline")
        self.assertIn("error", sent[-1])

    def test_interrupted(self):
        self.process.stdout.readline.side_effect = KeyboardInterrupt
        with patch("builtins.input", return_value="説明"):
            self.assertEqual(cli.main(["chat"]), 130)
        self.process.stdin.close.assert_called()


    def test_pipe_rejected(self):
        self.tty.return_value = False
        self.run_chat([], code=2)
        self.proc.assert_not_called()

    def test_model_default(self):
        self.messages.append({"id": 3, "result": {
            "data": [{"model": "small", "defaultReasoningEffort": "low"}]}})
        self.turn(4)
        config = ("standard", {"light": {"model": "small"}})
        with patch.object(cli, "load_config", return_value=config):
            sent = self.run_chat(["README", "/exit"])
        self.assertEqual(sent[-1]["params"]["effort"], "low")

    def test_greeting_then_work(self):
        self.turn(3)
        self.turn(4)
        config = ("standard", {"light": {"model": "small", "reasoning": "low"}})
        with patch.object(cli, "load_config", return_value=config):
            sent = self.run_chat(["こんにちは", "テストを追加", "/exit"])
        self.assertEqual([(m["params"]["model"], m["params"]["effort"]) for m in sent[-2:]],
                         [("small", "low"), ("gpt-6.2-sol", "medium")])

    def test_task_context_and_reset(self):
        for i in range(3, 9):
            self.turn(i)
        sent = self.run_chat(["DB移行", "y", "続けて", "ありがとう", "それを実装して", "Hello",
                              "テスト追加", "/exit"])
        self.assertEqual([m["params"]["model"] for m in sent[3:]],
                         ["gpt-6.3-astra", "gpt-6.3-astra", "gpt-6-luna", "gpt-6.3-astra",
                          "gpt-6-luna", "gpt-6.2-sol"])

    def test_local_only(self):
        self.run_chat(["こんにちは", "ありがとう", "Hello!", "Thanks", "/exit"], "--local")
        self.proc.assert_not_called()
        self.assertEqual(self.output.getvalue().count("Local >"), 4)

    def test_local_mixed(self):
        self.turn(3)
        self.turn(4)
        sent = self.run_chat(["こんにちは、テスト追加", "ありがとう", "続けて", "/exit"], "--local")
        self.assertEqual([m["params"]["model"] for m in sent[3:]], ["gpt-6.2-sol"] * 2)

    def test_manual_model(self):
        self.turn(3)
        sent = self.run_chat(["Hello", "/exit"], "--model", "manual-id", "--local")
        self.assertEqual(sent[-1]["params"]["model"], "manual-id")

    def test_invalid_input_recovers_before_sending(self):
        self.turn(3)
        broken = "あ".encode()[:-1].decode("utf-8", "surrogateescape")
        valid = "現在のバージョンは？😀"
        sent = self.run_chat([broken, "/paste", "secret", "\ud800", EOFError, valid, "/exit"])
        self.assertEqual(self.errors.getvalue().count("再入力"), 2)
        self.assertNotIn("secret", self.errors.getvalue())
        self.assertEqual(sent[-1]["params"]["input"][0]["text"], valid)

    def test_invalid_rpc_never_written(self):
        from model_router.chat import Server, ChatError
        with self.assertRaises(ChatError):
            Server(self.process).send({"model": "bad\ud800"})
        self.process.stdin.write.assert_not_called()

    def test_resume_reroute_and_next_model(self):
        self.resumed_thread()
        self.turn(4, extra=[{"method": "model/rerouted", "params": {
            "threadId": "same", "turnId": "4", "toModel": "replacement"}}])
        self.turn(5)
        sent = self.run_chat(["README", "テスト", "/exit"], "--resume", "same")
        self.assertEqual([m["params"]["model"] for m in sent[-2:]],
                         ["gpt-6-luna", "gpt-6.2-sol"])
        self.assertIn("replacement", self.output.getvalue())

        from model_router.history import database
        with database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM runs WHERE model='replacement'").fetchone()[0], 1)

    @patch("model_router.chat.show_tree")
    def test_stream_duplicates_and_tool_details(self, tree):
        def event(method, **values):
            return dict(method=method, params=dict(threadId="same", turnId="3", **values))

        done = event("item/completed", item=dict(id="a", type="agentMessage", text="確定文"))
        tool = dict(id="b", type="commandExecution", command="pytest", status="completed",
                    aggregatedOutput="private output", exitCode=0)
        self.turn(3, extra=[
            event("item/agentMessage/delta", itemId="a", delta="未確定"),
            done, done,
            event("item/completed", item=tool),
            event("item/completed", item=dict(tool, id="c", exitCode=1, status="failed")),
            {"method": "warning", "params": {"message": "重要な警告"}},
        ])
        self.run_chat(["テスト", "n", "/tools", "/exit"])
        tree.assert_called_once()
        output = self.output.getvalue()
        self.assertEqual(output.count("確定文"), 1)
        self.assertNotIn("未確定", output)
        self.assertNotIn("Codex", output)
        self.assertIn("pytest", output)
        self.assertIn("重要な警告", output)
        self.assertIn("exit 1", self.errors.getvalue())
        self.assertNotIn("private output", output + self.errors.getvalue())

    def test_file_approval_and_tools(self):
        path = str(Path.cwd() / "docs/example.md")
        change = {"type": "fileChange", "id": "edit", "changes": [{"path": path, "diff": "patch"}]}
        params = {"threadId": "same", "turnId": "3", "item": change}
        self.turn(3, extra=[
            {"method": "item/started", "params": params},
            {"method": "item/fileChange/requestApproval", "id": 90,
             "params": dict(threadId="same", turnId="3", itemId="edit")},
            {"method": "item/completed", "params": dict(params, item=dict(change, status="completed"))},
        ])
        sent = self.run_chat(["テスト", "y", "/tools", "/exit"])
        self.assertEqual(sent[-1]["result"]["decision"], "accept")
        output = self.output.getvalue()
        self.assertIn(path, output)
        self.assertIn("編集  docs/example.md", output)
        self.assertEqual(output.count("patch"), 1)

    def test_usage_only_from_notification(self):
        from types import SimpleNamespace
        from model_router.chat import Server
        ui = SimpleNamespace(usage="不明")
        server = Server(self.process, ui)
        server.notice({"method": "account/rateLimits/updated", "params": {"rateLimits": {}}})
        self.assertEqual(ui.usage, "不明")
        server.notice({"method": "account/rateLimits/updated", "params": {"rateLimits": {
            "primary": {"windowDurationMins": 300, "usedPercent": 87},
            "rateLimitReachedType": "rate_limit_reached"}}})
        self.assertEqual(ui.usage, "300分枠 使用 87%")
        self.assertIn("使用制限", self.errors.getvalue())
