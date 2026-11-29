"""Grounded replies for routine turns that should not be escalated."""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.app.core.avito_bot_engine import PiiMasker, keyword_matches, mentions_other_city, normalize, normalize_phone, valid_full_name

_PRIZE_CLAIM = re.compile(
    r"\b(?:розыгрыш\w*|выигра(?:л\w*|ш\w*)|(?:выдать|забрать|получить|дайте)\s+(?:мой\s+)?приз)\b",
    re.IGNORECASE,
)
_ADDRESS_REQUEST = re.compile(
    r"\b(?:напишите|укажите|пришлите|подскажите|уточните|нужен)\b[^.!?\n]{0,95}"
    r"\b(?:адрес(?:\s+(?:пвз|пункта|сдэк))?|пвз|пункт\s+выдачи)\b", re.IGNORECASE,
)
_DELIVERY = re.compile(r"\b(?:пвз|пункт\s+выдачи|сдэк|доставк\w*|курьер\w*)\b", re.IGNORECASE)
_ADDRESS_CORRECTION = re.compile(
    r"\b(?:ошиб(?:ся|лась)\s+(?:с\s+)?адрес\w*|не\s+тот\s+адрес|адрес\s+(?:не\s+тот|неверн\w*|неправильн\w*))\b",
    re.IGNORECASE,
)
_ADDRESS_FRAGMENT = re.compile(r"\b(?:улиц\w*|удиц\w*|ул\b|дом\b|корпус\b|проспект\w*|переул\w*|пвз\b)", re.I)
_ADDRESS_NUMBER = re.compile(r"(?:\b\d{1,5}[а-яa-z]?\b|https?://|\b[а-яa-z]{2,}\d{2,}\b)", re.I)
_OTHER_REQUEST = re.compile(r"\b(?:менеджер\w*|возврат\w*|жалоб\w*|претенз\w*|оплат\w*|сколько|поч[её]м)\b", re.I)
_HELLO = re.compile(r"(?:здравствуй(?:те)?|здраствуйте|привет(?:ствую)?|добр(?:ый|ое|ого) (?:день|дня|вечер|вечера|утро|утра))")
_ABOUT_BOT = re.compile(r"(?:вы|ты|это) (?:бот|робот|ии|живой человек|реальный человек)(?: или (?:человек|бот|робот))?")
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
    r"\b(?:беру|забираю|забронируйте|бронируйте|заброньте|отложите|зарезервируйте|оформляйте|"
    r"да\s+(?:оформим|бронируем|забронируйте|отложите)|(?:хочу|давайте|прошу)\s+(?:оформить|забронировать|отложить))\b"
)
_NO_RESERVE = re.compile(
    r"\b(?:не\s+(?:беру|забираю|буду брать|хочу|бронируй(?:те)?|оформляй(?:те)?|откладывай(?:те)?)|"
    r"(?:пока\s+)?не\s+(?:надо|нужно)\s+(?:оформлять|брон\w*)|передумал\w*)\b"
)
_CONDITIONAL_BOOKING = re.compile(r"\b(?:если (?:я |мы |бы )|допустим|например|пока думаю|что будет)\b")
_RESERVE_QUESTION = re.compile(
    r"\b(?:напишите|укажите|подскажите|пришлите)\b[^.!?\n]{0,125}\b(?:фио|телефон\w*|имя)\b", re.I,
)
_UPDATED_PRICE_QUESTION = re.compile(r"подходит вам эта цена\b")
_ACCEPT_PRICE = re.compile(r"(?:да\s+)?(?:подходит|согласен|согласна|устраивает|беру|да|давайте)")
_CONTACT = re.compile(r"(?<!\d)(?:\+?7|8)?[\s(.-]*(?:\d[\s().-]*){10}(?!\d)")
_PHONE_SECRET = re.compile(
    r"\b(?:cvv|cvc|код из смс|пин[- ]?код|номер вашей карты)\b|(?<!\d)(?:\d[ -]?){15,19}\d(?!\d)", re.I,
)
_WARRANTY = re.compile(r"\bгаранти\w*\b", re.I)
_WARRANTY_TERMS = re.compile(r"\b(?:гаранти\w*|гарантийн\w*)\b", re.I)
_TERM = re.compile(r"\b\d+\s*(?:месяц\w*|дн(?:ей|я)|год\w*|лет)\b", re.I)
_DELIVERY_REQUEST = re.compile(r"\b(?:достав\w*|отправ\w*|курьер\w*|привез\w*|сдэк)\b", re.I)
_DELIVERY_PRICE = re.compile(r"\b(?:сколько|поч[её]м|стоимост\w*|цен[ауы])\b", re.I)
_TRANSIT_TIME = re.compile(
    r"\b(?:сколько|скок[ао]?)\s+(?:(?:будет|надо|примерно)\s+)?(?:ждать|ехат[ьъ]|дней|по времени)|"
    r"\bкогда\s+(?:приедет|доставят|привезут)\b", re.I,
)
_NON_DELIVERY_PRICE = re.compile(
    r"\b(?:по\s*ч[её]м|сколько\s+за|цена\s+(?:устройства|товара|на\s+)|финальн\w*\s+цен\w*)\b", re.I,
)
_REGION = re.compile(r"\b(?:в (?:регион\w*|другой город)|по россии|сдэк|норильск\w*|подольск\w*)\b", re.I)
_LOCAL = re.compile(r"\b(?:москв\w*|мск)\b", re.I)
_SPLIT_TOPICS = re.compile(
    r"(?<=[?!.;])\s+|\n+|(?:,\s*|\s+(?:и|а)\s+)(?=(?:а\s+|и\s+)?"
    r"(?:(?:как(?:ая|ие|ой)?|можно(?: ли)?|есть ли|сколько стоит|хочу|могу|какая|по)\s+)?"
    r"(?:гаранти|достав|отправ|самовывоз|сколько|поч[её]м|цена|оплат|карт|кредит|рассроч|трейд|trade|адрес))", re.I,
)
_POLICY_HEADER = re.compile(r"^[А-ЯЁ][А-ЯЁ /-]{2,}(?:\s*:)?$")
_REGION_POLICY = re.compile(r"^(?:в другие регионы|в регионы|по россии)\b", re.I)
_MOSCOW_POLICY = re.compile(r"^(?:по москве|доставка по москве)\b", re.I)
_SELF_PICKUP_POLICY = re.compile(r"^самовывоз\b", re.I)
_ACTION_TEXT = re.compile(r"^(?:попроси|рассчитай|скажи|уточни|назови|пришли|передай|сообщи)\b", re.I)
_ACKNOWLEDGEMENT = re.compile(r"(?:ну |ага )?(?:ок|оке[йи]|понял[аи]?|ясно|принято|понятно)")


def unverified_prize_reply(pending: str, history: list[tuple[str, str]]) -> str | None:
    if not _PRIZE_CLAIM.search(pending):
        return None
    seen = any(author == "client" and normalize(message) == normalize(pending) for author, message in history[:-1])
    if seen:
        return "Без официального объявления магазина подтвердить выигрыш и выдать приз не получится."
    return ("У нас нет подтверждения этого розыгрыша, поэтому выдать приз не могу. "
            "Если видели объявление об акции, пришлите, пожалуйста, ссылку на официальную публикацию магазина.")


def incomplete_delivery_address_reply(pending: str, history: list[tuple[str, str]]) -> str | None:
    if _OTHER_REQUEST.search(pending) or _ADDRESS_NUMBER.search(pending):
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
    if re.search(r"\b(?:пвз|пункт\s+выдачи|сдэк)\b", request, re.I):
        return f"{prefix} Пришлите, пожалуйста, улицу и номер дома пункта выдачи СДЭК или ссылку на него."
    return f"{prefix} Напишите, пожалуйста, улицу и номер дома для доставки."


def social_reply(text: str) -> str | None:
    normalized = normalize(text)
    if _ABOUT_BOT.fullmatch(normalized):
        return "Я виртуальный помощник TakeSmart. Могу проверить цену и варианты по прайсу. Если хотите, подключу менеджера."
    if _HELLO.fullmatch(normalized):
        return "Чем могу помочь с покупкой?"
    return None


def is_acknowledgement(text: str) -> bool:
    return bool(_ACKNOWLEDGEMENT.fullmatch(normalize(text)))


def asks_for_staff(text: str) -> bool:
    normalized = normalize(text)
    return bool(_REQUEST_STAFF.search(normalized) and not _NO_STAFF_REQUEST.search(normalized))


def requires_staff(text: str, configured_topics: str) -> bool:
    if asks_for_staff(text) or _STAFF_CASE.search(text):
        return True
    normalized = normalize(text)
    return any(keyword_matches(topic, normalized) for topic in re.split(r"[,;\n]", configured_topics) if topic.strip())


def clarification_for(pending: str, subject: str | None = None) -> str:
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
    if _DELIVERY_REQUEST.search(pending):
        return "Подскажите, пожалуйста, в какой город нужна доставка?"
    if _WARRANTY.search(pending):
        return "Подскажите, пожалуйста, вас интересует срок гарантии или обращение по уже купленному товару?"
    if re.search(r"\b(?:цена|поч[её]м|сколько стоит|в наличии|есть)\b", pending, re.I):
        return "Подскажите, пожалуйста, какую модель и комплектацию вы рассматриваете?"
    return "Подскажите, пожалуйста, что именно хотите уточнить?"


def _agrees_to_book(text: str) -> bool:
    return bool(_RESERVE_CONSENT.search(text) and not (_CONDITIONAL_BOOKING.search(text) or _NO_RESERVE.search(text)))


def declines_booking(text: str) -> bool:
    return bool(re.search(r"\b(?:не (?:бронируй\w*|оформляй\w*|откладывай\w*)|"
                          r"(?:брон\w*|оформлять|откладывать) (?:пока )?не (?:надо|нужно))\b", normalize(text)))


def booking_question_reply(pending: str, order_status: str | None, cancelable: bool) -> str | None:
    words = normalize(pending)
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
        return "Чтобы оформить бронь, нужно выбрать конкретный товар и указать имя, телефон и время самовывоза."
    if not order_status and "не" in tokens and tokens <= {
        "я", "пока", "просто", "только", "смотрю", "спрашиваю", "бронить", "бронировать",
        "не", "надо", "нужно", "бронируй", "бронируйте",
    }:
        return "Хорошо. Если захотите отложить товар, напишите."
    return None


def booking_consent(pending: str, history: list[tuple[str, str]]) -> bool:
    normalized = normalize(pending)
    if _NO_RESERVE.search(normalized):
        return False
    if _agrees_to_book(normalized):
        return True
    latest_staff_text = next((message for author, message in reversed(history) if author in ("bot", "staff")), "")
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
            if _NO_RESERVE.search(previous):
                return False
            if _agrees_to_book(previous):
                return awaiting_contact or accepts_new_price
    return False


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


def shop_answers(pending: str, knowledge: str, history: list[tuple[str, str]]) -> ShopAnswers:
    """Answer independent service questions from the current shop policy."""
    sections = _policy_sections(knowledge)
    warranty = next((statement for heading, lines in sections.items() if "гаранти" in heading
                     for statement in _statements(lines) if _WARRANTY_TERMS.search(statement) and _TERM.search(statement)), "")
    delivery = [line for heading, lines in sections.items() if "достав" in heading for line in lines]
    local = next((line for line in delivery if _MOSCOW_POLICY.match(line)), "")
    regional = next((line for line in delivery if _REGION_POLICY.match(line)), "")
    pickup = next((line for line in delivery if _SELF_PICKUP_POLICY.match(line)), "")
    parts = _SPLIT_TOPICS.split(pending)
    answers: list[str] = []
    remaining: list[str] = []
    next_question = None
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if re.fullmatch(r"не (?:сколько стоит|про цену|про стоимость)", normalize(part)) and len(parts) > 1:
            continue
        if _TRANSIT_TIME.search(part):
            last_answer = next((message for who, message in reversed(history) if who != "client"), "")
            if _DELIVERY_REQUEST.search(part) or _DELIVERY.search(last_answer):
                answers.append("Точный срок зависит от маршрута доставки.")
                if _ADDRESS_REQUEST.search(last_answer) and _DELIVERY.search(last_answer):
                    next_question = "Пришлите, пожалуйста, адрес доставки или пункт выдачи, чтобы уточнить срок."
                elif not mentions_other_city(part) and not _LOCAL.search(part):
                    next_question = "Подскажите, пожалуйста, в какой город нужна доставка?"
                continue
        if warranty and _WARRANTY.search(part) and re.fullmatch(
            r"(?:а |на )?(?:на )?(?:сколько|скок[ао]?) (?:лет|месяцев|дней) (?:там )?гаранти\w*"
            r"|(?:а )?гаранти\w* на (?:сколько|скок[ао]?)(?: лет| месяцев| дней)?", normalize(part)
        ):
            answers.append(warranty)
            continue
        if warranty and _WARRANTY.search(part) and not (_STAFF_CASE.search(part) or _DELIVERY_REQUEST.search(part)
                or _NON_DELIVERY_PRICE.search(part) or _DELIVERY_PRICE.search(part)):
            answers.append(warranty)
            continue
        if len(normalize(part).split()) <= 5 and pickup and re.fullmatch(
            r"(?:(?:а|можно|ли|есть)\s+)*самовывоз(?:\s+(?:сегодня|есть|возможен|можно|бесплатный))*", normalize(part)
        ):
            answers.extend(_statements([pickup]))
            continue
        if not (local or regional) or not _DELIVERY_REQUEST.search(part) or _NON_DELIVERY_PRICE.search(part):
            remaining.append(part)
            continue
        location = part
        if not (_REGION.search(part) or _LOCAL.search(part) or mentions_other_city(part)):
            location = next((message for author, message in reversed(history[-10:]) if author == "client"
                             and (_REGION.search(message) or _LOCAL.search(message) or mentions_other_city(message))), "")
        out_of_town = bool(_REGION.search(location) or mentions_other_city(location))
        policy = regional if out_of_town else local if _LOCAL.search(location) else ""
        if policy:
            answers.extend(_statements([policy]))
            if re.search(r"\b(?:оба|обе|обоих|обеих|дв[ае]\s+товара)\b", part, re.I) and re.search(
                r"\b(?:вместе|одн\w*\s+посылк\w*)\b", part, re.I
            ):
                answers.append("Можно ли отправить оба товара одной посылкой, уточним по комплектациям и пункту выдачи.")
            if not (_ADDRESS_FRAGMENT.search(part) and _ADDRESS_NUMBER.search(part)):
                next_question = ("Подскажите, пожалуйста, какой пункт выдачи СДЭК вам удобен?"
                                 if out_of_town else "Подскажите, пожалуйста, адрес доставки.")
        elif not location and not _DELIVERY_PRICE.search(part):
            next_question = "Подскажите, пожалуйста, в какой город нужна доставка?"
        else:
            remaining.append(part)
    return ShopAnswers("\n".join(remaining) if answers or next_question else pending,
                       tuple(dict.fromkeys(answers)), next_question)
