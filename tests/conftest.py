import pytest


@pytest.fixture(autouse=True)
def isolate_notification_environment(monkeypatch):
    for name in ("HERDR_ENV", "HERDR_BIN_PATH", "HERDR_PANE_ID",
                 "MR_SLACK_WEBHOOK_URL", "MR_SLACK_APPROVAL_WAIT_SECONDS"):
        monkeypatch.delenv(name, raising=False)
