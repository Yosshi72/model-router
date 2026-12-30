"""Context pressure hints and explicit handover transitions."""
from pathlib import Path

DEFAULT_CONTEXT = dict(auto_compact=False, warn_threshold=60, compact_threshold=75,
                       handover_threshold=85, new_threshold=90)


def level(tokens, config):
    used = (tokens.get("last") or {}).get("totalTokens")
    maximum = tokens.get("modelContextWindow")
    if type(used) is not int or type(maximum) is not int or maximum <= 0:
        return 0
    return sum(100 * used >= maximum * config[key] for key in (
        "warn_threshold", "compact_threshold", "handover_threshold", "new_threshold"))


HINTS = ("", "コンテキストの使用量が増えています",
         "/compact で会話の圧縮を推奨します",
         "/handover で引き継ぎ文書の更新を推奨します",
         "/migrate で引き継ぎ後に新規会話へ切り替えることを推奨します")


def handover_files():
    files = {}
    for path in (Path("docs/HANDOVER.md"), Path("HANDOVER.md")):
        try:
            if path.is_file() and not path.is_symlink() and not path.parent.is_symlink():
                stat = path.stat()
                if stat.st_size:
                    files[str(path)] = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            continue
    return files
