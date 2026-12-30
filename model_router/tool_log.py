"""Summaries for the current turn. Do not retain command output or diffs."""
from collections import Counter

from .display import shorten, visible


def tool_info(item):
    kind = item.get("type")
    if kind == "commandExecution":
        actions = item.get("commandActions") or []
        action = actions[0] if len(actions) == 1 else {}
        label = {"read": "読込", "listFiles": "一覧", "search": "検索"}.get(
            action.get("type"), "実行")
        detail = action.get("path") or item.get("command", "")
    elif kind == "fileChange":
        label = "編集"
        detail = ", ".join(change["path"] for change in item.get("changes", []))
    elif kind in ("mcpToolCall", "dynamicToolCall"):
        label, detail = "ツール", item.get("tool", "")
    else:
        return None
    return label, visible(shorten(detail)).replace("\n", "\\n")


class ToolLog:
    def __init__(self):
        self.entries = []
        self.counts = Counter()

    def record(self, item, label, detail):
        self.counts[label] += 1
        status = item.get("status", "")
        code = item.get("exitCode")
        entry = f"{label}  {detail}  {status}"
        if code is not None:
            entry += f" (exit {code})"
        self.entries.append(entry)
        if status in ("failed", "declined", "interrupted") or code:
            return entry

    def summary(self):
        return " · ".join(f"{label} {n}" for label, n in self.counts.items())
