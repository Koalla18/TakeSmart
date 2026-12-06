"""Grounded replies for routine turns that should not be escalated."""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.app.core.avito_bot_engine import PiiMasker, keyword_matches, mentions_other_city, normalize, normalize_phone, valid_full_name
from src.app.core.avito_quotes import mentions_product, refers_to_listing

_PRIZE_CLAIM = re.compile(
    r"\b(?:розыгрыш\w*|выигра(?:л\w*|ш\w*)|(?:выдать|забрать|получить|дайте)\s+(?:мой\s+)?приз)\b",
    re.IGNORECASE,
)
_CARRIER = r"(?:сд[эе]к(?:ом|ами|а|е|у)?|cdek)"
_PICKUP_POINT = r"(?:пвз|пункт(?:а|е|у|ом|ы)?\s+выдачи)"
_ADDRESS_REQUEST = re.compile(
    r"\b(?:напишите|укажите|пришлите|подскажите|уточните|нужен)\b[^.!?\n]{0,95}"
    rf"\b(?:адрес|{_PICKUP_POINT})\b", re.IGNORECASE,
)
_DELIVERY = re.compile(rf"\b(?:{_PICKUP_POINT}|{_CARRIER}|доставк\w*|курьер\w*)\b", re.I)
_ADDRESS_CORRECTION = re.compile(
    r"\b(?:ошиб(?:ся|лась)\s+(?:с\s+)?адрес\w*|не\s+тот\s+адрес|адрес\s+(?:не\s+тот|неверн\w*|неправильн\w*))\b",
    re.IGNORECASE,
)
_ADDRESS_FRAGMENT = re.compile(r"\b(?:улиц\w*|удиц\w*|ул\b|дом\b|корпус\b|проспект\w*|переул\w*|пвз\b)", re.I)
_ADDRESS_NUMBER = re.compile(r"(?:\b\d{1,5}[а-яa-z]?\b|https?://|\b[а-яa-z]{2,}\d{2,}\b)", re.I)
_OTHER_REQUEST = re.compile(r"\b(?:менеджер\w*|возврат\w*|жалоб\w*|претенз\w*|оплат\w*|сколько|поч[её]м)\b", re.I)
_HELLO = re.compile(r"(?:здравствуй(?:те)?|здраствуйте|привет(?:ствую)?|добр(?:ый|ое|ого) (?:день|дня|вечер|вечера|утро|утра))")
_ABOUT_BOT = re.compile(r"(?:кто )?(?:вы|ты|это) (?:бот|робот|ии|живой человек|реальный человек)(?: или (?:человек|бот|робот))?")
_SHOP_VISIT_TOPIC = re.compile(r"\b(?:адрес\w*|где вас (?:найти|искать)|где вы находитесь|куда подъезжать|"
                               r"где самовывоз|с которого часа работаете|где (?:можно )?(?:сам )?(?:телефон |товар )?посмотреть до оплаты|"
                               r"до скольки|открыты|закрыты|открываетесь|закрываетесь|закроетесь|откроетесь|павильон|часы работы|режим работы)\b")
_SHOP_VISIT_WORDS = frozenset((
    "привет здравствуйте доброго времени суток добрый день вечер доброе утро спасибо ясно хорошо подскажите скажи скажите "
    "напомни напомнишь напомните пожалуйста просто а и как какой какому у к в по во с на вас вы ваш вашего мне "
    "магазин магазина магазине забрать забирать самовывоз самовывоза самовывозом где найти искать находитесь "
    "адрес адреса адресу адресом москве если я сам сама поеду приеду подъеду сегодня завтра сейчас уже еще открыты закрыты "
    "открываетесь закрываетесь закроетесь откроетесь до со скольки сколько часы режим работы когда куда подъезжать "
    "не курсе если понедельник вторник среда четверг пятница суббота воскресенье павильон приставкой какого "
    "сам телефон товар можно посмотреть оплаты самовывоз которого часа работаете уточнять человека надо понял поняла "
    "поеду обе оба вечером утром днем"
).split())
_REQUEST_STAFF = re.compile(
    r"\b(?:(?:позовите|позвать|подключите|подключить|соедините|переключите|передайте|хочу поговорить|можно поговорить)"
    r"\b[^.!?\n]{0,55}\b(?:менеджер\w*|сотрудник\w*|оператор\w*|человек\w*)|"
    r"(?:нужен|можно|дайте|хочу)\s+(?:живого\s+)?(?:менеджер\w*|оператор\w*|сотрудник\w*))\b"
)
_STAFF_CASE = re.compile(
    r"\b(?:возврат\w*|вернуть\s+(?:деньги|товар|заказ|покупку)|заводск\w*\s+брак\w*|"
    r"не\s+работает|слома(?:лся|лась|лось)|претензи\w*|жалоб\w*|"
    r"скиньте\s+(?:цену|ценник)|уступ\w*|поторг\w*|торг|скидк\w*|реквизит\w*|бик|"
    r"(?:выставить|выставьте|пришлите)\s+сч[её]т)\b", re.I,
)
_NO_STAFF_REQUEST = re.compile(r"\b(?:не (?:надо|нужно|хочу) (?:позвать|звать|подключать|беспокоить|говорить с)|без менеджера)\b")
_RESERVE_CONSENT = re.compile(
    r"\b(?:беру|забираю|забронируй(?:те)?|бронируй(?:те)?|заброньте|отложи(?:те)?|зарезервируйте|оформляйте|"
    r"да\s+(?:оформим|бронируем)|давай(?:те)?\s+(?:оформим|забронируем|отложим)|"
    r"(?:хочу|давай(?:те)?|прошу)\s+(?:оформить|забронировать|отложить))\b"
)
_NO_RESERVE = re.compile(
    r"\b(?:не\s+(?:беру|забираю|буду брать|хочу|бронируй(?:те)?|оформляй(?:те)?|откладывай(?:те)?)|"
    r"(?:пока\s+)?не\s+(?:надо|нужно)\s+(?:оформлять|брон\w*)|передумал\w*)\b"
)
_CONDITIONAL_BOOKING = re.compile(r"\b(?:если (?:я |мы |бы |потом |напишу|скажу)|допустим|например|пока думаю|что будет)\b")
_NO_BOOKING_TURN = frozenset((
    "стоп нет спасибо я пока передумал передумала пожалуйста ничего давайте теперь сегодня просто только смотрю "
    "выбираю спрашиваю цену цены приеду подъеду посмотреть хочу сам сама не оформлять надо нужно нужна "
    "бронь ставить бронировать откладывать оформляй оформляйте бронируй бронируйте бронируем откладывайте"
).split())
_RESERVE_QUESTION = re.compile(
    r"\b(?:напишите|укажите|подскажите|пришлите)\b[^.!?\n]{0,125}\b(?:фио|телефон\w*|имя)\b", re.I,
)
_BOOKING_TIME_QUESTION = re.compile(
    r"\b(?:к(?:о)? скольки|во сколько|в какое время|когда)\b[^.!?\n]{0,60}\b(?:ждать|подъехать|приехать|прийти|ожидать)\b|"
    r"\b(?:ждать|ожидать)\b[^.!?\n]{0,40}\b(?:к(?:о)? скольки|во сколько|когда)\b", re.I,
)
_BOOKING_CONFIRM_QUESTION = re.compile(
    r"\b(?:оформить|забронировать|отложить)\b[^.!?\n]{0,60}\b(?:брон\w*|товар|его|её|его)\b", re.I,
)
_UPDATED_PRICE_QUESTION = re.compile(r"подходит вам эта цена\b")
_PICKUP_OFFER = re.compile(
    r"\b(?:(?:хотите|желаете|давайте|можем|могу)\s+(?:вам\s+)?(?:забронировать|отложить)|"
    r"(?:оформить|подтвердить)\s+бронь)\b|"
    r"(?:^|[.!?]\s+|\n)(?:забронировать|отложить)\b[^.!?\n]{0,65}\?", re.I,
)
_PICKUP_CONTACT_PROMPT = re.compile(
    r"\b(?:брон\w*|резерв\w*|заявк\w*)\b[^.!?\n]{0,90}\b(?:фио|имя|телефон\w*)\b|"
    r"\b(?:фио|имя|телефон\w*)\b[^.!?\n]{0,90}\b(?:брон\w*|резерв\w*|заявк\w*)\b", re.I,
)
_PICKUP_ARRIVAL = re.compile(
    r"\b(?:(?:через\s+\d{1,3}\s+(?:мин\w*|час\w*)|сейчас|сегодня|завтра|послезавтра)\s+)?"
    r"(?:подъеду|приеду|подойду|заеду|зайду|заберу|самовывоз)"
    r"(?:\s+(?:через\s+\d{1,3}\s+(?:мин\w*|час\w*)|сегодня|завтра|послезавтра|к\s+\d{1,2}(?:[: ]\d{2})?))?\b", re.I,
)
_PICKUP_YES = re.compile(r"да(?: (?:я )?хочу| дава(?:й|йте))?|дава(?:й|йте)|конечно|подтверждаю|оформляйте")
_PICKUP_DESTINATION = r"(?:в\s+(?:[мб]агазин|павильон)|к\s+вам|сам[аи]?)"
_PICKUP_LOCATION = re.compile(rf"\s+{_PICKUP_DESTINATION}\b", re.I)
_FULFILMENT_QUESTION = re.compile(
    r"\b(?:забрать|самовывоз)\b[^.!?\n]{0,100}\b(?:достав\w*|привез\w*|курьер\w*)\b[^.!?\n]*\?|"
    r"\b(?:достав\w*|привез\w*|курьер\w*)\b[^.!?\n]{0,100}\b(?:забрать|самовывоз)\b[^.!?\n]*\?", re.I,
)
_BOOKING_DATA_QUESTION = re.compile(
    r"(?:а )?(?:(?:если (?:я )?(?:бы (?:я )?)?(?:захочу|захотел[аи]?) (?:бронь|забронировать)) )?"
    r"(?:(?:что|какие данные) (?:нужно|нужны)(?: (?:указать|написать|сообщить))?)"
    r"(?: (?:для брони|для бронирования|чтобы забронировать))?"
)
_BOOKING_TIME = re.compile(r"\b(?:к|в)\s+([01]?\d|2[0-3])(?:(?::|\s+)([0-5]\d))?(?:\s+час(?:у|ам|а|ов)?)?\b", re.I)
_TIME_ONLY_BOOKING_WORDS = frozenset((
    "а да тогда пожалуйста мне нам я мы на сегодня его ее их этот эту отложите отложи забронируйте "
    "забронируй бронируйте заброньте зарезервируйте самовывоз заберу приеду подъеду"
).split())
_ACCEPT_PRICE = re.compile(r"(?:да\s+)?(?:подходит|согласен|согласна|устраивает|беру|да|давайте)")
_CONTACT = re.compile(r"(?<!\d)(?:\+?7|8)?[\s(.-]*(?:\d[\s().-]*){10}(?!\d)")
_PHONE_SECRET = re.compile(
    r"\b(?:cvv|cvc|код из смс|пин[- ]?код|номер вашей карты)\b|(?<!\d)(?:\d[ -]?){15,19}\d(?!\d)", re.I,
)
_WARRANTY = re.compile(r"\bгаранти(?!р)\w*\b", re.I)
_DURATION_QUESTION = re.compile(r"\b(?:сколько|скок[ао]?)\s+(?:лет|месяцев|дней)\b", re.I)
_WARRANTY_TERMS = re.compile(r"\b(?:гаранти\w*|гарантийн\w*)\b", re.I)
_TERM = re.compile(r"\b\d+\s*(?:месяц\w*|дн(?:ей|я)|год\w*|лет)\b", re.I)
_DELIVERY_REQUEST = re.compile(rf"\b(?:достав\w*|отправ\w*|курьер\w*|привез\w*|{_CARRIER}|{_PICKUP_POINT})\b", re.I)
_SEND_INFORMATION = re.compile(r"\bотправ\w*\s+(?:(?:мне|нам|пожалуйста|ещ[её]|его|е[её])\s+){0,3}"
                               r"(?:фото\w*|видео\w*|ссылк\w*|сообщени\w*|номер|чек|сч[её]т|реквизиты|цен\w*|прайс|адрес)\b", re.I)
_CARRIER_LINK = re.compile(rf"\b(?:ссылк\w*|адрес)\s+(?:на\s+)?(?:{_CARRIER}|{_PICKUP_POINT})\b", re.I)
_DECLINE_DELIVERY = re.compile(r"\b(?:без\s+доставки|не\s+доставкой|"
                               r"от\s+доставки\s+(?:я\s+)?(?:отказал(?:ся|ась|ись)|отказываюсь)|"
                               r"доставк[ау]\s+(?:мне\s+)?не\s+(?:нужн[ао]|надо|хочу)|"
                               r"не\s+(?:нужн[ао]|надо|хочу)\s+(?:мне\s+)?доставк[ау]|"
                               r"не\s+отправляй(?:те)?)\b(?!\s+ли\b)", re.I)
_SHIPPING_METHOD = rf"(?:{_CARRIER}|курьер(?:а|ом)?)"
_DECLINE_CARRIER = re.compile(rf"\b(?:без\s+{_SHIPPING_METHOD}|{_SHIPPING_METHOD}\s+не\s+(?:надо|нужен|хочу)|"
                             rf"не\s+(?:надо|нужен|хочу)\s+{_SHIPPING_METHOD})\b", re.I)
_PICKUP_IN_PERSON = re.compile(r"(?:я\s+)?(?:сам(?:а|и)?\s+(?:забер\w+|приед\w+)|"
                               r"(?:забер\w+|приед\w+)\s+сам(?:а|и)?|(?:хочу\s+)?забрать\s+в\s+магазине)", re.I)
_CITY_ONLY = re.compile(r"(?:(?:я|мы|доставка|доставить)\s+)?(?:(?:в|во|из|до)\s+)?[а-яё-]+(?:\s+[а-яё-]+)?", re.I)
_NEGATED_CITY = re.compile(r"\bне\s+(?:в|из|до)\s+[а-яё-]+", re.I)
_DELIVERY_PRICE = re.compile(r"\b(?:сколько|поч[её]м|стоимост\w*|цен[ауы])\b", re.I)
_TRANSIT_TIME = re.compile(
    r"\b(?:сколько|скок[ао]?)\s+(?:(?:будет|надо|примерно)\s+)?(?:ждать|ехат[ьъ]|дней|по времени)|"
    r"\b(?:како[йе]|сколько)\s+(?:срок|время)\s+(?:доставк\w*|отправк\w*)\b|"
    r"\bкогда\s+(?:приедет|доставят|привезут)\b", re.I,
)
_DELIVERY_DEADLINE = re.compile(r"\b(?:гарантиру\w*|успеет\w*|точно (?:успеет|прид[её]т))\s+(?:к|до)\s+(?:завтра|послезавтра|выходных|пятниц\w*)\b", re.I)
_NON_DELIVERY_PRICE = re.compile(
    r"\b(?:по\s*ч[её]м|сколько\s+за|цена\s+(?:устройства|товара|на\s+)|финальн\w*\s+цен\w*)\b", re.I,
)
_REGION = re.compile(r"\b(?:в (?:регион\w*|другой город)|по россии|норильск\w*|подольск\w*)\b", re.I)
_LOCAL = re.compile(r"\b(?:москв\w*|мск)\b", re.I)
_SPLIT_TOPICS = re.compile(
    r"(?<=[?!.;])(?<!\bул\.)(?<!\bд\.)(?<!\bг\.)(?<!\bпр\.)\s+|\n+|(?:,\s*|\s+(?:и|а)\s+)(?=(?:а\s+|и\s+)?"
    rf"(?:(?:можете|сможете)\b[^?!.;]{{0,52}}\b(?:{_CARRIER}|курьером|отправить|доставить)\b|"
    r"(?:можно\s+(?:ли\s+)?)?(?:проверить|осмотреть)\b[^?!.;]{0,54}\b(?:до оплаты|перед оплатой)\b|"
    r"(?:(?:как(?:ая|ие|ой)?|можно(?: ли)?|есть ли|сколько стоит|хочу|могу|какая|по)\s+)?"
    rf"(?:(?:что|как)\s+(?:насч[её]т|с|по)\s+)?"
    rf"(?:гаранти|достав|отправ|курьер|{_CARRIER}|{_PICKUP_POINT}|самовывоз|сколько|по\s*ч[её]м|цена|оплат|карт|кредит|рассроч|трейд|trade|обмен|сдать|адрес)))", re.I,
)
_POLICY_HEADER = re.compile(r"^[А-ЯЁ][А-ЯЁ /-]{2,}(?:\s*:)?$")
_REGION_POLICY = re.compile(r"^(?:в другие регионы|в регионы|по россии)\b", re.I)
_MOSCOW_POLICY = re.compile(r"^(?:по москве|доставка по москве)\b", re.I)
_SELF_PICKUP_POLICY = re.compile(r"^самовывоз\b", re.I)
_ACTION_TEXT = re.compile(r"^(?:попроси|рассчитай|скажи|уточни|назови|пришли|передай|сообщи)\b", re.I)
_ACKNOWLEDGEMENT = re.compile(r"(?:ну |ага )?(?:ок|оке[йи]|понял[аи]?|ясно|принято|понятно)")
_PURCHASE_PAUSE = re.compile(
    r"(?:(?:я|мы|мне|нам) )?(?:"
    r"(?:(?:пока|еще|просто) ){0,3}(?:смотр(?:ю|им)|присматрива(?:юсь|емся)|выбира(?:ю|ем)|подума(?:ю|ем))|"
    r"(?:(?:надо|нужно|хочу|хотим) )?(?:еще )?(?:с [а-я-]+ )?посовет(?:оваться|уюсь|уемся)(?: с [а-я-]+)?|"
    r"(?:я |мы )?(?:напишу|напишем|вернусь|вернемся) (?:позже|потом)|"
    r"не заморачивай(?:те)?сь|"
    r"пока (?:ничего )?не (?:бронируйте|откладывайте|оформляйте))"
)
_PAUSE_COURTESY = re.compile(
    r"спасибо(?: вам| большое| что (?:разобрались|объяснили|ответили))?|понял[аи]?|хорошо|(?:ну )?ладно(?: понял[аи]?)?"
)


def unverified_prize_reply(pending: str, history: list[tuple[str, str]]) -> str | None:
    if not _PRIZE_CLAIM.search(pending):
        if not re.search(r"\bприз(?:а|ом|у)?\b", pending, re.I) or not any(
            author == "client" and _PRIZE_CLAIM.search(text) for author, text in history[-5:]
        ):
            return None
        return "Доставку приза подтвердить не могу. У нас нет подтверждения такого розыгрыша."
    seen = any(author == "client" and normalize(message) == normalize(pending) for author, message in history[:-1])
    if seen:
        return "Без официального объявления магазина подтвердить выигрыш и выдать приз не получится."
    return ("У нас нет подтверждения этого розыгрыша, поэтому выдать приз не могу. "
            "Если видели объявление об акции, пришлите, пожалуйста, ссылку на официальную публикацию магазина.")


def incomplete_delivery_address_reply(pending: str, history: list[tuple[str, str]]) -> str | None:
    if _OTHER_REQUEST.search(pending) or _ADDRESS_NUMBER.search(pending) or "?" in pending:
        return None
    correction = bool(_ADDRESS_CORRECTION.search(pending))
    if not correction and not _ADDRESS_FRAGMENT.search(pending):
        return None
    staff_messages = [message for author, message in reversed(history[-10:]) if author != "client"]
    request = next((message for message in staff_messages[:3]
                    if _DELIVERY.search(message) and _ADDRESS_REQUEST.search(message)), None)
    if not request:
        return None
    prefix = "Ничего страшного." if correction else "Спасибо. Не хватает номера дома."
    if re.search(rf"\b(?:{_PICKUP_POINT}|{_CARRIER})\b", request, re.I):
        return f"{prefix} Пришлите, пожалуйста, улицу и номер дома пункта выдачи СДЭК или ссылку на него."
    return f"{prefix} Напишите, пожалуйста, улицу и номер дома для доставки."


def social_reply(text: str) -> str | None:
    normalized = normalize(text)
    if _ABOUT_BOT.fullmatch(normalized):
        return "Я виртуальный помощник TakeSmart. Могу проверить цену и варианты по прайсу. Если хотите, подключу менеджера."
    if _HELLO.fullmatch(normalized) or re.fullmatch(r"прив|првиет|прев[еи]т|привте|привт", normalized):
        return "Чем могу помочь с покупкой?"
    return None


def pauses_purchase(text: str) -> bool:
    """Recognize a pause only when there is no new request in the same turn."""
    if "?" in text:
        return False
    text = re.sub(r"(\bспасибо(?: вам)?),\s*(?=что\s)", r"\1 ", text, flags=re.I)
    clauses = [part for raw in re.split(r"[.!…,;\n]+|\s+[—–-]\s+|\s+и\s+", text)
               if (part := normalize(raw)) and not _PAUSE_COURTESY.fullmatch(part)]
    return bool(clauses) and all(_PURCHASE_PAUSE.fullmatch(part) for part in clauses)


def asks_store_visit(text: str) -> bool:
    words = normalize(text)
    return bool(_SHOP_VISIT_TOPIC.search(words) and set(words.split()) <= _SHOP_VISIT_WORDS)


def is_acknowledgement(text: str) -> bool:
    return bool(_ACKNOWLEDGEMENT.fullmatch(normalize(text)))


def asks_for_staff(text: str) -> bool:
    normalized = normalize(text)
    return bool(_REQUEST_STAFF.search(normalized) and not _NO_STAFF_REQUEST.search(normalized))


def requires_staff(text: str, configured_topics: str) -> bool:
    text = re.sub(r"\bбез\s+(?:(?:всяк\w*|лишн\w*)\s+)?(?:скидок(?: и менеджеров)?|менеджер\w*)\b", "", text, flags=re.I)
    if asks_for_staff(text) or _STAFF_CASE.search(text):
        return True
    normalized = normalize(text)
    return any(keyword_matches(topic, normalized) for topic in re.split(r"[,;\n]", configured_topics) if topic.strip())


_CLARIFY_LEAD = re.compile(
    r"^(?:(?:пожалуйста|скажите|подскажите|извините|уточните|поясните|"
    r"(?:вы )?можете|не могли бы (?:вы )?|(?:я )?не (?:совсем )?(?:понял[аи]?|понимаю))\b\s*)+"
)
_EMPTY_QUESTION = re.compile(
    r"(?:(?:уточнить|пояснить|повторить|переформулировать|уточните|поясните|повторите|"
    r"переформулируйте)\s*)?(?:пожалуйста )?(?:"
    r"(?:а )?(?:что|чем) (?:(?:именно|конкретно|бы|вы|вам|вас|хотите|хотели|желаете) )*"
    r"(?:уточнить|узнать|интересует|интересуетесь|имели в виду|имеете в виду|подсказать)|"
    r"(?:ваш |свой )?(?:вопрос|запрос)(?: подробнее)?|о ч[её]м (?:именно )?(?:вы говорите|речь)"
    r")?(?: пожалуйста)?"
)


def without_empty_questions(reply: str) -> str:
    """Drop only whole, non-specific questions. Preserve concrete questions and quoted prices."""
    parts = re.split(r"(?<=[.!?…])(?=\s)|(?<=\n)", reply)
    kept = []
    for part in parts:
        words = normalize(part).strip("* ")
        if words and (_EMPTY_QUESTION.fullmatch(_CLARIFY_LEAD.sub("", words)) or re.fullmatch(
            r"по .+ вам подсказать цену или доступные комплектации", words
        )):
            continue
        kept.append(part)
    return "".join(kept).strip()


def clarification_for(pending: str, subject: str | None = None) -> str:
    if re.fullmatch(r"(?:а )?как (?:это |его |ее )?проверить (?:при покупке|до оплаты)", normalize(pending)):
        item = f"у {subject}" if subject else "у товара"
        return f"Что вы хотите проверить {item} перед покупкой — внешний вид или работу устройства?"
    if _SEND_INFORMATION.search(pending) and re.search(r"\b(?:фото\w*|видео\w*)\b", pending, re.I):
        return "Дополнительных фото и видео у меня сейчас нет. Могу проверить характеристики конкретной модели по прайсу."
    if re.search(r"\b(?:сколько|поч[её]м|цен[ауы])\b", pending, re.I) and re.search(
        r"\bзащитн\w*\s+стекл\w*\b", pending, re.I
    ):
        return "Цену защитного стекла по текущему прайсу пока не могу подтвердить."
    if re.search(r"\b(?:чехол\w*|стекло)\b", pending, re.I):
        return (f"Вам нужен аксессуар для {subject} или для другой модели?" if subject
                else "Для какой модели вы подбираете аксессуар?")
    if re.search(r"\b(?:ремонт\w*|замени\w*|замен[ау])\b", pending, re.I):
        return (f"Вы спрашиваете о стоимости ремонта {subject}?" if subject
                else "Подскажите, пожалуйста, для какой модели нужна стоимость ремонта?")
    if subject and re.search(r"\b(?:этот или тот|не понял[аи]? какой|какой именно)\b", normalize(pending)):
        return f"Мы смотрели {subject}. Подскажите, какой вариант уточнить — можно назвать цвет, память или цену из списка."
    if _delivery_requested(pending):
        return "Подскажите, пожалуйста, в какой город нужна доставка?"
    if _WARRANTY.search(pending):
        return "Подскажите, пожалуйста, вас интересует срок гарантии или обращение по уже купленному товару?"
    if re.search(r"\b(?:цена|поч[её]м|сколько стоит|в наличии|есть)\b", pending, re.I):
        return "Подскажите, пожалуйста, какую модель и комплектацию вы рассматриваете?"
    return ""


def _agrees_to_book(text: str) -> bool:
    return bool(_RESERVE_CONSENT.search(text) and not (_CONDITIONAL_BOOKING.search(text) or _NO_RESERVE.search(text)))


def declines_booking(text: str) -> bool:
    return bool(re.search(r"\b(?:не (?:бронируй\w*|бронируем|оформляй\w*|откладывай\w*)|"
                          r"не (?:надо|нужно) (?:ставить бронь|бронировать)|"
                          r"(?:брон\w*|оформлять|откладывать) (?:пока )?не (?:надо|нужно|нужна))\b", normalize(text)))


def booking_question_reply(pending: str, order_status: str | None, cancelable: bool) -> str | None:
    words = normalize(pending)
    if not order_status and declines_booking(words) and set(words.split()) <= _NO_BOOKING_TURN:
        return "Хорошо, оставим без брони."
    if not re.search(r"\b(?:брон\w*|заброн\w*|заказ\w*|заявк\w*)\b", words):
        return None
    tokens = set(words.split())
    if "отменить" in tokens and tokens & {"можно", "как"} and tokens <= {
        "а", "если", "я", "потом", "передумаю", "бронь", "заказ", "заявку", "можно", "ли",
        "будет", "как", "отменить", "его", "ее",
    }:
        if cancelable or not order_status:
            return "Да, бронь можно отменить. Для этого напишите в этот чат." + (
                " Ваша заявка пока действует." if cancelable else " Сейчас в этом диалоге нет оформленной брони.")
        if order_status == "cancelled":
            return "Ваша заявка уже отменена."
        return "По текущей заявке отмену нужно уточнить у менеджера."
    if _CONDITIONAL_BOOKING.search(words) and re.search(r"\b(?:напишу|скажу)\b", words) and "беру" in words:
        status = "" if order_status else "Сейчас брони нет. "
        return status + "Чтобы оформить бронь, нужно выбрать конкретный товар и указать имя, телефон и время самовывоза."
    if _BOOKING_DATA_QUESTION.fullmatch(words):
        return "Для брони понадобятся выбранная комплектация, имя, номер телефона и время самовывоза."
    if not order_status and "не" in tokens and tokens <= {
        "я", "пока", "просто", "только", "смотрю", "спрашиваю", "бронить", "бронировать",
        "не", "надо", "нужно", "бронируй", "бронируйте",
    }:
        return "Хорошо. Если захотите отложить товар, напишите."
    return None


def booking_consent(pending: str, history: list[tuple[str, str]]) -> bool:
    normalized = normalize(pending)
    if _NO_RESERVE.search(normalized) or declines_booking(normalized):
        return False
    if _agrees_to_book(normalized):
        return True
    latest_staff_text = next((message for author, message in reversed(history) if author in ("bot", "staff")), "")
    if re.fullmatch(r"(?:да|давайте|конечно|подтверждаю|оформляйте)", normalized) and _BOOKING_CONFIRM_QUESTION.search(
        normalize(latest_staff_text)
    ):
        return True
    accepts_new_price = bool(_ACCEPT_PRICE.fullmatch(normalized) and _UPDATED_PRICE_QUESTION.search(
        normalize(latest_staff_text)
    ))
    if not (_CONTACT.search(pending) or accepts_new_price):
        return False
    awaiting_contact = False
    # Contact details finish a booking only if the buyer had agreed and we asked for them.
    for author, message in reversed(history[-12:]):
        if author in ("bot", "staff") and re.search(r"\b(?:брон\w*|отлож\w*|заявк\w*)\b", message, re.I):
            awaiting_contact |= bool(_RESERVE_QUESTION.search(message))
        if author == "client":
            previous = normalize(message)
            if _NO_RESERVE.search(previous) or declines_booking(previous):
                return False
            if _agrees_to_book(previous):
                return awaiting_contact or accepts_new_price
    return False


def booking_history(history: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Identify a standalone full name only when the previous staff turn requested it."""
    labelled = []
    asked_name = False
    staff_turn = False
    for author, text in history:
        if author in ("bot", "staff"):
            requests_name = bool(_RESERVE_QUESTION.search(text) and re.search(r"\b(?:имя|фио|фамилию)\b", text, re.I))
            asked_name = requests_name or (staff_turn and asked_name)
            staff_turn = True
        elif author == "client":
            if asked_name and re.fullmatch(r"[А-ЯЁ][а-яё-]+(?:[ \t]+[А-ЯЁ][а-яё-]+){1,2}", text.strip()) and not mentions_product(text):
                text = f"ФИО: {text.strip()}"
            staff_turn = False
        labelled.append((author, text))
    return labelled


def _pickup_contacts(text: str) -> tuple[str, str | None] | None:
    """Parse a contact-only turn while the buyer is answering a booking prompt."""
    match = _CONTACT.search(text)
    phone = normalize_phone(match[0]) if match else None
    name = text[:match.start()] + " " + text[match.end():] if match else text
    name = re.sub(r"\b(?:фио|имя|мой (?:номер|телефон)|номер телефона|телефон)\s*[:–—-]?", " ", name, flags=re.I)
    name = " ".join(name.strip(" ,;:.–—-\n").split())
    if name:
        parts = name.split()
        labelled = bool(re.match(r"\s*(?:фио|имя)\s*:", text, re.I))
        has_patronymic = len(parts) == 3 and bool(re.search(r"(?:вич|вна|ыч|ична|оглы|кызы)$", parts[-1], re.I))
        if (len(parts) not in (2, 3) or not valid_full_name(name) or mentions_product(name)
                or re.search(r"\b(?:нет|не|хочу|спасибо|самовывоз|номер|позже|достав\w*|приед\w*|подъед\w*)\b", name, re.I)
                or not (phone or labelled or has_patronymic or all(word[0].isupper() for word in parts))):
            return None
        name = name.title()
    return (name, phone) if name or phone else None


def _pickup_choice(text: str, previous: list[tuple[str, str]]) -> tuple[str, str, str | None] | None:
    if not previous or previous[-1][0] == "client" or "?" in text or _NO_RESERVE.search(normalize(text)):
        return None
    arrival = _PICKUP_ARRIVAL.search(text)
    if (not arrival or declines_booking(text) or _CONDITIONAL_BOOKING.search(normalize(text))
            or re.search(r"\bне\s*$", text[:arrival.start()], re.I)):
        return None
    location = _PICKUP_LOCATION.match(text, arrival.end())
    end = location.end() if location else arrival.end()
    prefix = re.sub(rf"\b{_PICKUP_DESTINATION}[\s,]*$", "", text[:arrival.start()], flags=re.I)
    suffix = text[end:].strip(" ,.-—–\n")
    remainder = (prefix + " " + suffix).strip(" ,.-—–\n")
    latest = previous[-1][1]
    if _PICKUP_OFFER.search(latest):
        if _PICKUP_YES.fullmatch(normalize(remainder)):
            return text, "", None
        if _PICKUP_YES.fullmatch(normalize(prefix)) and (contacts := _pickup_contacts(suffix)):
            return arrival[0], *contacts
    if _FULFILMENT_QUESTION.search(latest) and any(
        _agrees_to_book(normalize(message)) for author, message in previous[-2:-1] if author == "client"
    ):
        contacts = _pickup_contacts(remainder) if remainder else ("", None)
        if contacts is not None:
            return arrival[0], *contacts
    return None


def pickup_booking(pending: str, history: list[tuple[str, str]]) -> tuple[str, str, str | None] | None:
    """Recover explicit pickup consent and contacts from the messages the buyer actually saw."""
    turns = list(history[-16:])
    while turns and turns[-1][0] == "client":
        turns.pop()
    if not turns or declines_booking(pending) or _NO_RESERVE.search(normalize(pending)) or "?" in pending:
        return None
    if choice := _pickup_choice(pending, turns):
        return choice
    latest = turns[-1][1]
    contact = _pickup_contacts(pending)
    price_accepted = bool(_UPDATED_PRICE_QUESTION.search(normalize(latest)) and _ACCEPT_PRICE.fullmatch(normalize(pending)))
    if (contact and _PICKUP_CONTACT_PROMPT.search(latest)) or price_accepted:
        name, phone = contact or ("", None)
    else:
        return None

    for position in range(len(turns) - 1, -1, -1):
        author, message = turns[position]
        if author != "client":
            if not (_PICKUP_CONTACT_PROMPT.search(message) or _UPDATED_PRICE_QUESTION.search(normalize(message))):
                break
            continue
        if choice := _pickup_choice(message, turns[max(0, position - 2):position]):
            visit, prior_name, prior_phone = choice
            return visit, name or prior_name, phone or prior_phone
        if (_PICKUP_ARRIVAL.search(message) and _agrees_to_book(normalize(message)) and "?" not in message
                and not declines_booking(message) and not _NO_RESERVE.search(normalize(message))):
            return message, name, phone
        details = _pickup_contacts(message)
        if not details:
            break
        name, phone = name or details[0], phone or details[1]
    return None


def pickup_method_details(text: str) -> tuple[str, str, str | None] | None:
    """Read a reply to the pickup/delivery choice without inferring consent from the method."""
    words = normalize(text)
    if "?" in text or _NO_RESERVE.search(words) or _CONDITIONAL_BOOKING.search(words):
        return None
    arrival = _PICKUP_ARRIVAL.search(text)
    if arrival is None or not set(normalize(text[:arrival.start()]).split()) <= {
        "да", "я", "сам", "сама", "давай", "давайте", "тогда", "к", "вам", "лучше",
    }:
        return None
    location = _PICKUP_LOCATION.match(text, arrival.end())
    end = location.end() if location else arrival.end()
    trailing = text[end:].strip(" ,.-—–\n")
    contact = _pickup_contacts(trailing) if trailing else ("", None)
    return (arrival[0], *contact) if contact is not None else None


def pickup_contact_turn(text: str, history: list[tuple[str, str]], *, confirming_price: bool) -> tuple[str, str | None] | None:
    if confirming_price and not _ACCEPT_PRICE.fullmatch(normalize(text)):
        return None
    current = ("", None) if confirming_price else _pickup_contacts(text)
    if current is None or "?" in text or declines_booking(text):
        return None
    name, phone = current
    past = list(history[-16:])
    pending_lines = {normalize(line) for line in text.splitlines()}
    while past and past[-1][0] == "client" and normalize(past[-1][1]) in pending_lines:
        past.pop()
    for author, message in reversed(past):
        if name and phone:
            break
        if author != "client":
            if _PICKUP_CONTACT_PROMPT.search(message) or _UPDATED_PRICE_QUESTION.search(normalize(message)):
                continue
            break
        if (parts := _pickup_contacts(message)) is None:
            break
        name, phone = name or parts[0], phone or parts[1]
    return name, phone


def booking_details_reply(pending: str, history: list[tuple[str, str]]) -> str | None:
    """Keep replies to a bot's booking-details request in that flow, not in free-form product search."""
    normalized = normalize(pending)
    if not history or "?" in pending or _NO_RESERVE.search(normalized) or declines_booking(normalized):
        return None
    if re.search(r"\b(?:цен\w*|поч[её]м|сколько стоит|карт\w*|кредит\w*|рассроч\w*|trade.?in|трейд.?ин|достав\w*)\b", normalized):
        return None

    staff_messages = [message for author, message in history if author in ("bot", "staff")][-6:]
    latest_turn = []
    for author, message in reversed(history):
        if author in ("bot", "staff"):
            latest_turn.append(message)
        elif latest_turn:
            break
    latest_staff_text = "\n".join(reversed(latest_turn))
    if not (_RESERVE_QUESTION.search(latest_staff_text) or _BOOKING_TIME_QUESTION.search(latest_staff_text)):
        return None
    asked_contact = any(_RESERVE_QUESTION.search(message) for message in staff_messages)
    asked_time = any(_BOOKING_TIME_QUESTION.search(message) for message in staff_messages)
    asked_to_book = any(re.search(r"\b(?:брон\w*|заброн\w*|отлож\w*)\b", normalize(message))
                        for message in staff_messages)
    if not asked_to_book or not (asked_contact or asked_time):
        return None

    clock = _BOOKING_TIME.search(pending)
    time_only_words = set(normalize(pending[:clock.start()] + " " + pending[clock.end():]).split()) if clock else set()
    has_time = bool(clock and time_only_words <= (_TIME_ONLY_BOOKING_WORDS | {"завтра", "послезавтра"}))
    visit_day = next((day[0] for message in [pending, *reversed(staff_messages)]
                      if (day := re.search(r"\b(?:сегодня|завтра|послезавтра)\b", normalize(message)))), "")
    visit_time = f"{visit_day} к {int(clock[1]):02d}:{clock[2] or '00'}" if has_time else ""
    client_messages = [message for author, message in booking_history([*history, ("client", pending)]) if author == "client"]
    current_name, current_phone = customer_pickup_contacts(client_messages[-1:])
    has_contact = bool(current_name or current_phone)
    correction = bool(re.search(r"\b(?:вы же|я же|уже отправил\w*|уже написал\w*)\b", normalized))
    if not (has_contact or has_time or correction):
        return None

    name, phone = customer_pickup_contacts(client_messages)
    missing = [label for label, value in (("ФИО", name), ("номер телефона", phone)) if not value]
    if missing:
        if has_time:
            return f"Понял, буду ждать вас {visit_time}. Для брони напишите, пожалуйста, {' и '.join(missing)}."
        return f"Спасибо, данные получил. Для брони напишите, пожалуйста, {' и '.join(missing)}."

    if asked_time and not has_time:
        if correction:
            return "Да, верно, ФИО и номер записал. Осталось уточнить время: к скольки вас ждать?"
        return f"Спасибо, {name.split()[0] if name else 'записал'}! К скольки вас сегодня ждать?"

    if has_time:
        return f"Спасибо, записал время — {visit_time}. Оформить бронь на это время?"
    return None


def timed_booking_prompt(pending: str, history: list[tuple[str, str]], hours: tuple[str, str] | None) -> str | None:
    clock = _BOOKING_TIME.search(pending)
    if not clock or not set(normalize(pending[:clock.start()] + " " + pending[clock.end():]).split()) <= _TIME_ONLY_BOOKING_WORDS:
        return None
    if not booking_consent(pending, history):
        return None
    hour, minute = int(clock[1]), clock[2] or "00"
    timestamp = f"{hour:02d}:{minute}"
    if hours and hours[0] < hours[1] and not hours[0] <= timestamp < hours[1]:
        if hour < 12 and len(clock[1]) == 1 and not clock[2]:
            evening = f"{hour + 12:02d}:00"
            if hours[0] <= evening < hours[1]:
                return f"Мы работаем с {hours[0]} до {hours[1]}. Вы имеете в виду {evening}?"
        return f"В {timestamp} магазин закрыт. Для самовывоза можно выбрать время с {hours[0]} до {hours[1]}."
    messages = [text for author, text in booking_history([*history, ("client", pending)]) if author == "client"]
    name, phone = customer_pickup_contacts(messages)
    missing = [label for label, value in (("ФИО", name), ("номер телефона", phone)) if not value]
    if not missing:
        return None
    return f"Понял, вы планируете подъехать к {timestamp}. Для брони напишите, пожалуйста, {' и '.join(missing)}."


def customer_phones(messages: list[str]) -> list[str]:
    return [match[0].strip() for text in messages for match in _CONTACT.finditer(text)]


def customer_pickup_contacts(messages: list[str]) -> tuple[str, str | None]:
    name, phone = "", None
    for message in reversed(messages):
        if name and phone:
            break
        if not name:
            masker = PiiMasker()
            masker.mask(message)
            name = next((value for key, value in masker.mapping.items() if key.startswith("[имя ")
                         and valid_full_name(value)), "")
        if not phone:
            phone = next((found for value in customer_phones([message]) if (found := normalize_phone(value))), None)
    return name, phone


def contains_payment_secret(text: str) -> bool:
    return bool(_PHONE_SECRET.search(text))


def _policy_sections(knowledge: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    section = ""
    for line in knowledge.splitlines():
        line = line.strip().lstrip("#").strip()
        if _POLICY_HEADER.fullmatch(line):
            section = normalize(line)
        elif line:
            if any(pattern.match(line) for pattern in (_REGION_POLICY, _MOSCOW_POLICY, _SELF_PICKUP_POLICY)):
                sections.setdefault("доставка", []).append(line)
            elif not section and _WARRANTY_TERMS.search(line) and _TERM.search(line):
                sections.setdefault("гарантия", []).append(line)
            else:
                sections.setdefault(section, []).append(line)
    return sections


def _statements(lines: list[str]) -> list[str]:
    return [part.strip() for line in lines for part in re.split(r"(?<=[.!?])\s+", line)
            if part.strip() and not _ACTION_TEXT.match(part.strip())]


@dataclass
class ShopAnswers:
    remaining: str
    facts: tuple[str, ...] = ()
    question: str | None = None


def _delivery_requested(text: str) -> bool:
    if _SEND_INFORMATION.search(text) and _CARRIER_LINK.search(text):
        return False
    text = _SEND_INFORMATION.sub("", text)
    return bool(_DELIVERY_REQUEST.search(_DECLINE_CARRIER.sub("", _DECLINE_DELIVERY.sub("", text))))


def delivery_in_context(pending: str, history: list[tuple[str, str]]) -> bool:
    """Use the buyer's latest delivery choice when explaining which charges a quote includes."""
    turns = [text for author, text in history if author == "client"]
    for turn in reversed([*turns, pending]):
        for part in reversed(_SPLIT_TOPICS.split(turn)):
            if _delivery_requested(part):
                return True
            if _DECLINE_DELIVERY.search(part) or _PICKUP_IN_PERSON.fullmatch(normalize(part)):
                return False
    return False


def _delivery_area(text: str) -> str | None:
    text = _NEGATED_CITY.sub("", text)
    if re.search(r"\bиз\s+[а-яё-]+", text, re.I):
        destination = re.sub(r"\bиз\s+[а-яё-]+", "", text, flags=re.I)
        if _LOCAL.search(destination) or mentions_other_city(destination):
            text = destination
    regional = _REGION.search(text) or mentions_other_city(_LOCAL.sub("", text))
    if regional and _LOCAL.search(text):
        return "choice"
    if regional:
        return "region"
    if _LOCAL.search(text):
        return "moscow"
    return None


def _has_delivery_address(text: str) -> bool:
    return bool(_ADDRESS_FRAGMENT.search(text) and _ADDRESS_NUMBER.search(text))


def _delivery_address_context(history: list[tuple[str, str]]) -> tuple[bool, bool]:
    asked, given = False, False
    for author, message in history:
        if author != "client":
            if _DELIVERY.search(message) and _ADDRESS_REQUEST.search(message):
                asked = not given
            continue
        shipping = _delivery_requested(message)
        if (_DECLINE_DELIVERY.search(message) or _ADDRESS_CORRECTION.search(message)
                or (shipping and _delivery_area(message))):
            asked, given = False, False
        if (asked or shipping) and _has_delivery_address(message) and not (
            _OTHER_REQUEST.search(message) or mentions_product(message) or "?" in message
        ):
            asked, given = False, True
    return asked, given


def _purchase_before_shipping(part: str) -> str:
    # Keep the selected item in “хочу Pixel 256 с доставкой в Казань”.
    match = _DELIVERY_REQUEST.search(part)
    if not match:
        return ""
    before = re.sub(r"\b(?:по|при|в|до|со?|через)\s*$", "", part[:match.start()].strip(), flags=re.I).strip(" ,")
    if re.search(r"\b(?:перевести|переводом|переведу)\b", before, re.I) and re.search(r"\bза\s+", before, re.I):
        return before
    return before if mentions_product(before) or refers_to_listing(before) else ""


_INSPECTION = re.compile(r"\b(?:провер(?:ить|ка|ку|ять)|осмотр(?:еть|а)?|посмотреть|включить)\b", re.I)
_BEFORE_PAYMENT = re.compile(r"\b(?:до (?:оплаты|покупки)|перед (?:оплатой|покупкой))\b", re.I)
_INSPECTED_PART = re.compile(r"\b(экран|диспле|камер|клавиатур|аккумулятор|упаковк)\w*", re.I)
_BOX_WEIGHT = re.compile(r"\b(?:вес\w*|весят)\b[^.!?]{0,65}\b(?:коробк\w*|упаковк\w*)\b"
                         r"|\b(?:коробк\w*|упаковк\w*)\b[^.!?]{0,65}\b(?:вес\w*|весят)\b", re.I)


def shop_answers(pending: str, knowledge: str, history: list[tuple[str, str]]) -> ShopAnswers:
    """Answer independent service questions from the current shop policy."""
    sections = _policy_sections(knowledge)
    shop_info = " ".join(sections.get("магазин", []))
    warranty_info = [sentence for heading, lines in sections.items() if "гаранти" in heading
                     for sentence in _statements(lines)]
    warranty = next((statement for heading, lines in sections.items() if "гаранти" in heading
                     for statement in _statements(lines) if _WARRANTY_TERMS.search(statement) and _TERM.search(statement)), "")
    delivery = [line for heading, lines in sections.items() if "достав" in heading for line in lines]
    local = next((line for line in delivery if _MOSCOW_POLICY.match(line)), "")
    regional = next((line for line in delivery if _REGION_POLICY.match(line)), "")
    pickup = next((line for line in delivery if _SELF_PICKUP_POLICY.match(line)), "")
    parts = _SPLIT_TOPICS.split(pending)
    last_answer = next((message for who, message in reversed(history) if who != "client"), "")
    asked_city = bool(re.search(r"в какой город|какой город доставки", last_answer, re.I))
    asked_address, address_given = _delivery_address_context(history)
    current_area = _delivery_area(pending)
    delivery_in_turn = _delivery_requested(pending)
    # A buyer can send the destination and the shipping question in separate messages.
    area = current_area or next((region for who, message in reversed(history) if who == "client"
                                 and (region := _delivery_area(message))), None)
    answers: list[str] = []
    remaining: list[str] = []
    next_question = None
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if _BOX_WEIGHT.search(part) and not _NON_DELIVERY_PRICE.search(part):
            answers.append("Точный вес коробки с комплектом в прайсе не указан.")
            continue
        if _INSPECTION.search(part) and _BEFORE_PAYMENT.search(part) and not _NON_DELIVERY_PRICE.search(part):
            component = _INSPECTED_PART.search(part)
            policies = (s for lines in sections.values() for s in _statements(lines)
                        if _INSPECTION.search(s) and _BEFORE_PAYMENT.search(s))
            fact = next((s for s in policies if not (parts_in_policy := _INSPECTED_PART.findall(s.lower())) or
                         (component and component[1].lower() in parts_in_policy)), "")
            answers.append(re.sub(r"^покупатель может\b", "Да, вы можете", fact, flags=re.I) if fact else
                           "В условиях магазина не указано, какую проверку можно провести до оплаты.")
            continue
        if answers and _BEFORE_PAYMENT.search(answers[-1]) and normalize(part) in {"так можно", "можно", "это можно"}:
            continue
        if re.fullmatch(r"(?:а |и )?(?:(?:дайте|напишите|подскажите|можно|какой у вас) )?"
                        r"(?:номер(?: телефона)?|телефон) (?:магазина|для связи)(?: подскажете| есть)?",
                        normalize(part)):
            phone = re.search(r"\b(?:телефон|тел\.)\s*[:—-]?\s*(\+?7[\s()\d-]{9,20}\d)", shop_info, re.I)
            answers.append(f"Телефон магазина — {phone[1].strip()}." if phone else
                           "У меня нет подтверждённого номера магазина. Можете написать нам здесь.")
            continue
        if _WARRANTY.search(part) and re.search(r"\b(?:кто принимает|принимает|куда обращаться|куда нести|в сервис)\b", part, re.I):
            procedure = next((s for s in warranty_info if re.search(r"\b(?:обраща\w*|принос\w*|принима\w*)\b", s, re.I)), "")
            answers.append(procedure.replace("покупатель обращается", "обращайтесь") if procedure else
                           "Порядок обращения по гарантии нужно проверить по гарантийному талону.")
            continue
        if re.search(r"\b(?:ид[её]т\s+(?:с ним|с ней|в комплекте)|"
                     r"входит\s+в\s+комплект|(?:в|из)\s+комплект[ае])\b", part, re.I) and re.search(
            r"\b(?:hdmi|кабел\w*|зарядк\w*|адаптер\w*|чехол\w*)\b", part, re.I,
        ) and not _DELIVERY_PRICE.search(part):
            answers.append("Точный состав комплекта по прайсу подтвердить не могу.")
            continue
        if answers and re.fullmatch(r"если в прайсе нет (?:так и скажи(?:те)?|просто скажи(?:те)?)", normalize(part)):
            continue
        if _CARRIER_LINK.search(part) and _SEND_INFORMATION.search(part):
            next_question = "Вам нужна ссылка на пункт выдачи или хотите отследить отправление?"
            continue
        decline = _DECLINE_DELIVERY.search(part) or _DECLINE_CARRIER.search(part)
        if decline and not _SEND_INFORMATION.search(part):
            answers.append("Понял, этот способ доставки вам не подходит." if decline.re == _DECLINE_CARRIER else "Хорошо, без доставки.")
            part = (part[:decline.start()] + " " + part[decline.end():]).strip(" ,.!?")
            if pickup and _PICKUP_IN_PERSON.fullmatch(part):
                answers.extend(_statements([pickup]))
                continue
            if not part or (_CITY_ONLY.fullmatch(part) and _delivery_area(part)):
                continue
        if re.fullmatch(r"не (?:сколько стоит|про цену|про стоимость)", normalize(part)) and len(parts) > 1:
            continue
        city_words = normalize(_NEGATED_CITY.sub("", part)).removeprefix("а ")
        city_only = bool(_delivery_area(part) and _CITY_ONLY.fullmatch(city_words))
        shipping = _delivery_requested(part) or (city_only and asked_city)
        if city_only and not shipping and delivery_in_turn:
            continue
        if asked_address and _has_delivery_address(part) and not (
            _OTHER_REQUEST.search(part) or mentions_product(part) or refers_to_listing(part) or "?" in part
        ):
            answers.append("Спасибо, адрес для доставки получил.")
            asked_address, address_given = False, True
            continue
        if _STAFF_CASE.search(part) and shipping:
            remaining.append(part)
            continue
        if _DELIVERY_DEADLINE.search(part) and (delivery_in_turn or _DELIVERY.search(last_answer)):
            answers.append("Гарантировать доставку к этому сроку не могу.")
            continue
        if _TRANSIT_TIME.search(part):
            if shipping or _DELIVERY.search(last_answer):
                answers.append("Точный срок зависит от маршрута доставки.")
                if asked_address:
                    next_question = "Пришлите, пожалуйста, адрес доставки или пункт выдачи, чтобы уточнить срок."
                elif not area:
                    next_question = "Подскажите, пожалуйста, в какой город нужна доставка?"
                continue
        if warranty and _WARRANTY.search(part) and re.fullmatch(
            r"(?:а |на )?(?:на )?(?:сколько|скок[ао]?) (?:лет|месяцев|дней) (?:там )?гаранти\w*"
            r"|(?:а |и )?(?:сколько|скок[ао]?) гарантии(?: (?:дадите|даете))?"
            r"|(?:а )?гаранти\w* (?:на )?(?:сколько|скок[ао]?)(?: лет| месяцев| дней)?", normalize(part)
        ):
            answers.append(warranty)
            continue
        if warranty and _WARRANTY.search(part) and not (_STAFF_CASE.search(part) or shipping
                or re.search(r"\b(?:без гарантии|дешевле|дороже)\b", part, re.I)
                or _NON_DELIVERY_PRICE.search(part) or _DELIVERY_PRICE.search(_DURATION_QUESTION.sub("", part))):
            answers.append(warranty)
            continue
        if len(normalize(part).split()) <= 5 and pickup and re.fullmatch(
            r"(?:(?:а|можно|ли|есть)\s+)*самовывоз(?:\s+(?:сегодня|есть|возможен|можно|бесплатный))*", normalize(part)
        ):
            answers.extend(_statements([pickup]))
            continue
        if not (local or regional) or not shipping:
            remaining.append(part)
            continue
        purchase = _purchase_before_shipping(part)
        shipping_question = part[len(purchase):].strip() if purchase else part
        if _NON_DELIVERY_PRICE.search(shipping_question) and not re.search(
            rf"\b(?:по\s*ч[её]м|сколько\s+за|цена\s+на)\s+(?:достав\w*|отправ\w*|{_CARRIER}|курьер\w*)\b",
            shipping_question, re.I,
        ):
            remaining.append(part)
            continue
        destination = _delivery_area(part) or area
        out_of_town = destination == "region"
        policy = regional if out_of_town else local if destination == "moscow" else ""
        if policy:
            answers.extend(_statements([policy]))
            if purchase:
                if destination == "moscow" and re.search(r"за\s+(?:устройство|товар)[^.]*курьеру\s+наличными", policy, re.I):
                    purchase = re.sub(r"\b(?:перевести|переводом|переведу)\b", "наличными", purchase, flags=re.I)
                remaining.append(purchase)
            if re.search(r"\b(?:оба|обе|обоих|обеих|дв[ае]\s+товара)\b", part, re.I) and re.search(
                r"\b(?:вместе|одн\w*\s+посылк\w*)\b", part, re.I
            ):
                answers.append("Можно ли отправить оба товара одной посылкой, уточним по комплектациям и пункту выдачи.")
            if not (_has_delivery_address(part) or address_given and not _delivery_area(part)):
                next_question = ("Подскажите, пожалуйста, какой пункт выдачи СДЭК вам удобен?"
                                 if out_of_town else "Подскажите, пожалуйста, адрес доставки.")
            elif (out_of_town and _DELIVERY_PRICE.search(shipping_question)
                  and not re.search(r"\d\s*(?:₽|рубл\w*)", policy, re.I)):
                answers.append("Точную стоимость доставки можно назвать после проверки тарифа СДЭК для выбранного пункта выдачи.")
        elif not destination or destination == "choice":
            next_question = "Подскажите, пожалуйста, в какой город нужна доставка?"
            if purchase:
                remaining.append(purchase)
        else:
            remaining.append(part)
    return ShopAnswers("\n".join(remaining) if answers or next_question else pending,
                       tuple(dict.fromkeys(answers)), next_question)
