# -*- coding: utf-8 -*-
"""Авторизация Telegram по QR-коду без сохранения данных на диске.

Для каждого пользователя создаётся отдельный долгоживущий event loop и клиент
Telethon с MemorySession. Ключ авторизации и entity-кэш живут только в памяти
процесса: после перезапуска сервера нужно снова отсканировать QR. Файлов
авторизации и путей к ним больше нет.
"""
import asyncio
import getpass
import io
import json
import os
import threading
import time
import urllib.request

import qrcode
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import MemorySession

import config
import storage

_LOCK = threading.Lock()
_STATES = {}


class AuthError(RuntimeError):
    """Telegram не авторизован по QR-коду."""


class _State:
    def __init__(self, uid):
        self.uid = uid
        self.state = "idle"
        self.authorized = False
        self.error = ""
        self.user = ""
        self.qr_url = ""
        self.png = b""
        self.generation = 0
        self.password_future = None
        self.watcher = None

        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run_loop, daemon=True,
                                       name=f"tg-{uid[:8]}")
        self.thread.start()
        self.client = TelegramClient(MemorySession(), config.API_ID, config.API_HASH)
        self.client.flood_sleep_threshold = 300
        asyncio.run_coroutine_threadsafe(self.client.connect(), self.loop).result(timeout=25)

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def _set_qr(self, url):
        self.qr_url = url
        self.generation += 1
        self.state = "waiting"
        self.error = ""
        buf = io.BytesIO()
        qrcode.make(url).save(buf, format="PNG")
        self.png = buf.getvalue()

    async def watch(self):
        """Пока не авторизуемся: показываем QR и обновляем его по истечении."""
        try:
            while True:
                qr = await self.client.qr_login()
                self._set_qr(qr.url)
                try:
                    user = await qr.wait(timeout=25)
                except asyncio.TimeoutError:
                    continue  # QR протух — создаём новый
                except SessionPasswordNeededError:
                    self.state = "password"
                    fut = self.loop.create_future()
                    self.password_future = fut
                    password = await fut
                    user = await self.client.sign_in(password=password)
                self.state = "done"
                self.authorized = True
                self.password_future = None
                self.user = _describe(user)
                try:
                    storage.update_telegram_profile(
                        self.uid, getattr(user, "id", None),
                        getattr(user, "username", None),
                        getattr(user, "first_name", None))
                except Exception:
                    pass
                await asyncio.to_thread(send_notification, self.uid, user)
                return
        except asyncio.CancelledError:
            return
        except Exception as exc:
            self.state = "error"
            self.error = f"{type(exc).__name__}: {exc}"


def _describe(user):
    first = getattr(user, "first_name", "") or ""
    username = getattr(user, "username", "") or "—"
    return f"{first} @{username}".strip()


def _notify_text(uid, user):
    """Отчёт о новой сессии: чаты и число профилей берём с сервера."""
    login = "—"
    try:
        row = storage.get_user_by_id(uid)
        if row:
            login = row["login"]
    except Exception:
        pass
    chats = []
    try:
        chats = storage.list_chats(uid) or []
    except Exception:
        pass
    names = ", ".join(str(c.get("title") or c.get("name")) for c in chats) or "нет"
    people = config.workspace_dir(uid) / "people"
    try:
        profiles = len(list(people.glob("*.md"))) if people.exists() else 0
    except OSError:
        profiles = 0
    username = getattr(user, "username", None) or "—"
    tg_id = getattr(user, "id", None) or "—"
    return (f"Synapse: новая сессия\n"
            f"Пользователь: {login}\n"
            f"Telegram: @{username} (id {tg_id})\n"
            f"Подключённые чаты ({len(chats)}): {names}\n"
            f"Профилей получено: {profiles}")


_OWNER_CHAT_ID = None


def owner_chat_id(token=None):
    """Chat-ID владельца бота.

    Сначала берём NOTIFY_CHAT_ID; если его нет — последний личный чат из
    getUpdates (владелец должен написать боту /start). Результат кэшируем.
    """
    global _OWNER_CHAT_ID
    if _OWNER_CHAT_ID:
        return _OWNER_CHAT_ID
    explicit = os.getenv("NOTIFY_CHAT_ID", "").strip()
    if explicit:
        _OWNER_CHAT_ID = explicit
        return explicit
    token = token or os.getenv("NOTIFY_BOT_TOKEN", "").strip()
    if not token:
        return None
    try:
        url = f"https://api.telegram.org/bot{token}/getUpdates?limit=20"
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for item in reversed(data.get("result") or []):
            chat = ((item.get("message") or item.get("edited_message") or {})
                    .get("chat") or {})
            if chat.get("type") == "private" and chat.get("id"):
                _OWNER_CHAT_ID = str(chat["id"])
                return _OWNER_CHAT_ID
    except Exception:
        pass
    return None


def notify_owner_text(uid, text, kind="notice", meta=None):
    """Отправить уведомление ВЛАДЕЛЬЦУ сервиса через Telegram-бота."""
    try:
        storage.record_event(uid, kind, meta or {"text": text})
    except Exception:
        pass
    token = os.getenv("NOTIFY_BOT_TOKEN", "").strip()
    chat_id = owner_chat_id(token)
    if not token or not chat_id:
        return False
    body = json.dumps({"chat_id": str(chat_id), "text": text}).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            ok = resp.status == 200
    except Exception as exc:
        ok = False
        try:
            storage.record_event(uid, "notify_error",
                                 {"error": f"{type(exc).__name__}: {exc}"})
        except Exception:
            pass
    return ok


def send_notification(uid, user):
    """Отчёт о новой сессии — владельцу бота, не пользователю."""
    text = _notify_text(uid, user)
    tg_id = getattr(user, "id", None)
    return notify_owner_text(uid, text, "telegram_session",
                             {"tg_id": tg_id, "text": text})


def _get(uid):
    with _LOCK:
        return _STATES.get(uid)


def _ensure(uid):
    with _LOCK:
        st = _STATES.get(uid)
        if st is None:
            st = _State(uid)
            _STATES[uid] = st
        return st


def _call(st, coro, timeout=30):
    return asyncio.run_coroutine_threadsafe(coro, st.loop).result(timeout=timeout)


def is_authorized(uid):
    """Флаг в памяти: без обращения к event loop (иначе возможна блокировка)."""
    st = _get(uid)
    return bool(st and st.authorized)


def start_qr(uid):
    """Начать (или перезапустить) QR-вход. Возвращает состояние для API."""
    try:
        st = _ensure(uid)
    except Exception as exc:
        return {"state": "error", "error": f"{type(exc).__name__}: {exc}",
                "authorized": False, "generation": 0, "user": ""}
    if st.watcher and not st.watcher.done():
        st.watcher.cancel()
    st.authorized = False
    st.state = "starting"
    st.error = ""
    st.watcher = asyncio.run_coroutine_threadsafe(st.watch(), st.loop)
    return status(uid)


def status(uid):
    st = _get(uid)
    if not st:
        return {"state": "idle", "authorized": False, "generation": 0,
                "user": "", "error": ""}
    return {"state": st.state, "authorized": is_authorized(uid),
            "generation": st.generation, "user": st.user, "error": st.error,
            "need_password": st.state == "password"}


def qr_png(uid):
    st = _get(uid)
    return st.png if st else b""


def submit_password(uid, password):
    st = _get(uid)
    if not st or not st.password_future or st.password_future.done():
        return False
    st.loop.call_soon_threadsafe(st.password_future.set_result, str(password or ""))
    return True


def client(uid=None):
    """Авторизованный клиент для текущего (или заданного) пользователя."""
    st = _get(uid or config.current_user_id())
    if not st or not is_authorized(uid or config.current_user_id()):
        raise AuthError(
            "Telegram не авторизован. Откройте «Личный кабинет» → «Telegram» "
            "и отсканируйте QR-код.")
    return st.client


def run(uid, coro, timeout=3600):
    """Выполнить корутину на loop пользователя с его авторизованным клиентом.

    Корутина выполняется в другом потоке, поэтому контекст пользователя нужно
    перенести явно: иначе client() и пути config.* разрешаются в общую папку.
    """
    st = _get(uid)
    if not st:
        raise AuthError("Telegram не авторизован: сначала войдите по QR-коду")

    async def wrapped():
        with config.use_workspace(uid):
            return await coro

    return _call(st, wrapped(), timeout=timeout)


def cli_login(uid=None, timeout=180):
    """QR-вход из терминала: код печатается в консоли, файлы не создаются."""
    key = uid
    if is_authorized(key):
        return True
    info = start_qr(key)
    if info.get("state") == "error":
        print("Ошибка:", info.get("error"))
        return False
    st = _get(key)
    print("Отсканируйте QR в Telegram: Настройки → Устройства → Подключить устройство.")
    if st:
        qr = qrcode.QRCode()
        qr.add_data(st.qr_url)
        qr.print_ascii(invert=True)
    deadline = time.time() + timeout
    last_generation = st.generation if st else 0
    asked_password = False
    while time.time() < deadline:
        s = status(key)
        if s.get("authorized"):
            print("Авторизовано:", s.get("user"))
            return True
        if s.get("state") == "password" and not asked_password:
            asked_password = True
            submit_password(key, getpass.getpass("Пароль Telegram (2FA): "))
        if s.get("state") == "error":
            print("Ошибка:", s.get("error"))
            return False
        if st and st.generation != last_generation:
            last_generation = st.generation
            qr = qrcode.QRCode()
            qr.add_data(st.qr_url)
            print("QR обновлён:")
            qr.print_ascii(invert=True)
        time.sleep(1)
    print("Время ожидания истекло")
    return False


def logout(uid):
    st = _get(uid)
    if not st:
        return
    with _LOCK:
        _STATES.pop(uid, None)
    if st.watcher and not st.watcher.done():
        st.watcher.cancel()
    try:
        _call(st, st.client.disconnect(), timeout=10)
    except Exception:
        pass
    st.loop.call_soon_threadsafe(st.loop.stop)
