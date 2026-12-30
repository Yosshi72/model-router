"""Read-only Git queries, without external diff drivers or optional index writes."""
import subprocess

from .display import visible


def git(*args):
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode == 0:
        return visible(result.stdout.rstrip("\n"))
    return None


def show_tree():
    status = git("status", "--short", "--branch")
    print(status or "Git の作業ツリーを確認できません")
    return status is not None


def branch_summary():
    status = git("status", "--porcelain=v1", "--branch")
    if not status:
        return ""
    head, *files = status.splitlines()
    branch = head.removeprefix("## ").split("...")[0]
    return f"{branch} ±{len(files)}" if files else branch


def show_diff():
    if not show_tree():
        return
    for title, options in (("ステージ済み", ["--cached"]), ("未ステージ", [])):
        patch = git("diff", "--no-ext-diff", "--no-textconv", "--no-color", *options, "--")
        print(title)
        print("取得できません" if patch is None else patch or "差分なし")
