"""Deterministic routing. Only a completed task's profile survives a turn."""
import re
import tomllib
import unicodedata
from pathlib import Path
from dataclasses import dataclass

# The packaged example is also the safe baseline for older, incomplete configs.
with Path(__file__).with_name("config.example.toml").open("rb") as stream:
    DEFAULTS = tomllib.load(stream)["profiles"]

# Match complete greetings, never just a prefix of a development request.
SMALL_TALK = {
    "こんにちは", "こんばんは", "おはよう", "おはようございます", "やあ", "どうも",
    "はじめまして", "初めまして", "よろしく", "よろしくお願いします", "元気", "元気ですか",
    "調子はどう", "調子はどうですか", "最近どう", "お疲れ様", "お疲れ様です",
    "おつかれさま", "おつかれさまです", "ありがとう", "ありがとうございます",
    "ありがとうございました", "どういたしまして", "助かりました", "なるほど",
    "わかりました", "分かりました", "了解", "了解です", "またね", "おやすみ",
    "おやすみなさい", "さようなら", "雑談しよう", "hello", "hi", "hey", "thanks",
    "thank you", "how are you", "good morning", "good night", "bye",

    "はい", "ええ", "うん", "そうですね", "そうです", "了解しました", "了解です",
    "そうなんですね", "うんうん", "承知しました", "オッケー", "ok", "okay", "yes", "sure", "got it", "i see",
    "sounds good", "great", "cool", "thanks a lot", "thank you very much",
}
GREET = {"こんにちは", "こんばんは", "おはよう", "おはようございます", "やあ",
         "hello", "hi", "hey", "good morning", "good evening"}
THANKS = {"ありがとう", "ありがとうございます", "ありがとうございました", "どうもありがとう",
          "どうもありがとうございます", "thanks", "thank you", "thanks a lot", "thank you very much"}
CONVERSATION = SMALL_TALK | GREET | THANKS
FOLLOW = re.compile(
    r"(?:続けて|続きをお願い|続行して|そのまま進めて|それを?実装して|それを?お願い)(?:ください|します)?"
    r"|(?:please )?(?:continue|go on|keep going|do it|implement (?:it|that))(?: please)?"
)
# Ignore quoted material for classification only. Keep an error signal even
# when the request follows a traceback or the entire log is fenced.
ERROR_LINE = re.compile(
    r"^(?:fatal:|error:|\[error\]|traceback \(most recent call last\):|"
    r"(?:[\w.]+\.)?(?:\w*error|\w*exception):|segmentation fault\b|permission denied\b|"
    r"exit [1-9]\d*\b|エラー:)|^.{1,100}: permission denied$"
)
REFERENCE_LINE = re.compile(
    r"^(?:hint:|warning:|\[(?:info|debug|warn|warning|trace)\]|file \".*\", line \d+|"
    r"at \S+ \(|\$ |% |\S+@\S+ .{0,120}[%$] |(?:ログ|参考資料|出力|log|output):$)"
)
TIMESTAMP = re.compile(r"^\[?\d{4}-\d\d-\d\d[ t]\d\d:\d\d:\d\d[.,\d+z:-]*\]?\s*")


def request_text(text):
    lines = []
    fence = ""
    error_log = False
    traceback = False
    for raw in text.splitlines():
        line = re.sub(r"\x1b\[[0-9;]*m", "", raw).strip()
        if fence and line.startswith(fence):
            fence = ""
            continue
        if not fence and line.startswith(("```", "~~~")):
            fence = line[:3]
            continue
        content = TIMESTAMP.sub("", line)
        if ERROR_LINE.search(content):
            error_log = True
            traceback = content.startswith("traceback ")
            continue
        if fence or not line or REFERENCE_LINE.match(content) or line.startswith("> "):
            continue
        if traceback and raw[:1].isspace():
            continue
        traceback = False
        lines.append(line)
    return "\n".join(lines), error_log


# Order matters: a request for a definition differs from a request to perform the work.
RULES = [
    ("light", "definition", "用語・一般知識",
     r"^(?:what (?:is|are) (?!.*(?:root cause|investigate|debug))|what does .+ mean|define |(?:簡単に)?[^。]{1,60}(?:とは|って何|ってなに)(?:何ですか|なんですか|ですか)?[?。!]?$)"),
    ("light", "explanation", "簡単な説明",
     r"^(?:簡単に|ざっくり).{0,45}説明|簡単に説明して[?。!]*$|^(?:briefly explain|explain briefly|explain .{0,45} in simple terms)"),
    ("light", "ideas", "次の機能のアイデア",
     r"次(?:の|期).{0,18}機能.{0,15}(?:考えて|提案|アイデア)|(?:suggest|brainstorm).{0,25}features?"),
    ("deep", "migration", "データ移行",
     r"(?:db|データ|database|postgres|sqlite|mysql).{0,60}移行|マイグレーション|\bmigrat(?:e|ing|ions?)\b|data transfer"),
    ("deep", "analysis", "根本原因・難解な障害",
     r"(?:エラー|不具合|バグ)(?:が|は)?(?:まだ)?(?:未解決|解決されていない|解決していない|直っていない|再発)|"
     r"(?:同じ|同様の|未解決の|再発した|再び|また|再度)(?:エラー|不具合|バグ)|"
     r"(?:まだ|依然として)(?:直らない|直りません|直っていない|解決しない|解決していない|解決していません)|"
     r"(?:エラー|不具合|バグ).{0,15}(?:直らない|直りません|解消されない|解決しない|解決していません|繰り返|何度も|断続的|再発)|"
     r"(?:修正|直し).{0,12}(?:のに|ても|たが|たけど).{0,15}(?:エラー|不具合|バグ)|"
     r"\b(?:recurring|unresolved|same) (?:error|bug|failure)\b|"
     r"根本原因|障害|(?:複雑|難解|再現困難|断続的).{0,30}(?:バグ|不具合|エラー)|"
     r"root[ -]cause|(?:complex|intermittent|elusive|hard.to.reproduce).{0,40}(?:bug|failure|issue|crash)|outage|deadlock|デッドロック"),
    ("deep", "architecture", "広範な設計変更",
     r"再設計|(?:複雑|大規模|広範|全体).{0,30}(?:設計|アーキテクチャ|構成変更)|アーキテクチャ変更|"
     r"redesign|rearchitect|(?:complex|major|large.scale).{0,40}(?:design|architect|refactor)|architectural changes?"),
    ("light", "basic_question", "一般的な質問",
     r"^(?:how (?:does|do) .{1,60} work|why (?:do|does) .{1,65}|.{1,40}(?:ってどういう意味|の意味を教えて|とは何|の仕組みを教えて))[?。!]*$"),
    ("deep", "security", "認証・セキュリティ",
     r"認証|セキュリティ|脆弱性|\b(?:authentication|security|vulnerabilit(?:y|ies))\b"),
    ("standard", "diagnosis", "原因調査・エラー解析",
     r"原因(?:を|の|が|は)?(?:分析|解析|調査|特定|究明|調べ|探|突き止め)|"
     r"(?:エラー|ログ|不具合|失敗)(?:ログ)?(?:を|の)?(?:分析|解析|調査|調べ)|"
     r"エラー(?:に(?:なる|なった)|が?(?:出る|出た|出ました|出てい|起きた|起きました|起こった|発生|表示され|生じ)|を?(?:解決|修正|直し))|"
     r"\b(?:analy[sz]e|diagnose|investigate|troubleshoot)\b.{0,40}\b(?:error|failure|cause|logs?)\b"),
    ("light", "command", "コマンド生成",
     r"コマンド(?:を|が)?(?:教|生成|作|出|知)|(?:generate|show|give|write).{0,35}command|^git\s+(?:push|status|pull|commit|add|log)(?![a-z])"),
    ("light", "documentation", "README・誤字修正",
     r"^(?:fix|update|edit|revise|change) (?:the )?(?:readme|typos?)\b(?!.*(?:test|implement|feature))"),
    ("light", "simple", "簡単な説明",
     r"^(?:please )?explain (?!.*(?:and fix|and implement))|^(?!.*(?:追加|実装|修正して)).{1,60}説明して(?:ください)?[?。!]*$"),
    ("standard", "development", "機能追加・テスト・修正",
     r"crud|テスト|機能.{0,8}追加|追加.{0,8}機能|実装|バグ|不具合|設計変更|"
     r"\b(?:tests?|testing|implement(?:ation)?|bugs?|bugfix|fix|debug|(?:add|build|create|develop) .{0,35}(?:features?|support|functionality|endpoint|api|button|export))\b"),
    ("standard", "change", "作成・開発・改善の依頼",
     r"^(?!.*(?:readme|誤字|脱字|文言|ドキュメント|コマンド|説明文)).*"
     r"(?:作成|開発|改良|改善|対応|追加|修正|変更|拡張)(?:を?し(?:て|たい|よう|ろ)|を?お願い|する|ください|[。.!]*$)"),
    ("light", "documents", "文書・説明・コマンド",
     r"誤字|脱字|readme|説明|軽微|文言|typo|コマンド|\b(?:explain|summari[sz]e|commands?|git)\b"),
    ("light", "question", "一般質問・アイデア",
     r"\?|教えて|ですか|ますか|とは$|何時|どうすれば|考えて|アイデア|\b(?:what|how|when|where|why|who|ideas?|suggest|brainstorm)\b"),
]


def describe_rules(show_patterns=False):
    yield "モデルの手動指定（--model）は、プロファイルに設定されたモデルより優先します。"
    yield "プロファイルの判定順"
    yield "  [manual] --profile の明示指定"
    yield "  [startup] 起動時に依頼がなければプロジェクト既定、次に共通既定"
    yield "  [conversation] 挨拶・感謝・相槌だけなら light"
    yield "  [followup] 継続指示は直前のプロファイルを使用。参照先がなければ light。実装指示なら light を standard に変更"
    yield ""
    yield "依頼文のルール（上から最初に一致したものを採用）"
    yield "  引用・コードブロック・ログを分類対象から分離し、エラーログの有無を保持します。"
    yield "  エラーログがあり意味・説明などの質問でなければ command、documents、question を飛ばします。"
    for profile, rule, reason, pattern in RULES:
        yield f"  {profile} [{rule}] {reason}"
        if show_patterns:
            yield f"    {pattern}"
    yield ""
    yield "ルールに一致しない場合"
    yield "  standard [error_log] エラーログがある"
    yield "  standard [goal] /goal の依頼"
    yield "  [fallback] プロジェクト既定、次に共通既定。分類不能時の deep は light に変更"


@dataclass(frozen=True)
class Decision:
    profile: str
    rule: str
    reason: str
    reply: str = ""


def classify(prompt, explicit=None, default="light", project=None, previous=None):
    if explicit:
        return Decision(explicit, "manual", "--profile 明示指定")
    text = unicodedata.normalize("NFKC", prompt).casefold().strip()
    if not text:
        return Decision(project or default, "startup", "初回入力前の既定設定")
    parts = [s.strip() for s in re.split(r"[、。,.!?〜~…\n]+", text) if s.strip()]
    if parts and all(p in CONVERSATION for p in parts):
        reply = ""
        if all(p in GREET | THANKS for p in parts):
            english = parts[-1].isascii()
            if parts[-1] in THANKS:
                reply = "You're welcome!" if english else "どういたしまして！"
            else:
                reply = "Hello!" if english else "こんにちは！"
        return Decision("light", "conversation", "挨拶・感謝・相槌", reply)
    if parts and all(p in SMALL_TALK for p in parts[:-1]) and FOLLOW.fullmatch(parts[-1]):
        implement = "実装" in text or "implement" in text
        profile = previous or "light"
        if implement and profile == "light":
            profile = "standard"
        reason = f"直前の作業（{previous}）を参照" if previous else "参照先なし・指示内容で判定"
        return Decision(profile, "followup", reason)
    text, error_log = request_text(text)
    goal = re.match(r"^/goal(?:\s+|$)", text)
    if goal:
        text = text[goal.end():]
    text = re.sub(r"(?<=[ぁ-鿿])\s+|\s+(?=[ぁ-鿿])", "", text)
    investigate = error_log and not re.search(r"意味|説明|とは|コマンドを教|explain|meaning", text)
    for profile, rule, reason, pattern in RULES:
        if investigate and rule in ("command", "documents", "question"):
            continue
        if re.search(pattern, text):
            return Decision(profile, rule, reason)
    if error_log:
        return Decision("standard", "error_log", "エラーログの調査")
    if goal:
        return Decision("standard", "goal", "目標に基づく作業依頼")
    preferred = project or default
    source = "プロジェクト" if project else "共通"
    if preferred == "deep":
        return Decision("light", "fallback", f"分類不能・{source}既定の deep を抑制")
    return Decision(preferred, "fallback", f"分類不能・{source}既定")


def choose(prompt, explicit, default, project_default=None):
    decision = classify(prompt, explicit, default, project_default)
    return decision.profile, decision.reason


def resolve(decision, profiles, manual_model=None):
    settings = {k: v for k, v in profiles.get(decision.profile, {}).items()
                if k in ("model", "reasoning")}
    baseline = DEFAULTS[decision.profile]
    model, effort = baseline["model"], baseline["reasoning"]
    if decision.rule != "manual":
        configured = settings.get("model") or model
        if decision.profile != "deep" and "astra" in configured.casefold():
            configured = model
        settings["model"] = configured
        if not settings.get("reasoning") and configured == model:
            settings["reasoning"] = effort
    if manual_model:
        settings["model"] = manual_model
    return settings
