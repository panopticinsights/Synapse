# -*- coding: utf-8 -*-
"""Кластеризация профилей по шести дихотомиям.

Модуль не использует внешние модели и сетевые вызовы: все признаки —
офлайн-лексиконы ru/uk/en, стилометрия, метаданные Telegram и уже
посчитанные психометрические прокси из psych.py.

Каждая ось — дихотомия «полюс A ↔ полюс B». Балл оси — z-score
относительно других профилей чата; при малом числе профилей (<5)
используются фиксированные якоря и в карточке появляется оговорка.

Нижняя граница для всех шести осей — 10 000 слов на человека.
15–20 000 слов — рекомендуемый объём, 25 000+ — идеальный.
Ниже 10 000 слов кластер не назначается: это не диагноз и не тест.
"""
import re
import statistics
from collections import Counter

MIN_WORDS = 10000
RECOMMENDED_WORDS = 15000
IDEAL_WORDS = 25000
MIN_PROFILES_FOR_Z = 5

AXES = [
    {"k": "rad", "name": "Радикальность", "low": "Умеренный", "high": "Радикал",
     "meaning": "Готовность к экстремальным мерам"},
    {"k": "conf", "name": "Конформность", "low": "Автоном", "high": "Конформист",
     "meaning": "Подстройка под группу"},
    {"k": "aggr", "name": "Агрессия", "low": "Медиатор", "high": "Агрессор",
     "meaning": "Токсичность, конфликтность"},
    {"k": "dog", "name": "Догматизм", "low": "Рефлексивный", "high": "Догматик",
     "meaning": "Хеджирование и признание неопределённости — обратный полюс"},
    {"k": "pol", "name": "Поляризация", "low": "Интегратор", "high": "Поляризатор",
     "meaning": "«Мы/они», дегуманизация против признания сложности"},
    {"k": "inf", "name": "Влияние", "low": "Последователь", "high": "Лидер мнений",
     "meaning": "Цитируемость, инициативность, реакции на сообщения"},
]
AXIS_KEYS = [a["k"] for a in AXES]


def _pat(words):
    parts = [w.replace(" ", r"\s+") for w in words.split() if w]
    if not parts:
        return re.compile(r"(?!x)x")
    return re.compile(r"(?<![\w])(?:" + "|".join(parts) + r")", re.I)


# Офлайн-лексиконы заменяют zero-shot классификаторы, detoxify/rubert и
# sentence-transformers без загрузки моделей и вызовов сети.
RADICAL = _pat(
    "свергнуть свержен революц расправ расправа истреб истреблен "
    "уничтож полное уничтожение смерти врагам смерть врагам "
    "война до победы до последнего вздоха без пощады нещадно жестоко "
    "насильств применить силу применение силы штурм захват "
    "purge destroy crush wipe out no mercy kill them "
    "exterminate annihilate revolution overthrow storm")
DEHUMAN = _pat(
    "нелюд недочеловек нелюди животные скоты таракан тараканы крысы крыса "
    "быдло плебс гниль гнильё мусор отбросы падаль "
    "предател враг народа враги народа подлец подонок мразь "
    "subhuman vermin rats cockroaches garbage scum enemies of the people")
WE = _pat("мы наш наши нас нам с нами своих сообщество команда наша "
          "we us our ours together community")
THEY = _pat("они их им ними чужие другие противник враги "
            "they them their theirs opponents enemies outsiders")
CERTAIN = _pat("точно конечно очевидно безусловно факт разумеется несомненно "
               "всегда никогда только так ясно clearly certain always never")
BINARY = _pat("или либо всегда никогда только так всё или ничего чёрное белое "
              "black white either or all or nothing")

STOP = set(
    "и в на во с со к ко у о об от до за по из для как что чтобы это тот эта эти "
    "а но да же ли бы не ни дабы очень просто вообще всё "
    "the a an and or but if to of in on for with is are were it this that"
    .split())

# Веса признаков внутри осей; сумма модулей весов = 1.
FEATURE_WEIGHTS = {
    "rad": {"radical": .35, "dehum": .20, "neg": .15, "rage": .15,
            "anti": .15},
    "conf": {"meme": .25, "centroid": .25, "low_ttr": .20,
             "loyalty": .15, "low_questions": .15},
    "aggr": {"aggression": .35, "toxicity": .25, "rage": .25,
             "low_agree": .15},
    "dog": {"certainty": .30, "low_hedge": .30, "rigidity": .20,
            "low_open": .10, "binary": .10},
    "pol": {"we_they": .35, "dehum": .25, "binary": .20, "anti": .20},
    "inf": {"reactions": .30, "replies": .25, "mentions": .15,
            "activity": .20, "fast_response": .10},
}

# Якоря для чатов с менее чем тремя профилями: переводят плотность
# признака в сопоставимый масштаб (-3..3).
ANCHORS = {
    "radical": 6.0, "dehum": 4.0, "neg": 25.0, "rage": 18.0, "anti": 8.0,
    "meme": .25, "centroid": .35, "low_ttr": .60, "loyalty": 60.0,
    "low_questions": 50.0, "aggression": 4.0, "toxicity": 4.0,
    "low_agree": 60.0, "certainty": 14.0, "low_hedge": 6.0,
    "rigidity": 60.0, "low_open": 60.0, "binary": 8.0, "we_they": 10.0,
    "reactions": 1.5, "replies": 3.0, "mentions": 3.0, "activity": 20.0,
    "fast_response": 10.0,
}

# Типы проверяются по порядку: от специфичных сочетаний к общим.
# Числовой id совместим с существующими фильтрами HTML.
CLUSTER_TYPES = [
    {"id": 1, "code": "РК", "name": "Радикальные конформисты",
     "short": "жёсткие меры + групповая линия",
     "desc": ("Готовы поддержать жёсткие меры, если их одобряет своя группа: "
              "радикальная лексика сочетается с частыми групповыми "
              "формулировками. Они не столько изобретают линию, сколько её "
              "усиливают."),
     "rec": ("Не апеллируйте к «своим» абстрактно — дайте конкретный факт и "
             "последствия. Оставляйте возможность отступить без потери лица.")},
    {"id": 2, "code": "РД", "name": "Догматичные радикалы",
     "short": "лозунги и чёрно-белые формулировки",
     "desc": ("Сочетают жёсткую риторику с категоричностью и почти не хеджируют "
              "высказывания. Неопределённость считывается как слабость, "
              "компромисс — как предательство."),
     "rec": ("Не спорьте с догмой в лоб: задайте уточняющий вопрос по факту и "
             "предложите критерии, при которых позиция изменится.")},
    {"id": 3, "code": "РА", "name": "Агрессивные радикалы",
     "short": "жёсткость через конфликт",
     "desc": ("Радикальные формулировки подаются в токсичной и конфликтной "
              "манере. Плотность агрессии и мата делает их заметными даже при "
              "умеренной частоте сообщений."),
     "rec": ("Коротко, без морализаторства и публичного давления. Снижайте "
             "эмоциональную температуру и переводите разговор в конкретные "
             "действия.")},
    {"id": 4, "code": "РП", "name": "Поляризующие радикалы",
     "short": "радикализм через «мы/они»",
     "desc": ("Радикализм выражается через дегуманизацию и резкую границу "
              "«мы/они». Сложность чужой позиции почти не признаётся, оппонент "
              "подаётся как угроза."),
     "rec": ("Не повторяйте их ярлыки. Возвращайте разговор к конкретным "
             "людям, мотивам и последствиям, фиксируйте общие интересы.")},
    {"id": 5, "code": "ВП", "name": "Влиятельные поляризаторы",
     "short": "задают рамку «свой — чужой»",
     "desc": ("Высокая цитируемость и много ответов на фоне поляризации. Такие "
              "авторы задают рамку обсуждения и усиливают её через реакции "
              "аудитории."),
     "rec": ("Работайте с аудиторией, а не только с автором: дайте "
             "альтернативную формулировку раньше, чем событие станет "
             "символом.")},
    {"id": 6, "code": "ИП", "name": "Идейные поляризаторы",
     "short": "категоричная граница групп",
     "desc": ("Чётко делят мир на своих и чужих и объясняют это принципами, без "
              "явной радикальной риторики. Уверенность в своей правоте выше "
              "готовности учитывать неопределённость."),
     "rec": ("Апеллируйте к общим правилам и процедуре, а не к чьей-то "
             "идеологии. Просите привести конкретный пример вместо ярлыка.")},
    {"id": 7, "code": "КД", "name": "Конформисты-догматики",
     "short": "правила группы без оговорок",
     "desc": ("Повторяют формулировки группы и подают их как бесспорные. "
              "Низкая доля вопросов и хеджирования, высокая — групповых "
              "мемов."),
     "rec": ("Предлагайте изменения как уже принятую норму или решение "
             "авторитета: так меньше сопротивления, чем открытая дискуссия.")},
    {"id": 8, "code": "КА", "name": "Конфликтные конформисты",
     "short": "агрессия от имени группы",
     "desc": ("Резкость направлена не на отдельных людей, а на нарушителей "
              "групповых норм. Поддерживают линию большинства и активно "
              "защищают её в споре."),
     "rec": ("Не противопоставляйте человека группе. Сначала подтвердите общую "
             "цель, затем обсудите конкретный способ.")},
    {"id": 9, "code": "ЛМ", "name": "Лидеры мнений",
     "short": "высокая цитируемость, низкая поляризация",
     "desc": ("На сообщения больше всего реакций и ответов, при этом риторика "
              "не поляризующая и не агрессивная. Служат точкой опоры для "
              "обсуждения."),
     "rec": ("Вовлекайте рано: дайте контекст и конкретный вопрос, они охотно "
             "формулируют позицию для остальных.")},
    {"id": 10, "code": "ПО", "name": "Последователи",
     "short": "подстройка при низком влиянии",
     "desc": ("Часто повторяют групповые формулировки, но их собственные "
              "сообщения редко собирают реакции. Ориентируются на линию "
              "большинства."),
     "rec": ("Давайте конкретную, легко повторяемую формулировку и понятный "
             "пример — так проще включиться в разговор.")},
    {"id": 11, "code": "РИ", "name": "Рефлексивные интеграторы",
     "short": "признание сложности без радикализма",
     "desc": ("Много хеджирования и вопросов, мало дегуманизации. Помогают "
              "удерживать сложность темы и снижать градус конфликта."),
     "rec": ("Просите их аргументировать и уточнять: они охотно объясняют "
             "компромиссы и помогают найти общую основу.")},
    {"id": 12, "code": "АА", "name": "Аналитические автономы",
     "short": "своя позиция, групповых формулировок мало",
     "desc": ("Высокая уникальность текста, мало повторений групповых "
              "формулировок и много вопросов. Свою позицию выводят из данных, а "
              "не из лозунгов."),
     "rec": ("Присылайте цифры, источники и альтернативные гипотезы; общие "
             "лозунги они отфильтровывают.")},
    {"id": 13, "code": "ПР", "name": "Токсичные провокаторы",
     "short": "агрессия без радикальной программы",
     "desc": ("Высокая конфликтность и поляризация при умеренной "
              "радикальности. Заводят спор ради самого спора, часто короткими "
              "репликами."),
     "rec": ("Не отвечайте на провокацию в том же регистре: один факт, один "
             "вопрос и прекращение дискуссии.")},
    {"id": 14, "code": "СМ", "name": "Смешанный стиль",
     "short": "без выраженной комбинации осей",
     "desc": ("Ни одна из осей не выходит за порог выраженности. Профиль "
              "переключает регистры в зависимости от темы и собеседника."),
     "rec": ("Начинайте с нейтрального конкретного вопроса и уточняйте, какой "
             "регистр общения уместен в этом чате.")},
]

# Пять архетипов из CLUSTER_GUIDE.md (кластеризация 179 профилей, ≥15 000 слов).
GUIDE = [
    {
        "name": "Радикальные поляризаторы", "size": 55,
        "desc": ("Жёсткая «мы vs. они» риторика при максимальной конформности: "
                 "повторяют групповые формулировки, дегуманизируют оппонентов, "
                 "высокая поляризация. Небольшая, но сплочённая группа."),
        "traits": ["Жёсткая «мы vs. они» риторика, дегуманизация оппонентов",
                   "Повторение групповых формулировок и мемов",
                   "Эмоциональная реактивность: гнев, страх, отвращение",
                   "Готовность к экстремальным мерам, отрицание компромисса"],
        "topics": "Война и фронт, геополитика, нация/язык/история. Негатив к «чужим», позитив к «своим».",
        "do": ["Говорить спокойно, без эмоций; признавать чувства, но не выводы",
               "Использовать конкретные факты и примеры, разделять человека и позицию",
               "Опора на общие ценности: безопасность, будущее детей"],
        "dont": ["Прямая конфронтация, морализаторство, обобщения",
                 "Споры о фактах без признания эмоционального фона",
                 "Попытки переубедить за один разговор"],
        "tone": "Нейтральный, уважительный, без сарказма. Короткие реплики, без лозунгов.",
    },
    {
        "name": "Влиятельные конформисты", "size": 89,
        "desc": ("Лидеры мнений при высокой конформности: формируют повестку, но "
                 "подстраиваются под групповую норму. Умеренные, неконфликтные, "
                 "но влиятельные, с развёрнутыми сообщениями по делу."),
        "traits": ["Формируют повестку, но подстраиваются под групповую норму",
                   "Умеренные и неконфликтные при высоком влиянии",
                   "Развёрнутые сообщения, прагматика: ресурсы, логистика",
                   "Быстро отвечают, задают вопросы, идут в контакт"],
        "topics": "Язык/нация/история, быт/ЖКХ/газ, технологии/ИИ. Умеренный тон, без экстремизма.",
        "do": ["Уважать статус, предлагать конкретные решения с аргументами",
               "Соглашаться в одном пункте, затем предлагать альтернативу",
               "Писать развёрнуто, обсуждать прагматику и эффективность"],
        "dont": ["Лозунги и эмоциональные призывы",
                 "Игнорирование позиции или прямая конфронтация",
                 "Попытки переиграть в споре вместо сотрудничества"],
        "tone": "Деловой, уважительный, с аргументами. «Говорите конкретно, без лозунгов.»",
    },
    {
        "name": "Умеренные конформисты", "size": 16,
        "desc": ("Независимые участники с низкой радикальностью и агрессией: не "
                 "следуют за большинством, открыты к новому и готовы менять "
                 "позицию. Мало сообщений, но содержательные."),
        "traits": ["Независимые, не следуют за большинством",
                   "Низкая агрессия, умеренный тон, избегают конфликтов",
                   "Открыты к новому опыту, готовы менять позицию",
                   "Мало сообщений, но содержательные"],
        "topics": "Разнообразные темы без доминирующей; умеренный сентимент.",
        "do": ["Предлагать факты и информацию — сами сделают выводы",
               "Задавать вопросы, обсуждать нюансы и альтернативы",
               "Быть честным об неопределённости, предлагать сотрудничество"],
        "dont": ["Давление и ультиматумы",
                 "Чёрно-белое мышление, игнорирование независимости",
                 "Попытки вписать в группу"],
        "tone": "Дружелюбный, открытый, без давления. «Давайте разберёмся вместе.»",
    },
    {
        "name": "Радикальные агрессоры", "size": 13,
        "desc": ("Максимальная токсичность: мат, оскорбления, угрозы и провокации. "
                 "Очень активны и влиятельны, поляризация «мы vs. они» с "
                 "дегуманизацией оппонентов."),
        "traits": ["Мат, оскорбления, угрозы, провокационный стиль",
                   "Очень высокая активность и влияние на группу",
                   "Импульсивность, ночная активность, вызовы вопросами",
                   "Поляризация «мы vs. они», дегуманизация"],
        "topics": "Война и фронт, геополитика, нация. Агрессивный тон, негатив к «чужим».",
        "do": ["Не вступать в спор — реакция усиливает агрессию",
               "Устанавливать границы, модерировать токсичный контент",
               "Обращаться к фактам; при угрозах — блокировать/игнорировать"],
        "dont": ["Ответная агрессия и эскалация",
                 "Попытки переубедить или долгие дискуссии",
                 "Игнорирование угроз безопасности"],
        "tone": "Твёрдый, краткий, без эмоций. «Границы важнее аргументов.»",
    },
    {
        "name": "Автономные догматики", "size": 6,
        "desc": ("Ригидные убеждения при низкой конформности: не агрессивны, но "
                 "непреклонны. Долгие развёрнутые сообщения с высокой уверенностью "
                 "в своей правоте и минимальным хеджированием."),
        "traits": ["Ригидные убеждения, непоколебимая позиция",
                   "Низкая конформность: не следуют за группой",
                   "Не агрессивны, но непреклонны",
                   "Долгие развёрнутые сообщения, минимальное хеджирование"],
        "topics": "Разнообразные темы, с чёткой позицией по каждому вопросу.",
        "do": ["Уважать позицию, предлагать факты без давления",
               "Искать точки соприкосновения и общие ценности",
               "Быть терпеливым; признавать экспертизу в конкретных вопросах"],
        "dont": ["Давление и ультиматумы — укрепляют ригидность",
                 "Обесценивание позиции, сарказм и ирония",
                 "Попытки сломать убеждения"],
        "tone": "Уважительный, терпеливый, без давления. «Признание важнее переубеждения.»",
    },
]

# Ближайший архетип CLUSTER_GUIDE.md для каждого типа из шести дихотомий.
GUIDE_BY_TYPE = {
    1: 0, 2: 0, 3: 3, 4: 0, 5: 1, 6: 4, 7: 1, 8: 3,
    9: 1, 10: 2, 11: 2, 12: 2, 13: 3, 14: 2,
}


def _clamp(v, low=-3.0, high=3.0):
    return max(low, min(high, float(v)))


def _safe(v, default=0.0):
    try:
        f = float(v)
        return f if f == f and abs(f) != float("inf") else default
    except (TypeError, ValueError):
        return default


def _group_context(prof):
    """Топовые слова и триграммы чата — прокси центроида и групповых мемов."""
    tokens, grams = Counter(), Counter()
    for p in prof:
        tokens.update(set(p.get("_tokens") or []))
        grams.update(set(p.get("_ngrams") or []))
    return ({w for w, c in tokens.most_common(200) if c >= 2},
            {g for g, c in grams.most_common(60) if c >= 2})


def _features(p, group_tokens, group_grams, tg_available):
    cf = p.get("cf") or {}
    b = p.get("b") or {}
    st = p.get("style") or {}
    sy = p.get("stylometry") or {}
    tg = p.get("tg") or {}
    emo = p.get("emotions") or {}
    rage = _safe(emo.get("гнев")) + _safe(emo.get("отвращение"))
    reactions = _safe(tg.get("reactions_total")) + _safe(st.get("reactions"))
    messages = max(int(p.get("c") or 0), 1)
    rt = _safe(p.get("rt"))
    return {
        "radical": _safe(cf.get("radical")),
        "dehum": _safe(cf.get("dehum")),
        "neg": _safe((p.get("sentiment") or {}).get("neg")),
        "rage": rage,
        "anti": _safe(p.get("ant")),
        "meme": len(set(p.get("_ngrams") or []) & group_grams) / max(len(group_grams), 1),
        "centroid": len(set(p.get("_tokens") or []) & group_tokens) / max(len(group_tokens), 1),
        "low_ttr": max(0.0, 1.0 - _safe(sy.get("ttr"), .5)),
        "loyalty": _safe(p.get("loy")),
        "low_questions": max(0.0, 50.0 - _safe(st.get("questions"))),
        "aggression": _safe(sy.get("aggression")),
        "toxicity": _safe(sy.get("profanity")),
        "low_agree": max(0.0, 100.0 - _safe(b.get("A"), 50)),
        "certainty": _safe(cf.get("certainty")),
        "low_hedge": max(0.0, 8.0 - _safe(cf.get("hedge"))),
        "rigidity": max(0.0, 100.0 - _safe(b.get("O"), 50)),
        "low_open": max(0.0, 100.0 - _safe(b.get("O"), 50)),
        "binary": _safe(cf.get("binary")),
        "we_they": _safe(cf.get("we_they")),
        "reactions": (reactions / messages) if tg_available else 0.0,
        "replies": _safe(cf.get("replies_received")) / messages,
        "mentions": _safe(cf.get("mentions_received")) / messages,
        "activity": _safe(st.get("per_day")),
        "fast_response": max(0.0, 10.0 - rt) if rt else 0.0,
    }


def _zscores(vals):
    if len(vals) < 2:
        return [0.0] * len(vals)
    mu = statistics.mean(vals)
    sd = statistics.pstdev(vals)
    if sd < 1e-9:
        return [0.0] * len(vals)
    return [(v - mu) / sd for v in vals]


def _axis_scores(raws, relative):
    """Сводит признаки в шесть осей; на выходе z-score (-3..3)."""
    names = sorted({k for row in raws for k in row if k in ANCHORS})
    zs = {}
    for name in names:
        vals = [row.get(name, 0.0) for row in raws]
        zs[name] = _zscores(vals) if relative else [_clamp(v / ANCHORS[name]) for v in vals]
    out = []
    for row in raws:
        axes = {}
        for axis, weights in FEATURE_WEIGHTS.items():
            axes[axis] = round(_clamp(sum(
                w * zs.get(feat, [0.0] * len(raws))[len(out)]
                for feat, w in weights.items())), 2)
        out.append(axes)
    return out


def _choose_type(axes):
    def hi(k, t=.35):
        return axes.get(k, 0) >= t

    def lo(k, t=-.35):
        return axes.get(k, 0) <= t

    rules = [
        (1, lambda a: hi("rad") and hi("conf")),
        (2, lambda a: hi("rad") and hi("dog")),
        (3, lambda a: hi("rad") and hi("aggr")),
        (4, lambda a: hi("rad") and hi("pol")),
        (5, lambda a: hi("inf", .5) and hi("pol")),
        (6, lambda a: hi("pol") and hi("dog")),
        (7, lambda a: hi("conf") and hi("dog")),
        (8, lambda a: hi("conf") and hi("aggr")),
        (9, lambda a: hi("inf", .5) and not hi("pol") and not hi("aggr")),
        (10, lambda a: hi("conf") and lo("inf", -.2)),
        (11, lambda a: lo("dog") and lo("pol") and lo("rad", -.2)),
        (12, lambda a: lo("conf") and lo("dog")),
        (13, lambda a: hi("aggr", .5) and hi("pol", .2) and not hi("rad")),
        (14, lambda a: True),
    ]
    by_id = {t["id"]: t for t in CLUSTER_TYPES}
    for tid, test in rules:
        if test(axes):
            return by_id[tid]
    return by_id[14]


def _confidence(p, tg_available, relative):
    # Порог кластера считаем по всем словам автора за период сбора — так же,
    # как порог профиля 5 000 слов. words_eff может быть ниже после очистки.
    words = int(p.get("w") or p.get("words_eff") or 0)
    reasons = []
    if words >= IDEAL_WORDS:
        level, score = "высокая", 3
        reasons.append("≥25 000 слов: оценки устойчивы, доступна динамика")
    elif words >= RECOMMENDED_WORDS:
        level, score = "средняя", 2
        reasons.append("≥15 000 слов: рекомендуемый объём для всех осей")
    else:
        level, score = "низкая", 1
        reasons.append("10 000–15 000 слов: нижняя граница, уточняйте после новых сборов")
    if not relative:
        score = max(1, score - 1)
        level = "низкая"
        reasons.append("мало профилей: абсолютные якоря вместо z-score внутри группы")
    if not tg_available:
        score = max(1, score - 1)
        level = "низкая"
        reasons.append("нет метаданных Telegram: ось Влияния считана по активности")
    return {"level": level, "score": score, "reasons": reasons}


def _person_cluster(p, ctype, axes, confidence, size):
    top = sorted(((k, v) for k, v in axes.items()), key=lambda kv: -abs(kv[1]))[:2]
    note = " · ".join(
        f"{next(a['name'] for a in AXES if a['k'] == k)} {v:+.1f}σ" for k, v in top)
    return {
        "id": ctype["id"], "code": ctype["code"], "name": ctype["name"],
        "short": ctype["short"], "brief": ctype["desc"], "rec": ctype["rec"],
        "axes": axes, "note": note, "confidence": confidence["level"],
        "confidence_score": confidence["score"], "reasons": confidence["reasons"],
        "words": int(p.get("w") or p.get("words_eff") or 0), "size": size,
    }


def _mean_metric(rows, section, key=None, digits=1):
    """Среднее по группе для одной шкалы или словаря шкал."""
    out = {}
    keys = [key] if key is not None else sorted({
        k for row in rows for k in ((row.get(section) or {}).keys())})
    for k in keys:
        vals = [(row.get(section) or {}).get(k) for row in rows]
        vals = [_safe(v, None) for v in vals if v is not None]
        if vals:
            out[k] = round(statistics.mean(vals), digits)
    return out


def _summary(people, eligible, below, relative, tg_available):
    """Сводка кластеров чата в формате из технического задания."""
    members = {}
    for p in eligible:
        tid = (p.get("cluster") or {}).get("id")
        if tid:
            members.setdefault(tid, []).append(p)
    out = []
    for tid, group in sorted(members.items(), key=lambda kv: -len(kv[1])):
        ctype = next((t for t in CLUSTER_TYPES if t["id"] == tid), CLUSTER_TYPES[-1])
        axes = {}
        for axis in AXIS_KEYS:
            vals = [(m.get("cluster") or {}).get("axes", {}).get(axis, 0)
                    for m in group]
            axes[axis] = round(statistics.mean(vals), 2)

        quotes = []
        for m in group:
            for q in (m.get("quotes") or []):
                q = str(q).strip()
                if q and q not in quotes:
                    quotes.append(q)
                if len(quotes) == 5:
                    break
            if len(quotes) == 5:
                break
        if len(quotes) < 3:
            grams = Counter()
            for m in group:
                for g in (m.get("_ngrams") or [])[:3]:
                    if len(str(g).split()) >= 2:
                        grams[g] += 1
            for g, _ in grams.most_common(5 - len(quotes)):
                quotes.append(str(g))

        mbti = Counter(str((m.get("mbti") or {}).get("type"))
                       for m in group if (m.get("mbti") or {}).get("type"))
        psychometric = {
            "big5": _mean_metric(group, "b", digits=0),
            "hexaco": _mean_metric(group, "hex", digits=0),
            "sd3": _mean_metric(group, "dark_triad", digits=1),
            "schwartz": _mean_metric(group, "schwartz", digits=1),
            "attachment": _mean_metric(group, "attachment", digits=1),
            "eq": _mean_metric(group, "eq", digits=1),
            "biases": _mean_metric(group, "biases", digits=1),
            "mmpi": _mean_metric(group, "mmpi", digits=1),
            "pf16": _mean_metric(group, "pf16", digits=1),
            "mbti": dict(mbti.most_common(3)),
        }
        levels = [(m.get("cluster") or {}).get("confidence_score", 1) for m in group]
        med = statistics.median(levels) if levels else 1
        conf = "высокая" if med >= 3 else "средняя" if med >= 2 else "низкая"
        reasons = []
        for m in group:
            for r in ((m.get("cluster") or {}).get("reasons") or []):
                if r not in reasons:
                    reasons.append(r)
        limitations = [
            "эвристика по словарям и метаданным, не валидированная методика",
            "нижняя граница оси — 10 000 слов; для Влияния и Поляризации желательно 15–20 000",
            "короткие сообщения (<10 слов) участвуют только в метриках стиля",
        ]
        if not relative:
            limitations.append("в чате мало профилей: баллы по фиксированным якорям, "
                               "не по распределению внутри группы")
        if not tg_available:
            limitations.append("часть чатов без метаданных Telegram: реакции и ответы недоступны")
        guide = GUIDE[GUIDE_BY_TYPE.get(tid, 2)]
        out.append({
            "id": tid, "code": ctype["code"], "name": ctype["name"],
            "description": ctype["desc"], "size": len(group),
            "guide": {k: guide[k] for k in ("name", "size", "desc", "traits",
                                            "topics", "do", "dont", "tone")},
            "axes": axes, "quotes": quotes[:5], "psychometric": psychometric,
            "recommendations": ctype["rec"], "confidence": conf,
            "reasons": reasons[:4], "limitations": limitations,
            "members": [{"id": m.get("id"), "n": m.get("n"),
                         "w": int(m.get("w") or 0)} for m in group],
        })
    return {
        "min_words": MIN_WORDS, "recommended_words": RECOMMENDED_WORDS,
        "ideal_words": IDEAL_WORDS, "eligible": len(eligible), "below_min": below,
        "relative": relative, "groups": out,
        "types": [{"id": t["id"], "code": t["code"], "name": t["name"],
                   "short": t["short"]} for t in CLUSTER_TYPES],
        "guide": GUIDE,
        "axes": AXES,
    }


def refresh(people, chat=None):
    """Назначает кластеры профилям и, если передан чат, строит сводку.

    Вызов идемпотентен: повторное применение (после приклеивания метаданных
    Telegram) пересчитывает результат с учётом реакций и ответов.
    """
    all_people = people or []
    prof = [p for p in all_people if p.get("pr") and p.get("b")]
    eligible = [p for p in prof
                if int(p.get("w") or p.get("words_eff") or 0) >= MIN_WORDS]
    below = max(0, len(prof) - len(eligible))
    if not eligible:
        for p in all_people:
            p["cluster"] = None
            p["cl"] = None
        if chat is not None:
            chat["clusters"] = _summary(all_people, [], below, False, False)
        return None

    # Replies/mentions полученные доступны из social-графа чата.
    if chat is not None:
        leaders = ((chat.get("social") or {}).get("leaders") or [])
        received = {str(l.get("id")): l for l in leaders}
        for p in eligible:
            row = received.get(str(p.get("id"))) or {}
            cf = p.setdefault("cf", {})
            cf["replies_received"] = row.get("replies", 0)
            cf["mentions_received"] = row.get("mentions", 0)

    tg_available = any(
        (p.get("tg") or {}).get("reactions_total") is not None
        or (p.get("tg") or {}).get("replies") is not None
        for p in all_people)
    relative = len(eligible) >= MIN_PROFILES_FOR_Z
    gtokens, ggrams = _group_context(eligible)
    raws = [_features(p, gtokens, ggrams, tg_available) for p in eligible]
    axes = _axis_scores(raws, relative)

    # _tokens/_ngrams нужны при повторном refresh() после приклеивания
    # метаданных Telegram: удаляем их только при сборке payload в панель.

    ids = {id(p) for p in eligible}
    for p, a in zip(eligible, axes):
        ctype = _choose_type(a)
        conf = _confidence(p, tg_available, relative)
        p["cluster"] = _person_cluster(p, ctype, a, conf, 0)
        p["cl"] = ctype["id"]
    for p in all_people:
        if id(p) not in ids:
            p["cluster"] = None
            p["cl"] = None

    counts = Counter(p["cl"] for p in eligible)
    for p in eligible:
        p["cluster"]["size"] = counts[p["cl"]]

    if chat is not None:
        chat["clusters"] = _summary(all_people, eligible, below, relative, tg_available)
        by_id = {str(p["id"]): p.get("cluster") for p in all_people}
        for leader in ((chat.get("social") or {}).get("leaders") or []):
            leader["cluster"] = by_id.get(str(leader.get("id")))
    return chat.get("clusters") if chat is not None else None
