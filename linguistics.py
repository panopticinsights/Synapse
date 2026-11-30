# -*- coding: utf-8 -*-
"""Лингвистический анализ всего текста чата.

Работает офлайн: словари для ru/uk/en, NER по справочнику, LDA через sklearn
(если библиотека доступна) с откатом на словарные темы.
"""
import math
import re
import statistics
from collections import Counter, defaultdict

import psych

LIWC_CATS = {
    "негативные эмоции": psych._pat("плохо ужас страх тревог гнев зло ненавиж грустн тоска боль "
                                    "bad awful fear angry hate sad pain"),
    "позитивные эмоции": psych._pat("хорошо рад счастлив спасибо надежда победа "
                                    "good happy glad hope win love"),
    "когнитивные процессы": psych._pat("думаю знаю понимаю считаю анализ вывод логика "
                                       "think know understand analyze logic reason"),
    "социальность": psych._pat("люди человек друзья семья народ вместе мы вы "
                               "people friends family society together"),
    "религия": psych._pat("бог аллах иисус церковь мечеть молитва вера священн "
                          "god church faith prayer religion"),
    "работа": psych._pat("работа офис проект deadlines сроки коллеги начальник "
                         "work office project colleague manager job"),
    "деньги": psych._pat("деньги рубл доллар цена бюджет зарплата налог "
                         "money price budget salary tax"),
    "семья": psych._pat("мама папа сын дочь жена муж дети семья "
                        "mother father son daughter wife husband children"),
    "здоровье": psych._pat("здоровье больница врач лекарство симптом "
                           "health hospital doctor medicine symptom"),
    "смерть": psych._pat("смерть умереть похороны погиб убийств "
                         "death die funeral killed"),
    "секс": psych._pat("секс любовь intim sex love intimate"),
    "достижение": psych._pat("успех цель победа результат достиг "
                             "success goal win achievement"),
    "аффилиация": psych._pat("дружба команда вместе поддержка "
                             "friendship team together support"),
    "власть": psych._pat("власть сила контроль доминир authority power control"),
    "награда": psych._pat("награда бонус подарок благодарност reward bonus gift"),
    "риск": psych._pat("риск опасно угроза случай risk danger threat"),
    "гипотетичность": psych._pat("если бы может быть perhaps maybe might could would"),
    "хеджирование": psych.HEDGE,
    "уверенность": psych.CERTAIN,
    "восприятие": psych._pat("вижу слышу чувствую заметил  see hear feel notice"),
    "причинность": psych._pat("потому поэтому значит из-за следствие because therefore cause"),
    "несоответствие": psych._pat("но однако хотя вместо видимо but however although"),
    "инклюзивность": psych._pat("мы все вместе каждый our everyone together"),
    "эксклюзивность": psych._pat("они autres чужие другие but they others"),
    "невербалика": psych._pat("кивнул улыбнулся вздохнул жест жест "
                              "nodded smiled sighed gesture"),
}

GAZETTER = {
    "страна": psych._pat("украин украина россия россиянин беларусь белорусс "
                         "america usa germany france china poland israel turkey "
                         "украин роси белорус америк герман kitaj кит"),
    "город": psych._pat("киев киев москва харьков одесса львов днепр донецк "
                        "запорожье херсон буча ирпинь варшава берлин "
                        "kyiv moscow kharkiv odessa lviv donetsk warsaw berlin"),
    "организация": psych._pat("нато ес оон оон who un nato eu cia fbi "
                              "telegram youtube google microsoft"),
    "событие": psych._pat("война выборы протест митинг sanкции санкции "
                          " ceasefire перемирие мобилизац пандеми "
                          "war election protest sanction ceasefire pandemic"),
}
CAP = re.compile(r"\b[А-ЯЁA-Z][а-яёa-z]{3,}\b")
STOP_CAPS = set("""Это Этот Эта Эти Тот Та Те Он Она Они Мы Вы Я Что Как Но Да же Ли бы В На К С По
У О Из До От За Для При Если Тогда Здесь Там Такой Такая Такое Свои Это Это""".split())
VOWELS = re.compile(r"[аеёиоуыэюяіїєґaeiouy]", re.I)


def _per_1000(text, pattern, words):
    return round(1000 * len(pattern.findall(text)) / max(words, 1), 2)


def _ner(kept):
    found = defaultdict(Counter)
    caps = Counter()
    for m in kept:
        t = m["text"]
        for kind, pat in GAZETTER.items():
            for hit in pat.findall(t):
                found[kind][str(hit).lower()] += 1
        for token in CAP.findall(m["text"]):
            if token not in STOP_CAPS:
                caps[token.lower()] += 1
    out = []
    for kind, c in found.items():
        for name, n in c.most_common(8):
            out.append({"t": name, "type": kind, "n": n})
    for name, n in caps.most_common(10):
        if n >= 3:
            out.append({"t": name, "type": "упоминание", "n": n})
    return sorted(out, key=lambda x: -x["n"])[:25]


def _readability(text):
    words = psych.WORD2.findall(text)
    if len(words) < 50:
        return {"score": None, "label": "мало текста"}
    sents = [s for s in psych.SENT_SPLIT.split(text) if s.strip()]
    syll = sum(len(VOWELS.findall(w)) for w in words)
    wps = len(words) / max(len(sents), 1)
    spw = syll / len(words)
    score = max(0, min(100, 206.835 - 1.3 * wps - 60.1 * spw))
    label = "лёгкий" if score >= 70 else "средний" if score >= 50 else "сложный"
    return {"score": round(score, 1), "label": label,
            "words_per_sentence": round(wps, 1), "syllables_per_word": round(spw, 2)}


def _lda(texts, topic_fn=None):
    """LDA через sklearn; при отсутствии библиотеки — словарные темы."""
    docs = [t for t in texts if len(t) >= 40][:4000]
    try:
        from sklearn.feature_extraction.text import CountVectorizer
        from sklearn.decomposition import LatentDirichletAllocation
        if len(docs) < 30:
            raise ValueError("мало документов")
        stop = set("и в во не что он на я с со как а то все она так его но да ты".split())
        cv = CountVectorizer(max_features=6000, min_df=3, max_df=0.6,
                             stop_words=list(stop),
                             token_pattern=r"(?u)\b[А-Яа-яЁёІіЇїЄєҐґA-Za-z]{3,}\b")
        X = cv.fit_transform(docs)
        if X.shape[1] < 20:
            raise ValueError("мало признаков")
        k = min(6, max(2, len(docs) // 80))
        lda = LatentDirichletAllocation(n_components=k, random_state=7,
                                        learning_method="online", max_iter=20)
        theta = lda.fit_transform(X)
        terms = cv.get_feature_names_out()
        topics = []
        for i, comp in enumerate(lda.components_):
            top = [terms[j] for j in comp.argsort()[-6:][::-1]]
            topics.append({"t": ", ".join(top), "share": round(100 * theta[:, i].mean(), 1)})
        topics.sort(key=lambda x: -x["share"])
        return {"method": "LDA (sklearn)", "topics": topics[:6]}
    except Exception:
        if topic_fn:
            c = Counter()
            for t in docs:
                c.update(topic_fn(t))
            n = max(len(docs), 1)
            return {"method": "словарные темы (fallback)",
                    "topics": [{"t": k, "share": round(100 * v / n, 1)}
                               for k, v in c.most_common(6)]}
        return {"method": "нет данных", "topics": []}


def linguistic_analysis(msgs, topic_fn=None):
    kept, stats = psych.prepare(msgs)
    all_text = " ".join(m["text"] for m in kept)
    words = stats["words"]
    sent = [s.strip() for s in psych.SENT_SPLIT.split(all_text) if len(s.strip()) >= 8]
    wcounts = [len(psych.WORD2.findall(s)) for s in sent]
    pos_m = sum(1 for m in kept if len(psych.POS.findall(m["text"])) >
                len(psych.NEG.findall(m["text"])))
    neg_m = sum(1 for m in kept if len(psych.NEG.findall(m["text"])) >
                len(psych.POS.findall(m["text"])))
    emo = Counter()
    for m in kept:
        for k, p in psych.EMOTIONS.items():
            emo[k] += len(p.findall(m["text"]))
    emo_sent = Counter()
    for s in sent:
        for k, p in psych.EMOTIONS.items():
            if p.search(s):
                emo_sent[k] += 1
    by_lang = {}
    for lang in ("ru", "uk", "en"):
        subset = [m for m in kept if m["lang"] == lang]
        if not subset:
            continue
        lpos = sum(1 for m in subset if len(psych.POS.findall(m["text"])) >
                   len(psych.NEG.findall(m["text"])))
        lneg = sum(1 for m in subset if len(psych.NEG.findall(m["text"])) >
                   len(psych.POS.findall(m["text"])))
        lem = Counter()
        for m in subset:
            for k, p in psych.EMOTIONS.items():
                lem[k] += len(p.findall(m["text"]))
        by_lang[lang] = {
            "messages": len(subset),
            "positive_pct": round(100 * lpos / len(subset), 1),
            "negative_pct": round(100 * lneg / len(subset), 1),
            "emotions": dict(lem.most_common(5)),
        }
    ttr = len(set(psych.WORD2.findall(all_text))) / max(words, 1)
    window = 50
    tok = psych.WORD2.findall(all_text)
    mattr = (statistics.mean([len(set(tok[i:i + window])) / window
                              for i in range(0, max(1, len(tok) - window), 10)])
             if len(tok) > window else ttr)
    return {
        "corpus": {"messages": stats["kept"], "words": words,
                   "unused": {k: stats[k] for k in ("forwarded", "sticker", "bot",
                                                    "short", "duplicate", "noise_messages")},
                   "languages": dict(Counter(m["lang"] for m in kept).most_common())},
        "liwc": {k: _per_1000(all_text, p, words) for k, p in LIWC_CATS.items()},
        "sentiment": {
            "positive_messages": round(100 * pos_m / max(stats["kept"], 1), 1),
            "negative_messages": round(100 * neg_m / max(stats["kept"], 1), 1),
            "neutral_messages": round(100 * (stats["kept"] - pos_m - neg_m)
                                      / max(stats["kept"], 1), 1),
            "emotions": dict(emo.most_common()),
            "emotions_by_sentence": dict(emo_sent.most_common()),
            "by_language": by_lang,
        },
        "topics": _lda([m["text"] for m in kept], topic_fn),
        "stylometry": {
            "sentence_len": round(statistics.mean(wcounts), 1) if wcounts else 0,
            "sentence_len_median": statistics.median(wcounts) if wcounts else 0,
            "ttr": round(ttr, 3), "mattr50": round(mattr, 3),
            "profanity_per_1000": _per_1000(all_text, psych.PROFANITY, words),
            "aggression_per_1000": _per_1000(all_text, psych.DT["психопатия"], words),
            "hedging_per_1000": _per_1000(all_text, psych.HEDGE, words),
            "questions_pct": round(100 * sum(1 for m in kept if "?" in m["text"])
                                   / max(stats["kept"], 1), 1),
        },
        "ner": _ner(kept),
        "readability": _readability(all_text),
        "emoji_top": [[e, c] for e, c in Counter(
            e for m in kept for e in m["emoji"]).most_common(10)],
        "method": "офлайн-словари ru/uk/en, эвристический NER, Flesch-адаптация; "
                  "модели transformers/sentiMENT для ru/uk не используются",
    }
