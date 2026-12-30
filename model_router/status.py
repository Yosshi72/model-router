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
        db.execute("""CREATE TABLE IF NOT EXISTS recovery(
            project TEXT, thread TEXT, pid INTEGER, updated REAL,
            PRIMARY KEY(project, thread))""")
        yield db


class SessionState:
    def __init__(self):
        self.pid = os.getpid()
        self.thread = None
        self.disconnected = False
        self.profile = ""
        self.state = "入力待ち"

    def attach(self, thread):
        try:
            project = str(Path.cwd())
            with registry() as db:
                if self.thread:
                    if self.disconnected:
                        db.execute("UPDATE recovery SET pid=0 WHERE project=? AND thread=? AND pid=?",
                                   (project, self.thread, self.pid))
                    else:
                        db.execute("DELETE FROM recovery WHERE project=? AND thread=? AND pid=?",
                                   (project, self.thread, self.pid))
                if thread:
                    db.execute("INSERT OR REPLACE INTO recovery VALUES(?,?,?,?)",
                               (project, thread, self.pid, time.time()))
            self.thread = thread
        except (sqlite3.Error, OSError, UnicodeError):
            pass

    def set(self, state, profile=None):
        self.state = state
        if profile is not None:
            self.profile = profile
        try:
            with registry() as db:
                if state is None:
                    db.execute("DELETE FROM sessions WHERE pid=?", (self.pid,))
                else:
                    if self.thread:
                        db.execute("UPDATE recovery SET updated=? WHERE project=? AND thread=? AND pid=?",
                                   (time.time(), str(Path.cwd()), self.thread, self.pid))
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
        session.attach(None)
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


def remember_thread(thread):
    if session := _current.get():
        session.attach(thread)


def disconnected():
    if session := _current.get():
        session.disconnected = True


def abandoned():
    try:
        with registry() as db:
            rows = db.execute("SELECT * FROM recovery WHERE project=? ORDER BY updated DESC",
                              (str(Path.cwd()),)).fetchall()
        for row in rows:
            if row["pid"] == 0:
                return row
            try:
                os.kill(row["pid"], 0)
            except ProcessLookupError:
                return row
            except PermissionError:
                continue
    except (sqlite3.Error, OSError, UnicodeError):
        pass
    return None


def dismiss(row):
    try:
        with registry() as db:
            db.execute("DELETE FROM recovery WHERE project=? AND thread=? AND pid=? AND updated=?",
                       (row["project"], row["thread"], row["pid"], row["updated"]))
    except (sqlite3.Error, OSError):
        pass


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
