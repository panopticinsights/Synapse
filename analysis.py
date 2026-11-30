# -*- coding: utf-8 -*-
"""Synapse: анализ файлов data и сборка панели panel.html."""
import json
import math
import os
import random
import re
import shutil
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import clusters
import config
import linguistics as lingmod
import psych

WORD = re.compile(r"[А-Яа-яЁёІіЇїЄєҐґA-Za-z][А-Яа-яЁёІіЇїЄєҐґA-Za-z'’ʼ]{2,}")
WORD2 = re.compile(r"[А-Яа-яЁёІіЇїЄєҐґA-Za-z][А-Яа-яЁёІіЇїЄєҐґA-Za-z'’ʼ]{1,}")
EXTRA_STOP = {"https", "http", "www", "tme", "telegram", "youtube", "instagram",
              "facebook", "twitter", "tiktok", "канал", "подписуйтесь", "ссылке",
              "ссылку", "ссылкой", "html", "www", "com", "net", "org", "amp",
              "nbsp", "quot", "url", "link", "site", "tg", "vk", "тебе", "меня",
              "мне", "тебя", "его", "ему", "её", "ей", "нас", "нам", "вас", "вам",
              "они", "их", "ним", "ними", "тобой", "мной"}


def _junk_word(w):
    """Технический мусор, URL-обрывки, смешение алфавитов и случайный набор букв."""
    w = w.lower().strip("-")
    if len(w) < 4 or w in EXTRA_STOP:
        return True
    if re.search(r"[a-z]", w) and re.search(r"[а-яёіїєґ]", w):
        return True
    letters = re.sub(r"[^a-zа-яёіїєґ]", "", w)
    if not letters:
        return True
    if not re.search(r"[аеёиоуыэюяіїєaeiouy]", letters):
        return True
    if re.search(r"[бвгджзйклмнпрстфхцчшщbcdfghjklmnpqrstvwxz]{5,}", letters):
        return True
    return False
QUAL_MESSAGES = 200
QUAL_WORDS = 5000
PROFILE_MIN_MESSAGES = 12
ANALYSIS_VERSION = 25
READONLY = os.getenv("SYNAPSE_READONLY") == "1"
TIER_BASE = psych.TIER_BASE
TIER_MID = psych.TIER_MID
TIER_HIGH = psych.TIER_HIGH

# Полные названия факторов HEXACO — для текстовых выводов.
HEX_NAMES = {"H": "Честность–смирение", "E": "Эмоциональность",
             "X": "Экстраверсия", "A": "Доброжелательность",
             "C": "Добросовестность", "O": "Открытость"}
# Порог эвристики «признаки бота», ниже которого аккаунт ещё показываем.
BOT_SCORE_MIN = 50


def bot_account_ids(chat):
    """ID аккаунтов с признаками бота: флаг Telegram или жёсткая эвристика."""
    out = set()
    for p in chat.get("people") or []:
        if (p.get("tg") or {}).get("bot"):
            out.add(str(p.get("id")))
    coord = ((chat.get("social") or {}).get("coordination") or {})
    for x in coord.get("suspicious") or []:
        if int(x.get("score") or 0) >= BOT_SCORE_MIN:
            out.add(str(x.get("id")))
    return out


def drop_bot_accounts(chat):
    """Фильтр перед выводом: убрать ботов из профилей и подозрительных."""
    ids = bot_account_ids(chat)
    if not ids:
        return chat
    chat["people"] = [p for p in chat.get("people") or []
                      if str(p.get("id")) not in ids]
    coord = ((chat.get("social") or {}).get("coordination") or {})
    if coord:
        coord["suspicious"] = [x for x in coord.get("suspicious") or []
                               if str(x.get("id")) not in ids]
    chat["n_profiled"] = sum(1 for p in chat.get("people") or [] if p.get("b"))
    return chat


def drop_extreme_profiles(chat):
    """Скрыть профили, где >=2 черты BIG5/HEXACO равны 0 или 100."""
    for p in chat.get("people") or []:
        if not p.get("pr"):
            continue
        vals = list((p.get("b") or {}).values()) + list((p.get("hex") or {}).values())
        if sum(1 for v in vals if v in (0, 100)) >= 2:
            p.update({"pr": 0, "b": None, "b_ci": None, "hex": None,
                      "hex_ci": None, "le": None, "ar": None, "how": [],
                      "pt": "", "mbti": None, "cluster": None, "cl": None})
    chat["n_profiled"] = sum(1 for p in chat.get("people") or [] if p.get("b"))
    return chat


def prepare_chat_for_output(chat):
    """Привести чат к виду для панели: фильтр ботов, свежие тексты, чистая этика."""
    chat = drop_bot_accounts(chat)
    chat = drop_extreme_profiles(chat)
    for p in chat.get("people") or []:
        lim = p.get("limitations") or []
        p["limitations"] = [x for x in lim if "согласия на обработку" not in x.lower()
                            and "согласие на обработку" not in x.lower()]
        mbti = p.get("mbti")
        if isinstance(mbti, dict):
            mbti.pop("note", None)
            if mbti.get("type") in SOCIONICS:
                abbr, _full, nick = SOCIONICS[mbti["type"]]
                mbti["socio"] = f"{abbr} «{nick}»"
        if p.get("pt"):
            p["pt"] = portrait_text(p)
        # Лексические массивы нужны только внутри clusters.refresh(); в payload
        # панели они не попадают, но сохраняются между повторными refresh().
        p.pop("_tokens", None)
        p.pop("_ngrams", None)
    return chat

# Приблизительные аналоги MBTI в соционике. Это не взаимно однозначное
# соответствие: тип MBTI здесь — стиль коммуникации по BIG5/HEXACO, а не тест.
SOCIONICS = {
    "INTJ": ("ILI", "интуитивно-логический интроверт", "Критик"),
    "INTP": ("LII", "логико-интуитивный интроверт", "Логик"),
    "ENTJ": ("LIE", "логико-интуитивный экстраверт", "Предприниматель"),
    "ENTP": ("ILE", "интуитивно-логический экстраверт", "Новатор"),
    "INFJ": ("EII", "этико-интуитивный интроверт", "Гуманист"),
    "INFP": ("IEI", "интуитивно-этический интроверт", "Лирик"),
    "ENFJ": ("EIE", "этико-интуитивный экстраверт", "Дипломат"),
    "ENFP": ("IEE", "интуитивно-этический экстраверт", "Энтузиаст"),
    "ISTJ": ("LSI", "логико-сенсорный интроверт", "Инспектор"),
    "ISFJ": ("ISI", "сенсорно-этический интроверт", "Хранитель"),
    "ESTJ": ("LSE", "логико-сенсорный экстраверт", "Управляющий"),
    "ESFJ": ("ESE", "этико-сенсорный экстраверт", "Коммуникатор"),
    "ISTP": ("IST", "сенсорно-логический интроверт", "Мастер"),
    "ISFP": ("SEI", "сенсорно-этический интроверт", "Гурман"),
    "ESTP": ("SLE", "сенсорно-логический экстраверт", "Делец"),
    "ESFP": ("SEE", "сенсорно-этический экстраверт", "Политик"),
}

EMO = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\u2b00-\u2bff]")
LINE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\] \[ID: ([^\]]+)\] \[([^\]]*)\](?: \[Телефон: [^\]]*\])?(?: \[MSG:(\d+)\])?(?: \[REPLY:(\d+)\])? ?(.*)$")

CHANNELS = {"-1001200595041", "1200595041", "2122880839"}

STOP = set("""и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по
только ее мне было вот от меня еще нет о из ему теперь когда даже ну если уже или ни
быть был него до вас нибудь опять уж вам ведь там потом себя ничего ей может они тут
где есть надо ней для мы тебя их чем была сам чтоб без будто чего раз тоже себе под
будет ж тогда кто этот того потому этого какой совсем ним здесь этом один почти мой тем
чтобы нее сейчас были куда зачем всех никогда можно при наконец два об другой хоть после
над больше тот через эти нас про всего них какая много разве три эту моя впрочем хорошо
свою этой перед иногда лучше чуть том нельзя такой им более всегда конечно всю между это
который которые которая всё ещё её оно этот эта эти та те такой такая такое такие свой
своя свое свои мой моя мое мои твой наш ваша ваше их его ее очень просто вообще вроде
типа короче значит таких также тоже лишь даже пока тут там почему-то этот этого этим
них ними ими её него неё свой свою своей своих своим таки всё всем всеми всех
будет будут есть был была были ли бы как-то что-то кто-то где-то пусть ведь друг друга другу другом друге""".split())

LIWC = {
    "i": r"\bя\b|\bменя\b|\bмне\b|\bмой\b|\bмоя\b|\bмоё\b",
    "we": r"\bмы\b|\bнас\b|\bнам\b|\bнаш\b|\bнаши\b",
    "they": r"\bони\b|\bих\b|\bим\b|\bних\b",
    "you": r"\bвы\b|\bты\b|\bвас\b|\bтебя\b",
    "neg": r"\bне\b|\bнет\b|\bни\b|\bникогда\b|\bничего\b",
    "cog": r"\bдумаю\b|\bзнаю\b|\bпонимаю\b|\bсчитаю\b|\bкажется\b|\bпонятно\b|\bпредставляю\b",
    "cause": r"\bпотому\b|\bзначит\b|\bпоэтому\b|\bследовательно\b|\bиз-за\b",
    "cert": r"\bточно\b|\bконечно\b|\bочевидно\b|\bбезусловно\b|\bфакт\b|\bразумеется\b|\bясно\b",
    "doubt": r"\bвряд ли\b|\bвозможно\b|\bнаверное\b|\bможет быть\b|\bякобы\b|\bвроде\b",
    "swear": r"хуй|пизд|бля|ебан|ебал|мудак|дебил|идиот|дурак|туп[оа]|сволоч|мраз|гнид|урод|скотин|шлюх|пидор|гандон|хер|жоп|срать|говн",
    "aggr": r"убить|убива|расстрел|повесить|казн|уничтож|сжечь|взорв|резать|труп|мочить|ликвидир",
    "humor": r"😂|🤣|😏|хаха|ахах|лол|смешн|ржач|прикол|сарказ",
    "hope": r"надежд|верю|побед|освобод|восстанов|спасиб|согласен|прав[аы]\b|наконец",
    "anx": r"боюсь|страшно|тревог|паник|опасн|угроз|кошмар|жутк",
    "anger": r"бесит|злюсь|ненавиж|достал|задолбал|раздраж|ярост|достали",
    "social": r"люди|человек|общество|вместе|друз|семь|дет[ией]|жена|муж|народ",
    "money": r"деньг|доллар|рубл|евро|миллиард|бюджет|зарплат|цен[аы]|дорог|налог|тариф",
}
LIWC = {kk: re.compile(v) for kk, v in LIWC.items()}

OCT = {
    "PA": (r"\bдолжен\b|\bдолжны\b|\bобязан\b|\bнадо\b|\bприказ\b|\bделай\b|\bзамолчи\b|\bхватит\b|\bпрекрати\b", "Властный"),
    "BC": (r"\bя считаю\b|\bмоё мнение\b|\bочевидно\b|\bфакт\b|\bглупо\b|\bбред\b|\bчушь\b", "Уверенно-конкурентный"),
    "DE": (r"\bконечно\b|\bточно\b|\bсогласен\b|\bверно\b|\bправильно\b|\bименно\b", "Прямолинейно-агрессивный"),
    "FG": (r"\bспасибо\b|\bпомог\b|\bподдержк\b|\bвместе\b|\bдрузья\b|\bбрат\b|\bребята\b", "Сотрудничающий"),
    "HI": (r"\bизвини\b|\bпрости\b|\bпожалуйста\b|\bблагодар\b|\bрад\b|\bжаль\b", "Великодушный"),
    "JK": (r"\bнаверное\b|\bвозможно\b|\bне знаю\b|\bкак бы\b|\bвроде\b|\bможет\b", "Послушный"),
    "LM": (r"\bне могу\b|\bбоюсь\b|\bстыдно\b|\bвиноват\b|\bпростите\b|\bустал\b", "Застенчивый"),
    "NO": (r"\bсам\b|\bсами\b|\bвсё равно\b|\bпофиг\b|\bотстань\b|\bне лезь\b|\bплевать\b", "Независимый"),
}
OCT = {kk: (re.compile(v[0]), v[1]) for kk, v in OCT.items()}
OCT_ORDER = ["PA", "BC", "DE", "FG", "HI", "JK", "LM", "NO"]

# Лексические маркеры лояльности/антисистемной риторики — признаки осей
# «Конформность» и «Поляризация» в clusters.py.
LOYAL_RE = re.compile(
    r"\b(?:легитимн\w*|официальн\w*\s+власт\w*|законн\w*\s+власт\w*|"
    r"поддерж\w*\s+(?:власт\w*|правительств\w*|президент\w*|арми\w*)|"
    r"довер\w*\s+(?:власт\w*|президент\w*|правительств\w*)|"
    r"государственн\w*\s+(?:политик\w*|интерес\w*|целостност\w*)|"
    r"территориальн\w*\s+целостност\w*|суверенитет\w*|конституци\w*|"
    r"порядок\s+и\s+стабильност\w*|стабильност\w*|"
    r"служить\s+(?:стране|государств\w*|народу)|патриот\w*|"
    r"законопослушн\w*|не\s+наруша\w*\s+закон\w*|"
    r"выборы\s*[—-]\s*единственн\w*|"
    r"наш\w*\s+(?:президент\w*|правительств\w*|власт\w*))", re.I)
ANTI_RE = re.compile(
    r"\b(?:режим\w*|диктатур\w*|узурпац\w*|коррупц\w*|продажн\w*|"
    r"свергнуть|свержен\w*|революц\w*|сопротивлен\w*|партизан\w*|"
    r"саботаж\w*|коллаборант\w*|предател\w*|тцк|"
    r"насильн\w*\s+мобилизац\w*|против\s+власт\w*|"
    r"власть\s+имущ\w*|система\s+(?:гнил\w*|прогнил\w*)|"
    r"фальсификац\w*|репресс\w*|политзаключенн\w*|"
    r"закон\w*\s*[—-]\s*фикц\w*|выборов\s+не\s+будет|олигарх\w*)", re.I)

# Кластеры/profile-осей вынесены в clusters.py (шесть дихотомий).
CL_LABELS = {a["k"]: a["name"] for a in clusters.AXES}


TOPICS = {
    "Война и фронт": r"войн|фронт|всу|военн|ракет|дрон|бпла|обстрел|прилет|сво\b|мобилиз|тцк|арми|боев|снаряд|пво|удар|наступлен|окоп|плен|герань|шахед",
    "Политика и власть": r"путин|зеленск|трамп|власт|кремл|рад[аеу]|депутат|правительств|выбор|президент|мерц|каллас|лавров|песков|медведев|байден|конгресс|сенат",
    "Переговоры и мир": r"переговор|мирн|соглашен|уступк|договор|саммит|абу-даби|кушнер|уиткофф|мединск|перемири|конфликт",
    "Экономика и санкции": r"санкц|экономик|рубл|доллар|банк|тариф|инфляц|бюджет|налог|нефт|бензин|ставк|акци|утиль|ипотек|кредит",
    "Геополитика и Запад": r"сша|америк|европ|нато|ес\b|польш|германи|финлянд|китай|иран|британ|англи|прибалт|литв|эстони|молдов|венгри",
    "Язык, нация, история": r"украин|русск|язык|наци|бандер|истори|ссср|советск|народ|хохол|москал|мов[аеу]|майдан|крым|донбасс",
    "Быт, ЖКХ, газ": r"жкх|свет\b|электр|отоплен|вод[аы]\b|газ\b|тариф|ремонт|дорог|мост|город|квартир|зарплат|работ|пенси|врач|школ|больниц",
    "Спорт": r"спорт|хокке|футбол|олимпиад|чемпион|самбо|фигурн|турнир|сборн|медал",
    "Технологии и ИИ": r"nvidia|хуанг|искусственн|нейросет|чип|openai|claude|маск|starlink|старлинк|тесла|ии\b|gpu|дата-центр",
    "Культура и шоу": r"киркоров|концерт|фильм|сериал|шоу|артист|певец|культур|пугачев|григори|лещенко",
    "Религия": r"церк|православ|бог\b|религи|храм|патриарх|молитв|вер[аы]\b",
    "Криминал и теракты": r"теракт|убий|взрыв|покушен|фсб|набу|коррупц|взятк|похит|следств|суд\b|тюрьм|сизо",
}
TOPICS = {kk: re.compile(v) for kk, v in TOPICS.items()}
TOPIC_NAMES = list(TOPICS)

SUFFIXES = sorted(["ами", "ями", "ого", "его", "ому", "ему", "ыми", "ими", "ая", "яя",
                   "ое", "ее", "ой", "ей", "ых", "их", "ые", "ие", "ов", "ев", "ам", "ям",
                   "ом", "ем", "ах", "ях", "ы", "и", "а", "я", "о", "е", "у", "ю", "ь"],
                  key=len, reverse=True)


def stem(w: str) -> str:
    for suf in SUFFIXES:
        if len(w) - len(suf) >= 4 and w.endswith(suf):
            return w[:-len(suf)]
    return w


def top_distinctive(counter, overall, k=6, min_count=3):
    """Слова, которые чаще встречаются именно в этой теме, а не в чате вообще."""
    groups = {}
    for w, c in counter.items():
        st = stem(w)
        g = groups.setdefault(st, [0, Counter()])
        g[0] += c
        g[1][w] = c
    ranked = sorted(((st, g) for st, g in groups.items()
                     if g[0] >= min_count and not _junk_word(
                         g[1].most_common(1)[0][0])),
                    key=lambda sg: -(sg[1][0] / (overall.get(sg[0], 0) + 3)))
    return [g[1].most_common(1)[0][0] for _, g in ranked[:k]]


def is_service(text: str, uid: str) -> bool:
    t = text.strip()
    return (uid in CHANNELS
            or "Приветствуем вас в чате канала" in t or "max.ru/OpenUkraine" in t)


def parse_file(path):
    msgs = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        m = LINE.match(ln)
        if m:
            msgs.append({"ts": m.group(1), "uid": m.group(2), "name": m.group(3),
                         "text": m.group(6), "mid": m.group(4) or "",
                         "reply": m.group(5) or ""})
        elif msgs:
            msgs[-1]["text"] += "\n" + ln
    clean = []
    for m in msgs:
        m["text"] = m["text"].strip()
        if not m["text"] or is_service(m["text"], m["uid"]):
            continue
        m["day"] = m["ts"][:10]
        m["hour"] = int(m["ts"][11:13])
        m["len"] = len(m["text"])
        m["dt"] = datetime.strptime(m["ts"], "%Y-%m-%d %H:%M")
        clean.append(m)
    return clean


def topic_hits(text):
    low = text.lower()
    return [t for t, p in TOPICS.items() if p.search(low)]


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def attach_telegram_meta(chat, path):
    """Приклеивает MTProto-метаданные к чату и его авторам, без записи в data/."""
    if not chat:
        return chat
    meta = load_json(config.TG_META_DIR / f"{path.stem}.json", {})
    per = meta.get("per_user") or {}
    chat["tg"] = {
        "participants_count": meta.get("participants_count"),
        "fetched_messages": meta.get("fetched_messages"),
        "updated": meta.get("updated"),
    }
    for p in chat.get("people", []):
        row = per.get(str(p["id"])) or {}
        p["tg"] = row
        if row:
            limits = [x for x in (p.get("limitations") or [])
                      if "реакции и флаги пересылки" not in x.lower()]
            p["limitations"] = limits
            st = p.get("style")
            if isinstance(st, dict):
                st["reactions"] = sum(int(x[1]) for x in (row.get("reactions") or []))
        else:
            p["tg"] = {}
    # Метаданные влияют на ось «Влияние»: пересчитываем кластеры с реакциями.
    clusters.refresh(chat.get("people") or [], chat)
    return chat


def save_json(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def update_history(path, msgs):
    """Копит счётчики по дням: повторный сбор перезаписывает день, а не удваивает."""
    hp = path.with_suffix(".days.json")
    data = load_json(hp, {"days": {}})
    agg = {}
    for m in msgs:
        day = m["day"]
        uid = m["uid"]
        rec = agg.setdefault(day, {}).setdefault(uid, [0, 0])
        rec[0] += 1
        rec[1] += len(WORD2.findall(m["text"]))
    for day, users in agg.items():
        data["days"][day] = users
    if not READONLY:
        save_json(hp, data)

    cum = defaultdict(lambda: [0, 0])
    for users in data["days"].values():
        for uid, pair in users.items():
            cum[uid][0] += pair[0]
            cum[uid][1] += pair[1]
    return {u: [v[0], v[1]] for u, v in cum.items()}


def update_qualified(path, cum, names):
    """Порог 200 сообщений и 5000 слов за всё время; новички помечаются."""
    qp = path.with_suffix(".qual.json")
    prev = load_json(qp, {"qualified": {}, "names": {}})
    old = prev.get("qualified", {})
    today = datetime.now().strftime("%Y-%m-%d")
    qualified, new = {}, set()
    for uid, (cn, cw) in cum.items():
        if cn >= QUAL_MESSAGES and cw >= QUAL_WORDS:
            qualified[uid] = old.get(uid) or today
            if uid not in old:
                new.add(uid)
    merged = dict(prev.get("names", {}))
    merged.update({u: n for u, n in names.items() if n})
    if not READONLY:
        save_json(qp, {"qualified": qualified, "names": merged})
    return set(qualified), new, merged


def peak_window(hours):
    """Самый плотный двухчасовой интервал, например 19:00-21:00."""
    if not any(hours):
        return "—"
    best, start = -1, 0
    for h in range(24):
        value = hours[h] + hours[(h + 1) % 24]
        if value > best:
            best, start = value, h
    return f"{start:02d}:00-{(start + 2) % 24:02d}:00"


BIG_TEXT = {
    "E": ("пишет часто и легко идёт в контакт", "включается редко и держит дистанцию"),
    "A": ("старается не переходить на личности", "спорит резко, без смягчений"),
    "C": ("формулирует развёрнуто и по делу", "отвечает короткими репликами"),
    "N": ("тон тревожный, много отрицаний и оценок «всё плохо»", "тон ровный, без надрыва"),
    "O": ("широкий круг тем и лексики", "держится узкого набора тем"),
}


def portrait_text(p):
    if not p.get("b"):
        return ""
    b = p["b"]
    ordered = sorted(b, key=lambda k: -b[k])
    hi = [k for k in ordered if b[k] >= 65][:2]
    lo = [k for k in ordered if b[k] <= 35][:1]
    bits = []
    for k in hi:
        bits.append(BIG_TEXT[k][0])
    for k in lo:
        bits.append(BIG_TEXT[k][1])
    if p["q"] >= 35:
        bits.append("часто задаёт вопросы и уточняет")
    if p["hu"] >= 6:
        bits.append("охотно иронизирует")
    if p["sw"] >= 8 or p["ag"] >= 8:
        bits.append("лексика жёсткая, с матом и агрессией")
    if p["ce"] >= 10:
        bits.append("говорит категорично, без оговорок")
    if p["m"] >= 120:
        bits.append("пишет развёрнутые сообщения")
    topics = ", ".join(t[0].lower() for t in p.get("tp", [])[:2])
    tail = f" Чаще всего пишет про {topics}." if topics else ""
    win = p.get("win")
    tail += f" Обычно активен около {win} UTC." if win and win != "—" else ""
    head = ""
    if p.get("tier_name"):
        head = f"Уровень профиля: {p['tier_name']}; уверенность — {p.get('confidence', 'н/д')}. "
    hexv = p.get("hex") or {}
    if hexv:
        top_h = max(hexv, key=lambda k: hexv[k])
        head += f"В HEXACO заметнее всего {HEX_NAMES.get(top_h, top_h)}. "
    return (head + f"Ведущий стиль — {str(p.get('ar', 'смешанный')).lower()}. "
            + ("; ".join(bits[:5]).capitalize() + "." if bits else "")
            + tail).strip()


def substantive(text):
    """Сообщение пригодно для анализа профиля: больше трёх предложений."""
    parts = [p.strip() for p in re.split(r"[.!?…]+", text) if len(p.strip()) >= 8]
    return len(parts) > 3


def finalize_profiles(people, authors):
    """Собирает профили только для авторов, прошедших многоуровневый порог."""
    def no_profile(p):
        p.update({"pr": 0, "b": None, "b_ci": None, "hex": None, "hex_ci": None,
                  "le": None, "ar": None, "how": [], "pt": "", "mbti": None,
                  "cluster": None, "cl": None})

    prof = [p for p in people if p.get("valid")]
    if not prof:
        for p in people:
            no_profile(p)
        return []

    def scale(getter):
        vals = {p["id"]: getter(p) for p in prof}
        if authors < 5 or len(vals) < 3 or max(vals.values()) == min(vals.values()):
            # В маленьком чате перцентили неустойчивы: балл — абсолютный
            # баланс лексики относительно midline 50, а не ранг в чате.
            out = {}
            for p in prof:
                out[p["id"]] = max(0, min(100, round(50 + getter(p) / 2)))
            return out
        mn, mx = min(vals.values()), max(vals.values())
        return {k: 100 * (v - mn) / (mx - mn) for k, v in vals.items()}

    big = {k: scale(lambda p, kk=k: p["b_raw"][kk]) for k in "OCEAN"}
    hexa = {k: scale(lambda p, kk=k: p["hex_raw"][kk]) for k in "HEXACO"}

    for p in people:
        if not p.get("valid"):
            no_profile(p)
            continue
        p["pr"] = 1
        p["b"] = {kk: round(big[kk][p["id"]]) for kk in "OCEAN"}
        p["b_ci"] = {kk: psych.score_ci(p["b"][kk], p["b_hits"][kk]) for kk in "OCEAN"}
        p["hex"] = {kk: round(hexa[kk][p["id"]]) for kk in "HEXACO"}
        p["hex_ci"] = {kk: psych.score_ci(p["hex"][kk], p["hex_hits"][kk])
                       for kk in "HEXACO"}
        extremes = sum(1 for v in list(p["b"].values()) + list(p["hex"].values())
                       if v in (0, 100))
        if extremes >= 2:
            no_profile(p)
            continue
        octv = p.get("le") or {}
        mx_oct = max(octv.values()) if octv else 0
        mx_oct = mx_oct or 1
        p["le"] = {kk: round(100 * octv.get(kk, 0) / mx_oct) for kk in OCT_ORDER}
        if p.get("tier", 0) >= 2:
            mbti_type = ("E" if p["b"]["E"] >= 50 else "I") \
                + ("N" if p["b"]["O"] >= 62 else "S") \
                + ("T" if p["b"]["A"] <= 45 else "F") \
                + ("J" if p["b"]["C"] >= 55 else "P")
            abbr, socio_name, socio_nick = SOCIONICS[mbti_type]
            p["mbti"] = {
                "type": mbti_type,
                "socio": f"{abbr} «{socio_nick}»",
                "socio_full": f"{socio_name} ({socio_nick})",
            }

    prof = [p for p in prof if p.get("pr")]
    # Шесть дихотомий: радикальность, конформность, агрессия, догматизм,
    # поляризация, влияние. Ниже 10 000 слов кластер не назначается.
    clusters.refresh(people)

    oct_stats = {}
    for kk in OCT_ORDER:
        vals = [p["le"][kk] for p in prof if p["le"]]
        oct_stats[kk] = (statistics.mean(vals), statistics.pstdev(vals) or 1)

    for p in people:
        if not p["le"]:
            continue
        peak = max(OCT_ORDER,
                   key=lambda kk: (p["le"][kk] - oct_stats[kk][0]) / oct_stats[kk][1])
        p["ar"] = OCT[peak][1]
        rec = []
        if p["q"] >= 35:
            rec.append("задайте конкретный вопрос по теме — человек любит отвечать и уточнять")
        if p.get("hu", 0) >= 6:
            rec.append("допустима ирония: юмор здесь рабочий регистр общения")
        if p.get("sw", 0) >= 8 or p.get("ag", 0) >= 8:
            rec.append("не спорьте в лоб и не морализируйте — прямая конфронтация включает защиту")
        if p["m"] >= 120:
            rec.append("пишите развёрнуто, с аргументом и примером: короткие реплики не считаются позицией")
        else:
            rec.append("пишите коротко и по делу, без длинных вступлений")
        if p.get("ce", 0) >= 10:
            rec.append("опирайтесь на цифры и факты — общие слова считываются как демагогия")
        if p.get("n_topics", 0) >= 3:
            rec.append("предложите разобрать вопрос по пунктам — ценит структурный разговор")
        if p.get("ng", 0) >= 25:
            rec.append("начните с согласия в одном пункте, иначе разговор уйдёт в спор")
        p["how"] = rec[:4]
        p["pt"] = portrait_text(p)
    for p in people:
        if not p.get("pt"):
            p["pt"] = portrait_text(p) if p.get("b") else ""
    return prof


def analyse_msgs(msgs, cum=None, qualified=None, new_uids=None, qnames=None):
    n = len(msgs)
    by_user = Counter(m["uid"] for m in msgs)
    by_uid = defaultdict(list)
    for m in msgs:
        by_uid[m["uid"]].append(m)
    authors = len(by_user)
    k = max(1, round(authors * 0.10))
    top = by_user.most_common(min(k, 400))

    day_c = Counter(m["day"] for m in msgs)
    hour_c = Counter(m["hour"] for m in msgs)
    lens = sorted(m["len"] for m in msgs)
    bd = max(day_c.items(), key=lambda kv: kv[1])

    gap = 30 * 60
    episodes, cur = [], []
    for m in msgs:
        if cur and (m["dt"] - cur[-1]["dt"]).total_seconds() > gap:
            episodes.append(cur)
            cur = []
        cur.append(m)
    if cur:
        episodes.append(cur)
    ep_of = {}
    for i, ep in enumerate(episodes):
        for m in ep:
            ep_of[id(m)] = i

    tc = Counter()
    tw = defaultdict(Counter)
    all_words = Counter()
    for m in msgs:
        hits = topic_hits(m["text"])
        for t in hits:
            tc[t] += 1
        if hits:
            words_t = [w for w in WORD.findall(m["text"].lower())
                       if w not in STOP and not _junk_word(w)]
            all_words.update(words_t)
            for t in hits:
                tw[t].update(words_t)

    ow = Counter()
    for w, c in all_words.items():
        ow[stem(w)] += c

    lat = defaultdict(list)
    for i in range(len(msgs) - 1):
        a, b = msgs[i], msgs[i + 1]
        if a["uid"] != b["uid"]:
            lat[a["uid"]].append((b["dt"] - a["dt"]).total_seconds() / 60)

    names = {}
    for m in msgs:
        if m["name"] and m["uid"] not in names:
            names[m["uid"]] = m["name"]

    corpus = {
        "period": [msgs[0]["ts"], msgs[-1]["ts"]],
        "n_user": n,
        "n_authors": authors,
        "top_k": k,
        "share_top": round(100 * sum(c for _, c in top) / n, 1),
        "busiest": {"d": bd[0], "n": bd[1]},
        "night_share": round(100 * sum(hour_c.get(h, 0) for h in range(6)) / n, 1),
        "per_day": round(n / max(len(day_c), 1)),
        "ep_median": statistics.median(len(e) for e in episodes),
        "episodes": len(episodes),
        "ones": sum(1 for v in by_user.values() if v == 1),
        "median_per_author": statistics.median(by_user.values()),
        "top_author": {"name": names.get(top[0][0], ""), "n": top[0][1],
                       "share": round(100 * top[0][1] / n, 1)},
        "len": {"mean": round(statistics.mean(lens)), "median": statistics.median(lens),
                "p90": lens[int(.9 * len(lens))], "max": lens[-1]},
        "days": [{"d": d, "n": day_c[d]} for d in sorted(day_c)],
        "hours": [hour_c.get(h, 0) for h in range(24)],
        "topics": sorted(({"t": t, "n": tc.get(t, 0),
                           "pct": round(100 * tc.get(t, 0) / n, 1),
                           "w": top_distinctive(tw.get(t, Counter()), ow)} for t in TOPIC_NAMES),
                         key=lambda x: -x["n"]),
        "style": {
            "q": round(100 * sum(1 for m in msgs if "?" in m["text"]) / n, 1),
            "emoji": round(100 * sum(1 for m in msgs if EMO.search(m["text"])) / n, 1),
            "links": round(100 * sum(1 for m in msgs if "http" in m["text"] or "t.me" in m["text"]) / n, 1),
            "caps": round(100 * sum(1 for m in msgs if re.search(r"\b[А-ЯЁA-Z]{4,}\b", m["text"])) / n, 1),
            "swear": round(1000 * len(LIWC["swear"].findall(" ".join(m["text"] for m in msgs).lower()))
                           / max(len(WORD.findall(" ".join(m["text"] for m in msgs).lower())), 1), 2),
        },
    }

    if cum is None:
        cum = {}
        for m in msgs:
            rec = cum.setdefault(m["uid"], [0, 0])
            rec[0] += 1
            rec[1] += len(WORD2.findall(m["text"]))
        qualified = {u for u, (cn, cw) in cum.items()
                     if cn >= QUAL_MESSAGES and cw >= QUAL_WORDS}
        new_uids = set()

    names = dict(qnames or {})
    for m in msgs:
        if m["name"]:
            names[m["uid"]] = m["name"]

    if authors < 3:
        qualified, new_uids = set(), set()

    total_cum = sum(v[0] for v in cum.values()) or 1
    qual = [u for u in cum if u in qualified]
    qual.sort(key=lambda u: -cum[u][0])

    people = []
    for uid in qual:
        mm_all = by_uid.get(uid, [])
        mm = [m for m in mm_all if substantive(m["text"])]
        snap = len(mm)
        text = "\n".join(m["text"] for m in mm)
        low = text.lower()
        words = WORD.findall(low)
        nw = max(len(words), 1)
        wc = Counter(w for w in words if w not in STOP and not _junk_word(w))
        hours = Counter(m["hour"] for m in mm)
        lens_p = [m["len"] for m in mm]
        tcc = Counter()
        for m in mm:
            for t in topic_hits(m["text"]):
                tcc[t] += 1
        octv = {kk: round(1000 * len(p.findall(low)) / nw, 2)
                for kk, (p, _) in OCT.items()}
        cn, cw = cum[uid]
        p_in = {
            "id": uid, "n": names.get(uid, ""),
            "c": cn, "w": cw, "snap": snap, "an": snap, "snap_all": len(mm_all),
            "s": round(100 * cn / total_cum, 1),
            "ch": round(100 * sum(lens_p) / max(sum(m["len"] for m in msgs), 1), 1)
                  if mm else 0,
            "m": statistics.median(lens_p) if lens_p else 0,
            "av": round(statistics.mean(lens_p)) if lens_p else 0,
            "d": len({m["day"] for m in mm}),
            "ni": round(100 * sum(c for h, c in hours.items() if 0 <= h <= 5) / snap, 1)
                  if snap else 0,
            "q": round(100 * sum(1 for m in mm if "?" in m["text"]) / snap, 1)
                 if snap else 0,
            "em": round(100 * sum(1 for m in mm if EMO.search(m["text"])) / snap, 1)
                  if snap else 0,
            "cp": round(100 * sum(1 for m in mm if re.search(r"\b[А-ЯЁA-Z]{4,}\b", m["text"]))
                        / snap, 1) if snap else 0,
            "ep": len({ep_of[id(m)] for m in mm}),
            "rt": round(statistics.median(lat[uid]), 1) if lat.get(uid) else None,
            "pk": [h for h, _ in hours.most_common(3)] if hours else [],
            "win": peak_window([hours.get(h, 0) for h in range(24)]),
            "h": [hours.get(h, 0) for h in range(24)],
            "w6": [[w, c] for w, c in wc.most_common(6)],
            "tp": [[t, round(100 * c / snap)] for t, c in tcc.most_common(3)] if snap else [],
            "le": octv,
            "liwc": {kk: round(1000 * len(p.findall(low)) / nw, 1)
                     for kk, p in LIWC.items()},
            "sw": round(1000 * len(LIWC["swear"].findall(low)) / nw, 1),
            "ag": round(1000 * len(LIWC["aggr"].findall(low)) / nw, 1),
            "ce": round(1000 * len(LIWC["cert"].findall(low)) / nw, 1),
            "ng": round(1000 * len(LIWC["neg"].findall(low)) / nw, 1),
            "hu": round(1000 * len(LIWC["humor"].findall(low)) / nw, 1),
            "ttr": round(len(set(words)) / nw, 3),
            "n_topics": sum(1 for c in tcc.values() if 100 * c / max(snap, 1) >= 10),
            "new": 1 if uid in new_uids else 0,
            "loy": round(1000 * len(LOYAL_RE.findall(low)) / nw, 1) if nw else 0,
            "ant": round(1000 * len(ANTI_RE.findall(low)) / nw, 1) if nw else 0,
        }
        if cn >= 50 and cw >= TIER_BASE:
            p_in.update(psych.enrich_person(mm_all))
        else:
            p_in.update(psych.skip_person(cw))
        people.append(p_in)

    corpus["qualified"] = len(qualified)
    corpus["hidden"] = max(0, k - sum(1 for u, _ in top if u in qualified))
    corpus["cum_messages"] = total_cum
    return corpus, people, finalize_profiles(people, authors), msgs


def semantic_analysis(msgs):
    """Ключевые термины, связки, кластеры, сеть и эмоциональный профиль."""
    texts = [m["text"] for m in msgs if len(m["text"]) >= 15]
    if len(texts) < 30:
        return None

    docs, tok_docs = [], []
    df = Counter()
    surface = defaultdict(Counter)
    for t in texts:
        toks = []
        for raw in WORD.findall(t.lower()):
            if raw in STOP or _junk_word(raw):
                continue
            st = stem(raw)
            toks.append(st)
            surface[st][raw] += 1
        tok_docs.append(toks)
        docs.append(t)
        for w in set(toks):
            df[w] += 1
    canon = {st: surface[st].most_common(1)[0][0] for st in surface}

    vocab = {w for w, c in df.items() if c >= 3 and len(w) >= 4}
    N = len(docs)
    idf = {w: math.log(N / df[w]) for w in vocab}

    tf_sum = Counter()
    for toks in tok_docs:
        for w in toks:
            if w in vocab:
                tf_sum[w] += 1
    terms = [{"w": canon.get(w, w), "n": c, "s": round(c * idf[w], 1)}
             for w, c in sorted(tf_sum.items(), key=lambda kv: -(kv[1] * idf[kv[0]]))[:28]]

    # устойчивые связки
    bg = Counter()
    uni = Counter()
    for toks in tok_docs:
        seq = [w for w in toks if w in vocab]
        uni.update(seq)
        for a, b in zip(seq, seq[1:]):
            bg[(a, b)] += 1
    total_bg = max(sum(bg.values()), 1)
    colloc = []
    for (a, b), c in bg.most_common(200):
        if c < 4:
            continue
        pmi = math.log((c / total_bg) / ((uni[a] / total_bg) * (uni[b] / total_bg) + 1e-9))
        colloc.append({"a": canon.get(a, a), "b": canon.get(b, b),
                       "n": c, "pmi": round(pmi, 1)})
    colloc.sort(key=lambda x: -(x["n"] * max(x["pmi"], 0)))
    colloc = colloc[:18]

    # кластеры: k-means по tf-idf
    vecs, vdocs = [], []
    for t, toks in zip(docs, tok_docs):
        tf = Counter(w for w in toks if w in vocab)
        if sum(tf.values()) < 4:
            continue
        v = {w: (1 + math.log(c)) * idf[w] for w, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1
        vecs.append({w: x / norm for w, x in v.items()})
        vdocs.append(t)
    # Для больших чатов кластеризуем выборку: качество подписей почти не меняется,
    # а k-means не превращается в многосекундную операцию.
    if len(vecs) > 4000:
        sample_rnd = random.Random(42)
        keep = sorted(sample_rnd.sample(range(len(vecs)), 4000))
        vecs = [vecs[i] for i in keep]
        vdocs = [vdocs[i] for i in keep]
    k = min(6, max(2, len(vecs) // 60))
    rnd = random.Random(42)

    def dist(a, b):
        return 1 - sum(x * b.get(w, 0) for w, x in a.items())

    if len(vecs) >= k * 3:
        cent = [dict(rnd.choice(vecs)) for _ in range(k)]
        for _ in range(25):
            groups = [[] for _ in range(k)]
            for i, v in enumerate(vecs):
                j = min(range(k), key=lambda c: dist(v, cent[c]))
                groups[j].append(i)
            new = []
            for j, g in enumerate(groups):
                if not g:
                    new.append(cent[j])
                    continue
                acc = Counter()
                for i in g:
                    for w, x in vecs[i].items():
                        acc[w] += x
                norm = math.sqrt(sum(x * x for x in acc.values())) or 1
                new.append({w: x / norm for w, x in acc.items()})
            if all(dist(new[j], cent[j]) < 1e-4 for j in range(k)):
                cent = new
                break
            cent = new
        groups = [[] for _ in range(k)]
        for i, v in enumerate(vecs):
            j = min(range(k), key=lambda c: dist(v, cent[c]))
            groups[j].append(i)
        clusters = []
        for j, g in enumerate(groups):
            if not g:
                continue
            top = sorted(cent[j].items(), key=lambda kv: -kv[1])[:5]
            sample = ""
            for i in sorted(g, key=lambda i: -len(vdocs[i]))[:8]:
                if 80 <= len(vdocs[i]) <= 240:
                    sample = re.sub(r"\s+", " ", vdocs[i])
                    break
            if not sample:
                sample = re.sub(r"\s+", " ", vdocs[g[0]])[:200]
            clusters.append({"share": round(100 * len(g) / len(vecs), 1),
                             "n": len(g),
                             "terms": [canon.get(w, w) for w, _ in top],
                             "sample": sample})
        clusters.sort(key=lambda c: -c["share"])
    else:
        clusters = []

    # сеть совместной встречаемости
    net_terms = [t["w"] for t in terms[:18]]
    idx = {w: i for i, w in enumerate(net_terms)}
    co = Counter()
    for toks in tok_docs:
        present = {w for w in toks if w in idx}
        for a in present:
            for b in present:
                if a < b:
                    co[(a, b)] += 1
    edges = [{"a": canon.get(a, a), "b": canon.get(b, b), "n": c}
             for (a, b), c in co.most_common(40) if c >= 3]
    nodes = [{"w": canon.get(w, w), "n": unison} for w, unison in
             ((w, sum(1 for toks in tok_docs if w in toks)) for w in net_terms)]

    # эмоциональный профиль
    joined = " ".join(texts).lower()
    nw = max(len(WORD.findall(joined)), 1)
    emo = {k: round(1000 * len(LIWC[k].findall(joined)) / nw, 1)
           for k in ("humor", "hope", "anger", "anx", "swear", "neg")}

    # семантические поля: доля токенов по словарям тем
    fields = Counter()
    for t, toks in zip(docs, tok_docs):
        hit = set()
        for name, pat in TOPICS.items():
            if pat.search(t.lower()):
                hit.add(name)
        for name in hit:
            fields[name] += len(toks)
    total_fields = sum(fields.values()) or 1
    fields = [{"t": t, "pct": round(100 * c / total_fields, 1)}
              for t, c in fields.most_common(6)]

    return {"terms": terms, "collocations": colloc, "clusters": clusters,
            "net": {"nodes": nodes, "edges": edges}, "emotions": emo, "fields": fields}


def _pearson(xs, ys):
    n = len(xs)
    if n < 4:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx == 0 or vy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(vx * vy)


def _plural(n, one, few, many):
    a, b = abs(n) % 100, abs(n) % 10
    if 10 < a < 20:
        return many
    if 1 < b < 5:
        return few
    if b == 1:
        return one
    return many


def _strength(r):
    a = abs(r)
    return "сильная" if a >= 0.6 else ("умеренная" if a >= 0.3 else "слабая")


def build_insights(corpus, people, prof, cum, qualified, sem):
    """Шесть ключевых карточек вкладки «Инсайты», без технических терминов."""
    items = []

    if corpus["n_authors"] <= 2:
        concentration = ("Все сообщения идут от одного источника: это канал, а не чат. "
                         "Концентрация здесь максимальная по определению.")
    else:
        concentration = (f"{corpus['share_top']}% сообщений дают {corpus['top_k']} "
                         f"{_plural(corpus['top_k'], 'автор', 'автора', 'авторов')} "
                         f"из топ-10%. После порога {QUAL_WORDS} слов "
                         f"в панели осталось {corpus['qualified']} человек.")
    items.append({"t": "Концентрация внимания", "v": f"{corpus['share_top']}%",
                  "d": concentration})

    new_count = sum(1 for p in people if p.get("new"))
    if corpus["n_authors"] <= 2:
        threshold_text = "Это канал: персональный порог к нему не применяется."
        threshold_value = "0"
    elif not qualified:
        threshold_text = ("Пока никто не добрал нужный объём. Счётчики копятся, "
                          "после следующих сборов список пополнится.")
        threshold_value = "0"
    else:
        threshold_value = str(len(qualified))
        threshold_text = (f"В этом сборе порог впервые прошли {new_count} человек."
                          if new_count else "Новых в этом сборе нет.")
    items.append({"t": "Порог активности", "v": threshold_value,
                  "d": (f"Столько участников набрали {QUAL_WORDS} слов за всё время сбора. "
                        + threshold_text)})

    win = peak_window(corpus["hours"])
    if win != "—":
        start_h = int(win[:2])
        share = 100 * (corpus["hours"][start_h] + corpus["hours"][(start_h + 1) % 24]) / corpus["n_user"]
        items.append({"t": "Пик активности", "v": win,
                      "d": (f"Самый плотный двухчасовой интервал: в нём написано "
                            f"{share:.0f}% сообщений.")})

    items.append({"t": "Ночная активность", "v": f"{corpus['night_share']}%",
                  "d": (f"Доля сообщений с 00:00 до 06:00 по всему чату — "
                        f"{corpus['night_share']}%. Это позволяет оценить, насколько "
                        f"аудитория растянута по часовым поясам.")})

    topics = [t for t in corpus["topics"] if t["pct"] > 0]
    if topics:
        top = topics[0]
        items.append({"t": "Главная тема", "v": f"{top['pct']}%",
                      "d": (f"«{top['t']}» — самая частая тема; на неё приходится "
                            f"{top['pct']}% сообщений.")})
    else:
        items.append({"t": "Главная тема", "v": "—",
                      "d": "Темы не определились: слишком мало текста."})

    if sem and sem.get("clusters"):
        c = sem["clusters"][0]
        terms = [t for t in c["terms"] if not _junk_word(t)][:4]
        items.append({"t": "Крупнейший смысловой кластер", "v": f"{c['share']}%",
                      "d": (f"Объединяет {c['n']} сообщений вокруг слов "
                            f"{', '.join(terms) if terms else 'без устойчивых слов'}.")})
    else:
        items.append({"t": "Крупнейший смысловой кластер", "v": "—",
                      "d": "Смысловые кластеры не определились."})

    return items

BIG_LABELS = {"E": "Экстраверсия", "A": "Доброжелательность",
              "C": "Добросовестность", "N": "Нейротизм", "O": "Открытость опыту"}


def _slug(text, fallback="person"):
    value = re.sub(r"[^\w\-]+", "-", (text or "").lower(), flags=re.UNICODE).strip("-")
    return (value[:56].strip("-") or fallback)


def _md(text):
    value = str(text).replace("\r", " ").replace("\n", " ").strip()
    value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for ch in "\\`*_{}[]|":
        value = value.replace(ch, "\\" + ch)
    return value


def _person_report(item, period):
    p = item["primary"]
    cl = p.get("cluster") or {}
    chats = item["entries"]
    lines = [f"# {_md(item['name'])}", "",
             (f"**Telegram:** [@{item['username']}](https://t.me/{item['username']})"
              if item.get("username") else f"**Telegram ID:** {item['uid']}"),
             f"**Кластер:** {_md(cl.get('name', 'не определён'))} "
             f"({_md(cl.get('code', ''))}) — {_md(cl.get('short', ''))}",
             f"**Период:** {_md(period)} UTC",
             f"**Всего:** {item['messages']} сообщений · {item['words']} слов · "
             f"{len(chats)} {('чат' if len(chats) == 1 else 'чата' if len(chats) < 5 else 'чатов')}",
             ""]
    if len(chats) > 1:
        lines += [f"**Чаты:** " + ", ".join(
            f"{_md(e['title'])} ({e['p'].get('c', 0)})" for e in chats), ""]

    lines += ["## Результаты анализа", "",
              f"- Сообщений за всё время сбора: **{item['messages']}**",
              f"- Из них для анализа (4+ предложения): **{item['analysis_messages']}**",
              f"- Слов: **{item['words']}**",
              f"- Дней с сообщениями: **{item['days']}**",
              f"- Медиана длины: **{item['median']}** символов",
              f"- Вопросы: **{item['q']}%** · ночью: **{item['ni']}%** · "
              f"эмодзи: **{item['em']}%**",
              f"- Часы активности (UTC): **{item['win']}**",
              f"- Реакция в основном чате: **{item['rt']} мин**",
              ""]
    if cl:
        lines += [f"**{_md(cl.get('brief', ''))}**"]
        if cl.get("note"):
            lines.append(f"_{_md(cl['note'])}_")
        axes = cl.get("axes") or {}
        axis_text = ", ".join(
            f"{CL_LABELS.get(k, k)} {float(axes.get(k, 0)):+.2f}σ"
            for k in clusters.AXIS_KEYS)
        lines.append(f"Кластер: **{_md(cl.get('code', ''))} · "
                     f"{_md(cl.get('name', ''))}**, размер группы — "
                     f"{cl.get('size', 0)}. Оси (z-score внутри чата): {_md(axis_text)}.")
        lines.append(f"Уверенность метки: {_md(cl.get('confidence', '—'))}. "
                     f"Рекомендация: {_md(cl.get('rec', ''))}. "
                     f"Кластер и Big Five взяты из основного чата: "
                     f"{_md(chats[0]['title'])}.")
    if p.get("pt"):
        lines += ["", p["pt"]]
    if p.get("beliefs"):
        lines += ["", "**Убеждения (реконструкция по тексту):** " + _md(p["beliefs"])]
    if p.get("b"):
        lines += ["", "**Big Five (относительно группы):** " +
                  ", ".join(f"{BIG_LABELS[k]} {v}" for k, v in p["b"].items())]
    if p.get("le"):
        top_oct = sorted(p["le"].items(), key=lambda kv: -kv[1])[:3]
        lines += ["**Лири:** " + ", ".join(f"{OCT[k][1]} {v}" for k, v in top_oct)]
    if item["topics"]:
        lines += ["**Темы:** " + ", ".join(f"{_md(t)} {pct}%"
                                           for t, pct in item["topics"])]
    if item["words_top"]:
        lines += ["**Частые слова:** " + ", ".join(
            f"{_md(w)} ({n})" for w, n in item["words_top"])]
    if p.get("how"):
        lines += ["", "### Как начинать разговор", ""]
        lines += [f"- {_md(h)}" for h in p["how"]]

    lines += ["", "## Чаты", "",
              "| Чат | Сообщений | Слов | Кластер |",
              "|---|---:|---:|---|"]
    for e in chats:
        ec = (e["p"].get("cluster") or {})
        lines.append(f"| {_md(e['title'])} | {e['p'].get('c', 0)} | "
                     f"{e['p'].get('w', 0)} | {_md(ec.get('name', '—'))} |")

    lines += ["", "## История сообщений", "",
              f"Всего постов: **{len(item['posts'])}**.", ""]
    current_day = None
    for m, chat_title in item["posts"]:
        day, hm = m["ts"][:10], m["ts"][11:16]
        if day != current_day:
            lines += [f"### {day}", ""]
            current_day = day
        lines.append(f"- **{hm}** · *{_md(chat_title)}* — {_md(m['text'])}")
    lines += ["", "---", "",
              "Профиль агрегирован по всем собранным чатам. Кластер и Big Five "
              "взяты из чата с наибольшей активностью этого человека — это "
              "эвристика по тексту и прокси, не СМИЛ и не диагноз. Не использовать "
              "для давления, манипуляции и кадровых решений.", ""]
    return "\n".join(lines)


def write_people_global(chats, data_dir):
    """Один профиль на человека across all chats.

    Пишет файлы напрямую в people Synapse без временных папок и резервных копий.
    Устаревшие *.md, которых нет в текущем наборе, удаляются из этой папки.
    """
    root = Path(getattr(config, "PEOPLE_DIR", Path(data_dir).parent / "people"))
    root.mkdir(parents=True, exist_ok=True)

    by_uid = {}
    for data in chats:
        path = Path(data_dir) / f"{data['name']}.txt"
        meta = load_json(path.with_suffix(".meta.json"), {})
        title = meta.get("title") or data["name"]
        msgs = parse_file(path)
        by_uid_msgs = defaultdict(list)
        for m in msgs:
            by_uid_msgs[m["uid"]].append(m)
        for p in data["people"]:
            if not p.get("pr"):
                continue
            uid = str(p["id"])
            by_uid.setdefault(uid, []).append({
                "data": data, "p": p, "title": title,
                "msgs": by_uid_msgs.get(uid, []),
                "username": p.get("un") or "",
            })

    items = []
    for uid, entries in by_uid.items():
        entries.sort(key=lambda e: -e["p"].get("c", 0))
        primary = entries[0]["p"]
        posts = []
        for e in entries:
            for m in e["msgs"]:
                posts.append((m, e["title"]))
        posts.sort(key=lambda x: x[0]["ts"])
        if not posts:
            continue
        total = len(posts)
        days = len({m["day"] for m, _ in posts})
        lens = [m["len"] for m, _ in posts]
        tc = Counter()
        wc = Counter()
        hours = Counter()
        for m, _ in posts:
            hours[m["hour"]] += 1
            for t in topic_hits(m["text"]):
                tc[t] += 1
            wc.update(w for w in WORD.findall(m["text"].lower())
                      if w not in STOP and w not in EXTRA_STOP and len(w) >= 4)
        topics = [(t, round(100 * c / total))
                  for t, c in tc.most_common(5)]
        words_top = wc.most_common(8)
        q = round(100 * sum(1 for m, _ in posts if "?" in m["text"]) / total, 1)
        ni = round(100 * sum(1 for m, _ in posts if m["hour"] <= 5) / total, 1)
        em = round(100 * sum(1 for m, _ in posts if EMO.search(m["text"])) / total, 1)
        rt = primary.get("rt")
        username = next((e.get("username") for e in entries if e.get("username")), "").strip()
        if username.startswith("@"):
            username = username[1:]
        if not username:
            raw_name = primary.get("n") or ""
            if raw_name.startswith("@"):
                username = raw_name[1:].strip()
        items.append({
            "uid": uid, "name": primary.get("n") or "аноним",
            "username": username,
            "primary": primary, "entries": entries, "posts": posts,
            "messages": sum(e["p"].get("c", 0) for e in entries),
            "analysis_messages": sum(e["p"].get("an", 0) for e in entries),
            "words": sum(e["p"].get("w", 0) for e in entries),
            "days": days, "median": round(statistics.median(lens)),
            "q": q, "ni": ni, "em": em,
            "rt": ("<1" if isinstance(rt, (int, float)) and rt < 1 else
                   (rt if rt is not None else "—")),
            "win": peak_window([hours.get(h, 0) for h in range(24)]),
            "topics": topics, "words_top": words_top,
        })

    items.sort(key=lambda x: -x["messages"])
    limit = max(0, getattr(config, "PEOPLE_LIMIT", 0))
    if limit:
        items = items[:limit]

    period_start = min(p[0]["ts"] for it in items for p in it["posts"]) if items else ""
    period_end = max(p[0]["ts"] for it in items for p in it["posts"]) if items else ""
    period = f"{period_start} — {period_end}" if items else "нет данных"

    def _clean_name(value):
        value = str(value or "").strip()
        value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", value)
        value = re.sub(r"\s+", " ", value).strip(" .")
        return value[:80].strip(" .")

    rows = []
    used = set()

    def _fname_for(item):
        # Приоритет: имя из профиля → @username → ID.
        name = _clean_name(item.get("name"))
        if name.casefold() in ("", "аноним", "anonymous", "неизвестно", "unknown"):
            name = ""
        uname = _clean_name(item.get("username"))
        candidates = [name, f"@{uname}" if uname else "", str(item["uid"])]
        for base in candidates:
            if not base:
                continue
            candidate = f"{base}.md"
            if candidate.casefold() not in used:
                used.add(candidate.casefold())
                return candidate
            # Одинаковые имена: добавляем номер, не теряя имя.
            n = 2
            while f"{base}-{n}.md".casefold() in used:
                n += 1
            candidate = f"{base}-{n}.md"
            used.add(candidate.casefold())
            return candidate
        return f"{item['uid']}.md"

    current_files = {"index.md"}
    for rank, item in enumerate(items, 1):
        fname = _fname_for(item)
        current_files.add(fname)
        target = root / fname
        content = _person_report(item, period)
        # Перезаписываем только изменившиеся файлы, без временных папок.
        try:
            old = target.read_text(encoding="utf-8")
        except OSError:
            old = None
        if old != content:
            target.write_text(content, encoding="utf-8")
        cl = item["primary"].get("cluster") or {}
        rows.append(f"| {rank} | {_md(item['name'])} | "
                    f"{_md(cl.get('name', '—'))} | {item['messages']} | "
                    f"{item['words']} | {len(item['entries'])} | "
                    f"[{fname}]({fname}) |")

    index = ["# People", "",
             "Агрегированные профили людей по всем собранным чатам. "
             "Один человек — один файл, без привязки к папке чата. "
             "Имя файла — имя из профиля; если оно пустое или недопустимо — "
             "@username, иначе ID.", "",
             f"**Людей:** {len(items)} · **Период:** {_md(period)} UTC", "",
             "| # | Участник | Кластер | Сообщений | Слов | Чатов | Файл |",
             "|---:|---|---|---:|---:|---:|---|"]
    index += rows if rows else ["| — | Пока нет профилей | — | — | — | — | — |"]
    index += ["", "Кластер и Big Five берутся из чата с наибольшей активностью "
              "человека; метрики и посты агрегированы по всем чатам.", ""]
    index_text = "\n".join(index)
    index_path = root / "index.md"
    try:
        old_index = index_path.read_text(encoding="utf-8")
    except OSError:
        old_index = None
    if old_index != index_text:
        index_path.write_text(index_text, encoding="utf-8")

    # Удаляем только устаревшие markdown-файлы профилей в корне папки.
    for p in root.glob("*.md"):
        if p.name not in current_files:
            try:
                p.unlink()
            except OSError as e:
                print(f"  people: не удалось удалить {p.name}: {e}")



MENTION_RE = re.compile(r"@([A-Za-z0-9_]{3,32})")
POS_RE = re.compile(
    r"\b(?:хорош|спасиб|побед|поддерж|надежд|рад|люб|сильн|правильн|успех|"
    r"помощ|мир|свобод|добр|крут|молодц|слав|здоров|интересн|полезн|согласен|"
    r"вірн|добре|дякую|перемог|підтримк|наді|любл|успіх|допомог|цікав|корисн|"
    r"згоден)\w*", re.I)
NEG_RE = re.compile(
    r"\b(?:плох|ужас|войн|смерт|убий|коррупц|предател|позор|страх|ненавист|"
    r"проблем|кризис|разруш|бол|потер|агресс|обман|врань|глуп|туп|зрад|"
    r"війн|смерт|вбив|корупц|ганьб|страх|ненавист|проблем|криз|руйн|біл|"
    r"втрат|агрес|обман|брехн|дурн)\w*", re.I)
TARGETS = {
    "Власть / Зеленский": re.compile(
        r"власт|зеленск|офис президент|опзж|депутат|правительств|кабмин", re.I),
    "Россия / Путин": re.compile(
        r"росси|путин|кремл|рф\b|москв", re.I),
    "Украина / ВСУ": re.compile(
        r"украин|всу|арми|фронт|киев|київ", re.I),
    "Запад / НАТО": re.compile(
        r"запад|нато|сша|америк|европ|ес\b", re.I),
    "Мобилизация / ТЦК": re.compile(
        r"мобилизац|тцк|военком|призыв", re.I),
    "Переговоры / мир": re.compile(
        r"переговор|мирн|перемири|соглашен|саммит", re.I),
}
EVIDENCE_RE = re.compile(
    r"https?://|t\.me|потому|поэтому|следовательно|факт|источник|данн|цифр|"
    r"например|аргумент|доказ|тому що|отже|факт|джерел|даних|цифр|наприклад|"
    r"аргумент|довед", re.I)
MONOLOGUE_GAP = 600  # секунд: сообщения рядом в одной сцене


def _sentiment_hits(text):
    low = text.lower()
    pos = len(POS_RE.findall(low))
    neg = len(NEG_RE.findall(low))
    score = (pos - neg) / (pos + neg + 1)
    return pos, neg, score


def _tone(score):
    return "позитив" if score > 0.15 else ("негатив" if score < -0.15 else "нейтрально")


def _tone_counts(pos, neg):
    if pos >= neg + 1.5:
        return "позитив"
    if neg >= pos + 1.5:
        return "негатив"
    return "нейтрально"


def _literacy_stats(msgs):
    n = len(msgs)
    if not n:
        return None
    sentence = sum(1 for m in msgs if re.search(r"[.!?…]\s*$", m["text"]))
    caps = sum(1 for m in msgs if re.match(r"^[A-ZА-ЯЁІЇЄҐ]", m["text"]))
    space_before = sum(1 for m in msgs if re.search(r"\s+[,.!?;:]", m["text"]))
    repeats = sum(1 for m in msgs if re.search(r"(.)\1{2,}", m["text"]))
    mixed = sum(1 for m in msgs if re.search(
        r"[A-Za-z]+[А-Яа-яЁёІіЇїЄєҐґ]|[А-Яа-яЁёІіЇїЄєҐґ]+[A-Za-z]", m["text"]))
    no_vowel = sum(1 for m in msgs if any(
        len(w) >= 4 and re.fullmatch(r"[А-Яа-яЁёІіЇїЄєҐґ]+", w)
        and not re.search(r"[аеёиоуыэюяіїє]", w, re.I)
        for w in WORD.findall(m["text"].lower())))
    short = sum(1 for m in msgs if m["len"] < 15)
    score = 100 * (0.25 * sentence / n + 0.20 * caps / n
                   + 0.20 * (1 - space_before / n)
                   + 0.15 * (1 - repeats / n)
                   + 0.10 * (1 - mixed / n)
                   + 0.10 * (1 - no_vowel / n))
    return {
        "score": round(score),
        "n": n,
        "sentence": round(100 * sentence / n, 1),
        "caps": round(100 * caps / n, 1),
        "space_before": round(100 * space_before / n, 1),
        "repeats": round(100 * repeats / n, 1),
        "mixed": round(100 * mixed / n, 1),
        "no_vowel": round(100 * no_vowel / n, 1),
        "short": round(100 * short / n, 1),
    }


def _network(msgs, people):
    prof = [p for p in people if p.get("pr")]
    if len(prof) < 2:
        return {"nodes": [], "edges": [], "leaders": [], "groups": []}
    top = sorted(prof, key=lambda p: -p.get("c", 0))[:40]
    by_id = {str(p["id"]): p for p in top}
    ids = set(by_id)
    unames = {str(p.get("un", "")).lower(): str(p["id"])
              for p in top if p.get("un")}
    edges = defaultdict(Counter)
    mentions = Counter()
    replies = Counter()
    mid_uid = {str(m.get("mid")): m["uid"] for m in msgs if m.get("mid")}

    # Reply-граф Telegram: сообщение → автор сообщения, на которое ответили.
    for m in msgs:
        sid = m["uid"]
        target = mid_uid.get(str(m.get("reply") or ""))
        if target and target != sid and sid in ids and target in ids:
            edges[sid][target] += 5
            replies[target] += 1

    for m in msgs:
        sid = m["uid"]
        if sid not in ids:
            continue
        for u in MENTION_RE.findall(m["text"]):
            target = unames.get(u.lower())
            if target and target != sid and target in ids:
                edges[sid][target] += 3
                mentions[target] += 1

    # Совместная активность: разные авторы в пределах 10 минут.
    prev = None
    for m in msgs:
        if m["uid"] not in ids:
            continue
        if prev and prev["uid"] in ids and prev["uid"] != m["uid"]:
            if (m["dt"] - prev["dt"]).total_seconds() <= MONOLOGUE_GAP:
                edges[prev["uid"]][m["uid"]] += 1
        prev = m

    und = defaultdict(Counter)
    for a, row in edges.items():
        for b, w in row.items():
            und[a][b] += w
            und[b][a] += w

    max_messages = max((p.get("c", 0) for p in top), default=1) or 1
    scored = []
    for uid, p in by_id.items():
        degree = sum(und[uid].values())
        score = (mentions[uid] * 3 + replies[uid] * 2 + degree
                 + 10 * p.get("c", 0) / max_messages)
        scored.append({
            "id": uid, "n": p.get("n") or "аноним", "un": p.get("un") or "",
            "cluster": p.get("cluster"), "messages": p.get("c", 0),
            "mentions": mentions[uid], "replies": replies[uid], "degree": degree,
            "score": round(score, 1),
        })
    scored.sort(key=lambda x: -x["score"])
    leaders = scored[:10]

    node_ids = {n["id"] for n in scored[:22]}
    nodes = [{"id": n["id"], "n": n["n"], "un": n["un"],
              "score": n["score"], "group": None}
             for n in scored[:22]]
    node_scores = {n["id"]: n["score"] for n in nodes}
    max_score = max(node_scores.values(), default=1) or 1
    for n in nodes:
        n["size"] = 5 + 12 * n["score"] / max_score
    net_edges = []
    for a in node_ids:
        for b, w in und[a].items():
            if b in node_ids and a < b:
                net_edges.append({"a": a, "b": b, "w": w})
    net_edges.sort(key=lambda e: -e["w"])
    net_edges = net_edges[:100]

    # Жадная модульность: ищем не «все связаны», а устойчивые сообщества.
    def modularity_groups(ids):
        ids = sorted(ids)
        if len(ids) < 2:
            return []
        m2 = sum(sum(w for v, w in und[u].items() if v in ids) for u in ids) or 1
        members = {u: {u} for u in ids}
        cdeg = {u: sum(w for v, w in und[u].items() if v in ids) for u in ids}
        while len(members) > 1:
            keys = list(members)
            best = None
            for i in range(len(keys)):
                for j in range(i + 1, len(keys)):
                    a, b = keys[i], keys[j]
                    between = sum(und[u].get(v, 0)
                                  for u in members[a] for v in members[b]) / 2
                    gain = between / m2 - cdeg[a] * cdeg[b] / (m2 * m2)
                    if best is None or gain > best[0]:
                        best = (gain, a, b)
            if not best or best[0] <= 1e-10:
                break
            _, a, b = best
            members[a] |= members[b]
            cdeg[a] += cdeg[b]
            del members[b]
            del cdeg[b]
        return [sorted(v, key=lambda u: -node_scores.get(u, 0))
                for v in members.values() if len(v) >= 2]

    chosen = modularity_groups(node_ids)
    if not chosen:
        chosen = [list(node_ids)] if len(node_ids) >= 2 else []

    groups = []
    for members in chosen:
        if len(members) < 2:
            continue
        members = sorted(members, key=lambda u: -node_scores.get(u, 0))
        topics = Counter()
        for u in members:
            for t, _ in by_id[u].get("tp", []):
                topics[t] += 1
        groups.append({
            "size": len(members),
            "topics": [t for t, _ in topics.most_common(3)],
            "members": [{"id": u, "n": by_id[u].get("n") or "аноним",
                         "un": by_id[u].get("un") or ""} for u in members],
        })
    groups.sort(key=lambda g: -g["size"])

    return {"nodes": nodes, "edges": net_edges,
            "leaders": leaders, "groups": groups[:6],
            "reply_edges": sum(replies.values())}


def _liveliness(msgs, people, corpus, by_uid):
    n = len(msgs)
    days = sorted({m["day"] for m in msgs})
    per_day = Counter(m["day"] for m in msgs)
    authors_day = defaultdict(set)
    for m in msgs:
        authors_day[m["day"]].add(m["uid"])
    first_dt, last_dt = msgs[0]["dt"], msgs[-1]["dt"]
    mid = first_dt + (last_dt - first_dt) / 2
    first_seen = {}
    for m in msgs:
        first_seen.setdefault(m["uid"], m["dt"])
    new_second = sum(1 for d in first_seen.values() if d >= mid)

    prof = [p for p in people if p.get("pr")]
    burn = []
    for p in prof:
        uid = str(p["id"])
        mm = by_uid.get(uid, [])
        first = sum(1 for m in mm if m["dt"] < mid)
        second = sum(1 for m in mm if m["dt"] >= mid)
        if first < 20:
            continue
        decline = round(100 * (1 - second / first))
        last_gap = (last_dt - mm[-1]["dt"]).days if mm else 0
        if decline >= 30 or last_gap >= 7:
            burn.append({
                "id": uid, "n": p.get("n") or "аноним", "un": p.get("un") or "",
                "decline": decline, "last_gap": last_gap,
                "first": first, "second": second,
            })
    burn.sort(key=lambda x: (-x["decline"], -x["last_gap"]))

    rts = [p["rt"] for p in prof if isinstance(p.get("rt"), (int, float))]
    med_rt = statistics.median(rts) if rts else None
    msgs_day = n / max(len(days), 1)
    authors_day_avg = sum(len(v) for v in authors_day.values()) / max(len(days), 1)
    speed = 0.5 if med_rt is None else 1 - min(1, med_rt / 120)
    score = 100 * (0.30 * min(1, msgs_day / 50)
                   + 0.20 * min(1, authors_day_avg / 20)
                   + 0.20 * min(1, corpus["episodes"] / 20)
                   + 0.15 * min(1, corpus["style"]["q"] / 30)
                   + 0.15 * speed)
    return {
        "score": round(score),
        "msgs_day": round(msgs_day, 1),
        "authors_day": round(authors_day_avg, 1),
        "days": len(days),
        "episodes": corpus["episodes"],
        "new_second": new_second,
        "median_rt": round(med_rt, 1) if med_rt is not None else None,
        "burnout": burn[:8],
    }


def _coordination(msgs, people, by_uid):
    def canon(text):
        t = text.lower()
        t = re.sub(r"https?://\S+|t\.me/\S+", " <url> ", t)
        t = re.sub(r"@\w+", " <user> ", t)
        t = re.sub(r"\d+", " <num> ", t)
        t = re.sub(r"[^\w\s]", " ", t)
        return re.sub(r"\s+", " ", t).strip()

    canons = {}
    buckets = defaultdict(list)
    for m in msgs:
        if len(m["text"]) < 30:
            continue
        c = canon(m["text"])
        canons[id(m)] = c
        if len(c) >= 25:
            buckets[c].append(m)

    groups = []
    group_canons = set()
    for c, mm in buckets.items():
        authors = {m["uid"] for m in mm}
        if len(mm) >= 3 and len(authors) >= 2:
            sample = min(mm, key=lambda m: -(m["len"]))["text"]
            sample = re.sub(r"\s+", " ", sample).strip()
            groups.append({
                "n": len(mm), "authors": len(authors),
                "text": sample[:220],
                "first": mm[0]["ts"], "last": mm[-1]["ts"],
            })
            group_canons.add(c)
    groups.sort(key=lambda g: -g["n"])
    dup_messages = sum(1 for m in msgs
                       if len(m["text"]) >= 30 and canons.get(id(m)) in group_canons)

    prof = [p for p in people if p.get("pr")]
    suspicious = []
    for p in prof:
        uid = str(p["id"])
        mm = by_uid.get(uid, [])
        if not mm:
            continue
        dup = sum(1 for m in mm if len(m["text"]) >= 30 and canons.get(id(m)) in group_canons)
        links = sum(1 for m in mm if re.search(r"https?://|t\.me/", m["text"]))
        caps = sum(1 for m in mm if re.search(r"\b[А-ЯЁA-Z]{4,}\b", m["text"]))
        dup_share = dup / len(mm)
        link_share = links / len(mm)
        caps_share = caps / len(mm)
        day = max(1, p.get("d", 1))
        rate = len(mm) / day
        score = 100 * (0.35 * min(1, dup_share * 2)
                       + 0.20 * min(1, rate / 100)
                       + 0.15 * min(1, link_share * 2)
                       + 0.15 * (1 - min(1, p.get("ttr", 1)))
                       + 0.15 * min(1, caps_share * 2))
        reasons = []
        if dup_share >= 0.05:
            reasons.append("копипаста")
        if rate >= 40:
            reasons.append("высокая частота")
        if link_share >= 0.15:
            reasons.append("много ссылок")
        if p.get("ttr", 1) <= 0.35:
            reasons.append("низкое разнообразие")
        if caps_share >= 0.2:
            reasons.append("CAPS")
        if score >= 25:
            suspicious.append({
                "id": uid, "n": p.get("n") or "аноним", "un": p.get("un") or "",
                "score": round(score), "dup": dup, "reasons": reasons,
                "dup_share": round(100 * dup_share, 2),
            })
    suspicious.sort(key=lambda x: -x["score"])

    burst = defaultdict(lambda: [0, set(), 0])
    for m in msgs:
        if len(m["text"]) < 30 or canons.get(id(m)) not in group_canons:
            continue
        key = m["dt"].replace(minute=(m["dt"].minute // 10) * 10).strftime("%Y-%m-%d %H:%M")
        burst[key][0] += 1
        burst[key][1].add(m["uid"])
        burst[key][2] = max(burst[key][2], 1)
    bursts = [{"time": k, "n": v[0], "authors": len(v[1])}
              for k, v in burst.items() if v[0] >= 3 and len(v[1]) >= 2]
    bursts.sort(key=lambda x: -x["n"])

    return {
        "dup_share": round(100 * dup_messages / max(len(msgs), 1), 2),
        "groups": groups[:8],
        "suspicious": suspicious[:10],
        "bursts": bursts[:6],
    }


def _sentiment(msgs, topic_map):
    counts = [0, 0, 0]  # pos, neutral, neg
    total_score = 0.0
    topics = defaultdict(lambda: [0, 0, 0, 0.0])  # n, pos, neg, sum
    targets = defaultdict(lambda: [0, 0, 0, 0.0])
    people = defaultdict(lambda: [0, 0, 0, 0.0])
    for i, m in enumerate(msgs):
        pos, neg, score = _sentiment_hits(m["text"])
        total_score += score
        if score > 0.15:
            counts[0] += 1
        elif score < -0.15:
            counts[2] += 1
        else:
            counts[1] += 1
        hits = topic_map[i]
        for t in hits:
            s = topics[t]
            s[0] += 1
            s[1] += 1 if score > 0.15 else 0
            s[2] += 1 if score < -0.15 else 0
            s[3] += score
        for name, pat in TARGETS.items():
            if pat.search(m["text"]):
                s = targets[name]
                s[0] += 1
                s[1] += 1 if score > 0.15 else 0
                s[2] += 1 if score < -0.15 else 0
                s[3] += score
        s = people[m["uid"]]
        s[0] += 1
        s[1] += 1 if score > 0.15 else 0
        s[2] += 1 if score < -0.15 else 0
        s[3] += score

    n = max(len(msgs), 1)
    topic_rows = []
    for t, s in topics.items():
        if s[0] < 10:
            continue
        avg = s[3] / s[0]
        topic_rows.append({"t": t, "n": s[0], "score": round(avg, 2),
                           "tone": _tone_counts(100 * s[1] / s[0], 100 * s[2] / s[0]),
                           "pos": round(100 * s[1] / s[0], 1),
                           "neg": round(100 * s[2] / s[0], 1)})
    topic_rows.sort(key=lambda r: -r["n"])
    stance = []
    for name, s in targets.items():
        if s[0] < 5:
            continue
        avg = s[3] / s[0]
        stance.append({"t": name, "n": s[0], "score": round(avg, 2),
                       "tone": _tone_counts(100 * s[1] / s[0], 100 * s[2] / s[0]),
                       "pos": round(100 * s[1] / s[0], 1),
                       "neg": round(100 * s[2] / s[0], 1)})
    stance.sort(key=lambda r: -r["n"])
    persons = []
    for uid, s in people.items():
        if s[0] < 20:
            continue
        persons.append({"id": uid, "n": uid, "nmsg": s[0],
                        "score": round(s[3] / s[0], 2)})
    return {
        "pos": round(100 * counts[0] / n, 1),
        "neutral": round(100 * counts[1] / n, 1),
        "neg": round(100 * counts[2] / n, 1),
        "score": round(total_score / n, 2),
        "topics": topic_rows[:10],
        "stance": stance,
        "persons": persons[:12],
    }


def _apply_beliefs(people, msgs, by_uid):
    """Краткая реконструкция политических убеждений по тексту (3-5 предложений)."""
    for p in people:
        if not p.get("pr"):
            continue
        topics = [t for t, _ in (p.get("tp") or [])[:3]]
        parts = []
        if topics:
            parts.append("В его текстах чаще звучат темы: " + ", ".join(topics) + ".")
        uid = str(p["id"])
        target_rows = []
        for name, pat in TARGETS.items():
            mm = [m for m in by_uid.get(uid, []) if pat.search(m["text"])]
            if len(mm) < 3:
                continue
            pos = neg = 0
            for m in mm:
                _, n, _ = _sentiment_hits(m["text"])
                neg += n
                pos += len(POS_RE.findall(m["text"].lower()))
            target_rows.append((len(mm), name, pos, neg))
        target_rows.sort(reverse=True)
        tone_words = {"позитив": "позитивный", "негатив": "негативный",
                      "нейтрально": "нейтральный"}
        for n, name, pos, neg in target_rows[:2]:
            tone = _tone_counts(pos, neg)
            parts.append(f"К теме «{name}» в его сообщениях преобладает "
                         f"{tone_words.get(tone, tone)} тон "
                         f"({n} {_plural(n, 'упоминание', 'упоминания', 'упоминаний')}).")
        cl = p.get("cluster") or {}
        if cl:
            parts.append(f"По кластеру он ближе к «{cl.get('name')}» — "
                         f"{cl.get('short')}; это метка по тексту, не диагноз.")
        if p.get("liwc"):
            marks = []
            if p["liwc"].get("swear", 0) >= 8:
                marks.append("жёсткая лексика")
            if p["liwc"].get("cert", 0) >= 10:
                marks.append("категоричные формулировки")
            if p["liwc"].get("humor", 0) >= 6:
                marks.append("ирония")
            if marks:
                parts.append("В речи заметны " + ", ".join(marks) + ".")
        if len(parts) < 3:
            parts.append("Прямых развёрнутых оценок политики в его текстах немного.")
        parts.append("Это реконструкция по публичным сообщениям, а не утверждение о личности.")
        p["beliefs"] = " ".join(parts[:5])


def _quality(msgs, corpus, topic_map):
    n = max(len(msgs), 1)
    questions = 0
    answered = 0
    for i, m in enumerate(msgs):
        if "?" not in m["text"]:
            continue
        questions += 1
        for j in range(i + 1, min(i + 4, len(msgs))):
            nxt = msgs[j]
            if (nxt["dt"] - m["dt"]).total_seconds() > MONOLOGUE_GAP:
                break
            if nxt["uid"] != m["uid"]:
                answered += 1
                break

    monologue = 0
    i = 0
    while i < len(msgs):
        j = i + 1
        while j < len(msgs) and msgs[j]["uid"] == msgs[i]["uid"]:
            j += 1
        if j - i >= 3:
            monologue += j - i
        i = j

    links = sum(1 for m in msgs if re.search(r"https?://|t\.me/", m["text"]))
    evidence = sum(1 for m in msgs if EVIDENCE_RE.search(m["text"]))
    caps = sum(1 for m in msgs if re.search(r"\b[А-ЯЁA-Z]{4,}\b", m["text"]))
    questions_share = round(100 * questions / n, 1)
    answer_rate = round(100 * answered / max(questions, 1), 1)
    monologue_share = round(100 * monologue / n, 1)
    evidence_share = round(100 * evidence / n, 1)
    link_share = round(100 * links / n, 1)
    caps_share = round(100 * caps / n, 1)
    quality_score = round(100 * (0.30 * answer_rate / 100
                                + 0.20 * (1 - monologue_share / 100)
                                + 0.20 * evidence_share / 100
                                + 0.15 * (1 - caps_share / 100)
                                + 0.15 * (1 - min(1, corpus["style"]["swear"] / 20))))

    # Темы: эмоциональность, категоричность, доказательность, вопросы.
    stats = defaultdict(lambda: {"n": 0, "neg": 0, "emo": 0, "cert": 0,
                                 "evidence": 0, "q": 0})
    for i, m in enumerate(msgs):
        hits = topic_map[i]
        if not hits:
            continue
        pos, neg, score = _sentiment_hits(m["text"])
        ev = bool(EVIDENCE_RE.search(m["text"]))
        ce = bool(LIWC["cert"].search(m["text"].lower()))
        emo = bool(NEG_RE.search(m["text"].lower())
                   or LIWC["anger"].search(m["text"].lower())
                   or LIWC["swear"].search(m["text"].lower()))
        q = "?" in m["text"]
        for t in hits:
            s = stats[t]
            s["n"] += 1
            s["neg"] += 1 if score < -0.15 else 0
            s["emo"] += 1 if emo else 0
            s["cert"] += 1 if ce else 0
            s["evidence"] += 1 if ev else 0
            s["q"] += 1 if q else 0

    weak = []
    for t, s in stats.items():
        if s["n"] < 20:
            continue
        neg = s["neg"] / s["n"]
        emo = s["emo"] / s["n"]
        cert = s["cert"] / s["n"]
        ev = s["evidence"] / s["n"]
        q = s["q"] / s["n"]
        risk = 100 * (0.40 * neg + 0.25 * emo + 0.20 * cert
                      + 0.15 * (1 - ev))
        why = []
        if neg >= 0.25:
            why.append("много негатива")
        if cert >= 0.15:
            why.append("категоричные формулировки")
        if emo >= 0.25:
            why.append("высокая эмоциональность")
        if ev < 0.12:
            why.append("мало ссылок и аргументов")
        if q < 0.08:
            why.append("почти нет вопросов")
        weak.append({"t": t, "n": s["n"], "risk": round(risk),
                     "neg": round(100 * neg, 1), "cert": round(100 * cert, 1),
                     "evidence": round(100 * ev, 1), "why": why})
    weak.sort(key=lambda x: -x["risk"])

    return {
        "answer_rate": answer_rate, "monologue": monologue_share,
        "evidence": evidence_share, "links": link_share, "caps": caps_share,
        "questions": questions_share, "score": quality_score,
        "weak": weak[:6],
    }


def social_analysis(msgs, corpus, people):
    if not msgs:
        return None
    by_uid = defaultdict(list)
    for m in msgs:
        by_uid[m["uid"]].append(m)
    topic_map = [topic_hits(m["text"]) for m in msgs]
    prof = [p for p in people if p.get("pr")]
    lit_people = []
    for p in prof[:40]:
        stats = _literacy_stats(by_uid.get(str(p["id"]), []))
        if stats:
            lit_people.append({"id": str(p["id"]), "n": p.get("n") or "аноним",
                               "un": p.get("un") or "", "lit": stats})
    lit_people.sort(key=lambda x: -x["lit"].get("score", 0))
    result = {
        "network": _network(msgs, people),
        "liveliness": _liveliness(msgs, people, corpus, by_uid),
        "literacy": {"all": _literacy_stats(msgs), "people": lit_people[:10]},
        "coordination": _coordination(msgs, people, by_uid),
        "sentiment": _sentiment(msgs, topic_map),
        "quality": _quality(msgs, corpus, topic_map),
    }
    _apply_beliefs(people, msgs, by_uid)
    return result


def build_chat(path):
    msgs = parse_file(path)
    if len(msgs) < 20:
        return None
    names = {}
    for m in msgs:
        if m["name"]:
            names[m["uid"]] = m["name"]
    cum = update_history(path, msgs)
    qualified, new_uids, qnames = update_qualified(path, cum, names)
    usernames = load_json(path.with_suffix(".users.json"), {})
    corpus, people, prof, _ = analyse_msgs(msgs, cum, qualified, new_uids, qnames)
    for p in people:
        p["un"] = usernames.get(str(p["id"]), "")
    sem = semantic_analysis(msgs)
    ling = lingmod.linguistic_analysis(msgs, topic_hits)
    insights = build_insights(corpus, people, prof, cum, qualified, sem)
    social = social_analysis(msgs, corpus, people)
    for p in people:
        p.pop("liwc", None)
    return {
        "name": path.stem,
        "corpus": corpus,
        "people": people,
        "semantics": sem,
        "linguistic": ling,
        "insights": insights,
        "social": social,
        "n_profiled": len([p for p in people if p.get("b")]),
    }


def _cache_file(path: Path) -> Path:
    return path.with_suffix(".json")


def augment_cached_chat(chat, path):
    """Добавляет новый слой к старому кэшу, не перезаписывая data/."""
    if not chat or chat.get("linguistic"):
        return chat
    msgs = parse_file(path)
    chat["linguistic"] = lingmod.linguistic_analysis(msgs, topic_hits)
    by_uid = defaultdict(list)
    for m in msgs:
        by_uid[m["uid"]].append(m)
    for p in chat.get("people", []):
        own = by_uid.get(str(p["id"]), [])
        if p.get("w", 0) >= TIER_BASE and len(own) >= 50:
            p.update(psych.enrich_person(own))
            low = "\n".join(m["text"] for m in own).lower()
            nw = max(len(WORD.findall(low)), 1)
            p["le"] = {kk: round(1000 * len(pat.findall(low)) / nw)
                       for kk, (pat, _) in OCT.items()}
        else:
            p.update(psych.skip_person(p.get("w", 0)))
    finalize_profiles(chat.get("people", []), len(chat.get("people", [])))
    chat["n_profiled"] = len([p for p in chat.get("people", []) if p.get("b")])
    return chat


def load_chat_cached(path: Path, use_cached=False):
    """Кэш по (mtime, size); use_cached — взять готовый анализ без пересчёта."""
    st = path.stat()
    key = f"v{ANALYSIS_VERSION}:{st.st_mtime_ns}:{st.st_size}"
    cp = _cache_file(path)
    if cp.exists():
        try:
            cached = json.loads(cp.read_text(encoding="utf-8"))
            old_key = str(cached.get("key", ""))
            if use_cached or cached.get("key") == key:
                data = cached.get("chat")
                if data and not data.get("linguistic"):
                    data = augment_cached_chat(data, path)
                return attach_telegram_meta(data, path)
            if READONLY and old_key.startswith("v21:"):
                data = augment_cached_chat(cached.get("chat"), path)
                return attach_telegram_meta(data, path)
        except (OSError, json.JSONDecodeError):
            pass
    data = build_chat(path)
    if not READONLY:
        try:
            cp.write_text(json.dumps({"key": key, "chat": data}, ensure_ascii=False),
                          encoding="utf-8")
        except OSError:
            pass
    return attach_telegram_meta(data, path)


def build_panel(data_dir, template_path, out_path, use_cached=False):
    files = sorted(Path(data_dir).glob("*.txt"))
    chats, skipped = [], []
    for f in files:
        try:
            data = load_chat_cached(f, use_cached=use_cached)
        except Exception as e:
            print(f"  {f.name}: ошибка {type(e).__name__}: {e}")
            continue
        if not data:
            skipped.append(f.stem)
            continue
        chats.append(prepare_chat_for_output(data))

    chats.sort(key=lambda c: -c["corpus"]["n_user"])
    if not READONLY:
        try:
            write_people_global(chats, data_dir)
        except Exception as e:
            print(f"  people: ошибка отчётов {type(e).__name__}: {e}")
    payload = {
        "chats": chats,
        "skipped": skipped,
        "generated": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "bn": {"E": "Экстр.", "A": "Доброж.", "C": "Доброс.",
               "N": "Нейр.", "O": "Откр."},
        "on": {k: v[1] for k, v in OCT.items()},
        "oo": OCT_ORDER,
        "pm": PROFILE_MIN_MESSAGES,
        "tiers": {"base": TIER_BASE, "mid": TIER_MID, "high": TIER_HIGH,
                  "long_words": psych.LONG_WORDS, "long_sentences": psych.LONG_SENTENCES,
                  "long_share": psych.MIN_LONG_SHARE},
    }
    tpl = Path(template_path).read_text(encoding="utf-8")
    html = tpl.replace("__DATA__", json.dumps(payload, ensure_ascii=False,
                                              separators=(",", ":")))
    Path(out_path).write_text(html, encoding="utf-8")
    return {"chats": len(chats), "skipped": skipped, "bytes": len(html)}


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Пересборка панели Synapse")
    ap.add_argument("--user", help="логин пользователя (персональные данные)")
    args = ap.parse_args()
    if args.user:
        config.set_cli_user(args.user)
    res = build_panel(config.DATA_DIR, config.TEMPLATE_FILE, config.PANEL_FILE)
    print(f"{Path(str(config.PANEL_FILE)).name}: {res['chats']} чатов, "
          f"{res['bytes'] / 1024:.0f} КБ"
          + (f"; без данных: {', '.join(res['skipped'])}" if res["skipped"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
