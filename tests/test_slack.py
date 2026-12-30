import json
import os
from threading import Event
from unittest.mock import patch

import pytest

from model_router.chat import confirm_once
from model_router.slack import SlackNotifier


def test_configuration_removes_secret_from_child_environment(monkeypatch):
    monkeypatch.setenv("MR_SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/test")
    monkeypatch.setenv("MR_SLACK_APPROVAL_WAIT_SECONDS", "2")
    assert SlackNotifier.from_env().delay == 2
    assert "MR_SLACK_WEBHOOK_URL" not in os.environ


def test_posts_status_as_json():
    with patch("model_router.slack.http.client.HTTPSConnection") as connect:
        connection = connect.return_value
        connection.getresponse.return_value.__enter__.return_value.status = 200
        with SlackNotifier("hooks.slack.com", "/services/T/B/test", 60) as notifier:
            notifier.send("完了")
    method, path, body, headers = connection.request.call_args.args
    assert (method, path) == ("POST", "/services/T/B/test")
    assert json.loads(body) == {"text": "Model Router: 完了"}
    assert headers == {"Content-Type": "application/json"}


def test_long_approval_notifies_while_input_is_blocked(monkeypatch):
    sent = Event()

    def answer(_prompt):
        assert sent.wait(4)
        return "n"

    monkeypatch.setattr("model_router.chat.os.isatty", lambda _: False)
    with SlackNotifier("hooks.slack.com", "/services/T/B/test", 1) as notifier:
        with patch.object(notifier, "_post", side_effect=lambda _: sent.set()) as post:
            with patch("builtins.input", side_effect=answer):
                assert not confirm_once("許可しますか？ ", notifier)
        post.assert_called_once()


@pytest.mark.parametrize("result", ["y", "n", EOFError(), KeyboardInterrupt()])
def test_confirmation_cancels_the_timer(result, monkeypatch):
    monkeypatch.setattr("model_router.chat.os.isatty", lambda _: False)
    with patch("model_router.slack.Timer") as timer:
        with SlackNotifier("hooks.slack.com", "/services/T/B/test", 60) as notifier:
            with patch("builtins.input", side_effect=[result]):
                if isinstance(result, KeyboardInterrupt):
                    with pytest.raises(KeyboardInterrupt):
                        confirm_once("許可しますか？ ", notifier)
                else:
                    assert confirm_once("許可しますか？ ", notifier) == (result == "y")
    timer.return_value.cancel.assert_called_once()


def test_configuration_reads_dotenv_and_environment_overrides(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        'MR_SLACK_WEBHOOK_URL="https://hooks.slack.com/services/T/B/from-file"\n'
        "MR_SLACK_APPROVAL_WAIT_SECONDS=7\n",
        encoding="utf-8",
    )
    notifier = SlackNotifier.from_env()
    assert notifier.path == "/services/T/B/from-file"
    assert notifier.delay == 7

    monkeypatch.setenv("MR_SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/from-env")
    monkeypatch.setenv("MR_SLACK_APPROVAL_WAIT_SECONDS", "9")
    notifier = SlackNotifier.from_env()
    assert notifier.path == "/services/T/B/from-env"
    assert notifier.delay == 9
