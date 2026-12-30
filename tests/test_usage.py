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
