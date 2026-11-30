# -*- coding: utf-8 -*-
"""Догрузка телеграм-метаданных через MTProto (Telethon).

Пишет только telegram_meta_data/<name>.json. Не трогает data/, профили,
защищённые папки; клиент приходит из QR-входа в памяти. Поля, которые Telethon не даёт для
других пользователей (устройства, удалённые сообщения), не собираются.

Запуск:
    python3 telegram_meta.py --all               # все отслеживаемые чаты
    python3 telegram_meta.py --chat @channel     # один чат
    python3 telegram_meta.py --all --limit 1000  # глубина по сообщениям
"""
import argparse
import asyncio
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import config
import tg_auth
from telethon.errors import FloodWaitError
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.messages import GetFullChatRequest, GetMessagesReactionsRequest
from telethon.tl.functions.stories import GetAllStoriesRequest
from telethon.tl.functions.users import GetFullUserRequest, GetUsersRequest
from telethon.tl.types import (
    Channel,
    DocumentAttributeAnimated,
    DocumentAttributeAudio,
    DocumentAttributeSticker,
    DocumentAttributeVideo,
    InputUser,
    MessageMediaContact,
    MessageMediaDocument,
    MessageMediaGeo,
    MessageMediaGeoLive,
    MessageMediaPhoto,
    MessageMediaPoll,
    MessageMediaVenue,
    MessageMediaWebPage,
    UserStatusEmpty,
    UserStatusLastMonth,
    UserStatusLastWeek,
    UserStatusOffline,
    UserStatusOnline,
    UserStatusRecently,
)

STATUS_LABELS = {
    UserStatusOnline: "в сети",
    UserStatusRecently: "был(а) недавно",
    UserStatusLastWeek: "был(а) на этой неделе",
    UserStatusLastMonth: "был(а) в этом месяце",
    UserStatusOffline: "не в сети",
    UserStatusEmpty: "скрыт(−а)",
}

MSG_RE = __import__("re").compile(r"\[MSG:(-?\d+)\]")
UID_RE = __import__("re").compile(r"\[ID:\s*(\d+)\]")
UA = "Synapse/22 (metadata enrichment)"


class AuthError(RuntimeError):
    pass


def _chunk(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _ftype(value):
    return type(value).__name__ if value is not None else ""


def _user_id(value):
    if value is None:
        return None
    user_id = getattr(value, "user_id", None)
    if user_id is not None:
        return str(user_id)
    return str(value) if isinstance(value, (int, str)) else None


def _media_kind(msg):
    """Возвращает (тип, длительность в секундах)."""
    media = getattr(msg, "media", None)
    if media is None:
        return "text", 0
    if isinstance(media, MessageMediaPhoto):
        return "photo", 0
    if isinstance(media, (MessageMediaGeo, MessageMediaGeoLive, MessageMediaVenue)):
        return "geo", 0
    if isinstance(media, MessageMediaPoll):
        return "poll", 0
    if isinstance(media, MessageMediaContact):
        return "contact", 0
    if isinstance(media, MessageMediaWebPage):
        return "link", 0
    if isinstance(media, MessageMediaDocument):
        doc = getattr(media, "document", None)
        attrs = getattr(doc, "attributes", []) or []
        for attr in attrs:
            if isinstance(attr, DocumentAttributeAudio):
                kind = "voice" if getattr(attr, "voice", False) else "audio"
                return kind, int(getattr(attr, "duration", 0) or 0)
        for attr in attrs:
            if isinstance(attr, DocumentAttributeVideo):
                animated = getattr(media, "gif", False) or getattr(attr, "gif", False)
                kind = "gif" if animated else "video"
                return kind, int(getattr(attr, "duration", 0) or 0)
        if any(isinstance(a, DocumentAttributeSticker) for a in attrs):
            return "sticker", 0
        if any(isinstance(a, DocumentAttributeAnimated) for a in attrs):
            return "gif", 0
        return "document", 0
    return _ftype(media).replace("MessageMedia", "").lower() or "other", 0


def _blank():
    return {
        "reactions": Counter(), "reactions_total": 0, "media": Counter(),
        "voice_count": 0, "voice_seconds": 0, "geo_count": 0,
        "contacts_shared": 0, "edited": 0, "replies": 0, "forwarded": 0,
    }


def parse_authors(path):
    """Соответствие ID сообщения → ID автора из уже собранного TXT."""
    out = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        m = MSG_RE.search(line)
        u = UID_RE.search(line)
        if m and u:
            out[int(m.group(1))] = str(u.group(1))
    return out


def parse_ids(path):
    """Достаёт ID сообщений и авторов из уже собранного TXT."""
    ids, users = [], set()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return [], set()
    for line in text.splitlines():
        m = MSG_RE.search(line)
        if m:
            ids.append(int(m.group(1)))
        u = UID_RE.search(line)
        if u:
            users.add(str(u.group(1)))
    return list(dict.fromkeys(ids)), users


async def participants_count(client, entity):
    try:
        if isinstance(entity, Channel):
            full = await client(GetFullChannelRequest(entity))
            value = getattr(full.full_chat, "participants_count", None)
            if value is not None:
                return int(value)
        else:
            full = await client(GetFullChatRequest(entity))
            people = getattr(full, "participants", None)
            value = getattr(people, "count", None)
            if value is not None:
                return int(value)
    except Exception:
        pass
    return getattr(entity, "participants_count", None)


def _user_ids(ids):
    """GetUsersRequest принимает только положительные ID пользователей."""
    out = set()
    for x in ids:
        s = str(x)
        if s.isdigit():
            v = int(s)
            if 0 < v < 10 ** 13:
                out.add(v)
    return out


def _users_result(res):
    users = list(res) if isinstance(res, list) else list(getattr(res, "users", []) or [])
    return SimpleNamespace(users=users)


async def get_users_safe(client, ids, on_log):
    """Получаем статусы по голым ID: InputUser с нулевым access_hash.

    Обычный GetUsersRequest([int, ...]) ищет ID в кэше сущностей клиента и
    падает ValueError для почти всех авторов чата.
    """
    request = GetUsersRequest([InputUser(int(x), 0) for x in ids])
    for attempt in range(2):
        try:
            return _users_result(await client(request))
        except FloodWaitError as exc:
            wait = int(getattr(exc, "seconds", 0) or 0)
            on_log(f"ожидание Telegram {wait} с перед запросом статусов")
            if attempt or not wait or wait > 600:
                return None
            await asyncio.sleep(wait + 1)
        except Exception as exc:
            on_log(f"не удалось получить статусы: {type(exc).__name__}")
            return None
    return None


def status_row(user):
    """Статус из полноценного объекта User (например, msg.sender)."""
    status = getattr(user, "status", None)
    seen = getattr(status, "was_online", None)
    return {
        "status": STATUS_LABELS.get(type(status)) or \
            (_ftype(status) or "неизвестно"),
        "last_seen": seen.strftime("%Y-%m-%d %H:%M") if seen else None,
        "contact": bool(getattr(user, "contact", False)),
        "mutual_contact": bool(getattr(user, "mutual_contact", False)),
        "verified": bool(getattr(user, "verified", False)),
        "bot": bool(getattr(user, "bot", False)),
        "premium": bool(getattr(user, "premium", False)),
        "username": getattr(user, "username", None),
    }


async def enrich_users(client, ids, cache=None, on_log=lambda _m: None):
    out = cache if cache is not None else {}
    todo = sorted(_user_ids(ids) - {int(x) for x in out if str(x).isdigit()})
    for chunk in _chunk(todo, 100):
        res = await get_users_safe(client, chunk, on_log)
        if res is None:
            continue
        for user in getattr(res, "users", []):
            out[str(user.id)] = status_row(user)
    return out


def reaction_emoji(item):
    r = getattr(item, "reaction", None)
    return getattr(r, "emoticon", None) or \
        str(getattr(r, "custom_id", None) or getattr(r, "document_id", "") or "")


async def collect_stories(client, on_log=lambda _m: None):
    """Счётчик историй, доступных текущему аккаунту. Без приватных архивов."""
    counts = Counter()
    state = None
    for _page in range(10):
        try:
            res = await client(GetAllStoriesRequest(state=state))
        except Exception as exc:
            on_log(f"истории недоступны: {type(exc).__name__}")
            break
        for story in getattr(res, "stories", []) or []:
            peer = getattr(story, "peer", None)
            uid = _user_id(peer)
            if uid:
                counts[uid] += 1
        if not getattr(res, "next", False):
            break
        state = getattr(res, "state", None)
    return counts


async def collect_one(client, name, chat, limit=500, status_cache=None,
                      stories=None, on_log=lambda _m: None):
    path = config.DATA_DIR / f"{name}.txt"
    ids, users = parse_ids(path)
    if limit and limit > 0:
        ids = ids[-limit:]
    entity = await client.get_entity(chat)
    count = await participants_count(client, entity)
    stats = {}
    sender_statuses = {}
    fetched = 0
    for chunk in _chunk(ids, 100):
        try:
            messages = await client.get_messages(entity, ids=chunk)
        except Exception as exc:
            on_log(f"{name}: пакет сообщений не получен: {type(exc).__name__}")
            continue
        reactions_by_id = {}
        try:
            res = await client(GetMessagesReactionsRequest(entity, chunk))
            for upd in getattr(res, "updates", []) or []:
                mid = getattr(upd, "msg_id", None)
                if mid is not None and getattr(upd, "reactions", None):
                    reactions_by_id[int(mid)] = upd.reactions
        except Exception as exc:
            on_log(f"{name}: реакции не получены: {type(exc).__name__}")
        for msg in messages:
            if msg is None:
                continue
            fetched += 1
            uid = _user_id(getattr(msg, "sender_id", None))
            if not uid:
                continue
            s = stats.setdefault(uid, _blank())
            reactions = getattr(msg, "reactions", None) or \
                reactions_by_id.get(int(msg.id))
            for item in getattr(reactions, "reactions", []) or []:
                emoji = reaction_emoji(item)
                total = int(getattr(item, "count", 0) or 0)
                if emoji and total:
                    s["reactions"][emoji] += total
                    s["reactions_total"] += total
            kind, seconds = _media_kind(msg)
            s["media"][kind] += 1
            if kind == "voice":
                s["voice_count"] += 1
                s["voice_seconds"] += seconds
            elif kind == "geo":
                s["geo_count"] += 1
            elif kind == "contact":
                s["contacts_shared"] += 1
            if getattr(msg, "edit_date", None):
                s["edited"] += 1
            if getattr(msg, "reply_to", None):
                s["replies"] += 1
            if getattr(msg, "fwd_from", None):
                s["forwarded"] += 1
            sender = getattr(msg, "sender", None)
            if sender is not None:
                sid = str(getattr(sender, "id", uid))
                users.add(sid)
                sender_statuses[sid] = status_row(sender)
    # Статусы других пользователей Telethon отдаёт только внутри msg.sender:
    # GetUsersRequest по голым ID возвращает пустой список без access_hash.
    statuses = sender_statuses
    payload = {
        "name": name, "chat": chat,
        "title": getattr(entity, "title", None) or name,
        "participants_count": count,
        "fetched_messages": fetched,
        "known_messages": len(ids),
        "limit": limit,
        "updated": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "per_user": {},
    }
    for uid, s in stats.items():
        row = dict(s)
        row["reactions"] = s["reactions"].most_common(5)
        row["media"] = dict(s["media"].most_common())
        row["voice_minutes"] = round(s["voice_seconds"] / 60, 1)
        row.pop("voice_seconds", None)
        row.update(statuses.get(str(uid), {}))
        if stories and stories.get(uid):
            row["stories_visible"] = int(stories[uid])
        payload["per_user"][uid] = row
    for uid, row in statuses.items():
        item = payload["per_user"].setdefault(uid, {})
        item.update(row)
        if stories and stories.get(uid):
            item["stories_visible"] = int(stories[uid])
    return payload


def save(name, payload):
    config.TG_META_DIR.mkdir(parents=True, exist_ok=True)
    path = config.TG_META_DIR / f"{name}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


def current_client():
    """Авторизованный по QR-коду клиент; данные живут только в памяти."""
    return tg_auth.client()


async def run(chats, limit=500, on_log=lambda _m: None):
    client = current_client()
    done = []
    status_cache = {}
    try:
        await client.connect()
        stories = await collect_stories(client, on_log)
        on_log(f"доступных историй: {sum(stories.values())}")
        for name, chat in chats:
            try:
                on_log(f"метаданные: {name}")
                payload = await collect_one(
                    client, name, chat, limit, status_cache, stories, on_log)
                save(name, payload)
                done.append(name)
                on_log(f"  {name}: {payload['fetched_messages']} сообщ., "
                       f"участников {payload['participants_count'] or '—'}")
            except Exception as exc:
                on_log(f"  {name}: ОШИБКА {type(exc).__name__}: {exc}")
    finally:
        # Клиент живёт в tg_auth и переиспользуется; на диск ничего не пишется.
        pass
    return done


async def refresh_statuses(chats, limit=500, on_log=lambda _m: None):
    """Догрузить статусы из последних сообщений в уже собранные JSON."""
    client = current_client()
    updated = 0
    cache = {}
    try:
        await client.connect()
        for name, _chat in chats:
            path = config.TG_META_DIR / f"{name}.json"
            if not path.exists():
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            per_user = payload.get("per_user") or {}
            if not per_user:
                continue
            on_log(f"статусы: {name} ({len(per_user)})")
            ids, _users = parse_ids(config.DATA_DIR / f"{name}.txt")
            if limit and limit > 0:
                ids = ids[-limit:]
            entity = await client.get_entity(_chat)
            statuses = {}
            sample = ids[-100:] if len(ids) > 100 else ids
            try:
                for msg in await client.get_messages(entity, ids=sample):
                    sender = getattr(msg, "sender", None)
                    if sender is not None:
                        statuses[str(sender.id)] = status_row(sender)
            except Exception as exc:
                on_log(f"{name}: статусы не получены: {type(exc).__name__}")
            filled = 0
            for uid, row in per_user.items():
                info = statuses.get(str(uid))
                if info:
                    row.update(info)
                    filled += 1
            payload["status_updated"] = datetime.now().strftime("%d.%m.%Y %H:%M")
            save(name, payload)
            updated += 1
            on_log(f"  {name}: статусов {filled}")
    finally:
        # Клиент живёт в tg_auth и переиспользуется; на диск ничего не пишется.
        pass
    return updated


async def refresh_meta(chats, limit=500, on_log=lambda _m: None):
    """Догрузить статусы и реакции в уже собранные JSON, без полного сбора."""
    client = current_client()
    updated = 0
    cache = {}
    try:
        await client.connect()
        for name, chat in chats:
            path = config.TG_META_DIR / f"{name}.json"
            if not path.exists():
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            per_user = payload.get("per_user") or {}
            if not per_user:
                continue
            on_log(f"обновление: {name} ({len(per_user)} авторов)")
            ids, _users = parse_ids(config.DATA_DIR / f"{name}.txt")
            if limit and limit > 0:
                ids = ids[-limit:]
            authors = parse_authors(config.DATA_DIR / f"{name}.txt")
            entity = await client.get_entity(chat)
            # Статусы доступны только у отправителей сообщений. Берём до 100
            # последних сообщений чата — этого достаточно для активных авторов.
            statuses = {}
            sample = ids[-100:] if len(ids) > 100 else ids
            try:
                for msg in await client.get_messages(entity, ids=sample):
                    sender = getattr(msg, "sender", None)
                    if sender is not None:
                        statuses[str(sender.id)] = status_row(sender)
            except Exception as exc:
                on_log(f"{name}: статусы не получены: {type(exc).__name__}")
            reactions = {}
            # Запрос реакций принимает большой вектор ID: один вызов на чат
            # вместо пяти, что заметно снижает число Telegraph-задержек.
            for chunk in _chunk(ids, 500):
                try:
                    res = await client(GetMessagesReactionsRequest(entity, chunk))
                except Exception as exc:
                    on_log(f"{name}: реакции не получены: {type(exc).__name__}")
                    continue
                for upd in getattr(res, "updates", []) or []:
                    uid = authors.get(int(getattr(upd, "msg_id", 0) or 0))
                    if not uid:
                        continue
                    row = reactions.setdefault(uid, Counter())
                    for item in getattr(getattr(upd, "reactions", None), "results", []) or []:
                        emoji = reaction_emoji(item)
                        total = int(getattr(item, "count", 0) or 0)
                        if emoji and total:
                            row[emoji] += total
            filled = 0
            for uid, row in per_user.items():
                info = statuses.get(uid)
                if info:
                    row.update(info)
                    filled += 1
                counts = reactions.get(uid)
                row["reactions"] = counts.most_common(5) if counts else []
                row["reactions_total"] = sum(counts.values()) if counts else 0
            now = datetime.now().strftime("%d.%m.%Y %H:%M")
            payload["status_updated"] = now
            payload["reactions_updated"] = now
            save(name, payload)
            updated += 1
            on_log(f"  {name}: статусов {filled}, реакций "
                   f"{sum(r['reactions_total'] for r in per_user.values())}")
    finally:
        # Клиент живёт в tg_auth и переиспользуется; на диск ничего не пишется.
        pass
    return updated


def panel_profile_ids():
    """ID авторов с портретом: из уже собранной панели, без пересчёта анализа."""
    try:
        text = config.PANEL_FILE.read_text(encoding="utf-8")
    except OSError:
        return {}
    m = re.search(r"const D\s*=\s*(\{.*?\});\n", text, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return {}
    out = {}
    for chat in data.get("chats") or []:
        ids = {str(p["id"]) for p in chat.get("people") or []
               if p.get("pr") and p.get("id") is not None}
        if ids:
            out[str(chat.get("name") or chat.get("chat"))] = ids
    return out


async def _full_fields(client, sender):
    res = await client(GetFullUserRequest(
        InputUser(sender.id, sender.access_hash)))
    user = (res.users or [None])[0]
    return (getattr(res.full_user, "about", None) or "",
            getattr(user, "phone", None) or "")


async def refresh_public_fields(chats, wanted=None, limit=500, on_log=lambda _m: None):
    """Догрузить публичные Bio и номер телефона для авторов с портретом.

    Полный User доступен только через GetFullUserRequest с access_hash из
    msg.sender; по голому ID Telegram возвращает UserIdInvalidError. Запросы
    идут только по авторам, которые уже прошли порог 5000 слов.
    """
    wanted = wanted if wanted is not None else panel_profile_ids()
    client = current_client()
    updated, filled = 0, 0
    seen = set()
    try:
        await client.connect()
        for name, chat in chats:
            path = config.TG_META_DIR / f"{name}.json"
            if not path.exists():
                continue
            ids = set(wanted.get(name) or set())
            if not ids:
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            per_user = payload.get("per_user") or {}
            ids = {uid for uid in ids
                   if not (per_user.get(uid) or {}).get("about_checked")}
            if not ids:
                continue
            on_log(f"публичные поля: {name} ({len(ids)} профилей)")
            msg_ids, _users = parse_ids(config.DATA_DIR / f"{name}.txt")
            if limit and limit > 0:
                msg_ids = msg_ids[-limit:]
            entity = await client.get_entity(chat)
            senders = {}
            try:
                for msg in await client.get_messages(entity, ids=msg_ids):
                    sender = getattr(msg, "sender", None)
                    uid = str(getattr(sender, "id", "")) if sender else ""
                    if uid in ids and getattr(sender, "access_hash", None):
                        senders[uid] = sender
            except Exception as exc:
                on_log(f"{name}: отправители не получены: {type(exc).__name__}")
            changed = False
            found = 0
            pending = []
            for uid in sorted(ids & set(senders)):
                if uid in seen:
                    continue
                seen.add(uid)
                row = per_user.setdefault(uid, {})
                if row.get("about_checked"):
                    continue
                pending.append((uid, senders[uid]))
            for batch in _chunk(pending, 5):
                results = await asyncio.gather(
                    *[_full_fields(client, sender) for _uid, sender in batch],
                    return_exceptions=True)
                for (uid, _sender), result in zip(batch, results):
                    row = per_user.setdefault(uid, {})
                    row["about_checked"] = True
                    changed = True
                    if isinstance(result, Exception):
                        on_log(f"  {uid}: {type(result).__name__}")
                        continue
                    about, phone = result
                    if about:
                        row["about"] = about
                    if phone:
                        row["phone"] = phone
                    if about or phone:
                        found += 1
            filled += found
            if changed:
                payload["public_updated"] = datetime.now().strftime("%d.%m.%Y %H:%M")
                save(name, payload)
                updated += 1
                on_log(f"  {name}: найдено публичных полей {filled}")
    finally:
        # Клиент живёт в tg_auth и переиспользуется; на диск ничего не пишется.
        pass
    return updated, filled


def _excluded():
    try:
        obj = json.loads(config.TRACKED_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return set(obj.get("excluded") or [])


def load_chats(names=None, include_hidden=False):
    hidden = set() if include_hidden else _excluded()
    pairs = []
    for meta in sorted(config.DATA_DIR.glob("*.meta.json")):
        try:
            obj = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = obj.get("name") or meta.name[:-10]
        if not (config.DATA_DIR / f"{name}.txt").exists():
            continue
        if name in hidden:
            continue
        if names and name not in names and obj.get("chat") not in names:
            continue
        pairs.append((name, obj.get("chat") or f"@{name}"))
    return pairs


def main():
    ap = argparse.ArgumentParser(description="Сбор метаданных Telegram через MTProto")
    ap.add_argument("--all", action="store_true", help="все отслеживаемые чаты из data/")
    ap.add_argument("--chat", help="имя файла или @username одного чата")
    ap.add_argument("--limit", type=int, default=500,
                    help="сколько последних сообщений разбирать (0 — все)")
    ap.add_argument("--include-hidden", action="store_true",
                    help="включить чаты, убранные из отслеживания")
    ap.add_argument("--status-only", action="store_true",
                    help="только догрузить статусы в уже собранные JSON")
    ap.add_argument("--refresh", action="store_true",
                    help="догрузить статусы и реакции в уже собранные JSON")
    ap.add_argument("--public-fields", action="store_true",
                    help="догрузить публичные Bio и телефон для авторов с портретом")
    ap.add_argument("--user", help="логин пользователя (персональные данные)")

    args = ap.parse_args()
    uid = config.set_cli_user(args.user)["id"] if args.user else None
    if not (args.all or args.chat or args.status_only or args.refresh or args.public_fields):
        ap.error("укажите --all, --chat, --refresh, --status-only или --public-fields")
    if not tg_auth.cli_login(uid):
        raise SystemExit("QR-авторизация не выполнена")
    def call(coro):
        return tg_auth.run(uid, coro) if uid else asyncio.run(coro)
    chats = load_chats([args.chat] if args.chat else None, args.include_hidden)
    if not chats:
        raise SystemExit("чаты не найдены")
    if args.public_fields:
        updated, filled = call(
            refresh_public_fields(chats, panel_profile_ids(), args.limit, print))
        print(f"обновлено чатов: {updated}; найдено публичных полей: {filled}")
        return 0
    if args.refresh:
        done = call(refresh_meta(chats, args.limit, print))
        print(f"обновлено чатов: {done} из {len(chats)}")
        return 0
    if args.status_only:
        done = call(refresh_statuses(chats, args.limit, print))
        print(f"обновлено чатов со статусами: {done} из {len(chats)}")
        return 0
    done = call(run(chats, args.limit, print))
    print(f"обработано чатов: {len(done)} из {len(chats)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
