import json
import os
import shlex
import sys
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from model_router import cli


@pytest.fixture
def config(monkeypatch):
    root = Path(os.environ["MR_STATE_DIR"])
    monkeypatch.setattr(cli, "load_version", lambda: "test")
    monkeypatch.setattr(cli, "ROOT", root)
    monkeypatch.chdir(root)
    example = cli.PACKAGE / "config.example.toml"
    (root / "config.example.toml").write_bytes(example.read_bytes())
    return root / "config.toml"


def test_show_project_overrides_without_unknown_keys(config, capsys):
    config.write_text('[profiles.standard]\nreasoning="high"\nother="do-not-print"')
    (config.parent / ".model-router.toml").write_text('[profiles.standard]\nreasoning="low"')
    assert cli.main(["config", "show"]) == 0
    text = capsys.readouterr().out
    assert "standard.reasoning = high" in text and "standard.reasoning = low" in text
    assert "do-not-print" not in text


def test_set_examples_preserve_comments(config):
    original = b"# header\r\n[profiles.standard]\r\nreasoning = 'medium'  # old\r\n"
    config.write_bytes(original)
    assert cli.main(["config", "set", "standard.reasoning", "high"]) == 0
    assert config.read_bytes() == original.replace(b"'medium'", b'"high"')
    assert cli.main(["config", "set", "deep.reasoning", "xhigh"]) == 0
    assert cli.main(["config", "set", "standard.model", "custom-id"]) == 0
    assert cli.load_config(config)[1] == {
        "standard": {"model": "custom-id", "reasoning": "high"}, "deep": {"reasoning": "xhigh"}}


def test_create_and_read_back(config, capsys):
    example = config.with_name("config.example.toml")
    original = example.read_bytes()
    for key, value in (("budget.enabled", "true"), ("context.compact_threshold", "71"),
                       ("router.default_profile", "standard"), ("deep.reasoning", "xhigh")):
        assert cli.main(["config", "set", key, value]) == 0
    assert example.read_bytes() == original
    parsed = tomllib.loads(config.read_text())
    assert parsed["budget"]["enabled"] is True
    assert parsed["context"]["compact_threshold"] == 71
    assert parsed["router"]["default_profile"] == "standard"
    assert cli.main(["plan", "認証"]) == 0
    assert "xhigh" in capsys.readouterr().out


@pytest.mark.parametrize("key,value", [
    ("standard.reasoning", "invalid"), ("deep.model", "bad id"), ("missing.model", "test"),
    ("budget.enabled", "wrong"), ("context.new_threshold", "10"), ("router.default_profile", "fake"),
])
def test_invalid_set_preserves_config(config, key, value):
    before = b'[router]\ndefault_profile = "light"\n'
    config.write_bytes(before)
    assert cli.main(["config", "set", key, value]) == 2
    assert config.read_bytes() == before


def test_edit_validates_before_saving(config, monkeypatch):
    monkeypatch.delenv("VISUAL", raising=False)
    script = config.parent / "edit file.py"
    monkeypatch.setenv("EDITOR", shlex.join([sys.executable, str(script)]))
    script.write_text("import sys\nopen(sys.argv[1], 'w').write('invalid toml')")
    assert cli.main(["config", "edit"]) == 2
    assert not config.exists()
    script.write_text("""import sys
from pathlib import Path
p = Path(sys.argv[1])
p.write_text(p.read_text().replace('"medium"', '"high"'))
""")
    assert cli.main(["config", "edit"]) == 0
    assert cli.load_config(config)[1]["standard"]["reasoning"] == "high"


def test_concurrent_change(config, monkeypatch):
    config.write_text("[router]")
    monkeypatch.setenv("VISUAL", "editor")
    with patch("model_router.settings.subprocess.run") as edit:
        def change(argv):
            config.write_text("# changed elsewhere")
            return type("Result", (), {"returncode": 0})
        edit.side_effect = change
        assert cli.main(["config", "edit"]) == 2
    assert config.read_text() == "# changed elsewhere"


def test_reset_requires_confirmation_and_backs_up(config):
    original = b"broken = ["
    config.write_bytes(original)
    with patch("builtins.input", side_effect=["", "y"]):
        assert cli.main(["config", "reset"]) == 0
        assert config.read_bytes() == original
        assert cli.main(["config", "reset"]) == 0
    assert config.read_bytes() == (cli.PACKAGE / "config.example.toml").read_bytes()
    assert [p.read_bytes() for p in config.parent.glob("config.toml.bak-*")] == [original]


def test_models_only_visible_supported(config, capsys):
    config.write_text("invalid")
    model = dict(slug="sample", visibility="list", default_reasoning_level="high",
                 supported_reasoning_levels=[{"effort": "high"}, {"effort": "persistent"}])
    with patch("model_router.settings.subprocess.run") as run:
        run.return_value.stdout = json.dumps({"models": [model, dict(model, slug="hidden", visibility="hide")]})
        assert cli.main(["models"]) == 0
        assert run.call_args.args[0] == ["codex", "debug", "models", "--bundled"]
        text = capsys.readouterr().out
        assert "sample" in text and "high" in text
        assert "hidden" not in text and "persistent" not in text
        run.return_value.stdout = "not json"
        assert cli.main(["models"]) == 2
        run.side_effect = FileNotFoundError()
        assert cli.main(["models"]) == 127


def test_running_chat_reloads_light_before_model_and_turn(config, capsys):
    from contextlib import contextmanager
    from model_router.chat import Server

    config.write_text('[profiles.light]\nmodel="gpt-6-luna"\nreasoning="low"')
    project = config.parent / ".model-router.toml"
    sent = []

    @contextmanager
    def fake_session(*args, **kwargs):
        server = Server(None)
        server.thread = "original"
        server.model = "gpt-6-luna"
        server.request = lambda method, params: sent.append((method, params)) or {"turn": {"id": "mock"}}
        server.follow = lambda turn: {"status": "completed"}
        yield server

    def prompts():
        yield "README"
        config.write_text('[profiles.light]\nmodel="gpt-6.2-sol"\nreasoning="low"')
        yield "/model"
        yield "README"
        project.write_text('[profiles.light]\nreasoning="invalid"')
        yield "送信しない"
        project.write_text('[profiles.light]\nreasoning="medium"')
        yield "README"
        project.unlink()
        yield "README"
        yield "/exit"

    with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=False), \
            patch("builtins.input", side_effect=prompts()), patch("model_router.chat.session", fake_session):
        assert cli.main(["chat"]) == 0
    output = capsys.readouterr()
    assert "light gpt-6.2-sol low" in output.out
    assert "設定を読み込めません" in output.err
    assert all(method == "turn/start" and params["threadId"] == "original" for method, params in sent)
    assert [(p["model"], p["effort"]) for _, p in sent] == [
        ("gpt-6-luna", "low"), ("gpt-6.2-sol", "low"),
        ("gpt-6.2-sol", "medium"), ("gpt-6.2-sol", "low"),
    ]


def test_reloaded_config_respects_explicit_options(config, capsys):
    custom = config.with_name("custom.toml")
    custom.write_text('[profiles.light]\nmodel="gpt-6-luna"\nreasoning="low"')
    config.write_text('[profiles.light]\nreasoning="medium"')

    def prompts():
        custom.write_text('[profiles.light]\nmodel="gpt-6.2-sol"\nreasoning="high"')
        yield "/model"
        yield "/model auto"
        yield "/exit"

    with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=False), \
            patch("builtins.input", side_effect=prompts()):
        assert cli.main(["chat", "--config", str(custom), "--model", "pinned"]) == 0
    output = capsys.readouterr().out
    assert "light pinned high" in output
    assert "light gpt-6.2-sol high" in output
