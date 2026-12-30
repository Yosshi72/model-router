import pytest


@pytest.fixture(autouse=True)
def isolate_notification_environment(monkeypatch):
    for name in ("HERDR_ENV", "HERDR_BIN_PATH", "HERDR_PANE_ID",
                 "MR_SLACK_WEBHOOK_URL", "MR_SLACK_APPROVAL_WAIT_SECONDS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def isolate_state(monkeypatch):
    from tempfile import TemporaryDirectory
    from pathlib import Path

    with TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as state:
        monkeypatch.setenv("MR_STATE_DIR", state)
        yield
