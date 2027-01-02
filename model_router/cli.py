"""Local rule-based router for interactive Codex sessions."""
import argparse
import shutil
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

from .display import style
from .settings import (ConfigError, PROFILES, load_config, valid_model, update_config,
                       list_models, show_config)
from .history import history, track, PERIODS
from .context import DEFAULT_CONTEXT
from .usage import DEFAULT_BUDGET
from .routing import Decision, classify, choose, describe_rules, resolve

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent if (PACKAGE.parent / "pyproject.toml").is_file() else PACKAGE
RISK = ("削除", "消去", "初期化", "上書き", "移行", "本番", "デプロイ",
        "push", "reset", "rm ", "drop ", "delete", "migration", "マイグレーション")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mr")
    parser.add_argument("--version", action="version", version=load_version())
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("models", help="Codex CLI 同梱モデルと推論レベルを表示")
    rules = commands.add_parser("rules", help="モデル選択の判定基準を表示")
    rules.add_argument("--patterns", action="store_true", help="依頼文ルールの正規表現も表示")
    config = commands.add_parser("config", help="共通設定を管理")
    actions = config.add_subparsers(dest="action", required=True)
    actions.add_parser("show", help="現在の設定と適用値を表示")
    actions.add_parser("edit", help="エディタで共通設定を変更")
    change = actions.add_parser("set", help="共通設定を1項目変更")
    change.add_argument("key", help="例 standard.reasoning、deep.model、budget.enabled")
    change.add_argument("value")
    actions.add_parser("reset", help="確認とバックアップ後に共通設定を初期化")
    commands.add_parser("completion").add_argument("shell", choices=("zsh",))
    commands.add_parser("status").add_argument("--watch", action="store_true")
    usage = commands.add_parser("usage")
    usage.add_argument("--watch", action="store_true", help="60秒間隔で監視し回復時に通知")
    usage.add_argument("--period", choices=PERIODS, default="5h")
    commands.add_parser("history").add_argument("--limit", type=int, default=20)
    for name in ("plan", "run", "chat", "doctor"):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument("--config", type=Path)
        if name != "doctor":
            command.add_argument("--profile", choices=PROFILES)
            command.add_argument("--model", help="手動モデル指定")
            command.add_argument("--debug", action="store_true", help="判定経路を表示")
            command.add_argument("--local", action="store_true", help="挨拶と感謝にローカルで応答")
            if name == "chat":
                eco = command.add_mutually_exclusive_group()
                eco.add_argument("--auto-eco", action="store_true", help="消費予測と残量に応じて自動節約")
                eco.add_argument("--eco", action="store_true", help="公式残量に応じて節約")
                command.add_argument("--native", action="store_true", help="Codex 純正画面で起動時のみ選択")
                resume = command.add_mutually_exclusive_group()
                resume.add_argument("--last", action="store_true", help="同じ作業場所の最新の再開可能な会話を開く")
                resume.add_argument("--resume", nargs="?", const=True, metavar="THREAD_ID",
                                     help="保存された会話を再開（ID 省略時は履歴から選択）")
                command.add_argument("prompt", nargs="?", help="起動時に分類して送る依頼（省略可）")
            else:
                command.add_argument("prompt")
        if name in ("run", "chat"):
            command.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "rules":
        print("\n".join(describe_rules(args.patterns)))
        return 0
    if args.command == "completion":
        body = (PACKAGE / "completions" / "_mr").read_text(encoding="utf-8")
        print("function _mr {")
        print(body, end="")
        print("}\ncompdef _mr mr")
        return 0
    if args.command in ("history", "usage", "status"):
        if args.command == "history" and not 1 <= args.limit <= 100000:
            parser.error("--limit は 1〜100000 で指定してください")
        try:
            if args.command == "status":
                from .status import status
                return status(args.watch)
            if args.command == "usage":
                import os
                from .chat import show_usage, watch_usage
                if args.watch:
                    from contextlib import nullcontext
                    from .slack import SlackNotifier
                    slack = SlackNotifier.from_env()
                    with slack or nullcontext():
                        return watch_usage(load_version(), args.period, slack)
                os.environ.pop("MR_SLACK_WEBHOOK_URL", None)
                show_usage(load_version(), period=args.period)
            else:
                history(args.limit)
            return 0
        except (sqlite3.Error, OSError):
            print("履歴を取得できません", file=sys.stderr)
            return 1
    if args.command == "chat" and (args.eco or args.auto_eco) and (args.native or args.dry_run):
        parser.error("--eco は通常の chat で使用してください")
    if args.command == "chat" and args.last and (args.native or args.dry_run or args.prompt is not None):
        parser.error("--last は --native、--dry-run、起動時の依頼と併用できません")
    if args.command == "chat" and args.resume is not None:
        if args.resume is not True and (not args.resume or any(
                c.isspace() or not c.isprintable() for c in args.resume)):
            parser.error("有効なスレッド ID を指定してください")
        if args.native or args.dry_run or args.prompt is not None:
            parser.error("--resume は --native、--dry-run、起動時の依頼と併用できません")
    if getattr(args, "model", None) is not None and (not args.model or not valid_model(args.model)):
        parser.error("モデル指定が不正です")
    try:
        if args.command == "models":
            return list_models()
        target = ROOT / "config.toml"
        if ROOT == PACKAGE and not target.exists():
            target = Path.home() / "projects/.model-router/config.toml"
        path = target if target.exists() else ROOT / "config.example.toml"
        if args.command == "config" and args.action != "show":
            return update_config(args, target, path, PACKAGE / "config.example.toml")
        explicit_path = getattr(args, "config", None)
        local = Path.cwd() / ".model-router.toml"

        def read_settings():
            source = explicit_path or (target if target.exists() else ROOT / "config.example.toml")
            limits = DEFAULT_BUDGET.copy()
            thresholds = DEFAULT_CONTEXT.copy()
            base, models = load_config(source, budget=limits, context=thresholds)
            if args.command == "config":
                show_config(source, base, models, limits, thresholds)
            project, changes = None, None
            if explicit_path is None and local.exists():
                project, changes = load_config(local, project=True, budget=limits, context=thresholds)
                for name, values in changes.items():
                    models.setdefault(name, {}).update(values)
            return source, base, models, project, changes, limits, thresholds

        path, default, profiles, project_default, overrides, budget, context = read_settings()
        use_project = overrides is not None
        if args.command == "config":
            if use_project:
                show_config(local, project_default or default, profiles, budget, context, project=True)
            print("自動選択時のモデルと推論レベル")
            for name in PROFILES:
                values = resolve(Decision(name, "auto", ""), profiles)
                print(name, values.get("model") or "Codex既定値", values.get("reasoning") or "Codex既定値")
            return 0
        if args.command == "doctor":
            binary = shutil.which("codex")
            print(f"設定: {path} (既定: {default})")
            if use_project:
                print(f"プロジェクト: {local} (既定: {project_default or '指定なし'})")
            print("Codex:", binary or "見つかりません")
            for name in PROFILES:
                effective = resolve(Decision(name, "auto", ""), profiles)
                model = effective.get("model")
                effort = effective.get("reasoning")
                print(name, "モデル:", model or "Codex既定値", "推論:", effort or "Codex既定値")
            print("モデルと推論レベルの利用可否は未確認です")
            return 0 if binary else 127

        if args.prompt is not None and (not args.prompt.strip() or "\0" in args.prompt):
            parser.error("有効な依頼文を入力してください")

        def chat_style(text, role):
            return style(text, role) if args.command == "chat" and not args.native else text

        def route(text, previous=None, *, escalate=False, economy=False):
            decision = classify(text, args.profile, default, project_default, previous)
            if economy:
                decision = Decision("light", "eco", "節約モード・分類不能")
            if escalate:
                decision = Decision("deep", "escalation", "確認済みの再調査")
            settings = resolve(decision, profiles, args.model)
            profile = decision.profile
            if args.local and decision.reply and not args.model:
                settings = {"reply": decision.reply}
            settings["profile"] = profile
            settings["rule"] = decision.rule
            settings["reason"] = decision.reason
            settings["custom_model"] = bool(args.model)
            settings["manual"] = bool(args.model or args.profile)
            if args.debug:
                configured = profiles.get(profile, {}).get("model")
                if "reply" in settings:
                    origin = "ローカル"
                elif args.model:
                    origin = "手動指定"
                elif configured and configured != settings.get("model"):
                    origin = "Astra自動選択を抑制"
                elif configured:
                    origin = "プロジェクト" if use_project and "model" in overrides.get(profile, {}) else "共通"
                else:
                    origin = "プロファイルの既定値" if settings.get("model") else "Codex既定値"
                print(chat_style(f"[debug] 設定={path} 共通既定={default} "
                      f"プロジェクト={local if use_project else 'なし'} 既定={project_default or 'なし'} "
                      f"直前={previous or 'なし'} 指定={args.profile or '自動'} "
                      f"設定モデル={profiles.get(profile, {}).get('model') or '未設定'} "
                      f"モデル選択={origin}", "dim"))
            target = ("ローカル応答・送信なし" if "reply" in settings else
                      f"モデル: {settings.get('model') or 'Codex既定値'} / 推論: {settings.get('reasoning') or 'Codex既定値'}")
            source = " / --model 手動指定" if args.model else ""
            if args.debug or args.command == "plan" or args.dry_run:
                print(chat_style(profile, "prompt"),
                      chat_style(f"[{decision.rule}] {decision.reason}{source} / {target}", "dim"), flush=True)
            return settings

        def model_command(values):
            if values:
                if len(values) != 1 or values[0] not in ("auto", *PROFILES):
                    print("/model [auto|light|standard|deep]")
                    return
                args.profile = None if values[0] == "auto" else values[0]
                args.model = None
            print("設定:", path)
            if use_project:
                print("プロジェクト:", local)
            print("選択:", args.profile or "auto", args.model or "")
            for profile in PROFILES:
                decision = Decision(profile, "manual" if args.profile else "auto", "")
                target = resolve(decision, profiles, args.model)
                print(profile, target.get("model") or "既定", target.get("reasoning") or "既定")

        slack = None

        def confirm(text):
            if any(word in text.casefold() for word in RISK):
                if args.command == "chat" and not args.native:
                    from .chat import confirm_once
                    return confirm_once("変更に注意が必要な操作です。送信しますか？ [y/N] ", slack)
                return input(chat_style("変更に注意が必要な操作です。送信しますか？ [y/N] ", "warning")).lower() == "y"
            return True

        if args.command == "chat" and not args.native and not args.dry_run:
            from contextlib import nullcontext

            from .chat import LAST, interact
            from .slack import SlackNotifier

            def refresh(current_budget, current_context):
                nonlocal path, default, profiles, project_default, overrides, use_project
                try:
                    updated = read_settings()
                except (OSError, ValueError) as exc:
                    detail = str(exc) if isinstance(exc, ConfigError) else type(exc).__name__
                    print(f"設定を読み込めません（{detail}）。送信せずに停止しました。"
                          "設定を修正して再入力してください。", file=sys.stderr)
                    return False
                path, default, profiles, project_default, overrides, limits, thresholds = updated
                use_project = overrides is not None
                current_context.update(thresholds)
                if args.auto_eco or args.eco or current_budget.get("manual_mode"):
                    limits.pop("enabled")
                    limits.pop("auto_eco")
                elif limits["auto_eco"]:
                    limits["enabled"] = False
                if not limits.get("auto_eco", current_budget["auto_eco"]):
                    current_budget.pop("active", None)
                current_budget.update(limits)
                return True

            budget["auto_eco"] = args.auto_eco or (budget["auto_eco"] and not args.eco)
            budget["enabled"] = (budget["enabled"] or args.eco) and not budget["auto_eco"]
            slack = SlackNotifier.from_env()
            with slack or nullcontext():
                return interact(args.prompt, route, confirm, load_version(), LAST if args.last else args.resume,
                                slack, budget, model_command, context, refresh)

        settings = route(args.prompt or "")
        if args.command == "plan" or args.dry_run:
            return 0
        if "reply" in settings:
            print(settings["reply"])
            return 0
        if args.prompt and not confirm(args.prompt):
            return 1
        model = settings.get("model")
        effort = settings.get("reasoning")
        cmd = ["codex"]
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--config", f'model_reasoning_effort="{effort}"'])
        if args.prompt is not None:
            cmd.extend(["--", args.prompt])
        try:
            with track(settings, "native" if args.command == "chat" else "run") as run:
                result = subprocess.run(cmd)
                if result.returncode:
                    run.update(completed=False, outcome=f"終了 {result.returncode}")
        except FileNotFoundError:
            print("Codex CLI が見つかりません", file=sys.stderr)
            return 127
        return result.returncode if result.returncode >= 0 else 128 - result.returncode
    except KeyboardInterrupt:
        return 130
    except EOFError:
        return 1
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        print("設定の読み込みまたは起動に失敗しました:", type(exc).__name__, file=sys.stderr)
        return 2


def load_version():
    if ROOT == PACKAGE:
        from importlib.metadata import version
        return version("model-router")
    with (ROOT / "pyproject.toml").open("rb") as stream:
        return tomllib.load(stream)["project"]["version"]


if __name__ == "__main__":
    sys.exit(main())
