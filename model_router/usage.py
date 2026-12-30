"""Use only official rate-limit windows for budget decisions."""
import time


def windows(limits):
    for key in ("primary", "secondary"):
        window = limits.get(key) or {}
        used = window.get("usedPercent")
        if type(used) in (int, float) and 0 <= used <= 100:
            yield window


def describe(limits):
    lines = []
    for window in windows(limits):
        minutes = window.get("windowDurationMins")
        period = f"{minutes}分枠" if minutes else "使用枠"
        reset = window.get("resetsAt")
        when = time.strftime("%m/%d %H:%M", time.localtime(reset)) if reset else "不明"
        lines.append(f"{period} 残り {100-window['usedPercent']}%  リセット {when}")
    if limits.get("unavailable") or limits.get("rateLimitReachedType") or limits.get("spendControlReached"):
        lines.append("使用制限あり")
    return "公式使用枠  " + (" / ".join(lines) or "不明")


DEFAULT_BUDGET = dict(enabled=False, economy_threshold=30, critical_threshold=10, confirm_deep=True)


def budget_action(limits, settings, budget):
    if limits.get("unavailable") or limits.get("rateLimitReachedType") or limits.get("spendControlReached"):
        return "stop"
    remaining = min((100 - w["usedPercent"] for w in windows(limits)), default=None)
    if remaining is None:
        return "unknown"
    if remaining <= 0:
        return "stop"
    if (remaining < 50 and settings["rule"] == "fallback" and
            settings["profile"] == "standard" and not settings["manual"]):
        return "light"
    if remaining < budget["critical_threshold"] and (settings["profile"] != "light" or settings["manual"]):
        return "confirm"
    if remaining < budget["economy_threshold"] and budget["confirm_deep"] and (
            settings["profile"] == "deep" or settings.get("custom_model")):
        return "confirm"
    return "allow"
