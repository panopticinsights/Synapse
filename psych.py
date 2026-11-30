# -*- coding: utf-8 -*-
"""Многоуровневый лингвистический профиль персоны.

Все шкалы — эвристические прокси по тексту, а не валидированные опросники
и не клинические инструменты. Пороги: базовый 5000 слов, средний 10000,
высокий 20000. Черты считаются только по длинным сообщениям; короткие
участвуют лишь в метриках стиля.
"""
import math
import re
import statistics
from collections import Counter, defaultdict

import clusters

TIER_BASE = 5000
TIER_MID = 10000
TIER_HIGH = 20000
MIN_MSG_WORDS = 10
LONG_WORDS = 20
LONG_SENTENCES = 4
MIN_LONG_SHARE = 0.20

WORD2 = re.compile(
    r"[А-Яа-яЁёІіЇїЄєҐґA-Za-z][А-Яа-яЁёІіЇїЄєҐґA-Za-z'’ʼ]{1,}")
EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\u2b00-\u2bff]")
URL = re.compile(r"(?:https?://|www\.|t\.me/)\S+", re.I)
FWD = re.compile(r"forwarded from|переслано от|↪|↞|⤾", re.I)
STICKER = re.compile(r"^\s*(?:\[(?:стикер|sticker|gif|гифка)\]|стикер\s*$)", re.I)
BOT_CMD = re.compile(r"^\s*/[\w@]+")
SENT_SPLIT = re.compile(r"[.!?…\n]+")
UK_CHARS = set("іїєґ")
RU_CHARS = set("ыэёъ")
CL_STOP = set(
    "это как что чтобы для все всё еще ещё уже очень просто вот не ни и а но да же ли "
    "то так если или всего быть был была были есть может надо свои свою своё "
    "сам сама сами себя себе собой тоже также".split())


def _pat(words):
    parts = [w.replace(" ", r"\s+") for w in words.split() if w]
    if not parts:
        return re.compile(r"(?!x)x")
    return re.compile(r"(?<![\w])(?:" + "|".join(parts) + r")", re.I)


# Префиксные лексиконы: «честн» ловит честный/честность/честно.
# slav — общий для ru/uk; en — английский. Язык сообщения определяет
# detect_language(), а метрики по языкам выводятся отдельно.
LEX = {
    "H": {
        "pos": _pat("честн искренн порядочн скромн смирн бескорыстн принципиальн "
                    "совестлив неподкупн правдив добросовестн honest sincere humble "
                    "modest principled integrity trustworthy fair"),
        "neg": _pat("обман лжив хваст кичлив жадн корыст манипул подлог фальш "
                    "лицемер притвор l cheat manipulate greedy boast deceit"),
    },
    "E": {
        "pos": _pat("тревог боюсь страшно волную переживаю эмоцион чувствительн "
                    "сочувств забот трепет nervous anxious fear emotional sensitive "
                    "care empathy"),
        "neg": _pat("спокойно ровно сдержанно безразлично отстранён cold calm neutral "
                    "detached unbothered"),
    },
    "X": {
        "pos": _pat("инициатив лидер веду предлагаю организую смело решаю "
                    "общаюсь контакт компания активн "
                    "assertive lead initiative decide bold confident speak outgoing"),
        "neg": _pat("пассивен жду уступаю стесняюсь не решаюсь робк молчу "
                    "один одиноч тихо избегаю "
                    "passive wait yield timid insecure quiet withdrawn avoid"),
    },
    "A": {
        "pos": _pat("добр поддерж сочувств солидарн понимаю помог вежлив "
                    "терпим прощаю уважаю спасибо kind support empathy help polite "
                    "forgive respect caring"),
        "neg": _pat("груб резко презрительн насмех оскорбл игнор враг зло "
                    "arrogant rude hostile contempt harsh cruel insult"),
    },
    "C": {
        "pos": _pat("планир порядок дисциплина срок работаю проверяю системн "
                    "последоват ответствен точно аккурат "
                    "plan order discipline deadline check reliable organized careful"),
        "neg": _pat("хаос опоздан леню откладываю недодел беспоряд небреж "
                    "chaos late lazy procrastinate careless messy sloppy"),
    },
    "O": {
        "pos": _pat("интересн новое творчеств фантази креатив эксперимент "
                    "разнообрази любопытн идея гипотез "
                    "curious creative novel imagine explore idea openminded"),
        "neg": _pat("привыч рутин консерват однообраз скуч традиц только так "
                    "routine conservative boring rigid traditional stable"),
    },
}

DT = {
    "нарциссизм": _pat("хвалюсь особенн уникальн восхищен статус престиж знаменит "
                     "лидер superior special admire status famous"),
    "макиавеллизм": _pat("хитр манипул выгод цинич обхитрить использую людей "
                       "стратег притвор ловко calculate manipulate cynical exploit"),
    "психопатия": _pat("холодн безразлич жесток риск импульс насилие угроз "
                      "ruthless violence cruel risk thrill reckless"),
}

PVQ = {
    "власть": _pat("власт влиян доминир авторитет контроль ресурсы "
                  "power influence authority control status"),
    "достижение": _pat("успех цель достиг результат работаю карьер награда "
                       "achievement success goal result career"),
    "гедонизм": _pat("удовольств наслажд отдых весело комфорт радость "
                     "pleasure enjoy comfort fun"),
    "стимуляция": _pat("новизна риск приключен экстрим excitement adventure "
                       "stimulating интересн"),
    "самостоятельность": _pat("своё мнение независим свободный выбор "
                              "selfdirection independent freedom choice"),
    "универсализм": _pat("все люди равенство справедлив природа мир гуманизм "
                         "universalism equality justice peace nature"),
    "доброжелательность": _pat("помощь друзья забота сочувств поддержка "
                               "benevolence care help friends kindness"),
    "традиция": _pat("традиц обычаи семья religion tradition custom family heritage"),
    "конформизм": _pat("правила порядок дисциплина obey "
                       "conformity rules obedience order"),
    "безопасность": _pat("безопасн стабильн порядок защита закон "
                         "security safety stability law protect"),
}

ATTACH = {
    "тревога": _pat("боюсь потерять бросят отвергнут одинок тревог нуждаюсь "
                   "не уверен переживаю anxiety abandon needy cling"),
    "избегание": _pat("не доверяю дистанц не привязываюсь independence "
                     "avoid distance detached selfreliant"),
}
EQ = {
    "распознавание": _pat("понимаю тебя чувствую эмпатия сочувств настроение "
                          "recognize empathy feel mood notice"),
    "регуляция": _pat("успокоился сдерживаю разобрался спокойно прошу прощения "
                       "переключился regulate calm compose apologize"),
}
BIAS = {
    "катастрофизация": _pat("всё пропало конец катастрофа никогда не хуже не будет "
                            "безысходн ужас crisis disaster hopeless worst"),
    "дихотомия": _pat("или или либо всегда никогда только так всё или ничего "
                       "black white either or always never"),
    "персонализация": _pat("моя вина виноват из-за меня я во всём "
                            "my fault blame myself personal"),
}
MMPI = {
    "ипохондрия": _pat("здоровье болезнь врач больно симптом устал лечусь "
                       "health illness doctor symptom pain"),
    "депрессия": _pat("грустн тоск бессил унын отчаяни бессмысл одинок "
                       "sad despair hopeless depressed lonely"),
    "истерия": _pat("драма внимание эмоции переживаю ярко "
                     "drama attention emotional theatrical"),
    "психопатия": _pat("конфликт власть правила нарушаю безнаказ "
                        "authority conflict rules violate"),
    "паранойя": _pat("подозреваю заговор следят обманывают не доверяю "
                      "suspicious conspiracy betray distrust"),
    "психастения": _pat("тревог сомневаюсь навязчив перепроверяю страх "
                         "anxious doubt obsessive fear"),
    "шизофрения": _pat("странн необыч галлюцин отделен отстранен "
                        "strange bizarre detached unreal"),
    "гипомания": _pat("энергич воодушевл много дел оптимизм "
                       "energetic excited optimistic active"),
    "социальная интроверсия": _pat("один избегаю компанию тихо не хочу "
                                    "alone avoid quiet solitary"),
    "напряжение": _pat("напряжен раздражен не могу остановиться нервничаю "
                        "tension irritable restless nervous"),
}
PF16 = {
    "A·теплота": _pat("друзья поддерж добр warm friendly caring"),
    "B·рассудок": _pat("логика анализ разум reasoning logic analyze"),
    "C·эмоциональная устойчивость": _pat("спокойно устойчив сдерживаю stable calm"),
    "E·доминирование": _pat("веду решаю лидер dominant lead decide"),
    "F·оживлённость": _pat("весело смеюсь шутка lively cheerful humor"),
    "G·сознательность": _pat("правила долг порядок ответствен dutiful orderly"),
    "H·смелость": _pat("смело рискую выступаю bold social brave"),
    "I·сенситивность": _pat("тонко чувствую creative sensitive artistic"),
    "L·настороженность": _pat("подозреваю осторожн не доверяю vigilant wary"),
    "M·абстрактность": _pat("идея фантази гипотез abstract imagine idea"),
    "N·закрытость": _pat("не рассказываю приватн скрываю private reserved"),
    "O·тревожность": _pat("тревог боюсь сомневаюсь apprehensive anxious"),
    "Q1·открытость изменениям": _pat("новое перемены эксперимент change novel"),
    "Q2·самостоятельность": _pat("сам решаю независим selfreliant independent"),
    "Q3·перфекционизм": _pat("точно аккурат проверяю perfection precise"),
    "Q4·напряжённость": _pat("нервничаю раздражен напряж tense restless"),
}
POS = _pat("хорошо отлично спасибо рад счастлив люблю поддерж победа надежда "
           "good great thanks happy love hope win")
NEG = _pat("плохо ужас бесит зло грустн тоска ненавиж страх боль problem "
           "bad awful hate fear sad angry")
EMOTIONS = {
    "радость": _pat("рад счастлив смеюсь весело joy happy laugh glad"),
    "гнев": _pat("злюсь бесит ненавиж раздраж ярост anger furious rage"),
    "страх": _pat("боюсь страшно тревог паник fear scared panic"),
    "печаль": _pat("грустн тоска плачу жаль sad sorrow cry grief"),
    "удивление": _pat("вау неожиданно ого surprise wow shocking"),
    "отвращение": _pat("омерзительн гадко фу тошно disgust gross"),
    "доверие": _pat("доверяю верю надеюсь support trust believe rely"),
    "ожидание": _pat("жду надеюсь впереди anticipate expect"),
}
HEDGE = _pat("возможно наверное может быть вроде как бы кажется perhaps maybe might")
CERTAIN = _pat("точно конечно очевидно безусловно факт разумеется clearly certain")
PROFANITY = _pat("хуй пизд бля ебан ебал мудак дебил идиот дурак сволоч мраз гнид")
REQUEST = _pat("пожалуйста прошу could you please")
PROMISE = _pat("обещаю сделаю гарантирую i promise")
ORDER = _pat("сделай надо должны must should")


def normalize_emoji(token):
    """Убирает вариации и тона кожи: топ-3 эмодзи без дублей по смыслу."""
    return "".join(ch for ch in token
                   if ch not in "\ufe0f\u200d"
                   and not (0x1F3FB <= ord(ch) <= 0x1F3FF))


def detect_language(text):
    cyr = len(re.findall(r"[А-Яа-яЁёІіЇїЄєҐґ]", text))
    lat = len(re.findall(r"[A-Za-z]", text))
    if lat > cyr * 3 and lat >= 8:
        return "en"
    uk = sum(text.count(c) for c in UK_CHARS)
    ru = sum(text.count(c) for c in RU_CHARS)
    if cyr and uk >= 2 and uk > ru:
        return "uk"
    if cyr:
        return "ru"
    return "other"


def prepare(msgs):
    """Очистка корпуса. Короткие сообщения остаются только для метрик стиля."""
    stats = Counter()
    seen, kept = set(), []
    for m in msgs:
        raw = (m.get("text") or "").strip()
        if not raw:
            stats["empty"] += 1
            continue
        if FWD.search(raw):
            stats["forwarded"] += 1
            continue
        if STICKER.search(raw):
            stats["sticker"] += 1
            continue
        if BOT_CMD.match(raw):
            stats["bot"] += 1
            continue
        text = URL.sub(" ", raw)
        text = re.sub(r"[ \t]+", " ", text).strip().lower()
        words = WORD2.findall(text)
        if not words:
            stats["empty"] += 1
            continue
        key = re.sub(r"\W+", "", text)
        if key in seen:
            stats["duplicate"] += 1
            continue
        seen.add(key)
        sents = [s for s in SENT_SPLIT.split(text) if len(s.strip()) >= 8]
        kept.append({
            "day": m.get("day", ""),
            "hour": m.get("hour", 0),
            "text": text,
            "lang": detect_language(text),
            "words": len(words),
            "short": len(words) < MIN_MSG_WORDS,
            "long": len(words) >= LONG_WORDS or len(sents) >= LONG_SENTENCES,
            "emoji": [normalize_emoji(e) for e in EMOJI.findall(text)],
        })
    # Шумовые дни: выбросы объёма по медиане и MAD.
    counts = Counter(m["day"] for m in kept if m["day"])
    stats["days"] = len(counts)
    stats["short"] = sum(1 for m in kept if m["short"])
    if counts:
        med = statistics.median(counts.values())
        mad = statistics.median([abs(v - med) for v in counts.values()])
        limit = med + 3 * 1.4826 * mad if mad else med * 2.5
        noisy = {d for d, c in counts.items() if c > limit and c >= med * 2}
        stats["noise_days"] = len(noisy)
        stats["noise_messages"] = sum(counts[d] for d in noisy)
        kept = [m for m in kept if m["day"] not in noisy]
    stats["kept"] = len(kept)
    stats["long"] = sum(1 for m in kept if m["long"])
    stats["words"] = sum(m["words"] for m in kept)
    stats["trait_words"] = sum(m["words"] for m in kept if m["long"])
    return kept, stats


def wilson_ci(k, n):
    if n <= 0:
        return 0.0, 100.0
    p, z = k / n, 1.96
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(100 * max(0.0, c - h), 1), round(100 * min(1.0, c + h), 1)


def score_ci(score, hits):
    """Ограниченный интервал для относительного балла 0–100."""
    se = min(15.0, 196.0 / math.sqrt(max(1, hits)))
    return [max(0, round(score - se)), min(100, round(score + se))]


def _hits(patterns, text):
    return sum(len(p.findall(text)) for p in patterns)


def _factor(pattern, texts):
    return sum(len(pattern.findall(m["text"])) for m in texts)


def arc_shape(values):
    if len(values) < 3:
        return "недостаточно данных"
    half = len(values) // 2
    a, b = statistics.mean(values[:half]), statistics.mean(values[half:])
    swing = max(values) - min(values)
    if swing < 0.12:
        return "ровная"
    if b - a > 0.12:
        return "восходящая"
    if a - b > 0.12:
        return "нисходящая"
    if min(values) == values[half]:
        return "U-образная"
    if max(values) == values[half]:
        return "перевёрнутая U"
    return "колебательная"


def skip_person(words=0):
    """Минимальная структура для автора ниже порога — профиль не выводится."""
    return {
        "valid": False, "tier": 0, "tier_name": "нет профиля",
        "pr": 0, "b": None, "b_ci": None, "hex": None, "hex_ci": None,
        "le": None, "ar": None, "pt": "", "how": [], "mbti": None,
        "cluster": None, "cl": None,
        "words_eff": words, "words_trait": 0, "long_share": 0.0,
        "clean": {}, "langs": {}, "emoji_top": [],
        "sentiment": {"pos": 0, "neg": 0, "score": 0.0}, "emotions": {},
        "stylometry": {}, "style": {},
        "b_raw": {}, "b_hits": {}, "hex_raw": {}, "hex_hits": {},
        "arc": [], "arc_shape": "недостаточно данных", "contradictions": [],
        "cf": {}, "quotes": [], "_tokens": [], "_ngrams": [],
        "confidence": "недостаточно данных",
        "limitations": ["профиль не выводится: порог 5000 слов не набран"],
    }


def enrich_person(all_msgs, base=None):
    """Базовые метрики + многоуровневые конструкты для одного автора."""
    kept, stats = prepare(all_msgs)
    longs = [m for m in kept if m["long"]]
    words = stats["words"]
    # Порог считается по объёму переписки, видимому в панели (все слова автора),
    # а не только по очищенному корпусу черт: иначе порог 5k отсекал бы
    # половину авторов из-за дедупликации и шумовых дней.
    raw_words = sum(len(WORD2.findall((m.get("text") or "").lower())) for m in all_msgs)
    tw = max(stats["trait_words"], 1)
    share = stats["long"] / max(stats["kept"], 1)
    tier = 0
    if raw_words >= TIER_BASE and share >= MIN_LONG_SHARE:
        tier = 1
        if raw_words >= TIER_MID:
            tier = 2
            if raw_words >= TIER_HIGH:
                tier = 3
    langs = Counter(m["lang"] for m in kept)
    emo = Counter(e for m in kept for e in m["emoji"])
    long_text = " ".join(m["text"] for m in longs)
    all_text = " ".join(m["text"] for m in kept)
    sent_pos, sent_neg = _factor(POS, longs), _factor(NEG, longs)
    emo_counts = {k: _factor(p, longs) for k, p in EMOTIONS.items()}

    weeks = defaultdict(lambda: [0, 0])
    for m in longs:
        if not m["day"] or len(m["day"]) < 10:
            continue
        try:
            week = (int(m["day"][8:10]) - 1) // 7 + 1
        except ValueError:
            continue
        w = m["day"][:8] + str(week).zfill(2)
        weeks[w][0] += len(POS.findall(m["text"]))
        weeks[w][1] += len(NEG.findall(m["text"]))
    arc = []
    for w in sorted(weeks):
        p, n = weeks[w]
        if p + n >= 8:
            arc.append(round((p - n) / (p + n), 3))
    contradictions = []
    if len(arc) >= 4:
        mid = len(arc) // 2
        if min(arc[:mid]) <= -0.15 and max(arc[mid:]) >= 0.15:
            contradictions.append("тон сменился с негативного на позитивный")
        if max(arc[:mid]) >= 0.15 and min(arc[mid:]) <= -0.15:
            contradictions.append("тон сменился с позитивного на негативный")
    if _hits([HEDGE], long_text) >= 8 and _hits([CERTAIN], long_text) >= 8:
        contradictions.append("в одном тексте сочетаются категоричность и хеджирование")

    hex_raw, hex_hits = {}, {}
    for k, v in LEX.items():
        pos, neg = _factor(v["pos"], longs), _factor(v["neg"], longs)
        hex_raw[k] = round(1000 * (pos - neg) / tw, 2)
        hex_hits[k] = pos + neg
    # Big Five N — прокси по HEXACO Emotionality; E — по HEXACO eXtraversion.
    bmap = {"O": "O", "C": "C", "A": "A", "E": "X", "N": "E"}
    b_raw = {k: hex_raw[v] for k, v in bmap.items()}
    b_hits = {k: hex_hits[v] for k, v in bmap.items()}

    sents = [s for s in SENT_SPLIT.split(all_text) if s.strip()]
    out = {
        "valid": tier > 0,
        "tier": tier,
        "tier_name": {0: "нет профиля", 1: "базовый · 5k+",
                      2: "средний · 10k+", 3: "высокий · 20k+"}[tier],
        "words_eff": words,
        "words_trait": stats["trait_words"],
        "long_share": round(share, 3),
        "clean": {k: stats[k] for k in ("forwarded", "sticker", "bot", "short",
                                       "duplicate", "noise_days", "noise_messages")},
        "langs": dict(langs.most_common()),
        "emoji_top": [[e, c] for e, c in emo.most_common(3)],
        "sentiment": {
            "pos": sent_pos,
            "neg": sent_neg,
            "score": round((sent_pos - sent_neg) / max(sent_pos + sent_neg, 1), 3),
        },
        "emotions": dict(sorted(emo_counts.items(), key=lambda kv: -kv[1])[:5]),
        "stylometry": {
            "sent_len": round(sum(len(s.split()) for s in sents) / max(len(sents), 1), 1),
            "ttr": round(len(set(WORD2.findall(long_text))) / tw, 3),
            "profanity": round(1000 * len(PROFANITY.findall(all_text)) / max(words, 1), 2),
            "hedging": round(1000 * len(HEDGE.findall(all_text)) / max(words, 1), 2),
            "aggression": round(1000 * len(DT["психопатия"].findall(all_text))
                                / max(words, 1), 2),
        },
        "b_raw": b_raw,
        "b_hits": b_hits,
        "hex_raw": hex_raw,
        "hex_hits": hex_hits,
        "arc": arc,
        "arc_shape": arc_shape(arc),
        "contradictions": contradictions,
        "style": {
            "per_day": round(stats["kept"] / max(stats["days"], 1), 1),
            "night": round(100 * sum(1 for m in kept if 0 <= m["hour"] <= 5)
                           / max(stats["kept"], 1), 1),
            "questions": round(100 * sum(1 for m in kept if "?" in m["text"])
                               / max(stats["kept"], 1), 1),
            "emoji_share": round(100 * sum(1 for m in kept if m["emoji"])
                                 / max(stats["kept"], 1), 1),
            "short_share": round(100 * stats["short"] / max(stats["kept"], 1), 1),
            "toxicity": round(1000 * len(PROFANITY.findall(all_text))
                              / max(words, 1), 2),
            "reactions": None,
        },
        "limitations": [
            "эвристика по тексту, не клинический или валидированный тест",
            "профиль описывает поведение в чате за период сбора, а не личность в целом",
            "ирония, цитаты и стендап словарями не различаются",
            "реакции и флаги пересылки в исходном формате отсутствуют",
        ],
        "confidence": {1: "базовая", 2: "средняя", 3: "высокая"}.get(tier,
                                                                        "недостаточно данных"),
    }

    # Признаки для кластеризации по шести дихотомиям. Считаются только по
    # очищенному длинному корпусу; внешние модели и сеть не используются.
    toks = [w.lower() for w in WORD2.findall(long_text.lower()) if len(w) > 2]
    toks = [w for w in toks if w not in CL_STOP]
    token_counts = Counter(toks)
    gram_counts = Counter(" ".join(toks[i:i + 3]) for i in range(len(toks) - 2))
    hedge_n = len(HEDGE.findall(long_text))
    certain_n = len(clusters.CERTAIN.findall(long_text))
    we_n = len(clusters.WE.findall(long_text))
    they_n = len(clusters.THEY.findall(long_text))
    out["cf"] = {
        "radical": round(1000 * len(clusters.RADICAL.findall(long_text)) / tw, 2),
        "dehum": round(1000 * len(clusters.DEHUMAN.findall(long_text)) / tw, 2),
        "certainty": round(1000 * certain_n / tw, 2),
        "hedge": round(1000 * hedge_n / tw, 2),
        "binary": round(1000 * len(clusters.BINARY.findall(long_text)) / tw, 2),
        "we": round(1000 * we_n / tw, 2),
        "they": round(1000 * they_n / tw, 2),
        # Граница «мы/они» сильнее, когда группы противопоставлены; простое
        # упоминание «мы» без «они» поляризацией не считается.
        "we_they": round(1000 * (abs(we_n - they_n) + 0.5 * min(we_n, they_n)) / tw, 2),
    }
    quotes = []
    for m in sorted(longs, key=lambda x: abs(len(x["text"]) - 140)):
        q = re.sub(r"\s+", " ", URL.sub("", m["text"])).strip(" -—")
        if 30 <= len(q) <= 280 and q not in quotes:
            quotes.append(q)
        if len(quotes) == 5:
            break
    if len(quotes) < 3:
        for m in sorted(longs, key=lambda x: -len(x["text"])):
            q = re.sub(r"\s+", " ", URL.sub("", m["text"])).strip(" -—")
            if len(q) > 280:
                q = q[:277].rsplit(" ", 1)[0] + "…"
            if 24 <= len(q) <= 300 and q not in quotes:
                quotes.append(q)
            if len(quotes) == 5:
                break
    out["quotes"] = quotes[:5]
    out["_tokens"] = [w for w, _ in token_counts.most_common(60)]
    out["_ngrams"] = [g for g, _ in gram_counts.most_common(40) if g.count(" ") == 2]

    if tier >= 2:
        out["dark_triad"] = {
            k: round(1000 * _factor(p, longs) / tw, 2) for k, p in DT.items()}
        out["schwartz"] = {
            k: round(1000 * _factor(p, longs) / tw, 2) for k, p in PVQ.items()}
        out["mbti"] = None  # заполняется в analysis.py из BIG5/HEXACO
        out["attachment"] = {
            k: round(1000 * _factor(p, longs) / tw, 2) for k, p in ATTACH.items()}
        out["eq"] = {
            k: round(1000 * _factor(p, longs) / tw, 2) for k, p in EQ.items()}
        out["biases"] = {
            k: round(1000 * _factor(p, longs) / tw, 2) for k, p in BIAS.items()}
    if tier >= 3:
        out["mmpi"] = {
            k: round(1000 * _factor(p, longs) / tw, 2) for k, p in MMPI.items()}
        out["pf16"] = {
            k: round(1000 * _factor(p, longs) / tw, 2) for k, p in PF16.items()}
        out["pragmatics"] = {
            "вопросы": round(100 * sum(1 for m in kept if "?" in m["text"])
                             / max(stats["kept"], 1), 1),
            "просьбы": _factor(REQUEST, kept),
            "обещания": _factor(PROMISE, kept),
            "приказы": _factor(ORDER, kept),
            "хеджирование": _hits([HEDGE], all_text),
            "уверенность": _hits([CERTAIN], all_text),
        }
    if tier < 2:
        out["limitations"].append(
            "средний и высокий уровни не показаны: порог 10 000 слов не набран")
    if tier < 3:
        out["limitations"].append(
            "СМИЛ-подобный профиль и прагматика не показаны: порог 20 000 слов не набран")
    if base:
        out.update(base)
    return out
