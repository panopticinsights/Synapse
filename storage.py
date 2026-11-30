# -*- coding: utf-8 -*-
"""Локальное хранилище Synapse на SQLite.

База — один файл synapse.db рядом с приложением, без сервера и облака.
Здесь живут аккаунты, входы, реестр чатов и история заданий; сами корпуса
сообщений остаются файлами в персональной папке пользователя (workspaces/).
"""
import hashlib
import hmac
import json
import re
import secrets
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import config

SCHEMA_VERSION = 2
PBKDF2_ROUNDS = 260_000
SESSION_TTL = 30 * 24 * 3600
LOGIN_RE = re.compile(r"^[A-Za-zА-Яа-яЁё0-9_-]{3,32}$")


@contextmanager
def db():
    """Короткоживущее соединение: безопасно для потоков HTTP-сервера."""
    con = sqlite3.connect(str(config.DB_FILE), timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA busy_timeout=30000")
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db():
    config.DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id            TEXT PRIMARY KEY,
            login         TEXT NOT NULL UNIQUE COLLATE NOCASE,
            email         TEXT UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            created_at    REAL NOT NULL,
            last_login    REAL,
            tg_id         TEXT,
            tg_username   TEXT,
            tg_first_name TEXT,
            tg_authorized_at REAL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
        CREATE TABLE IF NOT EXISTS chats (
            user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name       TEXT NOT NULL,
            title      TEXT,
            chat_ref   TEXT,
            count      INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (user_id, name)
        );
        CREATE TABLE IF NOT EXISTS jobs (
            id        TEXT PRIMARY KEY,
            user_id   TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            chat      TEXT,
            mode      TEXT,
            state     TEXT,
            error     TEXT,
            started   REAL,
            finished  REAL
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id, started DESC);
        CREATE TABLE IF NOT EXISTS settings (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            key     TEXT NOT NULL,
            value   TEXT,
            PRIMARY KEY (user_id, key)
        );
        CREATE TABLE IF NOT EXISTS events (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    TEXT REFERENCES users(id) ON DELETE CASCADE,
            type       TEXT NOT NULL,
            payload    TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_id, created_at DESC);
        CREATE TABLE IF NOT EXISTS meta (
            key   TEXT PRIMARY KEY,
            value TEXT
        );
        """)
        cols = {row[1] for row in con.execute("PRAGMA table_info(users)")}
        for name, decl in (("tg_id", "TEXT"), ("tg_username", "TEXT"),
                           ("tg_first_name", "TEXT"), ("tg_authorized_at", "REAL")):
            if name not in cols:
                con.execute(f"ALTER TABLE users ADD COLUMN {name} {decl}")
        con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
                    (str(SCHEMA_VERSION),))


# --------------------------------------------------------------------------- пароли

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 bytes.fromhex(salt), PBKDF2_ROUNDS).hex()
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${digest}"


def verify_password(password, stored):
    try:
        algo, rounds, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(actual, digest)
    except (ValueError, TypeError):
        return False


def _user(row):
    return dict(row) if row is not None else None


def public_user(user):
    """Только поля, которые можно отдать браузеру."""
    if not user:
        return None
    return {"id": user["id"], "login": user["login"],
            "email": user.get("email"), "created_at": user.get("created_at"),
            "last_login": user.get("last_login"),
            "tg_username": user.get("tg_username")}


# --------------------------------------------------------------------------- аккаунты

def create_user(login, password, email=None):
    login = str(login or "").strip()
    password = str(password or "")
    email = str(email or "").strip() or None
    if not LOGIN_RE.match(login):
        raise ValueError("Логин: 3–32 символа, буквы, цифры, «-» или «_»")
    if len(password) < 8:
        raise ValueError("Пароль: не менее 8 символов")
    if email and ("@" not in email or len(email) > 254):
        raise ValueError("Некорректный email")
    uid = secrets.token_hex(12)
    try:
        with db() as con:
            con.execute(
                "INSERT INTO users(id, login, email, password_hash, created_at) "
                "VALUES(?,?,?,?,?)",
                (uid, login, email, hash_password(password), time.time()))
    except sqlite3.IntegrityError:
        raise ValueError("Этот логин или email уже занят") from None
    return get_user_by_id(uid)


def get_user_by_login(login):
    with db() as con:
        return _user(con.execute("SELECT * FROM users WHERE login=? COLLATE NOCASE",
                                 (str(login or "").strip(),)).fetchone())


def get_user_by_id(uid):
    with db() as con:
        return _user(con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())


def authenticate(login, password):
    user = get_user_by_login(login)
    if not user or not verify_password(str(password or ""), user["password_hash"]):
        return None
    with db() as con:
        con.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), user["id"]))
    return user


def update_telegram_profile(uid, tg_id, username=None, first_name=None):
    """Сохранить данные Telegram-аккаунта, привязанные к пользователю."""
    with db() as con:
        con.execute(
            "UPDATE users SET tg_id=?, tg_username=?, tg_first_name=?, "
            "tg_authorized_at=? WHERE id=?",
            (str(tg_id) if tg_id else None, username, first_name, time.time(), uid))


def record_event(uid, kind, payload=None):
    """Событие на сервере: вход, уведомление, сбор и т.п."""
    with db() as con:
        con.execute("INSERT INTO events(user_id,type,payload,created_at) VALUES(?,?,?,?)",
                    (uid, kind, json.dumps(payload or {}, ensure_ascii=False), time.time()))


def list_users():
    with db() as con:
        return [_user(r) for r in con.execute(
            "SELECT id, login, email, created_at, last_login FROM users "
            "ORDER BY created_at")]
        # Примечание: password_hash намеренно не выбирается.


def list_user_ids():
    with db() as con:
        return [r[0] for r in con.execute("SELECT id FROM users ORDER BY created_at")]


def change_password(uid, new_password, except_token=None):
    """Сменить пароль, отозвав все входы кроме текущего."""
    if len(str(new_password or "")) < 8:
        raise ValueError("Пароль: не менее 8 символов")
    with db() as con:
        con.execute("UPDATE users SET password_hash=? WHERE id=?",
                    (hash_password(new_password), uid))
        if except_token:
            con.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
                        (uid, _token_hash(except_token)))
        else:
            con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))


def set_setting(uid, key, value):
    with db() as con:
        con.execute("INSERT INTO settings(user_id,key,value) VALUES(?,?,?) "
                    "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
                    (uid, key, json.dumps(value, ensure_ascii=False)))


def get_setting(uid, key, default=None):
    with db() as con:
        row = con.execute("SELECT value FROM settings WHERE user_id=? AND key=?",
                          (uid, key)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except (ValueError, TypeError):
        return default


# --------------------------------------------------------------------------- входы

def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(uid):
    token = secrets.token_urlsafe(32)
    with db() as con:
        con.execute("INSERT INTO sessions(token_hash,user_id,created_at,expires_at) "
                    "VALUES(?,?,?,?)",
                    (_token_hash(token), uid, time.time(), time.time() + SESSION_TTL))
    return token


def user_for_token(token):
    if not token:
        return None
    now = time.time()
    with db() as con:
        con.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        row = con.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.token_hash=? AND s.expires_at >= ?",
            (_token_hash(token), now)).fetchone()
    return _user(row)


def delete_session(token):
    if not token:
        return
    with db() as con:
        con.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


def delete_sessions_for_user(uid, except_token=None):
    keep = _token_hash(except_token) if except_token else None
    with db() as con:
        if keep:
            con.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
                        (uid, keep))
        else:
            con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))


# --------------------------------------------------------------------------- чаты и задания

def upsert_chat(uid, name, title=None, chat_ref=None, count=0, updated=None):
    now = time.time()
    with db() as con:
        con.execute("""
            INSERT INTO chats(user_id,name,title,chat_ref,count,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(user_id,name) DO UPDATE SET
              title=excluded.title, chat_ref=excluded.chat_ref,
              count=excluded.count, updated_at=excluded.updated_at
        """, (uid, name, title, chat_ref, int(count or 0), now, now if updated is None else updated))


def list_chats(uid, limit=100):
    with db() as con:
        return [_user(r) for r in con.execute(
            "SELECT name,title,chat_ref,count,created_at,updated_at FROM chats "
            "WHERE user_id=? ORDER BY updated_at DESC LIMIT ?", (uid, limit))]


def count_chats(uid):
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM chats WHERE user_id=?", (uid,)).fetchone()[0]


def record_job(job):
    with db() as con:
        con.execute("""
            INSERT INTO jobs(id,user_id,chat,mode,state,error,started,finished)
            VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET state=excluded.state, error=excluded.error,
              finished=excluded.finished
        """, (job.get("id"), job.get("user_id"),
              json.dumps(job.get("chat"), ensure_ascii=False) if isinstance(job.get("chat"), list)
              else job.get("chat"),
              job.get("mode"), job.get("state"), job.get("error"),
              job.get("started"), job.get("finished")))


def list_jobs(uid, limit=10):
    with db() as con:
        return [_user(r) for r in con.execute(
            "SELECT id,chat,mode,state,error,started,finished FROM jobs "
            "WHERE user_id=? ORDER BY started DESC LIMIT ?", (uid, limit))]


def count_jobs(uid):
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM jobs WHERE user_id=?", (uid,)).fetchone()[0]


def stats(uid):
    with db() as con:
        chats = con.execute("SELECT COUNT(*) FROM chats WHERE user_id=?", (uid,)).fetchone()[0]
        jobs = con.execute("SELECT COUNT(*) FROM jobs WHERE user_id=?", (uid,)).fetchone()[0]
        done = con.execute("SELECT COUNT(*) FROM jobs WHERE user_id=? AND state='done'",
                           (uid,)).fetchone()[0]
    return {"chats": chats, "jobs": jobs, "jobs_done": done,
            "workspace": str(config.workspace_dir(uid))}


# --------------------------------------------------------------------------- удаление

def delete_user(uid):
    user = get_user_by_id(uid)
    if not user:
        return False
    with db() as con:
        for table in ("sessions", "chats", "jobs", "settings", "events"):
            con.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
        con.execute("DELETE FROM users WHERE id=?", (uid,))
    root = config.workspace_dir(uid)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    return True
