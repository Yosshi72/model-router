"""Exercise release checks and Slack payloads without publishing or networking."""
import json
import os
from pathlib import Path
import runpy
import textwrap
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = runpy.run_path(str(ROOT / ".github/scripts/release.py"))


@pytest.fixture
def project():
    root = Path(os.environ["MR_STATE_DIR"])
    (root / "docs").mkdir()
    (root / "pyproject.toml").write_text('[project]\nversion="1.2.3"')
    (root / "uv.lock").write_text('[[package]]\nname="model-router"\nversion="1.2.3"')
    (root / "README.md").write_text("# Model Router v1.2.3\n")
    (root / "docs/HANDOVER.md").write_text("# 引き継ぎ\n## v1.2.3\n")
    (root / "docs/ROADMAP.md").write_text("| v1.2.3 | test |")
    (root / "CHANGELOG.md").write_text("# Changes\n## 1.2.3\n\n- 新機能\n\n## 1.2.2\n- old\n")
    return root


def test_release_requires_matching_tag_and_extracts_latest_notes(project):
    check = RELEASE["check_versions"]
    for ref in ("refs/heads/main", "refs/pull/1/merge", "refs/tags/v1.2.3"):
        assert check(project, ref, "1.2.3") == ("1.2.3", "- 新機能\n")
    for ref in ("refs/tags/v1.2.30", "refs/tags/v1.2.3-rc1", "refs/tags/vlatest"):
        with pytest.raises(ValueError):
            check(project, ref, "1.2.3")
    with pytest.raises(ValueError):
        check(project, "refs/heads/main", "1.2.2")


@pytest.mark.parametrize("name", ["uv.lock", "README.md", "CHANGELOG.md", "docs/HANDOVER.md",
                                   "docs/ROADMAP.md", "pyproject.toml"])
def test_mismatched_versions_block_publication(project, name):
    file = project / name
    file.write_text(file.read_text().replace("1.2.3", "1.2.4"))
    with pytest.raises(ValueError):
        RELEASE["check_versions"](project, "refs/tags/v1.2.3", "1.2.3")


def test_distribution_contents():
    check = RELEASE["check_contents"]
    paths = ["model_router/config.example.toml", "model_router/completions/_mr"]
    check(paths)
    for path in ("model_router/config.toml", ".env", "../other", "auth.json", "history.sqlite3"):
        with pytest.raises(ValueError):
            check(paths + [path])
    with pytest.raises(ValueError):
        check(paths[:1])


def notify(release, webhook):
    # Execute the workflow's inline Python step with the transport mocked.
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    script = textwrap.dedent(workflow.split("shell: python\n        run: |\n", 1)[1])
    env = dict(WEBHOOK=webhook, TEST="failure" if release == "skipped" else "success",
               PACKAGE="success", RELEASE=release, GITHUB_REPOSITORY="owner/project",
               GITHUB_REF_NAME="v1.2.3", GITHUB_SHA="a" * 40, GITHUB_RUN_ID="52",
               GITHUB_SERVER_URL="https://github.com")
    with patch.dict(os.environ, env, clear=True):
        exec(compile(script, "ci.yml", "exec"), {})


@patch("http.client.HTTPSConnection")
def test_slack_messages(connection):
    client = connection.return_value
    client.getresponse.return_value.status = 200
    for outcome, link in (("skipped", "actions/runs/52"), ("failure", "actions/runs/52"),
                          ("success", "releases/tag/v1.2.3")):
        notify(outcome, "https://hooks.slack.com/services/mock")
        text = json.loads(client.request.call_args.args[2])["text"]
        assert link in text and "hooks.slack.com" not in text
    assert client.request.call_count == 3


@patch("http.client.HTTPSConnection")
def test_no_slack_without_valid_secret(connection):
    for url, exit_code in (("", 0), ("https://example.com/services/mock", "Invalid Slack webhook configuration")):
        with pytest.raises(SystemExit) as exc:
            notify("success", url)
        assert exc.value.code == exit_code
    connection.assert_not_called()
