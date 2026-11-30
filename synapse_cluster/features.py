# -*- coding: utf-8 -*-
"""Вычисление 6 осей Набора C из профиля."""

import re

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
    "идиот","дебил","кретин","мраз","твар","ублюд","говн","туп","дурак","дура",
}
POLARIZATION_WORDS = {
    "мы","наши","наш","они","их","враг","враги","предатель","предатели",
    "изменник","изменники","коллаборант","коллаборанты","пятаяколонна",
    "чужие","чужой","оккупант","оккупанты","освободител",
}
DOGMATISM_MARKERS = {
    "точно","однозначно","очевидно","безусловно","непреложно","аксиома",
    "факт","доказано","на самом деле","истина","истинно","навсегда","навеки",
    "никогда","всегда","абсолютно","полностью","целиком",
}
HEDGING_MARKERS = {
    "возможно","кажется","наверное","похоже","вероятно","может быть","скорее",
    "пожалуй","вроде","как бы","не уверен","не уверена","сомневаюсь","по-моему",
    "имхо","мне кажется","допускаю","не исключаю",
}
CONFORMITY_PHRASES = {
    "как все","как обычно","как всегда","все так","принято","так принято",
    "нормально","ок","ладно","согласен","согласна","поддерживаю","поддерживаем",
    "единогласно","единодушно",
}


def _count_markers(text, word_set):
    if not word_set:
        return 0
    # single regex pass (much faster than per-word str.count)
    pattern = '(' + '|'.join(re.escape(w) for w in sorted(word_set, key=len, reverse=True)) + ')'
    return len(re.findall(pattern, text))


def compute_axes(profile):
    """Вычисляет 6 осей Набора C. Возвращает dict с осями + промежуточные метрики."""
    messages = profile['messages']
    full_text = ' '.join(messages).lower()
    total_words = max(len(full_text.split()), 1)
    n_msgs = max(len(messages), 1)

    radical_raw = _count_markers(full_text, RADICAL_WORDS)
    aggression_raw = _count_markers(full_text, AGGRESSIVE_WORDS)
    polarization_raw = _count_markers(full_text, POLARIZATION_WORDS)
    dogmatism_raw = _count_markers(full_text, DOGMATISM_MARKERS)
    hedging_raw = _count_markers(full_text, HEDGING_MARKERS)
    conformity_raw = _count_markers(full_text, CONFORMITY_PHRASES)

    # на 1000 слов
    radical_per1k = radical_raw / total_words * 1000
    aggression_per1k = aggression_raw / total_words * 1000
    polarization_per1k = polarization_raw / total_words * 1000
    dogmatism_per1k = dogmatism_raw / total_words * 1000
    hedging_per1k = hedging_raw / total_words * 1000
    conformity_per1k = conformity_raw / total_words * 1000

    # конформность: доля сообщений с групповыми фразами
    group_hits = sum(1 for m in messages
                     if any(p in m.lower() for p in CONFORMITY_PHRASES))
    conformity_group = group_hits / n_msgs * 100

    # Влияние (прокси)
    days = max(profile['days'], 1)
    influence = (
        (profile['msgs'] / days) * 0.3 +
        (profile['median_len'] / 100) * 0.2 +
        (profile['extraversion'] / 100) * 0.2 +
        (profile['leary_dominant'] / 100) * 0.2 +
        (profile['questions_pct'] / 100) * 0.1
    ) * 10

    # Комбинированные оси (0-100)
    radical = min(100, max(0, radical_per1k * 4 +
                            aggression_per1k * 0.2 * 4 +
                            (100 - profile['agreeableness']) * 0.01 * 0.15 * 4 +
                            (100 - profile['openness']) * 0.01 * 0.15 * 4))

    conformity = min(100, max(0, conformity_per1k * 4 +
                             conformity_group * 0.3 * 4 +
                             profile['agreeableness'] * 0.01 * 0.2 * 4 +
                             profile['leary_compliant'] * 0.01 * 0.2 * 4))

    aggression = min(100, max(0, aggression_per1k * 4 +
                              (100 - profile['agreeableness']) * 0.01 * 0.2 * 4 +
                              profile['night_pct'] * 0.01 * 0.1 * 4 +
                              (100 - profile['stability']) * 0.01 * 0.1 * 4))

    dogmatism = min(100, max(0, dogmatism_per1k * 5 +
                             (100 - hedging_per1k * 10) * 0.01 * 0.2 * 5 +
                             (100 - profile['openness']) * 0.01 * 0.2 * 5 +
                             (100 - profile['flexibility']) * 0.01 * 0.2 * 5))

    polarization = min(100, max(0, polarization_per1k * 3 +
                               (100 - profile['agreeableness']) * 0.01 * 0.3 * 3 +
                               radical_per1k * 0.3 * 3))

    axes = {
        'radicalism': round(radical, 1),
        'conformity': round(conformity, 1),
        'aggression': round(aggression, 1),
        'dogmatism': round(dogmatism, 1),
        'polarization': round(polarization, 1),
        'influence': round(influence, 1),
    }

    intermediates = {
        'radical_per1k': round(radical_per1k, 2),
        'aggression_per1k': round(aggression_per1k, 2),
        'polarization_per1k': round(polarization_per1k, 2),
        'dogmatism_per1k': round(dogmatism_per1k, 2),
        'hedging_per1k': round(hedging_per1k, 2),
        'conformity_per1k': round(conformity_per1k, 2),
        'conformity_group_pct': round(conformity_group, 1),
    }

    return axes, intermediates
