"""Use only official rate-limit windows for budget decisions."""
import time


def windows(limits):
    for key in ("primary", "secondary"):
        window = limits.get(key) or {}
        used = window.get("usedPercent")
        if type(used) in (int, float) and 0 <= used <= 100:
            yield window


def restricted(limits):
    return bool(limits.get("unavailable") or limits.get("rateLimitReachedType")
                or limits.get("spendControlReached"))


def describe(limits):
    lines = []
    for window in windows(limits):
        minutes = window.get("windowDurationMins")
        period = f"{minutes}分枠" if minutes else "使用枠"
        reset = window.get("resetsAt")
        when = time.strftime("%m/%d %H:%M", time.localtime(reset)) if reset else "不明"
        lines.append(f"{period} 残り {100-window['usedPercent']}%  リセット {when}")
    if restricted(limits):
        lines.append("使用制限あり")
    return "公式使用枠  " + (" / ".join(lines) or "不明")


DEFAULT_BUDGET = dict(enabled=False, auto_eco=False, economy_threshold=30, critical_threshold=10, confirm_deep=True)


def budget_action(limits, settings, budget):
    if restricted(limits):
        return "stop"
    remaining = min((100 - w["usedPercent"] for w in windows(limits)), default=None)
    if remaining is None:
        return "unknown"
    if remaining <= 0:
        return "stop"
    if ((remaining < 50 or budget.get("active")) and settings["rule"] == "fallback" and
            settings["profile"] == "standard" and not settings["manual"]):
        return "light"
    if remaining < budget["critical_threshold"] and (settings["profile"] != "light" or settings["manual"]):
        return "confirm"
    if remaining < budget["economy_threshold"] and budget["confirm_deep"] and (
            settings["profile"] == "deep" or settings.get("custom_model")):
        return "confirm"
    return "allow"


class RecoveryMonitor:
    """Notify once per observed blocked -> available transition for each limit."""
    def __init__(self):
        self.blocked = {}

    def update(self, limits, slack):
        scope = limits.get("limitId") or ""
        slots = {slot for slot in ("primary", "secondary")
                 if list(windows({slot: limits.get(slot)}))}
        exhausted = {slot for slot in slots if limits[slot]["usedPercent"] == 100}
        if restricted(limits) or exhausted:
            self.blocked.setdefault(scope, set()).update(exhausted)
        elif slots and scope in self.blocked and self.blocked[scope] <= slots:
            del self.blocked[scope]
            message = "Codex の使用枠が回復しました。"
            print(message, flush=True)
            if slack:
                slack.send(message)


def automatic_eco(limits, forecasts):
    return (restricted(limits) or any(w["usedPercent"] > 50 for w in windows(limits))
            or any(f.early for f in forecasts))
