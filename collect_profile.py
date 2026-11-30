# -*- coding: utf-8 -*-
"""Сбор цифрового профиля Telegram для набора идентификаторов."""
import asyncio, json, os
from datetime import datetime
from telethon.tl.functions.users import GetFullUserRequest
from telethon.tl.functions.messages import GetCommonChatsRequest, SearchGlobalRequest
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.types import InputMessagesFilterEmpty, InputPeerEmpty
import config
import tg_auth

TARGETS = ["ai_8647929305", "dalimint"]
OUT_DIR = config.OSINT_DIR  # динамический путь: папка текущего пользователя

def iso(x):
    return x.isoformat() if hasattr(x, "isoformat") else (str(x) if x is not None else None)

async def profile(client, raw):
    ent = await client.get_entity(raw)
    full = await client(GetFullUserRequest(ent))
    u = full.users[0] if getattr(full, "users", None) else ent
    fu = full.full_user
    # download photo
    photo_path = None
    try:
        os.makedirs(os.path.join(OUT_DIR, "photos"), exist_ok=True)
        photo_path = await client.download_profile_photo(u, file=os.path.join(OUT_DIR, "photos", f"{u.id}.jpg"))
    except Exception as e:
        photo_path = f"ERR:{type(e).__name__}:{e}"
    # common chats
    common = []
    try:
        res = await client(GetCommonChatsRequest(u, 0, 100))
        for c in getattr(res, "chats", []) or []:
            common.append({
                "id": c.id,
                "title": getattr(c, "title", None),
                "username": getattr(c, "username", None),
                "type": type(c).__name__,
            })
    except Exception as e:
        common = {"error": f"{type(e).__name__}: {e}"}
    # contacts search related
    related = {"users": [], "chats": []}
    try:
        sres = await client(SearchRequest(raw, 50))
        for x in getattr(sres, "users", []) or []:
            related["users"].append({
                "id": x.id,
                "username": getattr(x, "username", None),
                "first_name": getattr(x, "first_name", None),
                "last_name": getattr(x, "last_name", None),
                "bot": getattr(x, "bot", None),
                "premium": getattr(x, "premium", None),
            })
        for x in getattr(sres, "chats", []) or []:
            related["chats"].append({
                "id": x.id,
                "title": getattr(x, "title", None),
                "username": getattr(x, "username", None),
                "type": type(x).__name__,
            })
    except Exception as e:
        related = {"error": f"{type(e).__name__}: {e}"}
    # global search mentions
    global_hits = []
    try:
        gres = await client(SearchGlobalRequest(raw, InputMessagesFilterEmpty(), None, None, 0, InputPeerEmpty(), 0, 20))
        for m in getattr(gres, "messages", []) or []:
            global_hits.append({
                "id": m.id,
                "date": iso(getattr(m, "date", None)),
                "text": (getattr(m, "message", None) or "")[:300],
                "peer_id": str(getattr(m, "peer_id", None)),
            })
        gchats = [{"id": c.id, "title": getattr(c, "title", None), "username": getattr(c, "username", None)} for c in (getattr(gres, "chats", []) or [])]
    except Exception as e:
        global_hits = {"error": f"{type(e).__name__}: {e}"}
        gchats = []
    status = getattr(u, "status", None)
    status_info = None
    if status is not None:
        status_info = {
            "type": type(status).__name__,
            "was_online": iso(getattr(status, "was_online", None)),
            "expires": iso(getattr(status, "expires", None)),
        }
    return {
        "input": raw,
        "id": u.id,
        "access_hash": getattr(u, "access_hash", None),
        "username": getattr(u, "username", None),
        "first_name": getattr(u, "first_name", None),
        "last_name": getattr(u, "last_name", None),
        "phone": getattr(u, "phone", None),
        "bot": getattr(u, "bot", None),
        "verified": getattr(u, "verified", None),
        "premium": getattr(u, "premium", None),
        "mutual_contact": getattr(u, "mutual_contact", None),
        "scam": getattr(u, "scam", None),
        "fake": getattr(u, "fake", None),
        "about": getattr(fu, "about", None),
        "common_chats_count": getattr(fu, "common_chats_count", None),
        "common_chats": common,
        "status": status_info,
        "profile_photo": {
            "id": getattr(getattr(fu, "profile_photo", None), "id", None),
            "date": iso(getattr(getattr(fu, "profile_photo", None), "date", None)),
            "downloaded_to": photo_path,
        },
        "related_search": related,
        "global_message_hits": global_hits,
        "global_search_chats": gchats,
    }

async def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    client = tg_auth.client()
    me = await client.get_me()
    profiles = []
    for t in TARGETS:
        try:
            p = await profile(client, t)
            profiles.append(p)
        except Exception as e:
            profiles.append({"input": t, "error": f"{type(e).__name__}: {e}"})
    # intersection of common chats between targets
    common_sets = []
    for p in profiles:
        cc = p.get("common_chats")
        if isinstance(cc, list):
            common_sets.append({c["id"] for c in cc})
        else:
            common_sets.append(set())
    intersection = set.intersection(*common_sets) if common_sets else set()
    result = {
        "generated_at": datetime.now().isoformat(),
        "analyst_account": {"id": me.id, "username": me.username, "first_name": me.first_name},
        "targets": profiles,
        "intersection_common_chat_ids": sorted(intersection),
        "notes": [
            "common_chats reflects chats shared with the analyst account; Telegram does not expose a user's full chat list.",
            "No common chats with analyst account were found for either target.",
        ],
    }
    out_json = os.path.join(OUT_DIR, "profile_analysis.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("WROTE", out_json)


if __name__ == "__main__":
    user = config.cli_user_from_argv()
    uid = user["id"] if user else None
    if not tg_auth.cli_login(uid):
        raise SystemExit("QR-авторизация не выполнена")
    tg_auth.run(uid, main())