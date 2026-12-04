"""Resolve which side of an exchange a short chat reply describes."""
from __future__ import annotations

import re

from src.app.core import avito_quotes as quotes
from src.app.core.avito_bot_engine import _CAPACITY, _capacity, normalize
from src.app.core.avito_catalog import ProductQuery, listing_query

_EXCHANGE_FOR = re.compile(r"\bобмен\s+на\s+", re.I)
_DIRECTION_QUESTION = "Какую модель хотите взять взамен?"
_OLD_PHONE = re.compile(r"\b(?:ваш(?:его|ем|ей|а)?|сдаваем\w*|старого|для оценки|по трейд[ -]?ину)\b", re.I)
_MEMORY = re.compile(r"памят|гигабайт|объ[её]м|сколько\s+гиг", re.I)


def _ambiguous_offer(text: str) -> tuple[ProductQuery, str] | None:
    """A buyer naming one device after 'обмен на' may mean either side."""
    match = _EXCHANGE_FOR.search(text)
    if not match or quotes._BUY_DEVICE.search(text) or quotes._OFFER_DEVICE.search(text) or quotes._OWN_DEVICE.search(text):
        return None
    prefix = text[:match.start()]
    if quotes.mentions_product(prefix) or quotes._named_phone(prefix, iphone_context=True)[0] or re.search(
        r"\b(?:без|не нужен|отмен\w*|передумал\w*|этот|эту|его|её|сво\w+)\b", prefix, re.I
    ):
        return None
    phone, details = quotes._named_phone(text[match.end():], iphone_context=True)
    return (phone, details.strip(" .,!?:")) if phone else None


def direction_question(text: str) -> str | None:
    offer = _ambiguous_offer(text)
    if offer:
        return f"Правильно понимаю, вы хотите сдать свой {offer[0].model}? {_DIRECTION_QUESTION}"
    return None


def _answer(history: list[tuple[str, str]], text: str) -> str:
    if not history or history[-1][0] not in {"bot", "staff"}:
        return text
    last = history[-1][1]
    if last.endswith(_DIRECTION_QUESTION) and len(history) >= 2 and history[-2][0] == "client":
        offer = _ambiguous_offer(history[-2][1])
        if offer:
            phone, details = offer
            offered = f"Сдаю свой {phone.model} {details}".rstrip()
            wanted, specs = quotes._named_phone(text, iphone_context=True)
            wanted_text = f"{wanted.model} {specs.strip()}".strip() if wanted else text
            if not wanted and quotes.mentions_product(text):
                wanted = listing_query(text)
            if wanted and wanted.brand and wanted.model != phone.model and not (quotes._OWN_DEVICE.search(text)
                    or quotes._OFFER_DEVICE.search(text) or quotes._NO_TRADE_DEVICE.search(text)
                    or re.search(r"\b(?:не|нет|или)\b", text, re.I)):
                return f"Хочу купить {wanted_text}.\n{offered}"
            if re.fullmatch(r"да|(?:да )?(?:(?:его|свой|я) )*(?:сдаю|сдам|мой|на обмен)(?: его)?", normalize(text)):
                return offered
            if re.fullmatch(r"(?:нет )?(?:(?:его|я|хочу) )*(?:купить|взять|покупаю|беру)(?: его)?", normalize(text)):
                return f"Хочу купить {phone.model} {details}"

    size = _CAPACITY.fullmatch(quotes._memory_text(normalize(text).removeprefix("на ")))
    if not size or size[1] or size[4]:
        return text
    # In a compound reply the last question determines which device an answer belongs to.
    questions = re.findall(r"[^.!?\n]+\?", last)
    if not questions:
        return text
    question = questions[-1]
    if not _MEMORY.search(question) or not _OLD_PHONE.search(question) or re.search(
        r"\b(?:хотите\s+(?:купить|взять)|покупаем\w*|нов(?:ом|ого)|для покупки)\b", question, re.I
    ):
        return text
    target, _ = quotes._named_phone(question, iphone_context=True)
    storage = _capacity(size)[1]
    # Resolve only devices mentioned by the buyer; the seller's question cannot introduce one.
    for who, message in reversed(history[:-1][-30:]):
        if who != "client":
            continue
        if quotes._NO_TRADE_DEVICE.search(message):
            break
        offer = _ambiguous_offer(message)
        if offer:
            if target and target.model == offer[0].model:
                return f"Сдаю свой {target.model} {offer[1]}. У моего {storage} ГБ"
            break
        _, explicit = quotes._explicit_trade_in(message)
        phone, _ = quotes._named_phone(explicit, iphone_context=True)
        if phone:
            if not target or target.model == phone.model:
                return f"Мой на {storage} ГБ"
            break
    return text


def resolve(history: list[tuple[str, str]], pending: str) -> tuple[list[tuple[str, str]], str]:
    """Replay the recent answers so later totals retain the owner's model and capacity."""
    resolved = list(history[:-30])
    for author, text in history[-30:]:
        if author == "client":
            text = _answer(resolved, text)
        resolved.append((author, text))
    return resolved, _answer(resolved, pending)
