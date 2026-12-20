# -*- coding: utf-8 -*-
"""Веб-приложение Synapse: аккаунты, сбор чата, панель, портреты и шедулер.

После входа все запросы и фоновые задания работают в персональной папке
пользователя; публичная страница продукта и страница входа доступны без авторизации.
"""
import argparse
import csv
import hmac
import io
import json
import os
import re
import threading
import time
import uuid
import webbrowser
import zipfile
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import analysis
import build_portraits
import config
import storage
import telegram_collect
import telegram_meta
import tg_auth

COOKIE = "synapse_session"
JOBS = {}
ACTIVE = {"ids": {}}          # user_id -> job_id (по одному заданию на пользователя)
LOCK = threading.Lock()
SCHED = {"users": {}}         # user_id -> состояние шедулера


def job_log(job, msg):
    job["log"].append(msg)
    if len(job["log"]) > 500:
        del job["log"][:200]


def _prune_jobs():
    """Не хранить завершённые задания вечно."""
    cutoff = time.time() - 24 * 3600
    for jid, job in list(JOBS.items()):
        finished = job.get("finished")
        if finished and finished < cutoff:
            JOBS.pop(jid, None)
    while len(JOBS) > 200:
        finished = [(jid, j["finished"]) for jid, j in JOBS.items() if j.get("finished")]
        if not finished:
            break
        JOBS.pop(min(finished, key=lambda x: x[1])[0], None)


def _active(uid):
    with LOCK:
        return ACTIVE["ids"].get(uid)


def _set_active(uid, jid):
    with LOCK:
        ACTIVE["ids"][uid] = jid


def _clear_active(uid, jid=None):
    with LOCK:
        if jid is None or ACTIVE["ids"].get(uid) == jid:
            ACTIVE["ids"].pop(uid, None)


def _admin_ok(handler):
    admin_token = os.getenv("ADMIN_TOKEN", "")
    supplied = handler.headers.get("X-Admin-Token", "")
    if not admin_token or not hmac.compare_digest(supplied, admin_token):
        handler._json({"error": "forbidden"}, 403)
        return False
    return True


def _plural(n, one, few, many):
    a, b = abs(n) % 100, abs(n) % 10
    if 10 < a < 20:
        return many
    if 1 < b < 5:
        return few
    if b == 1:
        return one
    return many


def _tracked():
    try:
        obj = json.loads(config.TRACKED_FILE.read_text(encoding="utf-8"))
        return set(obj.get("excluded") or [])
    except (OSError, json.JSONDecodeError):
        return set()


def _panel_payload():
    if not config.PANEL_FILE.exists():
        return {}
    try:
        text = config.PANEL_FILE.read_text(encoding="utf-8")
        m = re.search(r"const D\s*=\s*(\{.*?\});\n", text, re.S)
        return json.loads(m.group(1)) if m else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _profiles_counts():
    """Сколько авторов чата преодолели порог профиля (есть BIG5/HEXACO)."""
    out = {}
    for chat in _panel_payload().get("chats") or []:
        out[chat.get("name")] = sum(1 for p in chat.get("people") or [] if p.get("pr"))
    return out


POLITICAL_THRESHOLD_FALLBACK = 15000


def _political_threshold():
    """Порог политического профиля из cluster_profiles.py без тяжёлых импортов."""
    try:
        src = (config.BASE_DIR / "cluster_profiles.py").read_text(encoding="utf-8")
    except OSError:
        return POLITICAL_THRESHOLD_FALLBACK
    m = re.search(r"^\s*WORD_THRESHOLD\s*=\s*(\d+)", src, re.M)
    return int(m.group(1)) if m else POLITICAL_THRESHOLD_FALLBACK


def political_payload():
    """Все профили, прошедшие порог кода, с полными текстами анализов."""
    threshold = _political_threshold()
    csv_path = config.POLITICAL_DIR / "cluster_results.csv"
    profiles = []
    if csv_path.exists():
        with csv_path.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                try:
                    words = int(float(row.get("words") or 0))
                except ValueError:
                    continue
                if words < threshold:
                    continue
                name = row.get("name") or row.get("file") or "без имени"
                safe = re.sub(r"[^\w\-]", "_", name)[:60] + ".md"
                report_path = config.POLITICAL_DIR / safe
                try:
                    report = report_path.read_text(encoding="utf-8")
                except OSError:
                    report = ""
                match = re.search(r"\*\*([^\n]+?)\*\* \(размер: (\d+) чел\.\)", report)
                cluster = row.get("cluster_name") or (match.group(1) if match else "")
                try:
                    cluster_size = int(match.group(2)) if match else None
                except ValueError:
                    cluster_size = None
                profiles.append({
                    "name": name,
                    "file": row.get("file") or "",
                    "words": words,
                    "msgs": int(float(row.get("msgs") or 0)),
                    "days": int(float(row.get("days") or 0)),
                    "telegram": row.get("telegram") or "",
                    "cluster": cluster,
                    "cluster_size": cluster_size,
                    "axes": {
                        "Радикальность": row.get("radicalism", ""),
                        "Конформность": row.get("conformity", ""),
                        "Агрессия": row.get("aggression", ""),
                        "Догматизм": row.get("dogmatism", ""),
                        "Поляризация": row.get("polarization", ""),
                        "Влияние": row.get("influence", ""),
                    },
                    "psych": {
                        "Экстраверсия": row.get("extraversion", ""),
                        "Доброжелательность": row.get("agreeableness", ""),
                        "Добросовестность": row.get("conscientiousness", ""),
                        "Нейротизм": row.get("neuroticism", ""),
                        "Открытость": row.get("openness", ""),
                        "Послушный": row.get("leary_compliant", ""),
                        "Властный": row.get("leary_dominant", ""),
                        "Независимый": row.get("leary_independent", ""),
                        "Лояльность": row.get("loyalty", ""),
                        "Гибкость": row.get("flexibility", ""),
                        "Устойчивость": row.get("stability", ""),
                    },
                    "activity": {
                        "Вопросы": row.get("questions_pct", ""),
                        "Ночью": row.get("night_pct", ""),
                        "Эмодзи": row.get("emoji_pct", ""),
                        "Медиана длины": row.get("median_len", ""),
                        "Часы": row.get("hours", ""),
                        "Реакция": row.get("reaction", ""),
                    },
                    "report": report,
                })
    profiles.sort(key=lambda p: (-p["words"], p["name"].lower()))
    return {"threshold": threshold, "total": len(profiles), "profiles": profiles}


def _participants(name):
    path = config.TG_META_DIR / f"{name}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("participants_count")
    except (OSError, json.JSONDecodeError):
        return None


def worker(job_id, chat, mode="initial"):
    job = JOBS[job_id]
    uid = job.get("user_id")
    try:
        job_log(job, "Подключаюсь к Telegram…")
        res = telegram_collect.collect(chat, config.DAYS_BACK,
                                      lambda m: job_log(job, m), mode=mode)
        if res["count"] < 20:
            raise ValueError(f"За выбранный период всего {res['count']} сообщений — "
                             f"для анализа мало (нужно 20+)")
        job["count"] = res["count"]
        job["title"] = res["title"]
        job["name"] = res["name"]
        job["days"] = res.get("days", config.DAYS_BACK)
        job["qualified"] = res.get("qualified", 0)
        job["new_count"] = res.get("new_count", 0)
        job["mode"] = mode
        n = res["count"]
        if res.get("mode", mode) != "repeat":
            if res.get("expanded"):
                job_log(job, f"Период расширен до {res['days']} дней: профилей "
                             f"{res.get('qualified', 0)} из {config.MIN_QUALIFIED}")
            job_log(job, f"Готово: {n} {_plural(n, 'сообщение', 'сообщения', 'сообщений')} "
                         f"за {res.get('days', config.DAYS_BACK)} дней")
        if uid:
            storage.upsert_chat(uid, res["name"], title=res.get("title"),
                                chat_ref=chat, count=n, updated=time.time())
        job_log(job, "Считаю анализ…")
        out = analysis.build_panel(config.DATA_DIR, config.TEMPLATE_FILE, config.PANEL_FILE)
        job["panel_chats"] = out["chats"]
        try:
            portraits = build_portraits.build(use_panel=True)
            job["portraits"] = portraits["profiles"]
            job_log(job, f"Портреты собраны: {portraits['profiles']} профилей")
        except Exception as exc:
            job_log(job, f"Портреты не собраны: {type(exc).__name__}: {exc}")
        job["state"] = "done"
        job_log(job, f"Панель собрана: {out['chats']} чатов")
    except telegram_collect.AuthError as e:
        job["state"] = "error"
        job["error"] = str(e)
    except Exception as e:
        job["state"] = "error"
        job["error"] = f"{type(e).__name__}: {e}"
        job_log(job, job["error"])
    finally:
        job["finished"] = time.time()
        if uid:
            try:
                storage.record_job(job)
            except Exception:
                pass
        _clear_active(uid, job_id)


def meta_worker(job_id, names, mode="meta"):
    """Обновление MTProto-метаданных и пересборка панели."""
    job = JOBS[job_id]
    uid = job.get("user_id")
    try:
        pairs = []
        for name in names:
            chat, safe = chat_from_name(name)
            if chat:
                pairs.append((safe, chat))
        if not pairs:
            raise ValueError("чаты не найдены")
        job["mode"] = mode
        if mode == "hourly":
            done = tg_auth.run(uid, telegram_meta.refresh_meta(
                pairs, 500, lambda m: job_log(job, m)))
        else:
            done = tg_auth.run(uid, telegram_meta.run(
                pairs, 500, lambda m: job_log(job, m)))
        job["meta_chats"] = done
        job_log(job, "Метаданные обновлены: " + str(done))
        job_log(job, "Считаю анализ…")
        out = analysis.build_panel(config.DATA_DIR, config.TEMPLATE_FILE, config.PANEL_FILE)
        job["panel_chats"] = out["chats"]
        try:
            portraits = build_portraits.build(use_panel=True)
            job["portraits"] = portraits["profiles"]
            job_log(job, f"Портреты собраны: {portraits['profiles']} профилей")
        except Exception as exc:
            job_log(job, f"Портреты не собраны: {type(exc).__name__}: {exc}")
        job["state"] = "done"
        job_log(job, f"Панель собрана: {out['chats']} чатов")
    except telegram_meta.AuthError as e:
        job["state"] = "error"
        job["error"] = str(e)
    except Exception as e:
        job["state"] = "error"
        job["error"] = f"{type(e).__name__}: {e}"
        job_log(job, job["error"])
    finally:
        job["finished"] = time.time()
        if uid:
            try:
                storage.record_job(job)
            except Exception:
                pass
        _clear_active(uid, job_id)


def _start_thread(target, args, mode, names=None, user_id=None):
    _prune_jobs()
    job_id = uuid.uuid4().hex[:10]
    JOBS[job_id] = {"id": job_id, "state": "running", "chat": names,
                    "mode": mode, "new_count": 0, "log": [], "count": 0, "error": None,
                    "started": time.time(), "finished": None, "user_id": user_id}
    if user_id:
        try:
            storage.record_job(JOBS[job_id])
        except Exception:
            pass

    def run():
        if user_id:
            with config.use_workspace(user_id):
                target(job_id, *args)
        else:
            target(job_id, *args)

    threading.Thread(target=run, daemon=True).start()
    return job_id


def start_job(chat, mode="initial", user_id=None):
    return _start_thread(worker, (chat, mode), mode, [chat], user_id=user_id)


def start_meta_job(names, mode="meta", user_id=None):
    return _start_thread(meta_worker, (names, mode), mode, names, user_id=user_id)


def batch_worker(job_id, chats, mode="initial", user_id=None):
    """Последовательно собрать несколько чатов и один раз пересобрать панель."""
    job = JOBS[job_id]
    uid = job.get("user_id") or user_id
    job["mode"] = mode
    job["chat"] = chats
    total, failed, ok = 0, [], 0
    try:
        for chat in chats:
            job_log(job, f"==> {chat}")
            try:
                res = telegram_collect.collect(
                    chat, config.DAYS_BACK,
                    lambda m, c=chat: job_log(job, f"{c}: {m}"), mode=mode)
                total += res.get("count", 0)
                ok += 1
                if user_id:
                    storage.upsert_chat(user_id, res["name"], title=res.get("title"),
                                        chat_ref=chat, count=res.get("count", 0),
                                        updated=time.time())
                job_log(job, f"{chat}: {res.get('count', 0)} сообщений")
            except Exception as exc:
                failed.append({"chat": chat, "error": f"{type(exc).__name__}: {exc}"})
                job_log(job, f"{chat}: ОШИБКА {type(exc).__name__}: {exc}")
            job["count"] = total
            job["ok"] = ok
            job["failed"] = failed
        job_log(job, "Считаю анализ…")
        out = analysis.build_panel(config.DATA_DIR, config.TEMPLATE_FILE, config.PANEL_FILE)
        job["panel_chats"] = out["chats"]
        try:
            portraits = build_portraits.build(use_panel=True)
            job["portraits"] = portraits["profiles"]
        except Exception as exc:
            job_log(job, f"Портреты не собраны: {type(exc).__name__}: {exc}")
        job["state"] = "done"
        job_log(job, f"Готово: {ok}/{len(chats)} чатов, {total} сообщений")
    except Exception as exc:
        job["state"] = "error"
        job["error"] = f"{type(exc).__name__}: {exc}"
        job_log(job, job["error"])
    finally:
        job["finished"] = time.time()
        if user_id:
            try:
                storage.record_job(job)
            except Exception:
                pass
        _clear_active(uid, job_id)


def start_batch_job(chats, mode="initial", user_id=None):
    return _start_thread(batch_worker, (chats, mode), mode, chats, user_id=user_id)


def chat_from_name(name):
    """Найти @handle и файл чата по безопасному имени из панели."""
    safe = telegram_collect.safe_name(name)
    txt = config.DATA_DIR / f"{safe}.txt"
    if not txt.exists():
        return None, safe
    meta = {}
    mp = config.DATA_DIR / f"{safe}.meta.json"
    if mp.exists():
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}
    return meta.get("chat") or safe, safe


def chats_index():
    excluded = _tracked()
    profiles = _profiles_counts()
    items = []
    for meta_path in config.DATA_DIR.glob("*.meta.json"):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = meta.get("name") or meta_path.name[:-10]
        txt = config.DATA_DIR / f"{name}.txt"
        if not txt.exists():
            continue
        count = _participants(name)
        prof = profiles.get(name)
        tracked = name not in excluded
        items.append({
            "name": name,
            "chat": meta.get("chat"),
            "title": meta.get("title") or meta.get("chat") or name,
            "count": meta.get("count", 0),
            "updated": meta.get("updated", ""),
            "since": meta.get("since", ""),
            "participants_count": count,
            "profiles": prof,
            "tracked": tracked,
            "hourly_eligible": bool(tracked and count is not None
                                    and count >= config.MIN_PARTICIPANTS
                                    and prof is not None and prof > 0),
            "_mtime": txt.stat().st_mtime,
        })
    items.sort(key=lambda x: x["_mtime"], reverse=True)
    for item in items:
        item.pop("_mtime", None)
    return items


def _tracking_handles(uid):
    """Список @handle из файла списка + уже собранных чатов."""
    handles = []
    tf = config.BASE_DIR / "russian_chats_to_track.json"
    try:
        for c in json.loads(tf.read_text(encoding="utf-8")):
            h = str(c.get("handle") or "").strip()
            if h:
                handles.append(h if h.startswith("@") else "@" + h)
    except (OSError, ValueError, TypeError):
        pass
    with config.use_workspace(uid):
        for item in chats_index():
            h = str(item.get("chat") or "").strip()
            if h:
                handles.append(h if h.startswith("@") else "@" + h)
    out, seen = [], set()
    excluded = _tracked()
    for h in handles:
        try:
            h = telegram_collect.normalize_chat(h) if h else ""
        except Exception:
            continue
        if h and h.lstrip("@") not in seen and h.lstrip("@") not in excluded:
            seen.add(h.lstrip("@"))
            out.append(h)
    return out


def hourly_tick(uid):
    """Периодический сбор диалогов для одного пользователя."""
    state = {"last": datetime.now().strftime("%d.%m.%Y %H:%M"),
             "last_ts": time.time(), "queue": [], "updated": [], "skipped": [],
             "queued": 0, "error": None}
    SCHED["users"][uid] = state
    config.prepare_workspace(uid)
    handles = _tracking_handles(uid)
    state["queue"] = handles
    state["queued"] = len(handles)
    while _active(uid):
        time.sleep(5)
    if handles:
        job_id = start_batch_job(handles, "repeat", user_id=uid)
        _set_active(uid, job_id)
        while JOBS.get(job_id, {}).get("state") == "running":
            time.sleep(5)
        state["updated"].append({"chats": len(handles), "job": job_id,
                                 "state": JOBS.get(job_id, {}).get("state"),
                                 "error": JOBS.get(job_id, {}).get("error")})
    state["queued"] = 0


def scheduler_loop():
    interval_hours = max(1, int(os.getenv("COLLECT_INTERVAL_HOURS", "3")))
    while True:
        now = datetime.now()
        target = now.replace(minute=0, second=0, microsecond=0)
        # next slot: every interval_hours from midnight
        hours_ahead = interval_hours - (target.hour % interval_hours)
        target = target + timedelta(hours=hours_ahead)
        if target <= now:
            target += timedelta(hours=interval_hours)
        time.sleep(max(1, (target - now).total_seconds()))
        for uid in storage.list_user_ids():
            try:
                if os.getenv("AUTO_COLLECT", "1") == "0":
                    continue
                with config.use_workspace(uid):
                    hourly_tick(uid)
            except Exception as exc:
                SCHED["users"].setdefault(uid, {})["error"] = f"{type(exc).__name__}: {exc}"


def rebuild_workspace(uid):
    """Пересобрать panel.html и portraits_panel.html из уже собранных файлов."""
    if _active(uid):
        raise RuntimeError("Идёт сбор — пересборка панели недоступна")
    with config.use_workspace(uid):
        config.prepare_workspace(uid)
        if not list(config.DATA_DIR.glob("*.txt")):
            return {"skipped": True, "reason": "нет собранных чатов"}
        out = analysis.build_panel(config.DATA_DIR, config.TEMPLATE_FILE,
                                   config.PANEL_FILE, use_cached=True)
        portraits = build_portraits.build(use_panel=True)
        return {"chats": out["chats"], "profiles": portraits["profiles"]}


def rebuild_missing_panels():
    """После рестарта восстановить панели, если задание сборa пропало из памяти."""
    for uid in storage.list_user_ids():
        try:
            with config.use_workspace(uid):
                config.prepare_workspace(uid)
                has_data = bool(list(config.DATA_DIR.glob("*.txt")))
                need = (not config.PANEL_FILE.exists()
                        or not config.PORTRAITS_FILE.exists())
            if has_data and need:
                res = rebuild_workspace(uid)
                print(f"Панель восстановлена ({uid[:8]}): {res}", flush=True)
        except Exception as exc:
            print(f"Не удалось восстановить панель {uid[:8]}: "
                  f"{type(exc).__name__}: {exc}", flush=True)


STATIC = {
    "/design.css": (config.DESIGN_CSS, "text/css; charset=utf-8"),
    "/theme.js": (config.THEME_JS, "application/javascript; charset=utf-8"),
    "/logo.png": (config.LOGO_FILE, "image/png"),
    "/favicon.ico": (config.FAVICON_FILE, "image/x-icon"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "Synapse"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)

    # ------------------------------------------------------------- ответы

    def _send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or []):
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200, extra=None):
        self._send(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8", extra=extra)

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length) or b"{}")

    # ------------------------------------------------------------- авторизация

    def _cookie_token(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except Exception:
            return None
        morsel = jar.get(COOKIE)
        return morsel.value if morsel else None

    def _current_user(self):
        return storage.user_for_token(self._cookie_token())

    @staticmethod
    def _cookie_header(token=None, delete=False):
        secure = "; Secure" if os.getenv("COOKIE_SECURE", "0") == "1" else ""
        if delete:
            return ("Set-Cookie", f"{COOKIE}=; Path=/; HttpOnly; SameSite=Lax; "
                                  f"Max-Age=0{secure}")
        return ("Set-Cookie", f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; "
                              f"Max-Age={storage.SESSION_TTL}{secure}")

    def _require_api_user(self):
        user = self._current_user()
        if not user:
            self._json({"error": "Требуется вход", "login_url": "/login"}, 401)
        return user

    def _require_page_user(self):
        user = self._current_user()
        if not user:
            self._redirect("/login?next=" + quote(self.path))
        return user

    def _auth_register(self):
        if os.getenv("ALLOW_REGISTRATION", "1") != "1":
            self._json({"error": "Регистрация закрыта"}, 403)
            return
        try:
            data = self._read_json()
        except Exception as e:
            self._json({"error": str(e)}, 400)
            return
        if str(data.get("password") or "") != str(data.get("repeat") or ""):
            self._json({"error": "Пароли не совпадают"}, 400)
            return
        try:
            user = storage.create_user(data.get("login"), data.get("password"),
                                       data.get("email"))
        except ValueError as e:
            self._json({"error": str(e)}, 400)
            return
        config.prepare_workspace(user["id"])
        try:
            tg_auth.notify_owner_text(
                user["id"],
                f"Synapse: новая регистрация\n"
                f"Логин: {user['login']}\n"
                f"Email: {user.get('email') or '—'}\n"
                f"Время: {datetime.now().strftime('%d.%m.%Y %H:%M')}",
                "registration",
                {"login": user["login"], "email": user.get("email")})
        except Exception:
            pass
        token = storage.create_session(user["id"])
        self._json(storage.public_user(user), extra=[self._cookie_header(token)])

    def _auth_login(self):
        try:
            data = self._read_json()
        except Exception as e:
            self._json({"error": str(e)}, 400)
            return
        user = storage.authenticate(data.get("login"), data.get("password"))
        if not user:
            self._json({"error": "Неверный логин или пароль"}, 401)
            return
        config.prepare_workspace(user["id"])
        token = storage.create_session(user["id"])
        self._json(storage.public_user(user), extra=[self._cookie_header(token)])

    def _auth_logout(self):
        storage.delete_session(self._cookie_token())
        self._json({"ok": True}, extra=[self._cookie_header(delete=True)])

    def _auth_password(self, user):
        try:
            data = self._read_json()
        except Exception as e:
            self._json({"error": str(e)}, 400)
            return
        try:
            storage.change_password(user["id"], data.get("password"),
                                    self._cookie_token())
        except ValueError as e:
            self._json({"error": str(e)}, 400)
            return
        self._json({"ok": True})

    # ------------------------------------------------------------- GET

    def do_HEAD(self):
        """Health check Render использует HEAD — отвечаем как для GET, но без тела."""
        path = urlparse(self.path).path
        if path in ("/", "/index.html", "/product", "/product.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path

        # Публичные страницы и статические ресурсы
        if path in ("/", "/index.html", "/product", "/product.html"):
            self._send(200, config.PRODUCT_FILE.read_text(encoding="utf-8"))
            return
        if path in ("/login", "/register"):
            self._send(200, config.AUTH_FILE.read_text(encoding="utf-8"))
            return
        if path in STATIC:
            file, ctype = STATIC[path]
            if file.exists():
                self._send(200, file.read_bytes(), ctype)
            else:
                self._send(404, "Not found")
            return
        if path.startswith("/fonts/") and path.endswith(".woff2"):
            file = config.FONTS_DIR / Path(path).name
            if file.exists():
                self._send(200, file.read_bytes(), "font/woff2")
            else:
                self._send(404, "Not found")
            return
        if path == "/api/admin/download":
            admin_token = os.getenv("ADMIN_TOKEN", "")
            supplied = self.headers.get("X-Admin-Token", "")
            if not admin_token or not hmac.compare_digest(supplied, admin_token):
                self._json({"error": "forbidden"}, 403)
                return
            rel = (parse_qs(url.query).get("path") or [""])[0].strip("/")
            root = Path(os.getenv("SYNAPSE_DATA_DIR", str(config.BASE_DIR))).resolve()

            # Спец-режим: только собранные данные чатов (корпуса .txt + meta json).
            if rel == "__chat_data__":
                buf = io.BytesIO()
                n = 0
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for f in sorted(root.glob("workspaces/*/data/*.txt")):
                        if f.is_file():
                            zf.write(f, f.relative_to(root).as_posix())
                            n += 1
                    for f in sorted(root.glob("workspaces/*/telegram_meta_data/*.json")):
                        if f.is_file():
                            zf.write(f, f.relative_to(root).as_posix())
                            n += 1
                if n == 0:
                    self._json({"error": "данные чатов не найдены"}, 404)
                    return
                self._send(200, buf.getvalue(), "application/zip",
                           [("Content-Disposition", 'attachment; filename="chat_data.zip"')])
                return

            try:
                target = (root / rel).resolve()
                target.relative_to(root)
            except (ValueError, OSError):
                self._json({"error": "недопустимый путь"}, 403)
                return
            if not target.exists():
                self._json({"error": "не найдено"}, 404)
                return
            if target.is_dir():
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for f in sorted(target.rglob("*")):
                        if f.is_file():
                            zf.write(f, f.relative_to(target).as_posix())
                data = buf.getvalue()
                self._send(200, data, "application/zip",
                           [("Content-Disposition", 'attachment; filename="synapse_data.zip"')])
            else:
                self._send(200, target.read_bytes(), "application/octet-stream",
                           [("Content-Disposition",
                             f'attachment; filename="{target.name}"')])
            return
        if path in ("/api/admin/telegram", "/api/admin/qr"):
            if not _admin_ok(self):
                return
            uid = (parse_qs(url.query).get("user_id") or [""])[0]
            if not uid:
                self._json({"error": "нужен user_id"}, 400)
                return
            if path == "/api/admin/telegram":
                self._json(tg_auth.status(uid))
            else:
                action = (parse_qs(url.query).get("action") or ["status"])[0]
                if action == "start":
                    self._json(tg_auth.start_qr(uid))
                elif action == "png":
                    if not tg_auth.is_authorized(uid):
                        tg_auth.start_qr(uid)
                        time.sleep(1.5)
                    png = tg_auth.qr_png(uid)
                    if not png:
                        self._json({"error": "QR недоступен"}, 404)
                        return
                    self._send(200, png, "image/png")
                else:
                    self._json(tg_auth.status(uid))
            return
        if path == "/api/admin/users":
            admin_token = os.getenv("ADMIN_TOKEN", "")
            supplied = self.headers.get("X-Admin-Token", "")
            if not admin_token or not hmac.compare_digest(supplied, admin_token):
                self._json({"error": "forbidden"}, 403)
                return
            out = []
            for uid in storage.list_user_ids():
                user = storage.get_user_by_id(uid)
                with config.use_workspace(uid):
                    config.prepare_workspace(uid)
                    files = list(config.DATA_DIR.glob("*.txt"))
                out.append({"id": uid, "login": user["login"] if user else "?",
                            "chats": len(files),
                            "panel": config.workspace_dir(uid, ).joinpath("panel.html").exists()})
            self._json({"users": out})
            return
        if path == "/api/admin/status":
            if not _admin_ok(self):
                return
            job_id = (parse_qs(url.query).get("id") or [""])[0]
            job = JOBS.get(job_id)
            if not job:
                self._json({"error": "job not found"}, 404)
            else:
                self._json(job)
            return
        if path == "/api/auth/me":
            user = self._current_user()
            if user:
                self._json(storage.public_user(user))
            else:
                self._json({"error": "Не авторизован"}, 401)
            return

        # Всё остальное — только после входа
        user = self._current_user()
        if not user:
            if path.startswith("/api/"):
                self._json({"error": "Требуется вход", "login_url": "/login"}, 401)
            else:
                self._redirect("/login?next=" + quote(self.path))
            return

        uid = user["id"]
        with config.use_workspace(uid):
            config.prepare_workspace(uid)
            if path in ("/app", "/app.html"):
                self._send(200, config.APP_FILE.read_text(encoding="utf-8"))
            elif path == "/cabinet":
                self._send(200, config.CABINET_FILE.read_text(encoding="utf-8"))
            elif path in ("/panel", "/panel.html"):
                if not config.PANEL_FILE.exists():
                    self._redirect("/app")
                else:
                    self._send(200, config.PANEL_FILE.read_text(encoding="utf-8"))
            elif path in ("/portraits", "/portraits.html"):
                if not config.PORTRAITS_FILE.exists():
                    self._redirect("/panel")
                else:
                    self._send(200, config.PORTRAITS_FILE.read_text(encoding="utf-8"))
            elif path == "/api/chats":
                self._json({"chats": chats_index()})
            elif path == "/api/political-profiles":
                self._json(political_payload())
            elif path == "/api/scheduler":
                empty = {"last": None, "queue": [], "updated": [], "skipped": [],
                         "queued": 0, "error": None}
                self._json(SCHED["users"].get(uid, empty))
            elif path == "/api/cabinet/stats":
                self._json(storage.stats(uid))
            elif path == "/api/telegram/status":
                self._json(tg_auth.status(uid))
            elif path == "/api/telegram/qr.png":
                png = tg_auth.qr_png(uid)
                if png:
                    self._send(200, png, "image/png")
                else:
                    self._send(404, "Not found")
            elif path == "/api/status":
                job_id = (parse_qs(url.query).get("id") or [""])[0]
                job = JOBS.get(job_id)
                if not job or job.get("user_id") != uid:
                    self._json({"error": "job not found"}, 404)
                else:
                    self._json(job)
            else:
                self._send(404, "Not found")

    # ------------------------------------------------------------- POST

    def do_POST(self):
        path = urlparse(self.path).path

        if path == "/api/auth/register":
            self._auth_register()
            return
        if path == "/api/auth/login":
            self._auth_login()
            return
        if path == "/api/auth/logout":
            self._auth_logout()
            return

        if path == "/api/rebuild":
            admin_token = os.getenv("ADMIN_TOKEN", "")
            supplied = self.headers.get("X-Admin-Token", "")
            if admin_token and hmac.compare_digest(supplied, admin_token):
                try:
                    payload = self._read_json()
                except Exception as e:
                    self._json({"error": str(e)}, 400)
                    return
                uid = payload.get("user_id")
                if not uid:
                    self._json({"error": "нужен user_id"}, 400)
                    return
                try:
                    self._json(rebuild_workspace(uid))
                except Exception as e:
                    self._json({"error": f"{type(e).__name__}: {e}"}, 500)
                return

        if path == "/api/admin/telegram/password":
            if not _admin_ok(self):
                return
            try:
                payload = self._read_json()
            except Exception as exc:
                self._json({"error": str(exc)}, 400)
                return
            uid = payload.get("user_id")
            password = payload.get("password")
            if not uid or password is None:
                self._json({"error": "нужны user_id и password"}, 400)
                return
            ok = tg_auth.submit_password(uid, str(password))
            self._json({"ok": ok, "state": tg_auth.status(uid)})
            return

        if path in ("/api/admin/collect", "/api/admin/collect/batch"):
            if not _admin_ok(self):
                return
            try:
                payload = self._read_json()
            except Exception as exc:
                self._json({"error": str(exc)}, 400)
                return
            uid = payload.get("user_id")
            if not uid:
                self._json({"error": "нужен user_id"}, 400)
                return
            mode = payload.get("mode") or "initial"
            if path.endswith("/batch"):
                chats = payload.get("chats") or []
            else:
                chats = [telegram_collect.normalize_chat(payload.get("chat", ""))]
            chats = [telegram_collect.normalize_chat(str(c)) for c in chats]
            if not chats:
                self._json({"error": "нет чатов"}, 400)
                return
            if _active(uid):
                self._json({"error": "Уже идёт сбор другого чата"}, 409)
                return
            if len(chats) > 1:
                job_id = start_batch_job(chats, mode, user_id=uid)
            else:
                job_id = start_job(chats[0], mode, user_id=uid)
            _set_active(uid, job_id)
            self._json({"id": job_id, "chats": chats, "mode": mode})
            return
        user = self._require_api_user()
        if not user:
            return
        if path == "/api/auth/password":
            self._auth_password(user)
            return

        uid = user["id"]
        if path == "/api/rebuild":
            try:
                self._json(rebuild_workspace(uid))
            except RuntimeError as e:
                self._json({"error": str(e)}, 409)
            except Exception as e:
                self._json({"error": f"{type(e).__name__}: {e}"}, 500)
            return
        if path == "/api/telegram/qr":
            self._json(tg_auth.start_qr(uid))
            return
        if path == "/api/telegram/logout":
            tg_auth.logout(uid)
            self._json({"ok": True})
            return
        if path == "/api/telegram/password":
            try:
                payload = self._read_json()
            except Exception as e:
                self._json({"error": str(e)}, 400)
                return
            if tg_auth.submit_password(uid, payload.get("password")):
                self._json({"ok": True})
            else:
                self._json({"error": "Нет ожидаемого запроса пароля"}, 400)
            return

        with config.use_workspace(uid):
            config.prepare_workspace(uid)
            valid = ("/api/collect", "/api/repeat", "/api/meta/refresh")
            if path not in valid:
                self._json({"error": "not found"}, 404)
                return
            try:
                payload = self._read_json()
            except Exception as e:
                self._json({"error": str(e)}, 400)
                return

            try:
                if path == "/api/meta/refresh":
                    names = payload.get("names") or [c["name"] for c in chats_index()
                                                     if c["tracked"]]
                    names = [telegram_collect.safe_name(str(x)) for x in names]
                    mode = "meta"
                elif path == "/api/collect":
                    chat = telegram_collect.normalize_chat(payload.get("chat", ""))
                    names = [chat]
                    mode = "initial"
                else:
                    chat, _safe = chat_from_name(payload.get("name") or payload.get("chat") or "")
                    if not chat:
                        self._json({"error": "Чат не найден"}, 404)
                        return
                    names = [chat]
                    mode = "repeat"
            except Exception as e:
                self._json({"error": str(e)}, 400)
                return

            if _active(uid):
                self._json({"error": "Уже идёт сбор другого чата"}, 409)
                return
            if mode == "meta":
                job_id = start_meta_job(names, mode, user_id=uid)
            else:
                job_id = start_job(names[0], mode, user_id=uid)
            _set_active(uid, job_id)
            self._json({"id": job_id, "chat": names[0] if names else None, "mode": mode})


def main():
    ap = argparse.ArgumentParser(description="Synapse — веб-панель анализа чата")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--port", type=int, default=config.PORT)
    args = ap.parse_args()

    storage.init_db()
    port = args.port
    for attempt in range(10):
        try:
            server = ThreadingHTTPServer((config.HOST, port), Handler)
            break
        except OSError:
            port += 1
    else:
        print("Не удалось занять порт")
        return 1

    if config.HOURLY_UPDATE:
        threading.Thread(target=scheduler_loop, daemon=True).start()

    url = f"http://{config.HOST}:{port}/"
    print(f"Synapse: {url}")
    print(f"Регистрация: {url}register")
    print(f"Личный кабинет: {url}cabinet")
    print("QR-вход в Telegram: личный кабинет → карточка «Telegram»")
    print(f"Приложение: {url}app")
    print("Ctrl+C — остановить сервер")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
