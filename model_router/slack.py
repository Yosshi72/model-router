"""Optional Slack notifications for the interactive chat."""
import http.client
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Timer
from pathlib import Path


class SlackNotifier:
    def __init__(self, host, path, delay):
        self.host = host
        self.path = path
        self.delay = delay

    @classmethod
    def from_env(cls):
        # Do not pass the webhook secret to Codex or its child processes.
        file_values = _read_dotenv(Path.cwd() / ".env")
        url = os.environ.pop("MR_SLACK_WEBHOOK_URL", "") or file_values.get("MR_SLACK_WEBHOOK_URL", "")
        if not url:
            return None
        match = re.fullmatch(
            r"https://(hooks\.slack(?:-gov)?\.com)(/services/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+)",
            url,
        )
        try:
            delay = int(os.getenv("MR_SLACK_APPROVAL_WAIT_SECONDS", file_values.get("MR_SLACK_APPROVAL_WAIT_SECONDS", "60")))
            if not 1 <= delay <= 86400 or match is None:
                raise ValueError
        except ValueError:
            print("Slack 通知の設定が無効です。README の設定手順を確認してください。", file=sys.stderr)
            return None
        return cls(*match.groups(), delay)

    def __enter__(self):
        self.worker = ThreadPoolExecutor(max_workers=1)
        return self

    def __exit__(self, *exc):
        self.worker.shutdown()

    def send(self, message):
        self.worker.submit(self._post, message)

    def _post(self, message):
        connection = http.client.HTTPSConnection(self.host, timeout=3)
        try:
            body = json.dumps({"text": f"Model Router: {message}"})
            connection.request("POST", self.path, body, {"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if response.status == 200:
                    return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        print("Slack 通知を送信できませんでした。", file=sys.stderr)

    @contextmanager
    def approval(self):
        timer = Timer(self.delay, self.send, ("承認待ちです。mr chat の端末を確認してください。",))
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            timer.join()


def _read_dotenv(path):
    """Read only the two Slack settings from a local .env file."""
    values = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return values
    except (OSError, UnicodeError):
        print(".env を読み込めません。Slack 通知を無効にします。", file=sys.stderr)
        return values

    allowed = {"MR_SLACK_WEBHOOK_URL", "MR_SLACK_APPROVAL_WAIT_SECONDS"}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or key not in allowed:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values
