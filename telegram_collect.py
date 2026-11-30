# -*- coding: utf-8 -*-
"""Сбор переписки: стартовое окно N дней, при нехватке профилей — глубже."""
import asyncio
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from telethon.tl.types import Channel, User

import analysis
import config
import telegram_meta
import tg_auth

SERVICE_MARKERS = ("Приветствуем вас в чате канала", "max.ru/OpenUkraine")
CHANNEL_IDS = {"1200595041", "-1001200595041"}


class AuthError(RuntimeError):
    """Telegram не авторизован по QR-коду."""


def safe_name(chat: str) -> str:
    name = (chat.strip()
            .replace("https://", "").replace("http://", "")
            .replace("t.me/", "").replace("@", "")
            .replace("/", "_"))
    name = re.sub(r"[^\w\-. ]+", "", name, flags=re.UNICODE).strip(" ._")
    return name or "chat"


def normalize_chat(raw: str) -> str:
    chat = raw.strip()
    if not chat:
        raise ValueError("Пустое название чата")
    chat = chat.replace("https://", "").replace("http://", "")
    if chat.startswith("t.me/"):
        chat = chat[5:]
    chat = chat.strip("/").strip()
    if chat.startswith("@"):
        chat = chat[1:]
    if not chat:
        raise ValueError("Пустое название чата")
    if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", chat) and not re.fullmatch(r"[+-]?\d+", chat):
        raise ValueError("Ожидается @username канала или чата")
    return "@" + chat


TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\]")


def file_ts(path, last=True):
    """Время последней/первой строки файла чата (UTC)."""
    try:
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return None
    seq = reversed(lines) if last else iter(lines)
    for ln in seq:
        m = TS_RE.match(ln)
        if m:
            return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M").replace(
                tzinfo=timezone.utc)
    return None


def is_service(text: str, broadcast: bool) -> bool:
    t = text.strip()
    if any(mark in t for mark in SERVICE_MARKERS):
        return True
    return (not broadcast) and t.startswith("❗")


def sender_name(sender) -> str:
    if isinstance(sender, User):
        full = f"{getattr(sender, 'first_name', '') or ''} {getattr(sender, 'last_name', '') or ''}".strip()
        if full:
            return full
        if getattr(sender, "username", None):
            return f"@{sender.username}"
        return "Аноним"
    if isinstance(sender, Channel):
        return getattr(sender, "title", "Канал")
    return "Аноним"


async def _collect(chat: str, days: int, on_log,
                   min_qualified=None, max_days=None, step_days=None) -> dict:
    min_qualified = config.MIN_QUALIFIED if min_qualified is None else min_qualified
    max_days = config.MAX_DAYS_BACK if max_days is None else max_days
    max_days = max(days, max_days)
    step_days = config.EXPAND_STEP_DAYS if step_days is None else max(1, step_days)

    try:
        client = telegram_meta.current_client()
    except telegram_meta.AuthError as e:
        raise AuthError(str(e)) from None

    try:
        entity = await client.get_entity(chat)
    except Exception as e:
        raise ValueError(f"Чат {chat} не найден или недоступен: {type(e).__name__}") from e

    broadcast = isinstance(entity, Channel) and not getattr(entity, "megagroup", False)
    title = getattr(entity, "title", chat)
    now = datetime.now(timezone.utc)
    target_days = days
    cutoff = now - timedelta(days=target_days)
    on_log(f"Чат: {title} ({'канал' if broadcast else 'группа'})")
    on_log(f"Период: с {cutoff:%d.%m.%Y %H:%M} UTC")
    if not broadcast and min_qualified > 0:
        on_log(f"Ориентир: {min_qualified} профилей по {analysis.QUAL_MESSAGES} сообщений "
               f"и {analysis.QUAL_WORDS} слов")

    path = config.DATA_DIR / f"{safe_name(chat)}.txt"
    history_path = path.with_suffix(".days.json")
    try:
        history = json.loads(history_path.read_text(encoding="utf-8")).get("days", {})
    except (OSError, json.JSONDecodeError):
        history = {}

    names = {}
    usernames = {}
    rows, chan_rows = [], []
    skipped = 0
    window = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # день -> uid -> [сообщ, слов]
    recent = Counter()

    def qualified_now() -> int:
        """Сколько людей уже можно профилировать: 100/3000 суммарно + 12 свежих."""
        merged = {d: dict(users) for d, users in history.items()}
        start_day = cutoff.date().isoformat()
        for d in list(merged):
            if d >= start_day:
                del merged[d]
        for d, users in window.items():
            merged[d] = dict(users)
        cum = defaultdict(lambda: [0, 0])
        for users in merged.values():
            for uid, (cn, cw) in users.items():
                cum[uid][0] += cn
                cum[uid][1] += cw
        return sum(1 for uid, (cn, cw) in cum.items()
                   if cn >= analysis.QUAL_MESSAGES and cw >= analysis.QUAL_WORDS
                   and recent.get(uid, 0) >= analysis.PROFILE_MIN_MESSAGES)

    stopped = False
    try:
        async for msg in client.iter_messages(entity):
            if msg.date is None:
                continue
            # Дошли до границы окна: хватает ли людей для панели?
            while msg.date < cutoff and not stopped:
                have = qualified_now()
                if broadcast or have >= min_qualified or target_days >= max_days:
                    stopped = True
                    break
                target_days = min(max_days, target_days + step_days)
                cutoff = now - timedelta(days=target_days)
                on_log(f"Мало данных для {min_qualified} профилей (готово {have}). "
                       f"Продолжаю сбор до {target_days} дней…")
            if stopped:
                break
            if not msg.text or msg.sender_id is None:
                skipped += 1
                continue

            sid = msg.sender_id
            cached = names.get(sid)
            if cached:
                name, is_chan = cached
            else:
                try:
                    sender = await msg.get_sender()
                except Exception:
                    sender = None
                if sender is None:
                    name, is_chan = "Аноним", False
                elif isinstance(sender, Channel):
                    name, is_chan = getattr(sender, "title", "Канал"), not broadcast
                    if getattr(sender, "username", None):
                        usernames[str(sid)] = sender.username
                elif getattr(sender, "bot", False):
                    skipped += 1
                    continue
                else:
                    name, is_chan = sender_name(sender), False
                    if getattr(sender, "username", None):
                        usernames[str(sid)] = sender.username
                names[sid] = (name, is_chan)

            if is_service(msg.text, broadcast or is_chan):
                skipped += 1
                continue

            ts = msg.date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")
            meta = f" [MSG:{msg.id}]"
            if msg.reply_to_msg_id:
                meta += f" [REPLY:{msg.reply_to_msg_id}]"
            row = config.LINE_FMT.format(ts=ts, uid=sid, name=name, meta=meta,
                                         text=msg.text)
            if is_chan:
                chan_rows.append(row)
            else:
                rows.append(row)
                day = msg.date.astimezone(timezone.utc).strftime("%Y-%m-%d")
                rec = window[day][str(sid)]
                rec[0] += 1
                rec[1] += len(analysis.WORD2.findall(msg.text))
                recent[str(sid)] += 1

            if (len(rows) + len(chan_rows)) % 500 == 0:
                on_log(f"… {len(rows) + len(chan_rows)} сообщений")
    finally:
        # Клиент живёт в tg_auth и переиспользуется; на диск ничего не пишется.
        pass

    have = qualified_now()
    if rows:
        skipped += len(chan_rows)
        chan_rows = []
    final = rows or chan_rows
    if not final and target_days < max_days:
        # В канале расширение окна не происходило, а в чате за 30 дней могло
        # не быть текстовых сообщений. Пробуем более широкий период, пока не
        # упрёмся в MAX_DAYS_BACK, вместо того чтобы сразу отдавать ошибку.
        next_days = min(max_days, max(target_days * 2, target_days + step_days))
        on_log(f"За {target_days} дней текстовых сообщений нет — расширяю до {next_days} дней")
        return await _collect(chat, next_days, on_log,
                              min_qualified=min_qualified, max_days=max_days,
                              step_days=step_days)
    if not final:
        raise ValueError(
            f"За период до {target_days} дней в чате нет текстовых сообщений участников. "
            f"Пропущено сообщений: {skipped}. Проверьте доступ аккаунта к чату и "
            "наличие текстовых постов.")

    final.reverse()
    config.DATA_DIR.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(final) + "\n", encoding="utf-8")
    tmp.replace(path)

    if target_days > days:
        on_log(f"Период расширен до {target_days} дней: {len(final)} сообщений, "
               f"профилей {have} из {min_qualified}")
    elif not broadcast and have < min_qualified:
        on_log(f"Для {min_qualified} профилей данных пока мало: {have}. "
               f"Собрано за {target_days} дней")

    name = safe_name(chat)
    meta = {
        "name": name, "chat": chat, "title": title,
        "count": len(final), "updated": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "since": cutoff.strftime("%d.%m.%Y"), "days": target_days,
        "qualified": have,
        "last_ts": (file_ts(path, last=True).strftime("%Y-%m-%d %H:%M")
                    if file_ts(path, last=True) else ""),
    }
    (config.DATA_DIR / f"{name}.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    # логины копим между сборами: по ним строятся ссылки на профили
    up = config.DATA_DIR / f"{name}.users.json"
    known = {}
    if up.exists():
        try:
            known = json.loads(up.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            known = {}
    known.update(usernames)
    if known:
        up.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")

    return {
        "chat": chat,
        "name": name,
        "title": title,
        "count": len(final),
        "skipped": skipped,
        "since": cutoff.strftime("%d.%m.%Y"),
        "path": str(path),
        "days": target_days,
        "qualified": have,
        "expanded": target_days > days,
        "new_count": len(final),
        "mode": "initial",
    }

async def _collect_repeat(chat: str, days: int, on_log) -> dict:
    """Дособрать сообщения с момента последнего исследования и дописать их в файл."""
    try:
        client = telegram_meta.current_client()
    except telegram_meta.AuthError as e:
        raise AuthError(str(e)) from None

    try:
        entity = await client.get_entity(chat)
    except Exception as e:
        raise ValueError(f"Чат {chat} не найден или недоступен: {type(e).__name__}") from e

    broadcast = isinstance(entity, Channel) and not getattr(entity, "megagroup", False)
    title = getattr(entity, "title", chat)
    name = safe_name(chat)
    path = config.DATA_DIR / f"{name}.txt"
    last_dt = file_ts(path, last=True)
    if last_dt is None:
        return await _collect(chat, days, on_log)

    cutoff = last_dt - timedelta(minutes=1)
    on_log(f"Повторный сбор: с {last_dt:%d.%m.%Y %H:%M} UTC")
    names = {}
    usernames = {}
    rows, chan_rows = [], []
    skipped = 0
    try:
        async for msg in client.iter_messages(entity):
            if msg.date is None:
                continue
            if msg.date < cutoff:
                break
            if not msg.text or msg.sender_id is None:
                skipped += 1
                continue

            sid = msg.sender_id
            cached = names.get(sid)
            if cached:
                nm, is_chan = cached
            else:
                try:
                    sender = await msg.get_sender()
                except Exception:
                    sender = None
                if sender is None:
                    nm, is_chan = "Аноним", False
                elif isinstance(sender, Channel):
                    nm, is_chan = getattr(sender, "title", "Канал"), not broadcast
                    if getattr(sender, "username", None):
                        usernames[str(sid)] = sender.username
                elif getattr(sender, "bot", False):
                    skipped += 1
                    continue
                else:
                    nm, is_chan = sender_name(sender), False
                    if getattr(sender, "username", None):
                        usernames[str(sid)] = sender.username
                names[sid] = (nm, is_chan)

            if is_service(msg.text, broadcast or is_chan):
                skipped += 1
                continue

            ts = msg.date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")
            meta = f" [MSG:{msg.id}]"
            if msg.reply_to_msg_id:
                meta += f" [REPLY:{msg.reply_to_msg_id}]"
            row = config.LINE_FMT.format(ts=ts, uid=sid, name=nm, meta=meta,
                                         text=msg.text)
            (chan_rows if is_chan else rows).append(row)
    finally:
        # Клиент живёт в tg_auth и переиспользуется; на диск ничего не пишется.
        pass

    existing = []
    try:
        existing = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        pass

    fresh = rows if rows else (chan_rows if broadcast else [])
    fresh.reverse()
    # Первые строки — это заголовки сообщений; хвост многострочного текста
    # в файле идёт отдельными строками и не должен мешать дедупликации.
    seen = {ln for ln in existing if TS_RE.match(ln)}
    new_rows = []
    for r in fresh:
        head = r.split("\n", 1)[0]
        if head in seen:
            continue
        seen.add(head)
        new_rows.append(r)
    if new_rows:
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(existing + new_rows) + "\n", encoding="utf-8")
        tmp.replace(path)

    first_dt = file_ts(path, last=False)
    last_dt = file_ts(path, last=True)
    span_days = max(1, (last_dt - first_dt).days + 1) if first_dt and last_dt else days
    total = len(existing) + len(new_rows)
    if new_rows:
        on_log(f"Добавлено {len(new_rows)} новых сообщений; всего {total}")
    else:
        on_log("Новых сообщений с момента последнего сбора нет")

    meta = {
        "name": name, "chat": chat, "title": title, "count": total,
        "updated": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "since": first_dt.strftime("%d.%m.%Y") if first_dt else "",
        "days": span_days, "last_ts": last_dt.strftime("%Y-%m-%d %H:%M") if last_dt else "",
    }
    (config.DATA_DIR / f"{name}.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    up = config.DATA_DIR / f"{name}.users.json"
    known = {}
    if up.exists():
        try:
            known = json.loads(up.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            known = {}
    known.update(usernames)
    if known:
        up.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")

    return {
        "chat": chat, "name": name, "title": title, "count": total,
        "skipped": skipped, "since": meta["since"], "path": str(path),
        "days": span_days, "expanded": False, "new_count": len(new_rows),
        "mode": "repeat",
    }


def collect(chat: str, days: int, on_log=lambda _msg: None, mode: str = "initial") -> dict:
    """Синхронная обёртка: собирает чат и пишет его в data/<имя>.txt.

    mode="repeat" дособирает только сообщения после последнего сбора.
    Окно расширяется шагами, пока не наберётся 5 профилей или не кончится история.
    """
    path = config.DATA_DIR / f"{safe_name(chat)}.txt"
    if mode == "repeat" and path.exists():
        coro = _collect_repeat(chat, days, on_log)
    else:
        coro = _collect(chat, days, on_log)
    uid = config.current_user_id()
    try:
        if uid:
            return tg_auth.run(uid, coro)
        return asyncio.run(coro)
    except BaseException:
        coro.close()  # например, нет QR-авторизации — корутина не была запущена
        raise
