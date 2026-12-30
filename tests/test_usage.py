import os
import time
from pathlib import Path

import pytest

from model_router import cli
from model_router.history import database, statistics, track
from model_router.usage import DEFAULT_BUDGET, budget_action


@pytest.mark.parametrize("used,profile,expected", [
    (0, "deep", "allow"), (70, "deep", "allow"), (71, "deep", "confirm"),
    (90, "standard", "allow"), (91, "standard", "confirm"),
    (99, "light", "allow"), (100, "light", "stop"),
])
def test_thresholds(used, profile, expected):
    settings = dict(profile=profile, rule="development", manual=False)
    limits = {"primary": {"usedPercent": 0}, "secondary": {"usedPercent": used}}
    assert budget_action(limits, settings, DEFAULT_BUDGET) == expected


def test_unknown_and_explicit():
    settings = dict(profile="standard", rule="fallback", manual=True)
    assert budget_action({}, settings, DEFAULT_BUDGET) == "unknown"
    assert budget_action({"unavailable": True}, settings, DEFAULT_BUDGET) == "stop"
    assert budget_action({"primary": {"usedPercent": 60}}, settings, DEFAULT_BUDGET) == "allow"


def test_budget_config():
    path = Path(os.environ["MR_STATE_DIR"]) / "config.toml"
    path.write_text("[budget]\nenabled=true\ncritical_threshold=20")
    budget = DEFAULT_BUDGET.copy()
    cli.load_config(path, budget=budget)
    assert budget["enabled"] and budget["critical_threshold"] == 20
    path.write_text("[budget]\ncritical_threshold=101")
    assert cli.main(["plan", "--config", str(path), "README"]) == 2


def test_rolling_statistics(capsys):
    with track(dict(profile="standard", model="mock-model", rule="test"), "chat"):
        pass
    with database() as db:
        db.execute("UPDATE runs SET started=?", (time.time() - 6 * 3600,))
    statistics()
    assert "mock-model" not in capsys.readouterr().out
    statistics("day")
    assert "mock-model" in capsys.readouterr().out


def sample(used, reset=18000):
    return {"primary": {"usedPercent": used, "windowDurationMins": 300, "resetsAt": reset}}


def test_forecast_boundaries():
    from model_router.forecast import observe

    assert observe(sample(30), 0)[0].pace is None
    assert observe(sample(35), 299)[0].pace is None
    prediction = observe(sample(40), 600)[0]
    assert prediction.pace == 60 and prediction.early
    assert "1.00時間後" in prediction.describe()
    assert observe(sample(10), 700)[0].pace is None
    assert observe(sample(10), 1100)[0].pace == 0
    assert observe(sample(11, 18100), 1200)[0].pace is None
    assert observe(sample(90), 18001) == []
    assert observe({}, 0) == []


def test_separate_windows_and_limit_ids():
    from model_router.forecast import observe

    limits = sample(42)
    limits["secondary"] = dict(limits["primary"], windowDurationMins=10080)
    observe(limits, 100)
    assert "ポイント/日" in observe(limits, 600)[1].describe()
    assert observe(dict(limits, limitId="other"), 900)[0].pace is None


def test_watch_recovers_once():
    from unittest.mock import Mock, patch
    from model_router.chat import watch_usage

    slack = Mock()
    blocked = {"secondary": {"usedPercent": 100}}
    with patch("model_router.chat.show_usage", side_effect=[
        blocked, {}, sample(0), {"secondary": {"usedPercent": 0}}, sample(20), KeyboardInterrupt
    ]), patch("model_router.chat.time.sleep"):
        assert watch_usage("test", "5h", slack) == 0
    slack.send.assert_called_once_with("Codex の使用枠が回復しました。")


def test_auto_eco_switches_back():
    from unittest.mock import Mock
    from model_router.chat import economy_check
    from model_router.forecast import Forecast

    server = Mock(forecasts=[Forecast(300, 80, 4, 30)])
    server.read_limits.return_value = sample(20)
    budget = dict(DEFAULT_BUDGET, auto_eco=True)
    settings = dict(profile="standard", rule="fallback", manual=False)
    assert economy_check(server, budget, settings, None) == "light"
    server.forecasts = []
    assert economy_check(server, budget, settings, None) == "allow"
    assert not budget["active"]


def test_context_levels_and_once(capsys):
    from model_router.chat import Server
    from model_router.context import DEFAULT_CONTEXT

    server = Server(None)
    config = dict(DEFAULT_CONTEXT, auto_compact=True)
    for amount, expected in [(59, 0), (60, 1), (75, 2), (85, 3), (90, 4), (30, 0)]:
        server.tokens = {"last": {"totalTokens": amount}, "modelContextWindow": 100}
        assert server.advise_context(config) == (amount == 75)
        assert server.pressure == expected
        assert not server.advise_context(config)
    assert capsys.readouterr().out.count("/migrate") == 1


def test_sample_retention_without_reset_or_account_info():
    from model_router.forecast import observe

    limits = {"primary": {"usedPercent": 42}, "accountId": "DO-NOT-STORE"}
    assert observe(limits, 100) == []
    with database() as db:
        row = db.execute("SELECT * FROM samples").fetchone()
        assert row["used"] == 42
        assert "DO-NOT-STORE" not in str(tuple(row))
    observe({}, 31 * 86400)
    with database() as db:
        assert db.execute("SELECT count(*) FROM samples").fetchone()[0] == 0


def test_context_config_bounds():
    from model_router.context import DEFAULT_CONTEXT

    path = Path(os.environ["MR_STATE_DIR"]) / "context.toml"
    path.write_text("[context]\ncompact_threshold=70\nauto_compact=true")
    config = DEFAULT_CONTEXT.copy()
    cli.load_config(path, context=config)
    assert config["auto_compact"] and config["compact_threshold"] == 70
    path.write_text("[context]\nnew_threshold=75")
    with pytest.raises(cli.ConfigError):
        cli.load_config(path, context=config)
