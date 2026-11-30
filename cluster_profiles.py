#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Кластеризация профилей Telegram-пользователей по Набору C (6 осей)
методом KMeans. Фильтр: >= 15 000 слов на профиль.
Результат: "политический профиль" в папке political_profiles/
"""

import re, os, glob, json, math, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import pandas as pd
from synapse_cluster.names import CLUSTER_DESCRIPTIONS as CLUSTER_DESCS
from sklearn.preprocessing import StandardScaler
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(BASE_DIR, "people Synapse")
OUT = os.path.join(BASE_DIR, "political_profiles")
WORD_THRESHOLD = 15000

# ============================================================
# 1. ЛЕКСИЧЕСКИЕ СЛОВАРИ (компактные)
# ============================================================

RADICAL_WORDS = {
    "уничтож","разбомб","сжечь","повес","расстрел","убить","стереть","геноцид",
    "террор","экстрем","радикал","беспощад","безжалост","кров","враг","смерть",
    "убийств","палач","казнь","ликвид","зачист","выжеч","восстан","революц",
    "мятеж","переворот","сверг","заговор","масон","рептилоид","глобалист",
    "сионист","кабал","иллюминат","deepstate","глубинн","бандеров","нацист",
    "фашист","укронацист","ненавиж","презира","отвращ","нелюд","недочеловек",
    "выродк","мраз","твар","сволоч","урод","скот","животн","расправ",
}
AGGRESSIVE_WORDS = {
    "бляд","бля","хуй","пизд","ебан","сука","мудак","гандон","пидор","долбо",
    "идиот","дебил","кретин","мраз","твар","ублюд","говн","говнюк","туп","дурак",
    "дура","идиотк","шизофр","псих","больн","вырод","недоум","тупиц","тупой",
}
POLARIZATION_WORDS = {
    "мы","наши","наш","они","их","ихний","враг","враги","предатель","предатели",
    "изменник","изменники","коллаборант","коллаборанты","пятаяколонна","пятая",
    "чужие","чужой","оккупант","оккупанты","освободител","освободители",
}
DOGMATISM_MARKERS = {
    "точно","однозначно","все знают","очевидно","безусловно","непреложно",
    "аксиома","факт","доказано","на самом деле","на самом-то","истина","истинно",
    "навсегда","навеки","никогда","всегда","абсолютно","полностью","целиком",
}
HEDGING_MARKERS = {
    "возможно","кажется","наверное","похоже","вероятно","может быть","скорее",
    "пожалуй","вроде","как бы","вроде бы","не уверен","не уверена","сомневаюсь",
    "по-моему","имхо","мне кажется","допускаю","не исключаю","возможно что",
}
CONFORMITY_PHRASES = {
    "как все","как обычно","как всегда","все так","все так делают","принято",
    "так принято","нормально","ок","ладно","согласен","согласна","поддерживаю",
    "поддерживаем","за","против","единогласно","единодушно","все за","все против",
}

# ============================================================
# 2. ПАРСЕР ПРОФИЛЯ
# ============================================================

def parse_profile(path):
    s = open(path, encoding='utf-8').read()
    name = os.path.basename(path).replace('.md', '')

    # --- шапка ---
    def grab(pattern, default=None):
        m = re.search(pattern, s)
        return m.group(1).strip() if m else default

    msgs_total = grab(r'\*\*Всего:\*\*\s*(\d+)\s*сообщений')
    words_total = grab(r'\*\*Всего:\*\*\s*\d+\s*сообщений\s*·\s*(\d+)\s*слов')
    chats_total = grab(r'\*\*Всего:\*\*\s*\d+\s*сообщений\s*·\s*\d+\s*слов\s*·\s*(\d+)\s*чат')
    period = grab(r'\*\*Период:\*\*\s*(.+)')
    cluster = grab(r'\*\*Кластер:\*\*\s*(.+)')
    telegram = grab(r'\*\*Telegram:\*\*\s*\[(.+?)\]')

    msgs_total = int(msgs_total) if msgs_total else 0
    words_total = int(words_total) if words_total else 0
    chats_total = int(chats_total) if chats_total else 0

    # --- метрики ---
    def metric(pattern, default=0.0):
        m = re.search(pattern, s)
        if not m: return default
        v = m.group(1)
        try: return float(v)
        except: return default

    days = metric(r'Дней с сообщениями:\s*\*\*(\d+)\*\*')
    median_len = metric(r'Медиана длины:\s*\*\*(\d+)\*\*\s*символов')
    questions_pct = metric(r'Вопросы:\s*\*\*([\d.]+)%\*\*')
    night_pct = metric(r'ночью:\s*\*\*([\d.]+)%\*\*')
    emoji_pct = metric(r'эмодзи:\s*\*\*([\d.]+)%\*\*')
    hours = grab(r'Часы активности \(UTC\):\s*\*\*(.+?)\*\*') or ''
    reaction = grab(r'Реакция в основном чате:\s*\*\*(.+?)\*\*') or ''

    # Big Five
    def bf(trait):
        m = re.search(rf'\*\*Big Five.*?\*\*.*?{trait}\s+(\d+)', s, re.S)
        if not m:
            m = re.search(rf'{trait}\s+(\d+)', s)
        return int(m.group(1)) if m else 50
    extraversion = bf('Экстраверсия')
    agreeableness = bf('Доброжелательность')
    conscientiousness = bf('Добросовестность')
    neuroticism = bf('Нейротизм')
    openness = bf('Открытость')

    # Leary
    def leary(trait):
        m = re.search(rf'\*\*Лири:\*\*.*?{trait}\s+(\d+)', s, re.S)
        if not m:
            m = re.search(rf'{trait}\s+(\d+)', s)
        return int(m.group(1)) if m else 50
    leary_compliant = leary('Послушный')
    leary_dominant = leary('Властный')
    leary_independent = leary('Независимый')

    # Оси (из шапки)
    def axis(name):
        m = re.search(rf'Оси:.*?{name}\s+(\d+)', s)
        return int(m.group(1)) if m else 50
    loyalty = axis('лояльность')
    flexibility = axis('гибкость')
    stability = axis('устойчивость')

    # Темы (проценты)
    def theme_pct(name):
        m = re.search(rf'{name}\s+(\d+)%', s)
        return int(m.group(1)) if m else 0
    theme_lang = theme_pct('Язык, нация, история') or theme_pct('Язык, нация')
    theme_life = theme_pct('Быт, ЖКХ, газ') or theme_pct('Быт')
    theme_war = theme_pct('Война и фронт') or theme_pct('Война')
    theme_tech = theme_pct('Технологии и ИИ') or theme_pct('Технологии')
    theme_geo = theme_pct('Геополитика и Запад') or theme_pct('Геополитика')

    # --- текст сообщений ---
    msg_re = re.compile(r'^- \*\*\d{2}:\d{2}\*\* · [^—]+— (.*)$', re.M)
    messages = msg_re.findall(s)
    full_text = ' '.join(messages).lower()

    # ============================================================
    # 3. ВЫЧИСЛЕНИЕ 6 ОСЕЙ
    # ============================================================

    total_words = max(len(full_text.split()), 1)

    def count_markers(text, word_set):
        cnt = 0
        for w in word_set:
            cnt += text.count(w)
        return cnt / total_words * 1000  # на 1000 слов

    radical_score = count_markers(full_text, RADICAL_WORDS)
    aggression_score = count_markers(full_text, AGGRESSIVE_WORDS)
    polarization_score = count_markers(full_text, POLARIZATION_WORDS)
    dogmatism_score = count_markers(full_text, DOGMATISM_MARKERS)
    hedging_score = count_markers(full_text, HEDGING_MARKERS)
    conformity_score = count_markers(full_text, CONFORMITY_PHRASES)

    # Семантическая близость к групповой норме (конформность)
    # Прокси: доля сообщений, содержащих групповые фразы
    group_phrase_hits = sum(1 for m in messages if any(p in m.lower() for p in CONFORMITY_PHRASES))
    conformity_group = group_phrase_hits / max(len(messages), 1) * 100

    # Влияние: прокси по метаданным
    # (реакции/ответы недоступны в файлах, используем частоту + длину + экстраверсию)
    influence_score = (
        (msgs_total / max(days, 1)) * 0.3 +          # сообщений в день
        (median_len / 100) * 0.2 +                    # длина
        (extraversion / 100) * 0.2 +                  # экстраверсия
        (leary_dominant / 100) * 0.2 +                # властность
        (questions_pct / 100) * 0.1                   # вопросы (инициатива)
    ) * 10

    # Догматизм: обратный хеджированию + низкая открытость + низкая гибкость
    dogmatism_combined = (
        dogmatism_score * 0.4 +
        (100 - hedging_score * 10) * 0.01 * 0.2 +
        (100 - openness) * 0.01 * 0.2 +
        (100 - flexibility) * 0.01 * 0.2
    ) * 5
    dogmatism_combined = max(0, min(100, dogmatism_combined))

    # Поляризация: "мы/они" + дегуманизация + низкая доброжелательность
    polarization_combined = (
        polarization_score * 0.4 +
        (100 - agreeableness) * 0.01 * 0.3 +
        radical_score * 0.3
    ) * 3
    polarization_combined = max(0, min(100, polarization_combined))

    # Радикальность: комбинированная
    radical_combined = (
        radical_score * 0.5 +
        aggression_score * 0.2 +
        (100 - agreeableness) * 0.01 * 0.15 +
        (100 - openness) * 0.01 * 0.15
    ) * 4
    radical_combined = max(0, min(100, radical_combined))

    # Конформность: комбинированная
    conformity_combined = (
        conformity_score * 0.3 +
        conformity_group * 0.3 +
        agreeableness * 0.01 * 0.2 +
        leary_compliant * 0.01 * 0.2
    ) * 4
    conformity_combined = max(0, min(100, conformity_combined))

    # Агрессия: комбинированная
    aggression_combined = (
        aggression_score * 0.6 +
        (100 - agreeableness) * 0.01 * 0.2 +
        night_pct * 0.01 * 0.1 +
        (100 - stability) * 0.01 * 0.1
    ) * 4
    aggression_combined = max(0, min(100, aggression_combined))

    return {
        'name': name,
        'file': os.path.basename(path),
        'words': words_total,
        'msgs': msgs_total,
        'days': int(days),
        'cluster_orig': cluster or '',
        'telegram': telegram or '',
        'radicalism': round(radical_combined, 1),
        'conformity': round(conformity_combined, 1),
        'aggression': round(aggression_combined, 1),
        'dogmatism': round(dogmatism_combined, 1),
        'polarization': round(polarization_combined, 1),
        'influence': round(influence_score, 1),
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
        'questions_pct': questions_pct,
        'night_pct': night_pct,
        'emoji_pct': emoji_pct,
        'median_len': median_len,
        'theme_lang': theme_lang,
        'theme_life': theme_life,
        'theme_war': theme_war,
        'theme_tech': theme_tech,
        'theme_geo': theme_geo,
        'hours': hours,
        'reaction': reaction,
    }

# ============================================================
# 4. ОСНОВНОЙ ПАЙПЛАЙН
# ============================================================

def main():
    os.makedirs(OUT, exist_ok=True)

    files = sorted(glob.glob(os.path.join(BASE, '*.md')))
    files = [f for f in files if os.path.basename(f) != 'index.md']

    rows = []
    total = len(files)
    for i, f in enumerate(files, 1):
        try:
            d = parse_profile(f)
            if d['words'] >= WORD_THRESHOLD:
                rows.append(d)
        except Exception as e:
            print(f"  [!] Ошибка парсинга {os.path.basename(f)}: {e}", flush=True)
        if i % 50 == 0 or i == total:
            print(f"  ... {i}/{total} обработано, профилей >= порога: {len(rows)}", flush=True)

    df = pd.DataFrame(rows)
    print(f"Профилей с >= {WORD_THRESHOLD} слов: {len(df)}")

    if len(df) < 20:
        print("Недостаточно профилей для кластеризации.")
        return

    # --- признаки для KMeans ---
    feature_cols = ['radicalism', 'conformity', 'aggression', 'dogmatism',
                    'polarization', 'influence']
    X = df[feature_cols].values

    scaler = StandardScaler()
    Xs = scaler.fit_transform(X)

    # --- определение числа кластеров ---
    best_k = 6
    best_sil = -1
    for k in range(3, min(12, len(df) // 15 + 1)):
        km = KMeans(n_clusters=k, random_state=42, n_init=10)
        labels = km.fit_predict(Xs)
        if len(set(labels)) < 2:
            continue
        sil = silhouette_score(Xs, labels)
        if sil > best_sil:
            best_sil = sil
            best_k = k
    print(f"Лучшее число кластеров: {best_k} (silhouette={best_sil:.3f})")

    # --- финальная кластеризация ---
    km = KMeans(n_clusters=best_k, random_state=42, n_init=10)
    df['cluster_id'] = km.fit_predict(Xs)
    df['cluster_label'] = df['cluster_id'].apply(lambda x: f"Кластер {x+1}")

    # --- назначение имён кластерам ---
    from synapse_cluster.cluster import _assign_names
    centers = df.groupby('cluster_id').agg(
        size=('name', 'count'),
        radicalism=('radicalism', 'mean'),
        conformity=('conformity', 'mean'),
        aggression=('aggression', 'mean'),
        dogmatism=('dogmatism', 'mean'),
        polarization=('polarization', 'mean'),
        influence=('influence', 'mean'),
    ).reset_index()
    mapping = _assign_names(centers)
    df['cluster_name_id'] = df['cluster_id'].map(mapping)
    df['cluster_name'] = df['cluster_name_id'].map(
        {0: 'Влиятельные конформисты', 1: 'Радикальные поляризаторы',
         2: 'Автономные догматики', 3: 'Умеренные конформисты',
         4: 'Радикальные агрессоры'})

    # нормализация влияния (0-100) — заменяем сырые значения
    df['influence_raw'] = df['influence']
    imin, imax = df['influence'].min(), df['influence'].max()
    rng = imax - imin
    if rng == 0:
        rng = 1
    df['influence'] = ((df['influence'] - imin) / rng * 100).round(1)

    # --- профили кластеров ---
    cluster_profiles = []
    for cid in sorted(df['cluster_id'].unique()):
        sub = df[df['cluster_id'] == cid]
        prof = {
            'cluster_id': int(cid),
            'cluster_name': sub['cluster_name'].iloc[0],
            'size': len(sub),
            'radicalism': round(sub['radicalism'].mean(), 1),
            'conformity': round(sub['conformity'].mean(), 1),
            'aggression': round(sub['aggression'].mean(), 1),
            'dogmatism': round(sub['dogmatism'].mean(), 1),
            'polarization': round(sub['polarization'].mean(), 1),
            'influence': round(sub['influence'].mean(), 1),
            'avg_words': int(sub['words'].mean()),
            'avg_msgs': int(sub['msgs'].mean()),
            'top_names': list(sub['name'].head(5)),
        }
        cluster_profiles.append(prof)

    # --- сохранение CSV ---
    csv_path = os.path.join(OUT, 'cluster_results.csv')
    df.to_csv(csv_path, index=False, encoding='utf-8')
    print(f"CSV сохранён: {csv_path}")

    # --- сохранение JSON с профилями кластеров ---
    json_path = os.path.join(OUT, 'cluster_profiles.json')
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(cluster_profiles, f, ensure_ascii=False, indent=2)
    print(f"JSON профилей кластеров: {json_path}")

    # --- генерация markdown "политического профиля" для каждого пользователя ---
    for _, row in df.iterrows():
        prof = next(p for p in cluster_profiles if p['cluster_id'] == row['cluster_id'])
        md = f"""# Политический профиль: {row['name']}

**Файл:** {row['file']}
**Слов:** {row['words']} · **Сообщений:** {row['msgs']} · **Дней:** {row['days']}
**Оригинальный кластер:** {row['cluster_orig']}
**Telegram:** {row['telegram']}

## Оси (Набор C)

| Ось | Значение (0–100) |
|---|---:|
| Радикальность | {row['radicalism']} |
| Конформность | {row['conformity']} |
| Агрессия | {row['aggression']} |
| Догматизм | {row['dogmatism']} |
| Поляризация | {row['polarization']} |
| Влияние | {row['influence']} |

## Психометрия

**Big Five:** Экстраверсия {row['extraversion']}, Доброжелательность {row['agreeableness']}, Добросовестность {row['conscientiousness']}, Нейротизм {row['neuroticism']}, Открытость {row['openness']}
**Лири:** Послушный {row['leary_compliant']}, Властный {row['leary_dominant']}, Независимый {row['leary_independent']}
**Оси чата:** Лояльность {row['loyalty']}, Гибкость {row['flexibility']}, Устойчивость {row['stability']}

## Кластер

**{row['cluster_name']}** (размер: {prof['size']} чел.)

{CLUSTER_DESCS.get(row['cluster_name_id'], '')}

Средние по кластеру: Радикальность {prof['radicalism']}, Конформность {prof['conformity']}, Агрессия {prof['aggression']}, Догматизм {prof['dogmatism']}, Поляризация {prof['polarization']}, Влияние {prof['influence']}

## Активность

**Часы:** {row['hours']} · **Вопросы:** {row['questions_pct']}% · **Ночью:** {row['night_pct']}% · **Эмодзи:** {row['emoji_pct']}% · **Медиана длины:** {row['median_len']} симв.
**Темы:** Язык/нация/история {row['theme_lang']}%, Быт/ЖКХ {row['theme_life']}%, Война/фронт {row['theme_war']}%, Технологии/ИИ {row['theme_tech']}%, Геополитика {row['theme_geo']}%
**Реакция:** {row['reaction']}

## Ограничения

- Профиль реконструирован по публичному дискурсу (Telegram-чаты).
- Не является клиническим диагнозом.
- Значения осей — относительные (z-score внутри выборки).
"""
        safe_name = re.sub(r'[^\w\-]', '_', row['name'])[:60]
        md_path = os.path.join(OUT, f"{safe_name}.md")
        with open(md_path, 'w', encoding='utf-8') as f:
            f.write(md)

    # --- сводный отчёт ---
    summary = f"""# Сводный отчёт кластеризации (Набор C, KMeans)

**Порог слов:** >= {WORD_THRESHOLD}
**Профилей:** {len(df)}
**Кластеров:** {best_k}
**Silhouette:** {best_sil:.3f}

## Профили кластеров

"""
    for p in cluster_profiles:
        summary += f"""### {p['cluster_name']} (n={p['size']})
- Радикальность: {p['radicalism']} | Конформность: {p['conformity']} | Агрессия: {p['aggression']}
- Догматизм: {p['dogmatism']} | Поляризация: {p['polarization']} | Влияние: {p['influence']}
- Среднее слов: {p['avg_words']} | Среднее сообщений: {p['avg_msgs']}
- Примеры: {', '.join(p['top_names'][:3])}

"""
    summary_path = os.path.join(OUT, 'SUMMARY.md')
    with open(summary_path, 'w', encoding='utf-8') as f:
        f.write(summary)
    print(f"Сводный отчёт: {summary_path}")
    print(f"Готово. Файлов профилей: {len(df)}")

if __name__ == '__main__':
    main()
