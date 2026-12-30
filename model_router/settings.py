"""Validated updates to the shared model-router TOML file."""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from .context import DEFAULT_CONTEXT
from .usage import DEFAULT_BUDGET

EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
PROFILES = ("light", "standard", "deep")


class ConfigError(ValueError):
    pass


def valid_model(model):
    return isinstance(model, str) and not model.startswith("-") and (
        not model or (model.isprintable() and not any(c.isspace() for c in model))
    )


def load_config(path, *, project=False, budget=None, context=None):
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    if context is not None:
        values = config.get("context", {})
        if not isinstance(values, dict) or any(
                k not in DEFAULT_CONTEXT or type(v) is not type(DEFAULT_CONTEXT[k])
                for k, v in values.items()):
            raise ConfigError("context の項目または型が不正です")
        context.update(values)
        if not (0 < context["warn_threshold"] < context["compact_threshold"]
                < context["handover_threshold"] < context["new_threshold"] <= 100):
            raise ConfigError("context のしきい値は 1〜100 の昇順で指定してください")
    if budget is not None:
        values = config.get("budget", {})
        if not isinstance(values, dict) or any(
                k not in DEFAULT_BUDGET or type(v) is not type(DEFAULT_BUDGET[k])
                for k, v in values.items()):
            raise ConfigError("budget の項目または型が不正です")
        budget.update(values)
        if not 0 <= budget["critical_threshold"] <= budget["economy_threshold"] <= 100:
            raise ConfigError("budget のしきい値が不正です")
    router = config.get("project" if project else "router", {})
    profiles = config.get("profiles", {})
    if not isinstance(router, dict) or not isinstance(profiles, dict):
        raise ConfigError("router/project と profiles はテーブルで指定してください")
    default = router.get("default_profile", None if project else "light")
    if (default is not None and default not in PROFILES) or set(profiles).difference(PROFILES):
        raise ConfigError("プロファイル名が不正です")
    for name, settings in profiles.items():
        if not isinstance(settings, dict):
            raise ConfigError(f"profiles.{name} はテーブルで指定してください")
        if settings.get("reasoning", "") not in ("", *EFFORTS):
            raise ConfigError(f"profiles.{name}.reasoning が不正です")
        model = settings.get("model", "")
        if not valid_model(model):
            raise ConfigError(f"profiles.{name}.model が不正です")
    return default, profiles


def show_config(path, default, profiles, budget, context, *, project=False):
    print("プロジェクト適用後" if project else "共通設定", path)
    print("router.default_profile =", default)
    for name in PROFILES:
        for field in ("model", "reasoning"):
            print(f"{name}.{field} =", profiles.get(name, {}).get(field) or "（未指定）")
    for section, values in (("budget", budget), ("context", context)):
        for key, value in values.items():
            print(f"{section}.{key} =", json.dumps(value))


def parse_setting(key, value):
    profile, _, field = key.removeprefix("profiles.").partition(".")
    if profile in PROFILES and field in ("model", "reasoning"):
        return "profiles." + profile, field, value
    group, _, field = key.partition(".")
    if key == "router.default_profile":
        return group, field, value
    default = {"budget": DEFAULT_BUDGET, "context": DEFAULT_CONTEXT}.get(group, {}).get(field)
    if type(default) is bool and value in ("true", "false"):
        return group, field, value == "true"
    if type(default) is int and re.fullmatch(r"[0-9]{1,3}", value):
        return group, field, int(value)
    raise ConfigError("設定名または値が不正です。mr config show で項目を確認してください")


def replace_setting(data, key, value):
    """Patch one scalar, then verify the complete TOML tree before accepting it."""
    section, field, value = parse_setting(key, value)
    text = data.decode("utf-8")
    expected = tomllib.loads(text)
    table = expected
    for part in section.split("."):
        table = table.setdefault(part, {})
        if not isinstance(table, dict):
            raise ConfigError("テーブル形式の設定が必要です")
    table[field] = value
    encoded = json.dumps(value, ensure_ascii=False)
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    start = None
    replaced = False
    assignment = re.compile(
        r"(\s*" + re.escape(field) + r"\s*=\s*)"
        r"""(?:"(?:\\.|[^"\\])*"|'[^']*'|[^#\s]+)([ \t]*(?:#[^\r\n]*)?\r?\n?)"""
    )
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            if start is not None:
                break
            if re.fullmatch(r"\[\s*" + re.escape(section) + r"\s*\]\s*(?:#.*)?", line.strip()):
                start = i + 1
        elif start is not None:
            match = assignment.fullmatch(line)
            if match:
                replaced = True
                lines[i] = match[1] + encoded + match[2]
                break
    if start is None:
        lines.append(f"{newline}[{section}]{newline}{field} = {encoded}{newline}")
    elif not replaced:
        if not lines[start - 1].endswith("\n"):
            lines[start - 1] += newline
        lines.insert(start, f"{field} = {encoded}{newline}")
    updated = "".join(lines)
    if tomllib.loads(updated) != expected:
        raise ConfigError("この TOML 形式は自動変更できません。mr config edit を使用してください")
    return updated.encode()


def update_config(args, target, source, example):
    if target.is_symlink() or target.parent.is_symlink():
        raise ConfigError("シンボリックリンクの設定は変更できません")
    original = target.read_bytes() if target.exists() else None
    if args.action == "reset":
        if input(f"{target} を同梱設定に戻しますか？ [y/N] ").strip().lower() != "y":
            print("変更を取り消しました")
            return 0
        data = example.read_bytes()
    else:
        data = original if original is not None else source.read_bytes()
        if args.action == "set":
            data = replace_setting(data, args.key, args.value)

    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".mr-config-") as directory:
        draft = Path(directory) / "config.toml"
        draft.write_bytes(data)
        if args.action == "edit":
            command = os.getenv("VISUAL") or os.getenv("EDITOR")
            if not command and not sys.stdin.isatty():
                raise ConfigError("端末で実行するか EDITOR を指定してください")
            editor = shlex.split(command or "vi")
            try:
                failed = not editor or subprocess.run([*editor, str(draft)]).returncode
            except OSError:
                raise ConfigError("エディタを起動できません。VISUAL または EDITOR を確認してください") from None
            if failed:
                raise ConfigError("エディタが正常終了しなかったため保存しませんでした")
        if draft.is_symlink() or not draft.is_file() or not draft.read_bytes().strip():
            raise ConfigError("有効な設定ファイルがないため保存しませんでした")
        try:
            load_config(draft, budget=DEFAULT_BUDGET.copy(), context=DEFAULT_CONTEXT.copy())
        except tomllib.TOMLDecodeError:
            raise ConfigError("TOML の構文が不正なため保存しませんでした") from None
        if target.is_symlink() or (target.read_bytes() if target.exists() else None) != original:
            raise ConfigError("編集中に設定が変わりました。mr config show で再確認してください")
        if draft.read_bytes() == original:
            print("変更はありません")
            return 0
        if args.action == "reset" and original is not None:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix="config.toml.bak-",
                                             delete=False) as backup:
                backup.write(original)
            print("バックアップ", backup.name)
        draft.chmod(0o600)
        os.replace(draft, target)
    print("保存しました", target)
    return 0


def list_models():
    try:
        result = subprocess.run(["codex", "debug", "models", "--bundled"], capture_output=True,
                                timeout=15, check=True,
                                env={k: v for k, v in os.environ.items() if k != "MR_SLACK_WEBHOOK_URL"})
    except FileNotFoundError:
        print("Codex CLI が見つかりません", file=sys.stderr)
        return 127
    except subprocess.SubprocessError:
        raise ConfigError("モデル一覧を取得できません。codex debug models --help を確認してください") from None
    try:
        rows = []
        for model in json.loads(result.stdout)["models"]:
            if model.get("visibility") != "list":
                continue
            slug = model["slug"]
            if not slug or not valid_model(slug):
                continue
            levels = {item["effort"] for item in model["supported_reasoning_levels"]}
            default = model.get("default_reasoning_level")
            rows.append((slug, default if default in EFFORTS else "-", [e for e in EFFORTS if e in levels]))
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ConfigError("Codex CLI のモデル一覧を読み取れませんでした") from None
    if not rows:
        raise ConfigError("表示対象のモデルがありません")
    print("Codex CLI 同梱モデル（アカウントでの利用可否は未確認）")
    print(f"{'model':<24} {'既定':<8} reasoning")
    for slug, default, levels in rows:
        print(f"{slug:<24} {default:<10} {', '.join(levels) or '-'}")
    return 0
