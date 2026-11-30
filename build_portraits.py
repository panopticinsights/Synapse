# -*- coding: utf-8 -*-
"""Сборка статической страницы «Портреты» из кэша анализа (только чтение data/).

Запуск: SYNAPSE_READONLY=1 python3 build_portraits.py
Результат: portraits_panel.html. Папки data/, people Synapse/, osint_output/
не изменяются.
"""
import html
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

os.environ.setdefault("SYNAPSE_READONLY", "1")
import analysis  # noqa: E402
import clusters  # noqa: E402
import config  # noqa: E402
import psych  # noqa: E402

BIG = {"O": "Откр.", "C": "Доброс.", "E": "Экстр.",
       "A": "Доброж.", "N": "Нейр."}
HEX = {"H": "Честн.", "E": "Эмоц.", "X": "Экстр.",
       "A": "Доброж.", "C": "Доброс.", "O": "Откр."}
PVQ = {"власть": "Власть", "достижение": "Достижение", "гедонизм": "Гедонизм",
       "стимуляция": "Стимуляция", "самостоятельность": "Самостоятельность",
       "универсализм": "Универсализм", "доброжелательность": "Доброжелательность",
       "традиция": "Традиция", "конформизм": "Конформизм", "безопасность": "Безопасность"}
D3 = {"нарциссизм": "Нарциссизм", "макиавеллизм": "Макиавеллизм",
      "психопатия": "Психопатия"}

HEAD = """<!doctype html>
<html lang="ru" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
 <link rel="icon" type="image/x-icon" href="/favicon.ico">
<title>Портреты — Synapse</title>
<script src="theme.js"></script>
<style>
:root{--bg:#0e1116;--panel:#161b22;--panel2:#1d232c;--line:#2a3140;--fg:#e8ebf0;--mut:#96a0b0;--acc:#7aa2ff;--ok:#4ade80;--warn:#f0b429}
html[data-theme="light"]{--bg:#f7f8fa;--panel:#fff;--panel2:#eef1f6;--line:#dde2ea;--fg:#161a22;--mut:#5b6472;--acc:#2f5bd7;--ok:#15803d;--warn:#946200}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}
.wrap{max-width:1200px;margin:0 auto;padding:0 20px}
h1{font-size:30px;line-height:1.2;margin:0 0 6px;letter-spacing:-.02em}
h2{font-size:19px;margin:0 0 10px}
h3{font-size:17px;margin:0}
.sub{color:var(--mut);margin:0 0 16px}
.callout{border-left:3px solid var(--acc);background:var(--panel);padding:12px 14px;border-radius:0 10px 10px 0;margin:0 0 16px}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:12px}
@media(max-width:900px){.cards{grid-template-columns:1fr}}
.pcard{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px}
.pcard header{display:flex;justify-content:space-between;gap:10px;align-items:flex-start;flex-wrap:wrap}
.pcard h3{font-size:17px;margin:0 0 4px}
.traits{display:flex;gap:18px;flex-wrap:wrap;font-size:12.5px;margin:2px 0 10px}
.traits b{font-weight:650}
.radar{display:grid;grid-template-columns:1fr 1fr;gap:10px;font-size:15px}
@media(max-width:820px){.radar{grid-template-columns:1fr}}
.radar-cap{font-size:.5em;color:var(--mut);text-align:center;text-transform:uppercase;
  letter-spacing:.06em;margin:2px 0 4px}
.radar-svg{display:block;margin:4px auto;max-width:190px}
.axis{fill:var(--mut);font-size:11px}
.nodata{color:var(--mut);font-size:11px}
.b5{display:grid;gap:3px;margin:10px 0}
.b5 .row{display:flex;align-items:center;gap:8px;font-size:12.5px}
.b5 .muted{color:var(--mut);width:52px}
.b5 .track{flex:1;height:7px;background:var(--panel2);border-radius:6px;overflow:hidden}
.b5 .fill{display:block;height:7px;background:var(--acc);border-radius:6px}
.b5 .ci{color:var(--mut);font-size:11px;white-space:nowrap;width:56px;text-align:right}
.stats{display:grid;gap:10px;margin:12px 0}
.stat{display:flex;justify-content:space-between;gap:8px;font-size:12.5px}
.stat-l{color:var(--mut);white-space:nowrap}
.stat-v{font-weight:650}
.spark24{height:18px;margin:4px 0 0}
.spark24 rect{fill:var(--acc)}
.archetype,.score-box{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:10px 0;font-size:12.5px;line-height:1.5}
.arch-names{color:var(--mut);font-size:11.5px;margin-top:2px}
.arch-sub{margin:5px 0}
.arch-sub b{color:var(--mut);font-weight:600}
.bel{background:var(--panel2);border-radius:10px;padding:10px 12px;margin:8px 0 10px;font-size:13px;line-height:1.5}
.bel b{display:block;font-size:12.5px;color:var(--mut);margin-bottom:4px}
.bel-t{font-size:12.5px}
.plink{color:var(--acc);text-decoration:none;border-bottom:1px dashed rgba(122,162,255,.45)}
.plink:hover{color:#fff;border-color:#fff}
.chat-link{color:var(--acc);font-weight:600}
.hours{display:flex;gap:10px;align-items:center;margin:10px 0;font-size:12.5px}
.sparkwrap{flex:1;display:flex;align-items:flex-end;gap:1px;height:20px}
.sparkwrap svg{flex:1;height:20px}
.sparkwrap rect{fill:var(--acc)}
.badge,.ptier{display:inline-block;font-size:11px;padding:2px 7px;border-radius:6px;background:rgba(122,162,255,.12);color:var(--acc);border:1px solid rgba(122,162,255,.25)}
.ptier.t2{background:rgba(240,180,41,.12);color:var(--warn);border-color:rgba(240,180,41,.3)}
.ptier.t3{background:rgba(74,222,128,.12);color:var(--ok);border-color:rgba(74,222,128,.3)}
.badge.cl{border-color:rgba(122,162,255,.32)}
.axis-list{display:flex;flex-wrap:wrap;gap:4px 10px;margin:4px 0;font-size:12px;color:var(--mut)}
input[type=search]{background:var(--panel);border:1px solid var(--line);color:var(--fg);border-radius:9px;padding:8px 12px;font:inherit;min-width:230px}
input[type=search]:focus{outline:2px solid rgba(122,162,255,.35);outline-offset:1px}
.clusters{display:grid;grid-template-columns:1fr;margin-top:12px}
.cl-item{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:11px 13px;margin-bottom:8px}
.cl-item b{display:block;font-size:13.5px;margin-bottom:3px}
.cl-item span{display:block;color:var(--mut);font-size:12.5px;line-height:1.45}
.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 12px}
.clpick{font-size:13px;align-self:center;margin-right:8px}
.clfilters{display:flex;flex-wrap:wrap;gap:3px 9px;align-items:center}
.clcheck{margin:0 4px 0 0;vertical-align:middle}
.clcheck-lbl{font-size:13px;align-self:center;margin-right:8px;user-select:none}
.stats-table{margin:10px 0;border-collapse:collapse;font-size:12.5px;width:100%}
.stats-table td{padding:4px 8px;border-bottom:1px solid var(--line);text-align:left}
.stats-table td:first-child{color:var(--mut);padding-right:0;white-space:nowrap}
.sec-title{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--mut);margin:12px 0 6px;font-weight:600}
.score-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
@media(max-width:820px){.score-grid{grid-template-columns:1fr}}
.score-box{margin:0}
.score-box h4{font-size:12.5px;margin:0 0 6px;color:var(--mut);font-weight:600}
.score-row{display:grid;grid-template-columns:104px 1fr 34px 62px;gap:7px;align-items:center;font-size:12px;margin:4px 0}
.score-row .ci{color:var(--mut);font-size:11px;white-space:nowrap}
.score-row .nodata{grid-column:3/5;color:var(--mut);font-size:11px;white-space:nowrap;text-align:right}
.kv{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin:8px 0}
.kv div{background:var(--panel2);border-radius:8px;padding:6px 8px;font-size:12.5px}
.kv b{font-weight:650}
.chips{display:flex;flex-wrap:wrap;gap:5px;margin:6px 0}
.chips .badge{margin:0}
.note{color:var(--mut);font-size:12px;line-height:1.5}
.limits{color:var(--mut);font-size:12px;line-height:1.5}
.contr{color:var(--warn);font-size:12.5px}
.arc{font-size:13px;margin:6px 0}
html.embedded,html.embedded body{background:transparent}
footer{border-top:1px solid var(--line);color:var(--mut);font-size:12.5px;padding-top:14px;margin-top:10px}
details summary{cursor:pointer;font-size:12.5px;color:var(--mut)}
.tg-public{font-size:12.5px;color:var(--mut);margin:3px 0 6px;line-height:1.5}
.tg-public a{color:var(--acc);text-decoration:none;border-bottom:1px dashed rgba(122,162,255,.45)}
.detail-btn{margin:0 0 6px;font-size:12.5px;padding:6px 11px;cursor:pointer}
.profile-modal{width:min(940px,calc(100vw - 28px));max-height:88vh;padding:0;border:1px solid var(--line);
border-radius:14px;background:var(--panel);color:var(--fg);box-shadow:0 24px 70px rgba(0,0,0,.45)}
.profile-modal::backdrop{background:rgba(6,9,14,.72)}
.profile-modal .modal-head{position:sticky;top:0;z-index:2;display:flex;justify-content:space-between;
align-items:center;gap:12px;padding:12px 16px;border-bottom:1px solid var(--line);background:var(--panel)}
.profile-modal .modal-body{padding:14px 16px 22px;overflow:auto}
.profile-modal .modal-close{border:1px solid var(--line);background:var(--panel2);color:var(--fg);
border-radius:8px;width:30px;height:30px;font-size:18px;line-height:1;cursor:pointer}
</style>
<link rel="stylesheet" href="design.css">
</head>
<body>
<div class="bg-glow" aria-hidden="true"><i></i><i></i><i></i></div>
<header class="top wrap">
  <div class="sitebar">
    <a class="brand" href="/" aria-label="Synapse — на главную">
      <img class="brand-logo" src="logo.png" alt="" aria-hidden="true">
      <span class="brand-name">Synapse</span>
    </a>
    <nav class="head-menu">
      <a href="/">Главная</a>
      <a href="/app">Приложение</a>
      <a href="/portraits" aria-current="page">Портреты</a>
    </nav>
    <button class="theme-btn" id="themeBtn" type="button" aria-label="Переключить тему"></button>
  </div>
</header>
<main class="wrap">
  <div class="callout warn"><b>Это не диагноз и не тест.</b> Все шкалы — эвристические
    прокси по тексту: BIG5/HEXACO, Dark Triad, Schwartz, СМИЛ-подобная реконструкция
    и 16PF не являются валидированными опросниками. Профиль не выводится, пока не
    набрано 5 000 слов и доля длинных сообщений не достигнет 20%. Авторы ниже порога
    скрыты полностью.</div>
  <div style="background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:14px">
    <h2>Кластеры по шести дихотомиям</h2>
    <p class="note">Оси: радикальность, конформность, агрессия, догматизм, поляризация и влияние.
      Профиль есть от 5 000 слов, но кластер назначается только от 10 000 слов;
      15–20 000 рекомендуется для влияния и поляризации, 25 000+ даёт устойчивую динамику.
      Это эвристика по тексту и метаданным, не тест и не диагноз.</p>
    <div class="clusters" id="clusterLegend">__CLUSTER_LEGEND__</div>
  </div>
  <div class="toolbar">
    <span class="clpick">Кластеры:</span>
    <div class="clfilters" id="clusterFilters">__CLUSTER_FILTERS__</div>
    <input type="search" id="q" placeholder="Найти человека…" aria-label="Поиск по карточкам">
  </div>
  <p class="note" id="cnt"></p>
  <div class="cards" id="cards">
"""


def esc(v):
    return html.escape(str(v if v is not None else ""), quote=True)


def fmt(v):
    try:
        return f"{int(v):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "—"


def num(v):
    try:
        return f"{float(v):g}".replace(".", ",")
    except (TypeError, ValueError):
        return "—"


def pct(v):
    try:
        return f"{float(v):g}".replace(".", ",") + "%"
    except (TypeError, ValueError):
        return "—"


CL_COLORS = {
    1: "4ade80", 2: "f87171", 3: "f0b429", 4: "a78bfa",
    5: "f472b6", 6: "fb923c", 7: "84cc16", 8: "ef4444",
    9: "38bdf8", 10: "94a3b8", 11: "2dd4bf", 12: "818cf8",
    13: "e879f9", 14: "a1aabe",
}
AXIS_LABELS = {a["k"]: a["name"] for a in clusters.AXES}


def badge_style(cid):
    color = CL_COLORS.get(int(cid or 0), CL_COLORS[14])
    return (f"background:rgba({int(color[0:2], 16)},{int(color[2:4], 16)},"
            f"{int(color[4:6], 16)},.12);color:#{color};"
            f"border-color:rgba({int(color[0:2], 16)},{int(color[2:4], 16)},"
            f"{int(color[4:6], 16)},.32)")


def cluster_legend():
    items = []
    for t in clusters.CLUSTER_TYPES:
        g = clusters.GUIDE[clusters.GUIDE_BY_TYPE.get(t["id"], 2)]
        traits = "".join(f"<li>{esc(x)}</li>" for x in (g.get("traits") or [])[:4])
        do = "".join(f"<li>{esc(x)}</li>" for x in (g.get("do") or [])[:2])
        dont = "".join(f"<li>{esc(x)}</li>" for x in (g.get("dont") or [])[:2])
        items.append(
            f'<div class="cl-item"><b><span class="badge cl" style="{badge_style(t["id"])}">'
            f'{esc(t["code"])}</span> {esc(t["name"])}</b>'
            f'<span>{esc(t["short"])}</span>'
            f'<div class="note" style="margin-top:6px"><b>Архетип CLUSTER_GUIDE:</b> {esc(g["name"])}</div>'
            f'<div class="note" style="margin-top:4px">{esc(g.get("desc",""))}</div>'
            + (f'<div class="note" style="margin-top:4px"><b>Черты:</b><ul class="clean" style="margin:2px 0 0">{traits}</ul></div>' if traits else '')
            + (f'<div class="note" style="margin-top:4px"><b>Что делать:</b><ul class="clean" style="margin:2px 0 0">{do}</ul></div>' if do else '')
            + (f'<div class="note" style="margin-top:4px"><b>Чего избегать:</b><ul class="clean" style="margin:2px 0 0">{dont}</ul></div>' if dont else '')
            + (f'<div class="note" style="margin-top:4px"><b>Тон:</b> {esc(g.get("tone",""))}</div>' if g.get("tone") else '')
            + '</div>')
    return "".join(items)


def cluster_filters():
    items = [('<input type="checkbox" id="f_clear" class="clclear">'
              '<label class="clcheck-lbl" for="f_clear">Очистить</label>'),
             ('<input type="checkbox" id="f_none" class="clcheck" data-cluster="" checked>'
              '<label class="clcheck-lbl" for="f_none">Без кластера</label>')]
    for t in clusters.CLUSTER_TYPES:
        cid = t["id"]
        items.append(
            f'<input type="checkbox" id="f_c{cid}" class="clcheck" '
            f'data-cluster="{cid}" checked>'
            f'<label class="clcheck-lbl" for="f_c{cid}">{esc(t["code"])}</label>')
    return "".join(items)


def cluster_axes_line(cl):
    axes = cl.get("axes") or {}
    parts = []
    for key, label in AXIS_LABELS.items():
        if key not in axes:
            continue
        try:
            val = f"{float(axes[key]):+.2f}".replace(".", ",") + "σ"
        except (TypeError, ValueError):
            val = "—"
        parts.append(f"{esc(label)} {val}")
    return " · ".join(parts)


NO_DATA = "недостаточно данных"
NO_INFO = "данные собираются"


def is_zero(v):
    if v is None or v == "":
        return True
    try:
        return float(v) == 0
    except (TypeError, ValueError):
        return False


def all_zero(obj):
    vals = [v for v in (obj or {}).values() if v is not None and v != ""]
    return not vals or all(is_zero(v) for v in vals)


def zero_note():
    return f'<div class="note">{NO_INFO}</div>'


def permille(v):
    return NO_DATA if is_zero(v) else f"{num(v)} ‰"


def marker_text(v):
    return NO_DATA if is_zero(v) else num(v)


def row(label, value):
    return f'<div class="stat"><span class="stat-l">{esc(label)}</span>' \
           f'<span class="stat-v">{esc(value)}</span></div>'


def bars(obj, ci=None, names=None):
    if all_zero(obj):
        return zero_note()
    out = ['<div class="b5">']
    for k, v in (obj or {}).items():
        c = (ci or {}).get(k) or []
        ci_txt = f"ДИ {c[0]}–{c[1]}" if len(c) == 2 else ""
        val = f'<span class="num">{num(v)}</span><span class="ci">{esc(ci_txt)}</span>'
        out.append(
            f'<div class="row"><span class="muted">{esc((names or {}).get(k, k))}</span>'
            f'<span class="track"><span class="fill" style="width:{max(0,min(100,float(v or 0)))}%"></span></span>'
            f'{val}</div>')
    out.append('</div>')
    return "".join(out)


def box(title, obj, note="", only_present=True):
    if not obj:
        return ""
    if only_present:
        obj = {k: v for k, v in obj.items() if not is_zero(v)}
        if not obj:
            return ""
    parts = [f'<div class="score-box"><h4>{esc(title)}</h4>']
    if all_zero(obj):
        parts.append(zero_note())
    else:
        for k, v in obj.items():
            val = (f'<span class="nodata">{NO_DATA}</span>' if is_zero(v)
                   else f'<span class="num">{num(v)}</span><span class="ci">‰</span>')
            parts.append(
                f'<div class="score-row"><span>{esc(k)}</span><span class="track">'
                f'<span class="fill" style="width:{max(0,min(100,float(v or 0)))}%"></span></span>'
                f'{val}</div>')
    if note:
        parts.append(f'<div class="note">{esc(note)}</div>')
    parts.append('</div>')
    return "".join(parts)


def tg_block(t):
    t = t or {}
    keys = ("reactions", "media", "voice_minutes", "geo_count", "contacts_shared",
            "edited", "replies", "forwarded", "status", "last_seen", "stories_visible")
    if not any(k in t for k in keys):
        return ""
    parts = ['<div class="sec-title">Telegram-метаданные</div><div class="kv">']
    rx = list(t.get("reactions") or [])[:5]
    if rx:
        parts.append('<div>Эмодзи-реакции: <b>' +
                     ", ".join(f"{esc(k)} · {v}" for k, v in rx) + '</b></div>')
    media = [(k, v) for k, v in (t.get("media") or {}).items() if v]
    if media:
        parts.append('<div>Медиа: <b>' +
                     ", ".join(f"{esc(k)} {v}" for k, v in media) + '</b></div>')
    for label, key in (("Голосовые, мин", "voice_minutes"),
                       ("Геолокация", "geo_count"),
                       ("Отправленные контакты", "contacts_shared"),
                       ("Редактирования", "edited"), ("Ответы", "replies"),
                       ("Пересылки", "forwarded"),
                       ("Видимые истории", "stories_visible")):
        if t.get(key):
            parts.append(f'<div>{label}: <b>{esc(num(t[key]))}</b></div>')
    if t.get("status"):
        parts.append(f'<div>Статус: <b>{esc(t["status"])}</b></div>')
    if t.get("last_seen"):
        parts.append(f'<div>Последний вход: <b>{esc(t["last_seen"])}</b></div>')
    if t.get("contact"):
        parts.append('<div>Контакт в моей записной книге: <b>да</b></div>')
    if t.get("mutual_contact"):
        parts.append('<div>Взаимный контакт: <b>да</b></div>')
    if len(parts) == 1:
        return ""
    parts.append('</div><div class="note">MTProto: только видимые сообщения и '
                 'доступные статусы. Устройства и удалённые сообщения для других '
                 'пользователей недоступны.</div>')
    return "".join(parts)


def spark(hours):
    if not hours:
        return ""
    mx = max(hours) or 1
    rects = "".join(
        f'<rect x="{i*8}" y="{18-16*v/mx:.1f}" width="6" height="{16*v/mx:.1f}"/>'
        for i, v in enumerate(hours))
    return f'<svg class="spark24" viewBox="0 0 192 18" aria-label="Активность по часам">{rects}</svg>'


def tg_username(p):
    raw = str(((p.get("tg") or {}).get("username") or p.get("un") or "")).lstrip("@").strip()
    return raw if re.fullmatch(r"[A-Za-z0-9_]{5,32}", raw) else ""


def link(p):
    name = esc(p.get("n") or "аноним")
    un = tg_username(p)
    if un:
        return (f'<a class="plink" href="https://t.me/{esc(un)}" target="_blank" '
                f'rel="noopener" title="@{esc(un)}">{name}</a>')
    uid = str(p.get("id") or "")
    if uid:
        return f'<a class="plink" href="tg://user?id={esc(uid)}" title="ID {esc(uid)}">{name}</a>'
    return name


def tg_public_line(p):
    t = p.get("tg") or {}
    bits = []
    un = tg_username(p)
    if un:
        bits.append(f'Telegram: <a href="https://t.me/{esc(un)}" target="_blank" '
                    f'rel="noopener">@{esc(un)}</a>')
    if t.get("about"):
        bits.append('Bio: ' + esc(t["about"]))
    if t.get("phone"):
        phone = str(t["phone"])
        digits = re.sub(r"[^\d+]", "", phone)
        tel = digits if digits.startswith("+") else ("+" + digits if digits else "")
        bits.append('Телефон: ' + (f'<a href="tel:{esc(tel)}">{esc(phone)}</a>'
                                   if tel else esc(phone)))
    return '<div class="tg-public">' + ' · '.join(bits) + '</div>' if bits else ""


def radar(vals, order="OCEAN"):
    import math
    if all_zero(vals):
        return zero_note()
    cx, cy, r = 95, 95, 62
    pts = []
    for i, key in enumerate(order):
        a = -math.pi / 2 + 2 * math.pi * i / len(order)
        v = max(0, min(100, float(vals.get(key, 0) or 0))) / 100
        pts.append(f"{cx+r*v*math.cos(a):.1f},{cy+r*v*math.sin(a):.1f}")
    grid = []
    for f in (0.25, 0.5, 0.75, 1.0):
        gp = []
        for i in range(len(order)):
            a = -math.pi / 2 + 2 * math.pi * i / len(order)
            gp.append(f"{cx+r*f*math.cos(a):.1f},{cy+r*f*math.sin(a):.1f}")
        grid.append(f'<polygon points="{" ".join(gp)}" fill="none" stroke="var(--line)"/>')
    for i in range(len(order)):
        a = -math.pi / 2 + 2 * math.pi * i / len(order)
        grid.append(f'<line x1="{cx}" y1="{cy}" x2="{cx+r*math.cos(a):.1f}" '
                    f'y2="{cy+r*math.sin(a):.1f}" stroke="var(--line)"/>')
    labels = []
    for i, key in enumerate(order):
        a = -math.pi / 2 + 2 * math.pi * i / len(order)
        labels.append(f'<text class="axis" x="{cx+(r+22)*math.cos(a):.1f}" '
                      f'y="{cy+(r+22)*math.sin(a):.1f}" text-anchor="middle">{esc(key)}</text>')
    return (f'<svg class="radar-svg" viewBox="0 0 190 190" role="img" '
            f'aria-label="Профиль {" ".join(order)}">'
            + "".join(grid)
            + f'<polygon points="{" ".join(pts)}" fill="rgba(122,162,255,.16)" '
              f'stroke="var(--acc)" stroke-width="1.8"/>'
            + "".join(labels) + '</svg>')


def card(item):
    p = item["primary"]
    tier = int(p.get("tier") or 0)
    st = p.get("style") or {}
    sy = p.get("stylometry") or {}
    se = p.get("sentiment") or {}
    cl = p.get("cluster") or {}
    cls = f' data-cluster="{cl.get("id", "")}"' if cl else ""
    tier_cls = "t3" if tier >= 3 else "t2" if tier >= 2 else ""
    parts = [f'<article class="pcard"{cls}>', "<header><div>", f"<h3>{link(p)}</h3>"]
    parts.append('<div class="traits">')
    parts.append(f'<span><b>Уверенность:</b> {esc(p.get("confidence") or "—")}</span>')
    if p.get("ar"):
        parts.append(f'<span><b>Стиль:</b> {esc(p["ar"])}</span>')
    parts.append("</div></div><div>")
    parts.append(f'<span class="ptier {tier_cls}">{esc(p.get("tier_name") or "профиль")}</span> ')
    if cl:
        parts.append(f'<span class="badge cl" style="{badge_style(cl.get("id"))}">'
                     f'{esc(cl.get("code") or cl.get("id"))} · {esc(cl.get("name"))}</span>')
    parts.append("</div></header>")

    if p.get("pt"):
        parts.append(f'<div class="archetype"><b>Портрет</b><div>{esc(p["pt"])}</div></div>')

    parts.append(tg_public_line(p))
    did = 'pd-' + re.sub(r'[^A-Za-z0-9_-]', '_', str(item["uid"]))
    parts.append(f'<button class="btn detail-btn" type="button" data-detail="{did}" '
                 f'data-title="{esc(p.get("n") or "аноним")}">подробнее</button>')
    parts.append(f'<div class="pcard-detail" id="{did}" hidden>')

    parts.append('<div class="stats">')
    parts.append(row("Сообщений", fmt(item["messages"])))
    parts.append(row("Слов всего", fmt(item["words"])))
    parts.append(row("Слов после очистки", fmt(p.get("words_eff") or 0)))
    parts.append(row("Слов в корпусе черт", fmt(p.get("words_trait") or 0)))
    parts.append(row("Доля длинных", pct(100 * float(p.get("long_share") or 0))))
    parts.append(row("Дней", fmt(item["days"])))
    parts.append(row("Медиана символов", fmt(item["median"])))
    parts.append(row("Вопросы", pct(item["q"])))
    parts.append(row("Ночью", pct(item["ni"])))
    parts.append(row("Эмодзи", pct(item["em"])))
    parts.append("</div>")

    parts.append('<div class="kv">')
    parts.append(f'<div>Скорость: <b>{num(st.get("per_day") or 0)}</b> сообщ./день</div>')
    parts.append(f'<div>Короткие (&lt;10 слов): <b>{pct(st.get("short_share") or 0)}</b></div>')
    parts.append(f'<div>Токсичность: <b>{permille(st.get("toxicity"))}</b></div>')
    parts.append(f'<div>Языки: <b>{esc(", ".join(f"{k} {v}" for k, v in (p.get("langs") or {}).items()) or "—")}</b></div>')
    parts.append("</div>")
    emo_top = p.get("emoji_top") or []
    if emo_top:
        parts.append('<div class="chips">' + "".join(
            f'<span class="badge">{esc(e[0])} · {e[1]}</span>' for e in emo_top[:3]) + '</div>')
    parts.append(f'<div class="hours"><span class="stat-l">Часы (UTC):</span>'
                 f'<span class="stat-v">{esc(item["win"] or "—")}</span></div>')
    parts.append(spark(item["hours"]))
    parts.append(tg_block(item.get("tg")))

    parts.append('<div class="sec-title">BIG5 / OCEAN и HEXACO</div>')
    parts.append('<div class="radar">')
    parts.append('<div><div class="radar-cap">BIG5 / OCEAN</div>')
    parts.append(radar(p.get("b") or {}))
    parts.append(bars(p.get("b") or {}, p.get("b_ci") or {}, BIG))
    parts.append('</div><div><div class="radar-cap">HEXACO</div>')
    parts.append(radar(p.get("hex") or {}, "HEXACO"))
    parts.append(bars(p.get("hex") or {}, p.get("hex_ci") or {}, HEX))
    parts.append('</div></div>')
    parts.append('<div class="note">Баллы 0–100 относительные внутри чата; ДИ — приблизительный '
                 '95% интервал по числу лексических маркеров.</div>')

    if tier >= 2:
        mid = []
        mid.append(box("Dark Triad (SD3-лексика)",
                       {D3.get(k, k): v for k, v in (p.get("dark_triad") or {}).items()},
                       "Подобные опроснику индексы, не диагноз.", only_present=True))
        mid.append(box("Schwartz (PVQ-лексика)",
                       {PVQ.get(k, k): v for k, v in (p.get("schwartz") or {}).items()},
                       only_present=True))
        mbti = p.get("mbti") or {}
        if mbti:
            soc = mbti.get("socio") or ""
            mid.append(f'<div class="score-box"><h4>MBTI как коммуникативный стиль</h4>'
                       f'<div class="stat-v">{esc(mbti.get("type"))}'
                       f'{" · " + esc(soc) if soc else ""}</div></div>')
        mid.append(box("Привязанность", p.get("attachment"), only_present=True))
        mid.append(box("Эмпатия и регуляция", p.get("eq"), only_present=True))
        mid.append(box("Когнитивные искажения", p.get("biases"), only_present=True))
        mid = [x for x in mid if x]
        if mid:
            parts.append('<div class="sec-title">Средний уровень · 10 000+ слов</div><div class="score-grid">')
            parts.extend(mid)
            parts.append("</div>")

    if tier >= 3:
        parts.append('<div class="sec-title">Высокий уровень · 20 000+ слов</div><div class="score-grid">')
        parts.append(box("СМИЛ-подобная реконструкция по тексту", p.get("mmpi"),
                         "Не MMPI: нет пунктов, норм и валидизации."))
        parts.append(box("16PF — описательный прокси", p.get("pf16"),
                         "Не опросник, без лицензированных пунктов."))
        prag = p.get("pragmatics") or {}
        prag_rows = [(k, v) for k, v in prag.items() if not is_zero(v)]
        if prag_rows:
            inner = "".join(row(k, num(v)) for k, v in prag_rows)
            parts.append('<div class="score-box"><h4>Прагматика</h4>' + inner + '</div>')
        parts.append("</div>")

    parts.append('<div class="sec-title">Тематический профиль и эмоциональная дуга</div>')
    parts.append('<div class="chips">' + "".join(
        f'<span class="badge">{esc(t[0])} · {t[1]}%</span>' for t in (p.get("tp") or [])) + '</div>')
    parts.append('<div class="kv">')
    parts.append(f'<div>Форма дуги: <b>{esc(p.get("arc_shape") or "—")}</b></div>')
    parts.append(f'<div>Тон: <b>{num(se.get("score") or 0)}</b></div>')
    parts.append(f'<div>Позитив/негатив: <b>{se.get("pos", 0)}/{se.get("neg", 0)}</b></div>')
    parts.append(f'<div>Эмоции: <b>{esc(", ".join(f"{k} {v}" for k, v in (p.get("emotions") or {}).items()) or "—")}</b></div>')
    parts.append("</div>")
    arc = p.get("arc") or []
    if arc:
        parts.append('<div class="chips">' + "".join(
            f'<span class="badge">{num(v)}</span>' for v in arc[-12:]) + '</div>')

    parts.append('<div class="sec-title">Стилометрия и маркеры</div>')
    pm = [sy.get("sent_len"), sy.get("ttr"), sy.get("hedging"), sy.get("aggression"),
          p.get("sw"), p.get("ag"), p.get("ce"), p.get("ng"), p.get("hu")]
    if all(is_zero(v) for v in pm):
        parts.append(zero_note())
    else:
        parts.append('<div class="kv">')
        parts.append(f'<div>Длина предложения: <b>{marker_text(sy.get("sent_len"))}</b></div>')
        parts.append(f'<div>TTR: <b>{marker_text(sy.get("ttr"))}</b></div>')
        parts.append(f'<div>Хеджирование: <b>{permille(sy.get("hedging"))}</b></div>')
        parts.append(f'<div>Агрессия: <b>{permille(sy.get("aggression"))}</b></div>')
        parts.append('</div>')
        parts.append('<div class="note">Маркеры на 1000 слов: мат '
                     f'{marker_text(p.get("sw"))}, агрессия {marker_text(p.get("ag"))}, '
                     f'категоричность {marker_text(p.get("ce"))}, отрицания {marker_text(p.get("ng"))}, '
                     f'юмор {marker_text(p.get("hu"))}</div>')

    contradictions = p.get("contradictions") or []
    if contradictions:
        parts.append('<div class="sec-title">Противоречия</div><ul class="clean contr">' +
                     "".join(f'<li>{esc(x)}</li>' for x in contradictions) + '</ul>')

    parts.append('<div class="sec-title">Как начинать разговор</div>')
    how = p.get("how") or []
    parts.append('<p class="howtext">' +
                 (esc("; ".join(how)[:1].upper() + "; ".join(how)[1:] + ".") if how else "—") +
                 '</p>')
    if cl:
        axis_line = cluster_axes_line(cl)
        parts.append(
            f'<div class="bel"><b>Кластер {esc(cl.get("code") or cl.get("id"))} · '
            f'{esc(cl.get("name"))}</b>'
            f'<div class="bel-t">{esc(cl.get("brief"))}</div>'
            + (f'<div class="axis-list">{axis_line}</div>' if axis_line else '')
            + f'<div class="bel-t"><b>Рекомендация:</b> {esc(cl.get("rec") or "")}</div>'
            + f'<div class="note">Уверенность: {esc(cl.get("confidence") or "—")} · '
            f'{fmt(cl.get("words"))} слов · группа {fmt(cl.get("size"))} чел.</div>'
            + ((f'<div class="note">Причины: {esc("; ".join(cl.get("reasons") or []))}</div>')
               if cl.get("reasons") else '')
            + '</div>')

    parts.append('<details><summary>Ограничения и уверенность</summary>')
    parts.append(f'<div class="limits">Уверенность: <b>{esc(p.get("confidence") or "—")}</b>.</div>')
    parts.append('<ul class="limits">' + "".join(
        f'<li>{esc(x)}</li>' for x in (p.get("limitations") or [])) + '</ul>')
    parts.append('<div class="limits">Отброшено при очистке: ' +
                 esc(" ".join(f"{k} {v}" for k, v in (p.get("clean") or {}).items()) or "—") +
                 '</div></details>')

    parts.append('<div class="bel"><b>Чаты</b><div class="bel-t">' + "<br>".join(
        f'<a class="chat-link" href="panel.html?chat={esc(c["name"])}">{esc(c["title"])}</a>'
        for c in item["chats"]) + '</div></div>')
    parts.append('</div>')
    parts.append('</article>')
    return "".join(parts)


TAIL = """  </div>
  <footer>Портреты собраны из кэша папки data. Методы: лексические прокси BIG5/HEXACO,
    офлайн-словари LIWC/Empath, LDA, эвристический NER. Не публиковать без замены имён и ID.
  </footer>
</main>
<dialog class="profile-modal" id="profileModal" aria-label="Подробный профиль">
  <div class="modal-head"><b id="profileModalTitle">Профиль</b>
    <button class="modal-close" type="button" id="profileModalClose" aria-label="Закрыть">×</button>
  </div>
  <div class="modal-body" id="profileModalBody"></div>
</dialog>
<script>
(function(){
  const cards=[...document.querySelectorAll('#cards .pcard')];
  const cnt=document.getElementById('cnt');
  function apply(){
    const boxes=[...document.querySelectorAll('.clcheck:checked')].map(x=>x.dataset.cluster);
    const q=document.getElementById('q').value.trim().toLowerCase();
    let n=0;
    cards.forEach(c=>{
      const ok=boxes.includes(c.dataset.cluster||'') &&
        (!q || (c.textContent||'').toLowerCase().includes(q));
      c.style.display=ok?'':'none';
      if(ok) n++;
    });
    cnt.textContent=`Показано ${n} из ${cards.length} профилей (ниже порога скрыты полностью).`;
  }
  document.querySelectorAll('.clcheck,#q').forEach(x=>x.addEventListener('input',apply));
  const clearBox=document.getElementById('f_clear');
  if(clearBox) clearBox.addEventListener('change',()=>{
    document.querySelectorAll('.clcheck').forEach(x=>{x.checked=!clearBox.checked});
    apply();
  });
  apply();
  const modal=document.getElementById('profileModal');
  document.addEventListener('click', ev=>{
    const btn=ev.target.closest('.detail-btn');
    if(!btn || !modal) return;
    const src=document.getElementById(btn.dataset.detail);
    if(!src) return;
    document.getElementById('profileModalBody').innerHTML=src.innerHTML;
    document.getElementById('profileModalTitle').textContent=btn.dataset.title || 'Профиль';
    modal.showModal();
  });
  document.getElementById('profileModalClose').addEventListener('click',()=>modal.close());
  modal.addEventListener('click', ev=>{ if(ev.target===modal) modal.close(); });
})();
</script>
</body>
</html>
"""


def chats_from_panel():
    """Готовый payload panel.html — не пересчитывает analysis.py."""
    text = config.PANEL_FILE.read_text(encoding="utf-8")
    m = re.search(r"const D\s*=\s*(\{.*?\});\n", text, re.S)
    if not m:
        raise RuntimeError("не найден payload в panel.html")
    return json.loads(m.group(1))["chats"]


def collect(use_panel=False):
    by_uid = {}
    if use_panel:
        sources = [(c, c.get("name", ""), c.get("name", "")) for c in chats_from_panel()]
    else:
        sources = []
        for path in sorted(config.DATA_DIR.glob("*.txt")):
            chat = analysis.load_chat_cached(path)
            if not chat:
                continue
            meta = analysis.load_json(path.with_suffix(".meta.json"), {})
            sources.append((analysis.drop_extreme_profiles(analysis.drop_bot_accounts(chat)), path.stem,
                            meta.get("title") or path.stem))
    for chat, name, title in sources:
        for p in chat.get("people", []):
            if not p.get("pr"):
                continue
            uid = str(p["id"])
            item = by_uid.setdefault(uid, {
                "uid": uid, "primary": p, "messages": 0, "words": 0,
                "chats": [], "hours": [0] * 24,
                "_tg": {"reactions": Counter(), "media": Counter(),
                        "voice_minutes": 0, "geo_count": 0, "contacts_shared": 0,
                        "edited": 0, "replies": 0, "forwarded": 0,
                        "stories_visible": 0},
            })
            tg = p.get("tg") or {}
            acc = item["_tg"]
            for emo, val in (tg.get("reactions") or []):
                acc["reactions"][emo] += int(val or 0)
            for kind, val in (tg.get("media") or {}).items():
                acc["media"][kind] += int(val or 0)
            for key in ("voice_minutes", "geo_count", "contacts_shared",
                        "edited", "replies", "forwarded", "stories_visible"):
                acc[key] += float(tg.get(key) or 0)
            for key in ("status", "last_seen", "contact", "mutual_contact",
                        "username", "premium", "verified"):
                if key in tg:
                    acc[key] = tg[key]
            item["messages"] += int(p.get("c") or 0)
            item["words"] += int(p.get("w") or 0)
            item["chats"].append({"name": name, "title": title, "c": int(p.get("c") or 0)})
            for h, v in enumerate(p.get("h") or []):
                item["hours"][h] += int(v or 0)
            if int(p.get("c") or 0) > int(item["primary"].get("c") or 0):
                item["primary"] = p
    items = sorted(by_uid.values(), key=lambda x: -x["messages"])
    for item in items:
        p = item["primary"]
        acc = item.pop("_tg", {})
        acc["reactions"] = acc["reactions"].most_common(5)
        acc["media"] = dict(acc["media"].most_common())
        acc["voice_minutes"] = round(acc["voice_minutes"], 1)
        for key in ("geo_count", "contacts_shared", "edited", "replies",
                    "forwarded", "stories_visible"):
            acc[key] = int(acc[key])
        item["tg"] = acc
        item["days"] = int(p.get("d") or 0)
        item["median"] = int(p.get("m") or 0)
        item["q"] = float(p.get("q") or 0)
        item["ni"] = float(p.get("ni") or 0)
        item["em"] = float(p.get("em") or 0)
        item["win"] = p.get("win") or ""
        item["chats"].sort(key=lambda x: -x["c"])
    return items


def build(use_panel=False):
    """Собрать portraits_panel.html; возвращает счётчики для вызывающего."""
    items = collect(use_panel=use_panel)
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    head = HEAD.replace("</header>", f"</header>\n<!-- собрано {esc(now)} -->", 1)
    head = head.replace("__CLUSTER_LEGEND__", cluster_legend()) \
                .replace("__CLUSTER_FILTERS__", cluster_filters())
    out = head + "".join(card(it) for it in items) + TAIL
    config.PORTRAITS_FILE.write_text(out, encoding="utf-8")
    return {"profiles": len(items), "bytes": len(out)}


def main():
    config.cli_user_from_argv()
    res = build(use_panel="--from-panel" in sys.argv)
    print(f"portraits_panel.html: {res['profiles']} профилей, "
          f"{res['bytes']/1024:.0f} КБ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
