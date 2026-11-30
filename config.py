# -*- coding: utf-8 -*-
"""Настройки веб-приложения Synapse.

Данные разделены на два уровня:
  * synapse.db            — локальная БД (аккаунты, входы, реестр чатов, задания);
  * workspaces/<user_id>/ — персональные файлы пользователя (корпуса, кэши, панели).

Пути вида config.DATA_DIR динамически разрешаются в папку текущего пользователя,
поэтому остальные модули работают без изменений. Вне веб-запроса и без `--user`
пути разрешаются в общий каталог проекта (старый CLI-режим без пользователей).
"""
import contextlib
import os
import re
import sys
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
# На хостинге (Render) код и данные лежат в разных местах: диск монтируется
# в /data, поэтому БД и персональные папки должны создаваться именно там.
DATA_ROOT = Path(os.getenv("SYNAPSE_DATA_DIR", str(BASE_DIR))).expanduser()
WORKSPACES_DIR = DATA_ROOT / "workspaces"
DB_FILE = DATA_ROOT / "synapse.db"


def _load_dotenv(path: Path) -> None:
    """Минимальный загрузчик .env без внешних зависимостей."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")

# ------------------------------------------------------------------ рабочие папки

_LOCAL = threading.local()
_TRACKED_DEFAULT = ('{\n "version": 1,\n "added": {},\n "excluded": [],\n "updated": ""\n}\n')


def workspace_dir(user_id):
    """Безопасная папка пользователя внутри workspaces/."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(user_id))
    if not safe or safe in (".", ".."):
        safe = "unknown"
    return WORKSPACES_DIR / safe


def current_user_id():
    return getattr(_LOCAL, "user_id", None)


def prepare_workspace(user_id):
    root = workspace_dir(user_id)
    for sub in ("data", "people", "osint_output", "telegram_meta_data",
                "political_profiles"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    tracked = root / "tracked_chats.json"
    if not tracked.exists():
        tracked.write_text(_TRACKED_DEFAULT, encoding="utf-8")
    return root


@contextlib.contextmanager
def use_workspace(user_id):
    """Привязать все path-прокси к одному пользователю на время запроса/задания."""
    previous = getattr(_LOCAL, "user_id", None)
    _LOCAL.user_id = user_id
    try:
        yield workspace_dir(user_id)
    finally:
        _LOCAL.user_id = previous


def set_cli_user(login):
    """Выбрать пользователя для CLI-скрипта и подготовить его папку."""
    import storage
    storage.init_db()
    user = storage.get_user_by_login(login)
    if not user:
        raise SystemExit(f"Пользователь {login!r} не найден. "
                         f"Создайте его: python accounts.py create-user --login {login}")
    prepare_workspace(user["id"])
    _LOCAL.user_id = user["id"]
    return user


def cli_user_from_argv(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if "--user" not in argv:
        return None
    i = argv.index("--user")
    if i + 1 >= len(argv):
        raise SystemExit("--user требует логин пользователя")
    return set_cli_user(argv[i + 1])


class _WPath:
    """Path-подобный прокси: путь зависит от текущего пользователя."""

    __slots__ = ("_rel", "_fallback")

    def __init__(self, rel, fallback=None):
        self._rel = Path(rel)
        self._fallback = Path(fallback) if fallback else None

    def _resolve(self):
        uid = current_user_id()
        if uid:
            return workspace_dir(uid) / self._rel
        if self._fallback:
            return self._fallback
        return BASE_DIR / self._rel

    def __getattr__(self, name):
        return getattr(self._resolve(), name)

    def __str__(self):
        return str(self._resolve())

    def __repr__(self):
        return repr(self._resolve())

    def __fspath__(self):
        return str(self._resolve())

    def __truediv__(self, other):
        return self._resolve() / other

    def __rtruediv__(self, other):
        return other / self._resolve()

    def __eq__(self, other):
        try:
            return self._resolve() == Path(other)
        except TypeError:
            return NotImplemented

    def __hash__(self):
        return hash(self._resolve())


# ------------------------------------------------------------------ общие ресурсы

DESIGN_CSS = BASE_DIR / "design.css"
THEME_JS = BASE_DIR / "theme.js"
LOGO_FILE = BASE_DIR / "logo.png"
FAVICON_FILE = BASE_DIR / "favicon.ico"
FONTS_DIR = BASE_DIR / "fonts"
FONT_FILES = {
    "inter-cyrillic.woff2", "inter-latin.woff2",
    "montserrat-cyrillic.woff2", "montserrat-latin.woff2",
}
TEMPLATE_FILE = BASE_DIR / "panel_template.html"
APP_FILE = BASE_DIR / "app.html"
PRODUCT_FILE = BASE_DIR / "product.html"
AUTH_FILE = BASE_DIR / "auth.html"
CABINET_FILE = BASE_DIR / "cabinet.html"

# ------------------------------------------------------------------ личные ресурсы

DATA_DIR = _WPath("data")
PEOPLE_DIR = _WPath("people")
OSINT_DIR = _WPath("osint_output")
TG_META_DIR = _WPath("telegram_meta_data")
POLITICAL_DIR = _WPath("political_profiles")
PANEL_FILE = _WPath("panel.html")
PORTRAITS_FILE = _WPath("portraits_panel.html")
TRACKED_FILE = _WPath("tracked_chats.json")

# ------------------------------------------------------------------ Telegram

_API_ID = os.getenv("TG_API_ID")
API_HASH = os.getenv("TG_API_HASH")
if not _API_ID or not API_HASH:
    raise RuntimeError(
        "Не заданы Telegram API-ключи. Скопируйте .env.example в .env, "
        "заполните TG_API_ID / TG_API_HASH или экспортируйте их в окружении."
    )
API_ID = int(_API_ID)

DAYS_BACK = int(os.getenv("DAYS_BACK", "30"))
MIN_QUALIFIED = int(os.getenv("MIN_QUALIFIED", "5"))
MIN_PARTICIPANTS = int(os.getenv("MIN_PARTICIPANTS", "2000"))
HOURLY_UPDATE = os.getenv("HOURLY_UPDATE", "1") != "0"
MAX_DAYS_BACK = int(os.getenv("MAX_DAYS_BACK", "365"))
EXPAND_STEP_DAYS = int(os.getenv("EXPAND_STEP_DAYS", "30"))
PEOPLE_LIMIT = int(os.getenv("PEOPLE_LIMIT", "0"))

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8777"))

LINE_FMT = "[{ts}] [ID: {uid}] [{name}]{meta} {text}"
