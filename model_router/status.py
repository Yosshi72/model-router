"""Live chat state, shared between local terminals."""
import os
import sqlite3
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .display import visible
from .history import database

_current = ContextVar("chat_state", default=None)


@contextmanager
def registry():
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS sessions(
            pid INTEGER PRIMARY KEY, project TEXT, state TEXT, profile TEXT, updated REAL)""")
        yield db


class SessionState:
    def __init__(self):
        self.pid = os.getpid()
        self.profile = ""
        self.state = "入力待ち"

    def set(self, state, profile=None):
        self.state = state
        if profile is not None:
            self.profile = profile
        try:
            with registry() as db:
                if state is None:
                    db.execute("DELETE FROM sessions WHERE pid=?", (self.pid,))
                else:
                    db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?)",
                               (self.pid, str(Path.cwd()), state, self.profile, time.time()))
        except (sqlite3.Error, OSError, UnicodeError):
            pass


@contextmanager
def live_chat():
    session = SessionState()
    token = _current.set(session)
    try:
        session.set("入力待ち")
        yield session
    finally:
        _current.reset(token)
        session.set(None)


@contextmanager
def waiting():
    session = _current.get()
    if session:
        before = session.state
        session.set("承認待ち")
    try:
        yield
    finally:
        if session:
            session.set(before)


def snapshot():
    lines = ["PID      状態      選択       更新時刻  プロジェクト"]
    with registry() as db:
        for row in db.execute("SELECT * FROM sessions ORDER BY updated DESC").fetchall():
            pid = row["pid"]
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                db.execute("DELETE FROM sessions WHERE pid=? AND updated=?", (pid, row["updated"]))
                continue
            except PermissionError:
                continue
            stamp = time.strftime("%H:%M:%S", time.localtime(row["updated"]))
            lines.append(f"{pid:<8} {row['state']}  {row['profile'] or '-':<9}  {stamp}  "
                         + visible(row["project"]))
    return "\n".join(lines) if len(lines) > 1 else "起動中のチャットはありません"


def status(watch=False):
    try:
        while True:
            screen = snapshot()
            if watch and sys.stdout.isatty():
                print("\033[2J\033[H", end="")
            print(screen, flush=True)
            if not watch:
                return 0
            time.sleep(2)
    except KeyboardInterrupt:
        return 0
