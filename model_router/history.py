"""Local metadata only. Never persist prompts, tool output or exceptions."""
import os
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path

from .display import visible


@contextmanager
def database():
    root = Path(os.environ.get("MR_STATE_DIR") or Path.home() / "projects/.model-router")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "history.sqlite3"
    if root.is_symlink() or path.is_symlink():
        raise OSError("unsafe state path")
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS runs(
            started REAL, project TEXT, profile TEXT, model TEXT, rule TEXT,
            elapsed REAL, outcome TEXT, kind TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS recent ON runs(started)")
        yield db


@contextmanager
def track(settings, kind):
    started = time.time()
    start = time.monotonic()
    result = {"outcome": "失敗", "model": settings.get("model") or "既定"}
    try:
        yield result
    except KeyboardInterrupt:
        result["outcome"] = "中断"
        raise
    else:
        if result.get("completed", True):
            result["outcome"] = "成功"
    finally:
        try:
            with database() as db:
                db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                           (started, str(Path.cwd()), settings["profile"], result["model"],
                            settings["rule"], time.monotonic() - start, result["outcome"], kind))
        except (sqlite3.Error, OSError, UnicodeError):
            print("実行履歴を保存できませんでした", file=sys.stderr)


def history(limit=20):
    with database() as db:
        rows = db.execute("SELECT * FROM runs ORDER BY started DESC LIMIT ?", (limit,)).fetchall()
    if not rows:
        print("実行履歴はありません")
    for r in rows:
        date = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["started"]))
        print(visible(f"{date} {r['kind']} {r['profile']} {r['model']} [{r['rule']}] "
                      f"{r['elapsed']:.1f}秒 {r['outcome']} {r['project']}"))


PERIODS = {"5h": 5, "day": 24, "week": 168, "month": 720}


def statistics(period="5h"):
    since = time.time() - PERIODS[period] * 3600
    print(f"ローカル実行統計（直近 {PERIODS[period]} 時間）")
    with database() as db:
        for field, title in (("profile", "プロファイル"), ("model", "モデル"),
                             ("project", "プロジェクト"), ("outcome", "結果")):
            rows = db.execute(f"""SELECT {field}, count(*), sum(elapsed),
                               avg(outcome='成功') FROM runs WHERE started>=?
                               GROUP BY {field} ORDER BY count(*) DESC""", (since,))
            print(title)
            for key, count, elapsed, success in rows:
                print(f"  {visible(key)}  {count}回  {elapsed:.1f}秒  成功率 {success:.0%}")
