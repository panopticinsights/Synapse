# -*- coding: utf-8 -*-
"""Парсер профилей Telegram-пользователей из markdown-файлов."""

import re, os


def _grab(s, pattern, default=None):
    m = re.search(pattern, s)
    return m.group(1).strip() if m else default


def _metric(s, pattern, default=0.0):
    m = re.search(pattern, s)
    if not m:
        return default
    try:
        return float(m.group(1))
    except (ValueError, TypeError):
        return default


def _bf(s, trait):
    m = re.search(rf'{trait}\s+(\d+)', s)
    return int(m.group(1)) if m else 50


def _leary(s, trait):
    m = re.search(rf'{trait}\s+(\d+)', s)
    return int(m.group(1)) if m else 50


def _axis(s, name):
    m = re.search(rf'Оси:.*?{name}\s+(\d+)', s)
    return int(m.group(1)) if m else 50


def _theme(s, name):
    # Ищем только в строке **Темы:**, чтобы избежать ложных совпадений
    m = re.search(r'\*\*Темы:\*\*\s*(.+)', s)
    if not m:
        return 0
    themes_line = m.group(1)
    m2 = re.search(re.escape(name) + r'\s+(\d+)%', themes_line)
    return int(m2.group(1)) if m2 else 0


def parse_profile(path):
    """Парсит один профиль. Возвращает dict с метаданными и текстом."""
    s = open(path, encoding='utf-8').read()
    name = os.path.basename(path).replace('.md', '')

    msgs_total = _grab(s, r'\*\*Всего:\*\*\s*(\d+)\s*сообщений')
    words_total = _grab(s, r'\*\*Всего:\*\*\s*\d+\s*сообщений\s*·\s*(\d+)\s*слов')
    chats_total = _grab(s, r'\*\*Всего:\*\*\s*\d+\s*сообщений\s*·\s*\d+\s*слов\s*·\s*(\d+)\s*чат')

    msgs_total = int(msgs_total) if msgs_total else 0
    words_total = int(words_total) if words_total else 0
    chats_total = int(chats_total) if chats_total else 0

    period = _grab(s, r'\*\*Период:\*\*\s*(.+)')
    cluster = _grab(s, r'\*\*Кластер:\*\*\s*(.+)')
    telegram = _grab(s, r'\*\*Telegram:\*\*\s*\[(.+?)\]')

    days = _metric(s, r'Дней с сообщениями:\s*\*\*(\d+)\*\*')
    median_len = _metric(s, r'Медиана длины:\s*\*\*(\d+)\*\*\s*символов')
    questions_pct = _metric(s, r'Вопросы:\s*\*\*([\d.]+)%\*\*')
    night_pct = _metric(s, r'ночью:\s*\*\*([\d.]+)%\*\*')
    emoji_pct = _metric(s, r'эмодзи:\s*\*\*([\d.]+)%\*\*')
    hours = _grab(s, r'Часы активности \(UTC\):\s*\*\*(.+?)\*\*') or ''
    reaction = _grab(s, r'Реакция в основном чате:\s*\*\*(.+?)\*\*') or ''

    extraversion = _bf(s, 'Экстраверсия')
    agreeableness = _bf(s, 'Доброжелательность')
    conscientiousness = _bf(s, 'Добросовестность')
    neuroticism = _bf(s, 'Нейротизм')
    openness = _bf(s, 'Открытость')

    leary_compliant = _leary(s, 'Послушный')
    leary_dominant = _leary(s, 'Властный')
    leary_independent = _leary(s, 'Независимый')

    loyalty = _axis(s, 'лояльность')
    flexibility = _axis(s, 'гибкость')
    stability = _axis(s, 'устойчивость')

    theme_lang = _theme(s, 'Язык, нация, история') or _theme(s, 'Язык, нация')
    theme_life = _theme(s, 'Быт, ЖКХ, газ') or _theme(s, 'Быт')
    theme_war = _theme(s, 'Война и фронт') or _theme(s, 'Война')
    theme_tech = _theme(s, 'Технологии и ИИ') or _theme(s, 'Технологии')
    theme_geo = _theme(s, 'Геополитика и Запад') or _theme(s, 'Геополитика')

    msg_re = re.compile(r'^- \*\*\d{2}:\d{2}\*\* · [^—]+— (.*)$', re.M)
    messages = msg_re.findall(s)

    return {
        'name': name,
        'file': os.path.basename(path),
        'words': words_total,
        'msgs': msgs_total,
        'days': int(days),
        'chats': chats_total,
        'period': period or '',
        'cluster_orig': cluster or '',
        'telegram': telegram or '',
        'median_len': median_len,
        'questions_pct': questions_pct,
        'night_pct': night_pct,
        'emoji_pct': emoji_pct,
        'hours': hours,
        'reaction': reaction,
        'extraversion': extraversion,
        'agreeableness': agreeableness,
        'conscientiousness': conscientiousness,
        'neuroticism': neuroticism,
        'openness': openness,
        'leary_compliant': leary_compliant,
        'leary_dominant': leary_dominant,
        'leary_independent': leary_independent,
        'loyalty': loyalty,
        'flexibility': flexibility,
        'stability': stability,
        'theme_lang': theme_lang,
        'theme_life': theme_life,
        'theme_war': theme_war,
        'theme_tech': theme_tech,
        'theme_geo': theme_geo,
        'messages': messages,
    }
