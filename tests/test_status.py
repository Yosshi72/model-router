from unittest.mock import patch

from model_router import cli
from model_router.status import live_chat, snapshot, waiting


def test_registry_lifecycle(capsys):
    with live_chat() as live:
        assert "入力待ち" in snapshot()
        live.set("実行中", "deep")
        with waiting():
            assert "承認待ち" in snapshot()
        assert "実行中" in snapshot()
        with patch("model_router.status.time.sleep", side_effect=KeyboardInterrupt):
            assert cli.main(["status", "--watch"]) == 0
        assert "deep" in capsys.readouterr().out
    assert "ありません" in snapshot()


def test_git_summary_and_diff(capsys):
    from model_router.git_info import branch_summary, show_diff

    with patch("model_router.git_info.git", side_effect=[
        "## main...origin/main\n M README.md\n?? test.py", "## main", "cached", "working",
    ]) as call:
        assert branch_summary() == "main ±2"
        show_diff()
        assert "--cached" in call.call_args_list[2].args
        assert "--no-ext-diff" in call.call_args_list[3].args
    assert "working" in capsys.readouterr().out
    with patch("model_router.git_info.git", return_value=None):
        assert branch_summary() == ""
        show_diff()


def test_stale_cleanup():
    from model_router.status import registry
    with registry() as db:
        db.execute("INSERT INTO sessions VALUES(42, 'old', '実行中', 'deep', 0)")
    with patch("model_router.status.os.kill", side_effect=ProcessLookupError):
        assert "old" not in snapshot()
    with registry() as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0


def test_width_with_extras():
    from model_router.composer import status_line
    from wcwidth import wcswidth

    parts = ("ECO", "standard", "main ±2", "3ターン", "Context 約20%")
    for width in (20, 60, 160):
        line = status_line(width, "入力待ち", "project", "再開", "mock", "主枠", parts)
        assert wcswidth(line) <= width
    assert all(part in line for part in parts)


def test_recovery_ignores_live_and_other_projects():
    from model_router.status import abandoned, remember_thread, registry

    with live_chat():
        remember_thread("running")
        with registry() as db:
            db.execute("INSERT INTO recovery VALUES('/other', 'other', 0, 1)")
        assert abandoned() is None
        with patch("model_router.status.os.kill", side_effect=ProcessLookupError):
            assert abandoned()["thread"] == "running"
    assert abandoned() is None


def test_abrupt_process_exit():
    import subprocess
    import sys
    from model_router.status import abandoned, dismiss

    child = """
import os
from model_router.status import live_chat, remember_thread
with live_chat():
    remember_thread("interrupted")
    os._exit(7)
"""
    assert subprocess.run([sys.executable, "-c", child]).returncode == 7
    row = abandoned()
    assert row["thread"] == "interrupted"
    dismiss(row)
    assert abandoned() is None
