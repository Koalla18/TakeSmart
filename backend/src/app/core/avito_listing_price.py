"""Distinguish the price shown on an Avito listing from a request to appraise a device."""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.app.core.avito_bot_engine import format_price, normalize
from src.app.core.avito_quotes import _buyer_amounts

_PRICE = r"(?:цен[ауы]|стоимость|сумм[ау])"
_AD = r"(?:(?:в|на|из) (?:этом |вашем |этого )?(?:объявлени[ияю]|объяве|авито))"
_TRADE = r"(?:trade ?in|тр[еэ]йд ?ин\w*|обмен\w*)"
_WITH = rf"(?:с учетом|с|по|при) {_TRADE}"
_WITHOUT = rf"без (?:учета )?{_TRADE}"
_TERMS = rf"(?P<condition>{_WITH}|{_WITHOUT})"
_STATED = r"(?:указан[ао]?|написан[ао]?|стоит)"
_GREETING = re.compile(r"^(?:здравствуйте|привет|добрый (?:день|вечер)|доброе утро)[\s,.!—-]*", re.I)
_QUALIFIER = re.compile(
    rf"(?:(?:а |это )*(?:{_AD} )?(?:{_STATED} )?{_PRICE} (?:{_AD} )?(?:{_STATED} )?(?:уже )?{_TERMS}"
    rf"(?: {_STATED})?(?: {_AD})?(?: верно| правильно)?)$"
)
_AD_AMOUNT = re.compile(rf"(?:а |но |так |же |у вас )*(?:{_PRICE} )?(?:{_AD})(?: же)?(?: {_STATED})?(?: {_PRICE})?")
_PARTS = re.compile(
    r"(?<=[?!;])\s*|\n+|\.\s+|,?\s+(?:а|и)\s+(?=(?:сколько|почем|какая|какой|где|можно|есть|"
    r"картой|по карте|хочу|если|гарантия|наличными|могу|возьмете|мой|свой|достав)\b)"
    r"|,\s*(?=сколько|какая|где|можно|хочу|а\s)", re.I,
)
_HEDGED = re.compile(r"\b(?:может|могут|част[ьи]|некотор\w*|иногда|обычно|зависит|не всегда|не все|не для всех|если|только для)\b")


def price_policy(knowledge: str, title: str | None, marked: bool) -> bool | None:
    """An item-specific setting or explicit, unconditional written shop policy is authoritative."""
    if marked:
        return True
    title = normalize(title or "")
    for value, condition in ((False, _WITHOUT), (True, _WITH)):
        if re.search(rf"\b{_PRICE}\s+{condition}\b", title):
            return value
    if re.search(rf"\bс учетом {_TRADE}\b", title):
        return True
    if not title:
        return None
    evidence = set()
    for part in re.split(r"[.!?;\n]|,\s*(?:а|но)\s+", knowledge):
        text = normalize(part)
        if not (re.search(rf"\b{_PRICE}\b", text) and re.search(rf"\b{_AD}\b", text)) or _HEDGED.search(text):
            continue
        if re.search(rf"\b(?:{_WITHOUT}|не (?:{_WITH})|не учитывает {_TRADE})\b", text):
            evidence.add(False)
        elif re.search(r"\bне\b", text):
            continue
        elif re.search(rf"\b(?:{_WITH}|учитывает {_TRADE}|доплат\w* (?:при сдаче|в рамках программы)\b.*?\b{_TRADE})\b", text):
            evidence.add(True)
    return evidence.pop() if len(evidence) == 1 else None


@dataclass
class ListingInquiry:
    with_exchange: bool | None
    amount: int | None
    remainder: str


def inquiry(text: str, *, first_turn: bool) -> ListingInquiry | None:
    condition = None
    amount = None
    rest = []
    for raw in _PARTS.split(_GREETING.sub("", text.strip())):
        raw = raw.strip(" .,—-")
        if not raw:
            continue
        clause = normalize(raw)
        match = _QUALIFIER.fullmatch(clause)
        # «Подбираю синий на 256. Цена без обмена?» asks for a retail quote.
        # A bare reference to the listing's terms is plausible only when it stands on its own.
        references_ad = re.search(rf"{_AD}|{_STATED}", clause)
        if match and (references_ad or (first_turn and not rest and (
            not match["condition"].startswith("без") or re.match(r"(?:а )?это ", clause)
        ))):
            condition = not match["condition"].startswith("без")
            continue
        amounts = _buyer_amounts(raw)
        if len(amounts) == 1:
            span, value = amounts[0]
            words = normalize(raw[:span.start()] + " " + raw[span.end():])
            if _AD_AMOUNT.fullmatch(re.sub(r"\s+(?:рублей|рубля|руб)$", "", words)):
                amount = value
                continue
        rest.append(raw)
    if condition is None and amount is None:
        return None
    return ListingInquiry(condition, amount, "\n".join(rest))


def explain(question: ListingInquiry, applies: bool | None, item_price: str | None) -> str:
    parts = []
    if question.amount is not None:
        observed = _buyer_amounts(item_price or "")
        if len(observed) == 1:
            actual = observed[0][1]
            lead = "Да, в объявлении указано" if actual == question.amount else "Сейчас в объявлении указано"
            parts.append(f"{lead} {format_price(actual)} ₽.")
        else:
            parts.append("Сумму в самом объявлении сейчас не могу проверить.")
    if applies is None:
        parts.append("По этой карточке не могу подтвердить, учтён ли трейд-ин в указанной цене.")
    else:
        answer = ("Цена в объявлении действует при сдаче устройства по trade-in. Доплата зависит от оценки."
                  if applies else "Цена в объявлении указана без трейд-ина.")
        if question.with_exchange is not None:
            answer = ("Да, " if applies == question.with_exchange else "Нет, ") + answer[0].lower() + answer[1:]
        parts.append(answer)
    return " ".join(parts)
