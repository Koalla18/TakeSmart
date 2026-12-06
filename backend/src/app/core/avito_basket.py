"""Keep purchase selections across quotes. All money is read from the current import."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from src.app.core import avito_catalog as catalog, avito_quotes as quotes
from src.app.core.avito_bot_engine import ChatContext, format_price, normalize
from src.app.core.avito_catalog import ProductQuery
from src.app.core.avito_purchase import PriceEvidence, PurchasePosition, PurchaseState, stored_purchase


# A group is one requested product. Multiple queries in a group are alternatives, never quantities.
Groups = list[list[ProductQuery]]
_BOTH = re.compile(r"\b(?:оба|обе|обоих|обеих|двоих|двои[хм]|пару|две позиции|две вещи|вс[её] (?:это |их )?(?:вместе|сразу|скопом)|за вс[её]|вс(?:ю|ей) (?:покупк\w*|корзин\w*)|общ(?:ая|ую) (?:цен\w*|стоимост\w*|сумм\w*)|сложи\w*|вместе|суммарно|в сумме|за (?:оставшееся|оставшиеся (?:товары|позиции)|то что осталось))\b", re.I)
_AMOUNT = re.compile(r"\b(?:сколько|скок\w*|поч[её]м|цен\w*|стоимост\w*|сумм\w*|итог\w*|выйдет|выходит|спишут|получится|обойд\w*|допла\w*|посчита\w*|отда\w*|ден[еь]г\w*|платить|налом|картой)\b", re.I)
_DECLINE_TRADE = re.compile(r"\b(?:без (?:(?:его|её|их) зач[её]та|моего (?:телефона|айфона)|сдачи|обмена|зач[её]та|трейд[ -]?ин\w*|trade[ -]?in)|не сдаю|сдавать не буду)\b", re.I)
_ADD = re.compile(r"\b(?:к (?:нему|ней|ним)|добав\w*|плюс|(?:и|а|хочу|беру) ещ[её]|заодно|вдобавок|в придачу)\b", re.I)
_DROP_ITEM = re.compile(r"\b(?:убери(?:те)?|убер[её]м|убира(?:ем|й(?:те)?)|выч[её]рк\w*)\b", re.I)
_REMOVE = re.compile(rf"(?:{_DROP_ITEM.pattern})|\b(?:передумал\w*|погорячился|не (?:нуж\w*|надо|беру|брать|буду брать|буду покупать)|(?:брать|покупать) не буду|без|вместо)\b")
_PRICE_AFTER_REMOVAL = re.compile(r"\b(?:(?:тогда|теперь)\s+)?(?:сколько|скок[ао]?|по\s*ч[её]м)\b")
_ONLY = re.compile(r"\b(?:оставь\w*|только|один лишь)\b")
_NOUN = {
    'smartphone': r'телефон\w*|смартфон\w*', 'console': r'плойк\w*|приставк\w*|консол\w*',
    'computer': r'ноут\w*|компьютер\w*|макбук\w*|мак', 'tablet': r'планшет\w*',
    'headphones': r'наушник\w*', 'haircare': r'стайлер\w*|фен\w*', 'accessory': r'аксессуар\w*',
}
_EXPLICIT_SWITCH = re.compile(r"\b(?:вместо|замен\w*|переключ\w*|лучше возьму)\b")
_REPLACE_ITEM = re.compile(
    r"\b(?:вместо\s+(?P<before>[^.!?;,\n]+?)\s*,?\s+(?:я\s+)?(?:хочу|беру|возьму|давайте)"
    r"|замени(?:ть|м|те)?\s+(?P<after>[^.!?;,\n]+?)\s+на"
    r"|(?P<named>[^.!?;,\n]+?)\s+замени(?:ть|м|те)?\s+на)\s+(?P<new>[^.!?;\n]+)", re.I,
)
_ORDINAL = re.compile(r"\b(перв|втор|трет|четверт)(?:ый|ой|ая|ое|ую|ого|ому|ий|ья|ье|ью|ьего|ьему)\b")
_ORDINAL_STEMS = ("перв", "втор", "трет", "четверт")
_REFERENCE_FILLER = quotes._PAYMENT_QUERY_WORDS | {
    "про", "что", "спишут", "спишете", "снимут", "возьмете", "давайте", "саму", "сам",
    "спрашиваю", "считайте", "посчитайте", "товар", "товара", "товару", "позицию", "позиции",
    "вариант", "варианту", "варианта", "модель", "из", "списка", "заодно",
}
_CHOOSE_ITEMS = re.compile(
    r"\b(?:беру|бер[её]м|возьму|возьм[её]м|забираю|давай(?:те)?|хочу|пожалуйста|тоже|ещ[её]|мне|"
    r"тогда|я|ну|ага|ок(?:ей)?|добавь(?:те|им)?|оставь(?:те|им)?|обратно|лучше)\b", re.I,
)
_BASKET_PAYMENT_QUESTION = re.compile(r"\b(?:сколько|скок[ао]?|итого|в итоге|сумм\w*|посчита\w*|поч[её]м|цену)\b", re.I)
_BASKET_CHOICE = re.compile(r"\b(?:беру|бер[её]м|возьму|возьм[её]м|забираю|хочу|добавь\w*|оставь\w*)\b", re.I)
_COMPOUND_SEPARATOR = re.compile(r"(?<=[.!?])\s+|\s+а\s+(?=(?:сколько|скок[ао]?|что по|поч[её]м|можно)\b)", re.I)


def _ordinal_index(words: str) -> int | None:
    matches = _ORDINAL.findall(words)
    if len(matches) == 1:
        return _ORDINAL_STEMS.index(matches[0])
    return None


def offer_reference(ctx: ChatContext, text: str, palette: catalog.ImportColors) -> quotes.QuoteRequest | None:
    """Interpret a price follow-up against the options in the order the buyer saw them."""
    words = normalize(text)
    position = _ordinal_index(words)
    if position is not None and set(_ORDINAL.sub("", words).split()) <= _REFERENCE_FILLER:
        # A single most recent quote doesn't erase the other products in the purchase.
        options = (ctx.quoted_subject or {}).get("options") or []
        groups = ([[ProductQuery.model_validate(q)] for q in options] if len(options) > 1
                  else selections(ctx, palette))
        if groups:
            if position < len(groups) and len(groups[position]) == 1:
                return quotes.QuoteRequest(groups[position], contextual_product=True)
            choices = groups[position] if position < len(groups) else [g[0] for g in groups]
            return quotes.QuoteRequest([], clarification="Какой вариант посчитать — " +
                                       " или ".join(q.model for q in choices[:4] if q.model) + "?")
    # Reuse a previously selected edition only when the request actually describes it.
    # A newer PlayStation generation, another edition or a standalone drive goes through catalog search.
    edition_words = re.sub(rf"\bпро (?=(?:{_NOUN['console']})\b)", "", words)
    wanted = catalog.console_edition(edition_words)
    if wanted and (_AMOUNT.search(words) or quotes.asks_card(words)) and (
        {"disk", "digital"} & wanted or re.search(rf"\b(?:{_NOUN['console']})\b", edition_words)
    ):
        remainder = re.sub(rf"\b(?:{_NOUN['console']}|с дисководом|без дисковода|с дисками|digital|disk|disc|slim|pro)\b", "", edition_words)
        if set(remainder.split()) <= _REFERENCE_FILLER:
            matches = [q for g in selections(ctx, palette) for q in g if q.category == "console"
                       and catalog.playstation_console(q.model or "") and wanted <= catalog.console_edition(q.model or "")]
            if len(matches) == 1:
                return quotes.QuoteRequest(matches, contextual_product=True)
    return None


def accepted_alternative(ctx: ChatContext, text: str) -> tuple[ProductQuery, int] | None:
    """Resolve consent to the single substitute the buyer was just offered."""
    if not re.fullmatch(r"(?:да )?(?:беру|возьму|подходит|подойдет|устраивает|давайте)", normalize(text)):
        return None
    subject = ctx.quoted_subject or {}
    options = subject.get("options") or []
    if not subject.get("model") or len(options) != 1:
        return None
    option = ProductQuery.model_validate(options[0])
    requested = subject.get("attributes", {})
    if not any(key in option.attributes and option.attributes[key] != value for key, value in requested.items()):
        return None
    previous = next((message for who, message in reversed(ctx.history) if who != "client"), "")
    rows = [row for line in previous.splitlines() if (row := quotes._SENT_PRICE.fullmatch(line))]
    if len(rows) == 1:
        return option, int("".join(rows[0]["retail"].split()))
    return None


def wants_total(text: str) -> bool:
    words = normalize(text)
    # A pair of SIMs describes one device. Leave unrelated «за оба» intact.
    words = re.sub(r"\b(?:физически\w* (?:обе|две)|(?:обе|две) физически\w*|обе сим\w*)\b", " ", words)
    # A standalone final question can follow another instruction, e.g. removing one item.
    final_question = any(re.fullmatch(
        r"(?:(?:а|и|ну|тогда) )*(?:сколько (?:тогда )?(?:в итоге|по итогу|итого)|(?:в итоге|итого) сколько)"
        r"(?: (?:выйдет|получится|будет|с меня|к оплате|наличными|налом|картой))*",
        normalize(clause),
    ) for clause in re.split(r"[,;.!?\n—]+", text))
    return bool(final_question or (_BOTH.search(words) and (_AMOUNT.search(words) or _payment_methods(words))) or re.search(
        r"\b(?:итог (?:за|с) |доплат\w* за |(?:посчита\w*|сложи\w*) .{0,60}\bи\b)", words))


def wants_exchange(text: str, *, include_prior_offer: bool = False) -> bool:
    return not _DECLINE_TRADE.search(text) and bool(
        include_prior_offer or
        quotes.asks_trade_in(text) or quotes.contextual_trade_in(text) or asks_balance_due(text) or
        re.search(r"\b(?:с (?:уч[её]том|моим)|за вычетом|доплач\w*|доплат\w*)\b", text, re.I))


def asks_balance_due(text: str) -> bool:
    """Recognize a monetary top-up. The caller must have a buyer's trade-in offer to apply it."""
    words = normalize(text)
    if re.search(r"\b(?:за (?:доставку|ремонт|гарантию|память|дисковод|чехол)|"
                 r"(?:к|в) (?:заказ|корзин)\w*)\b", words):
        return False
    return bool(re.search(
        r"\b(?:сколько|скок[ао]?|какую сумму) (?:(?:же|минимум|мне|нам|тогда|еще|сверху|"
        r"нужно|надо|останется|остается|придется|будет|денег|теперь) )*"
        r"(?:добавить|доложить|докинуть|накинуть|доплат\w*|доплач\w*)\b|"
        r"\b(?:доплата|доплатить) (?:тогда )?сколько\b", words))


def named_balance_target(text: str, selected: Groups, palette: catalog.ImportColors) -> str:
    """A separately named purchase in a trade-in question must go through normal product lookup."""
    match = re.search(r"\bза\s+(.+?)(?=[,;.!?]|\s+(?:налом|наличными|картой|по карте|"
                      r"если|с уч[её]том)\b|$)", text, re.I)
    target = match[1].strip() if match else ""
    if not target or _BOTH.search(target):
        return ""
    if quotes.has_model_identifier(target):
        return target
    return target if (quotes.names_another_item(target, palette)
                      and not any(_mentions(target, group) for group in selected)) else ""


def needs_second_item(text: str, groups: Groups) -> bool:
    return len(groups) == 1 and bool(re.search(r"\b(?:оба|обе|обоих|две позиции)\b", text, re.I))


def total_scope(text: str, selected: Groups, palette: catalog.ImportColors) -> Groups:
    if len(selected) < 2 or _BOTH.search(text) or not (target := re.search(r"\bза\s+(.+)", text, re.I)):
        return selected
    named = [g for g in selected if _mentions(target[1], g)]
    if named:
        return named
    colors = palette.mentions(target[1])
    if len(colors) == 1:
        matching = palette.candidates(colors[0]) | {catalog.color_key(colors[0])}
        focused = [g for g in selected if any(catalog.color_key(str(q.attributes.get("color", ""))) in matching for q in g)]
        if len(focused) == 1:
            return focused
        return []
    return selected


def comparing_card(ctx: ChatContext, text: str) -> bool:
    if not re.match(r"^(?:а|и) (?:еще|сама?)\b", normalize(text)) or len(text.split()) > 8:
        return False
    previous = next((reply for author, reply in reversed(ctx.history) if author in {"staff", "bot"}), "")
    return any((m := quotes._SENT_PRICE.fullmatch(line.strip())) and m["card"] for line in previous.splitlines())


def asks_color_price_difference(text: str) -> bool:
    words = normalize(text)
    fillers = {
        "а", "и", "то", "есть", "так", "какая", "какой", "какую", "будет", "ли", "они", "между",
        "этими", "двумя", "ними", "у", "них", "при", "в", "по", "на", "за", "сколько", "насколько",
        "чем", "одного", "другого", "пожалуйста", "подскажите", "скажите", "все", "таки", "тогда",
        "карте", "картой", "налом", "наличными",
    }
    return bool(re.search(r"\bцвет(?:а|ами|ов|ах|ам)\b", words)
                and re.search(r"\b(?:разниц\w*|отлича\w*|дороже|дешевле)\b", words)
                and re.search(r"\b(?:рубл\w*|цен\w*|стоимост\w*|дороже|дешевле|сколько)\b", words)
                and all(w in fillers or re.fullmatch(r"(?:цвет|разниц|отлича|рубл|цен|стоимост|оплат)\w*|дороже|дешевле", w)
                        for w in words.split()))


async def color_price_difference(session, import_id, ctx: ChatContext, palette: catalog.ImportColors,
                                 card_markup: Decimal | None) -> tuple[str, list]:
    """Use the quoted titles for identity and the current import for both amounts."""
    clarify = "Какие два цвета и какую комплектацию сравнить по цене?"
    offers = []
    for who, text in reversed(ctx.history):
        if who not in {"bot", "staff"}:
            continue
        for line in text.splitlines():
            if row := quotes._SENT_PRICE.fullmatch(line.strip()):
                query = catalog.listing_query(row["title"], palette)
                if not query or not query.brand or not query.model or not query.attributes.get("color"):
                    return clarify, []
                if query not in offers:
                    offers.append(query)
        if len(offers) >= 2:
            break
    if len(offers) != 2 or _key(offers[0]) != _key(offers[1]) or offers[0].brand != offers[1].brand:
        return clarify, []
    results, matches = [], []
    for offer in offers:
        result = await catalog.search(session, import_id, offer, limit=2, allow_other_models=False, palette=palette)
        exact = [m for m in result.matches if m.relation == "exact"]
        if result.status != "exact" or len(exact) != 1:
            return "По текущему прайсу не удалось подтвердить однозначную цену для обоих цветов.", []
        results.append(result)
        matches.append(exact[0])
    specs, colors, amounts = [], [], []
    for match in matches:
        item = match.item
        attrs = dict(item.attributes.get("catalog_attributes", {}))
        attrs.pop("few", None)
        colors.append(attrs.pop("color", None))
        specs.append((item.attributes.get("model_id"), attrs))
        price = int(item.price)
        amounts.append(quotes._card_total(price, card_markup) if card_markup is not None else price)
    if specs[0] != specs[1] or not all(colors) or colors[0] == colors[1]:
        return clarify, []
    method = "картой" if card_markup is not None else "наличными"
    difference = abs(amounts[0] - amounts[1])
    label = f"Разница {method} — {format_price(difference)} ₽." if difference else f"Цена {method} одинаковая."
    return f"{quotes.format_quote(results, card_markup)}\n\n{label}", results


def descriptive_reference(text: str) -> bool:
    """Buyers often refer back to an offer by its function without naming the product."""
    words = normalize(text)
    return bool(_AMOUNT.search(text) and re.match(
        r"^(?:(?:а|и|ну|вот|тот|та|ту|то|эту|меня|интересует|сколько|стоит|за|на|с|в) )*"
        r"(?:котор(?:ый|ая|ую|ое|ые)|(?:тот|ту|та|то) (?:что|куда|где|чем))\b", words)
        and not catalog.mentioned_brands(text) and not quotes.refers_to_listing(text))


def joined_selection(ctx: ChatContext, text: str, query: ProductQuery, palette: catalog.ImportColors) -> str:
    if not (_ADD.search(text) and re.search(r"\b(?:беру|возьму|заберу)\b", text, re.I)):
        return ""
    groups = selections(ctx, palette)
    if len(groups) < 2 or not all(len(group) == 1 and group[0].model for group in groups):
        return ""
    if not any(_key(query) == _key(group[0]) for group in groups):
        return ""
    return "Хорошо, тогда вы выбрали " + " и ".join(group[0].model for group in groups) + "."


def repeated_choice(ctx: ChatContext, text: str, palette: catalog.ImportColors) -> ProductQuery | None:
    """A plain acceptance of an identified second product, with no other questions to answer."""
    if not (_ADD.search(text) and re.search(r"\b(?:беру|возьму|заберу)\b", text, re.I)):
        return None
    groups = selections(ctx, palette)
    choices = [g[0] for g in groups if len(g) == 1 and _mentions(text, g)]
    if len(choices) != 1:
        return None
    q = choices[0]
    words = set(catalog.product_words(text).split())
    ordinary = set("да ну хорошо ладно я тогда и а еще тоже беру возьму заберу к нему ней".split())
    named = set(catalog.product_words(q.model or "").split())
    noun = _NOUN.get(q.category or "")
    return q if all(w in ordinary or w in named or noun and re.fullmatch(noun, w) for w in words) else None


def _key(q: ProductQuery) -> str:
    return catalog.model_key(q.model or "", catalog.brand_key(q.brand or ""))


def _mentions(text: str, group: list[ProductQuery]) -> bool:
    words = catalog.product_words(text)
    for q in group:
        model = catalog.product_words(q.model or '').split()
        # Generic descriptors shared across unrelated products cannot select one.
        identifiers = {word for word in model[:2] if not word.isnumeric() and word not in {"pro", "air", "galaxy"}}
        if identifiers.intersection(words.split()) or (
            q.brand and catalog.product_words(q.brand) in words.split()
        ):
            return True
        noun = _NOUN.get(q.category or '')
        if noun and re.search(rf"\b(?:{noun})\b", words):
            return True
    return False


def validate_groups(raw: list) -> Groups:
    if not isinstance(raw, list) or len(raw) > 12:
        raise ValueError("Некорректный список товаров")
    groups = []
    for group in raw:
        if not isinstance(group, list) or not 1 <= len(group) <= 24:
            raise ValueError("Некорректный список вариантов")
        groups.append([ProductQuery.model_validate(row) for row in group])
    return groups


def dump_groups(groups: Groups) -> list:
    return [[q.model_dump(exclude_none=True) for q in group] for group in groups]


def apply_removals(groups: Groups, text: str) -> Groups:
    """Apply an explicit change to the purchase, independently of a trade-in refusal."""
    kept = list(groups)
    for clause in re.split(r"[,;.!?\n]+|\s+а\s+|\s+(?=(?:только|верну(?:ть|сь|ться)|оставля\w*)\b)",
                           normalize_clauses(text), flags=re.I):
        words = normalize(clause)
        if _DECLINE_TRADE.search(words):
            words = _DECLINE_TRADE.sub(" ", words)
        removal = _REMOVE.search(words)
        if not (_ONLY.search(words) or removal):
            continue
        if removal and (price_question := _PRICE_AFTER_REMOVAL.search(words, removal.end())):
            words = words[:price_question.start()].strip()
        named = [g for g in kept if _mentions(words, g)]
        if not named and _DROP_ITEM.search(words) and (pos := _ordinal_index(words)) is not None:
            remainder = _DROP_ITEM.sub("", _ORDINAL.sub("", words))
            if pos < len(groups) and set(remainder.split()) <= _REFERENCE_FILLER | {"если", "давай", "пока"}:
                named = [groups[pos]]
        if not named:
            continue
        if re.search(r"\bне (?:убир\w*|убер\w*|вычерк\w*|отменяй\w*)\b", words):
            continue
        if _REMOVE.search(words):
            if re.search(r"\bбез (?:дисковод\w*|сим\w*|шумодав\w*|шумоподавлени\w*|карты|переплат\w*|ремонта)\b", words):
                continue
            kept = [g for g in kept if g not in named]
        elif "только" in words and _AMOUNT.search(words) and not re.search(r"\b(?:остав\w*|беру|возьму|заберу)\b", words):
            continue
        elif not re.search(r"\b(?:только (?:по карте|картой|наличными|переводом|цен\w*|спросить|посмотреть)|(?:сколько|цен\w*|посчитай)\b.*\bтолько)", words):
            kept = named
    return kept


def normalize_clauses(text: str) -> str:
    return re.sub(r"\s+[-–—]\s+", ", ", text.lower())


def quoted_groups(trace: list[dict], pending: str) -> Groups:
    categories: dict[str, Groups] = {}
    skus = set()
    for row in trace:
        query = ProductQuery.model_validate(row['query'])
        if not query.model:
            continue
        shown = [m for m in row['matches'] if m.get('shown')]
        if not shown and any(m["relation"] == "exact" and m.get("id") in skus for m in row["matches"]):
            continue
        if len(shown) == 1 and shown[0]['relation'] == 'exact':
            m = shown[0]
            if m.get('id') and m['id'] in skus:
                continue
            if m.get('id'):
                skus.add(m['id'])
            attrs = {k: v for k, v in m['attributes'].items() if k != "few"}
            query = query.model_copy(update={'attributes': {**query.attributes, **attrs},
                                            'model': m.get('model') or query.model})
        package = categories.setdefault(query.category or query.brand or '', [])
        if not any(q == query for g in package for q in g):
            package.append([query])
    groups = []
    clauses = quotes.purchase_clauses(quotes.retail_part(pending))
    for package in categories.values():
        if len(package) == 1 or (len(clauses) > 1 and all(
            any(_key(g[0]) == _key(q) for clause in clauses if (q := catalog.listing_query(clause))) for g in package
        )):
            groups.extend(package)
        else:
            groups.append([q for g in package for q in g][:24])
    return groups


def hypothetical_removal(pending: str) -> bool:
    if re.search(r"\bесли\b", pending, re.I) and _DROP_ITEM.search(pending):
        return True
    match = _REPLACE_ITEM.search(pending)
    if not match:
        return False
    lead = re.split(r"[.!?;\n]", pending[:match.start("new")])[-1]
    return bool(re.search(r"\b(?:если|можно ли|не (?:хочу|буду|надо|нужно|замени\w*)|подумаю)\b", lead, re.I))


def advance(groups: Groups, pending: str, offered: Groups) -> Groups:
    if hypothetical_removal(pending):
        return list(groups)
    active = apply_removals(groups, quotes.retail_part(pending))
    if not offered:
        return active
    words = normalize(pending)
    adding = bool(_ADD.search(words)) or (
        words.startswith("и ") and re.search(r"\b(?:нужен|нужна|нужны|беру|возьму|хочу)\b", words)
        and not re.search(r"\b(?:не|вместо|замен\w*)\b", words)
        and all(_mentions(words, group) for group in offered)
    )
    if not active or len(offered) > 1 and not adding:
        return offered[:12]
    for group in offered:
        keys = {_key(q) for q in group}
        pos = next((i for i, prior in enumerate(active) if any(_key(q) in keys for q in prior)), None)
        if pos is not None:
            active[pos] = group
        elif adding or _EXPLICIT_SWITCH.search(pending) and active != groups:
            active.append(group)
        elif len(offered) == 1:
            # A new unrelated standalone search starts a new selection.
            active = [group]
        else:
            active.append(group)
    return active[:12]


def selections(ctx: ChatContext, palette: catalog.ImportColors) -> Groups:
    subject = ctx.quoted_subject or {}
    if state := stored_purchase(subject):
        return state.groups
    if 'basket' in subject:
        return validate_groups(subject['basket'])
    # Older stored messages and transcripts that contain only visible text.
    active: Groups = []
    pending = []
    for who, text in ctx.history:
        if who == 'client':
            pending.append(text)
        elif who == 'bot':
            question = '\n'.join(pending)
            pending = []
            by_category = {}
            for line in text.splitlines():
                match = quotes._SENT_PRICE.fullmatch(line.strip())
                query = catalog.listing_query(match['title'], palette) if match else None
                if query and query.brand:
                    bucket = by_category.setdefault(query.category or query.brand, [])
                    if query not in bucket:
                        bucket.append(query)
            active = advance(active, question, list(by_category.values()))
    return active


def purchase_state(ctx: ChatContext, palette: catalog.ImportColors) -> PurchaseState:
    existing = stored_purchase(ctx.quoted_subject)
    if existing is not None:
        return existing
    groups = selections(ctx, palette)
    return PurchaseState(positions=[PurchasePosition(options=group) for group in groups],
                         focus=0 if len(groups) == 1 else None)


@dataclass(frozen=True)
class BasketTurn:
    groups: Groups
    positions: tuple[int, ...]
    removed: bool
    money_question: str = ""
    clarification: str | None = None


def basket_segments(text: str) -> list[str]:
    return [piece for part in _COMPOUND_SEPARATOR.split(text) for piece in quotes.purchase_segments(part)]


def _position_references(groups: Groups, wording: str, parsed: ProductQuery | None) -> dict[int, ProductQuery]:
    known = {}
    label = catalog.product_words(wording)
    for index, group in enumerate(groups):
        if parsed and any(catalog.model_identity_matches(parsed, option) for option in group):
            known[index] = parsed
        elif len(group) == 1 and label and catalog.model_key(label, catalog.brand_key(group[0].brand or "")) == _key(group[0]):
            known[index] = group[0]
    return known


async def resolve_basket_turn(session, revision: int | None, ctx: ChatContext, state: PurchaseState, text: str,
                              palette: catalog.ImportColors) -> BasketTurn | None:
    """Resolve references, additions and removals independently, before calculating a subtotal."""
    if not state.positions or hypothetical_removal(text) or re.search(
        r"\b(?:или|вместо|замени\w*|если|допустим|возможно|предположим|подумаю)\b", text, re.I,
    ):
        return None
    parts = basket_segments(text)
    if not 2 <= len(parts) <= 10:
        return None
    groups = state.groups
    removals = set()
    for index, part in enumerate(parts):
        words = normalize(part)
        if _REMOVE.search(words) or re.search(r"\b(?:только|один лишь)\b", words):
            remaining = apply_removals(groups, part)
            if remaining != groups:
                groups = remaining
                removals.add(index)
    removed = bool(removals)
    chosen = {}
    money_question = ""
    clarification = None
    used_context = False
    accepted_items = 0
    unhandled = []
    for part_index, part in enumerate(parts):
        if part_index in removals:
            continue
        chooses_item = bool(_BASKET_CHOICE.search(part))
        attrs, sizes, _ = quotes._options(part, None, palette)
        config = bool(sizes or attrs)
        if _BASKET_PAYMENT_QUESTION.search(part) and not (chooses_item or config):
            money_question = part
            continue
        if (quotes.payment_only(part) or quotes.asks_trade_in(part) or quotes.requests_delivery(part)
                or re.fullmatch(r"(?:а )?(?:в корзине|выбрали) (?:оба|обе) (?:вещи|товара|позиции)", normalize(part))):
            continue
        wording = " ".join(_CHOOSE_ITEMS.sub(" ", part).strip(" .!–—-").split())
        if not wording:
            continue
        request = quotes.price_request(ctx, wording, palette)
        parsed = request.queries[0] if request and len(request.queries) == 1 else None
        known = _position_references(groups, wording, parsed if config or quotes.mentions_product(wording) else None)
        referenced = request.purchase_position if request else None
        if parsed and referenced is not None and referenced < len(state.positions):
            # An edition change can have a new catalogue model key and still occupy the earlier position.
            prior = state.positions[referenced].options
            known = {index: parsed for index, group in enumerate(groups) if group == prior}
        if len(known) == 1:
            index, query = next(iter(known.items()))
            if index in chosen:
                return None  # Distinct proposed configurations of the same position remain a comparison.
            chosen[index] = [query]
            used_context |= config or referenced is not None
            accepted_items += int(chooses_item)
            continue
        if request and request.clarification and not quotes.mentions_product(wording):
            clarification = request.clarification
            used_context |= bool(re.search(r"\b(?:sim|сим|есим|esim|\d{2,4}|гб|тб)\b", wording, re.I))
            continue
        if not (quotes.mentions_product(wording) or quotes.has_model_identifier(wording)):
            unhandled.append(wording)
            continue
        queries = await catalog.models_in_text(session, revision, wording)
        if parsed and (not queries or any(catalog.model_identity_matches(parsed, query) for query in queries)):
            queries = [parsed]
        if not queries:
            unhandled.append(wording)
            continue
        positions = {index for index, group in enumerate(groups)
                     if any(catalog.model_identity_matches(query, option) for query in queries for option in group)}
        if len(positions) > 1:
            clarification = "Какую из уже выбранных позиций вы хотите изменить?"
            continue
        index = next(iter(positions)) if positions else len(groups)
        if index in chosen:
            return None
        chosen[index] = [adjust_query(query, part, palette) for query in queries[:24]]
        accepted_items += int(chooses_item)
        if not positions:
            groups.append(chosen[index])
    if not (used_context or removed or accepted_items > 1) or not (
        len(chosen) > 1 or (chosen and (removed or money_question or clarification))
    ):
        return None
    if unhandled:
        clarification = clarification or "Уточните, пожалуйста, какой ещё товар нужно включить в подборку?"
    for index, queries in chosen.items():
        groups[index] = queries
    return BasketTurn(groups, tuple(chosen), removed, money_question, clarification)


def update_purchase(state: PurchaseState, groups: Groups, trace: list[dict]) -> PurchaseState:
    """Persist independently verified SKU evidence per position and keep focus separate from the list."""
    verified = []
    for row in trace:
        exact = [match for match in row["matches"] if match["relation"] == "exact"]
        if len(exact) != 1 or not exact[0].get("shown") or not row.get("revision"):
            continue
        match = exact[0]
        attributes = {key: value for key, value in match["attributes"].items() if key != "few"}
        query = ProductQuery.model_validate(row["query"]).model_copy(update={"model": match["model"], "attributes": attributes})
        verified.append((query, PriceEvidence(variant_key=match["id"], revision=row["revision"], amount=match["price_rub"])))

    positions = []
    quoted_positions = []
    focus = None
    for index, group in enumerate(groups):
        price = None
        if len(group) == 1:
            query = group[0]
            facts = [fact for option, fact in verified if catalog.model_identity_matches(option, query)
                     and all(query.attributes.get(key) == value for key, value in option.attributes.items())]
            if len(facts) == 1:
                price = facts[0]
                quoted_positions.append(index)
        comparable = [position for position in state.positions if position.options == group]
        if price is None and len(comparable) == 1:
            price = comparable[0].price
        if state.focus is not None and any(_key(option) == _key(previous) for option in group
                                          for previous in state.positions[state.focus].options):
            focus = index
        positions.append(PurchasePosition(options=group, price=price))
    if len(quoted_positions) == 1:
        focus = quoted_positions[0]
    elif len(positions) == 1:
        focus = 0
    return state.model_copy(update={"positions": positions, "focus": focus})


def change_parts(text: str) -> list[str]:
    return [part.strip() for part in re.split(
        r"[,;.!?\n]+|\s+(?:и (?:ещ[её] )?|плюс |добав(?:ь|ьте|им) |замени(?:ть|м|те)? на )", text, flags=re.I
    ) if part.strip()]


def wants_item_changes(text: str, selected: Groups | None = None) -> bool:
    kept = apply_removals(selected, text) if selected and _REMOVE.search(normalize(text)) else selected
    return bool((kept != selected and (_DROP_ITEM.search(text) or re.search(r"\bне (?:беру|буду брать|нуж\w*)\b", text, re.I)
                                       or any(_mentions(text, g) for g in kept)))
                or re.search(r"\b(?:добавь|заменим на|погорячился|только .{1,35} оставь|"
                          r"только (?:(?!\bне\b)[^,.!?;\n]){1,35} беру|"
                          r"без (?:(?:самой|самого|этих) )?(?:телефона|приставки|наушников|ноутбука)|"
                          r"об[ае] цен\w*|поч[её]м кажд\w*|по ч[её]м кажд\w*|сколько за кажд\w*)\b", text, re.I))


def adjust_query(base: ProductQuery, text: str, palette: catalog.ImportColors) -> ProductQuery:
    if base.category == "console":
        text = re.sub(r"\b(825)(?!\s*(?:гб|gb))\b", r"\1 ГБ", text, flags=re.I)
    changes = quotes.query_from_words(base, text, palette).attributes
    return base.model_copy(update={"attributes": {**base.attributes, **changes}})


def purchase_replacement(text: str, palette: catalog.ImportColors | None = None) -> tuple[str, str] | None:
    if not (match := _REPLACE_ITEM.search(text)) or hypothetical_removal(text):
        return None
    new = match["new"].strip()
    _, sizes, colors = quotes._options(new, None, palette)
    if quotes._short_variant_choice(new, sizes, colors, palette):
        return None
    return (match["before"] or match["after"] or match["named"]).strip(), new


async def replace_position(session, revision: int | None, active: Groups, old: str, new: str,
                           palette: catalog.ImportColors) -> Groups | None:
    """Resolve both ends before changing one purchase position."""
    named = await catalog.models_in_text(session, revision, old)
    positions = [i for i, group in enumerate(active) if any(
        _key(query) == _key(option) for query in named for option in group)]
    if not positions:
        positions = [i for i, group in enumerate(active) if _mentions(old, group)]
    if len(positions) != 1:
        return None
    candidates = await catalog.models_in_text(session, revision, new)
    if len(candidates) != 1:
        return None
    groups = list(active)
    index, = positions
    replacement = candidates[0]
    previous = next((option for option in active[index] if _key(option) == _key(replacement)), None)
    groups[index] = [adjust_query(previous or replacement, new, palette)]
    return groups


async def turn_groups(session, import_id, ctx: ChatContext, text: str, active: Groups,
                      palette: catalog.ImportColors) -> Groups:
    """Resolve each purchase clause separately; use the listing only for a matching reference."""
    remaining = apply_removals(active, text)
    listing = catalog.listing_query(ctx.item_title, palette)
    references = [*remaining]
    if listing and not any(_key(q) == _key(listing) for g in remaining for q in g):
        references.append([listing])
    mentioned: Groups = []
    for part in change_parts(text):
        if _REMOVE.search(normalize(part)) and not _DECLINE_TRADE.search(part):
            continue
        named = await catalog.models_in_text(session, import_id, part)
        candidates = [q for group in remaining for q in group if _mentions(part, [q])]
        if listing and (quotes.refers_to_listing(part) or not candidates and _mentions(part, [listing])):
            candidates = [listing]
        edition = set(catalog.product_words(part).split()) & {"digital", "disk", "disc", "slim"}
        if edition:
            editions = [q for group in references for q in group if q.category == "console" and
                        edition <= set(catalog.product_words(q.model or "").split())]
            if editions:
                candidates = editions
                named = [q for q in named if q.category != "console" or any(_key(q) == _key(p) for p in editions)]
        if len(candidates) == 1 and named and any(_key(q) == _key(candidates[0]) for q in named):
            named = [candidates[0]]
        if named:
            queries = []
            for q in named:
                prior = next((p for p in candidates if _key(p) == _key(q)), None)
                queries.append(adjust_query(prior or q, part, palette))
        elif candidates:
            # Multiple earlier models from the same family stay alternatives.
            identified = {}
            for q in candidates:
                identified.setdefault(_key(q), q)
            queries = [adjust_query(q, part, palette) for q in identified.values()]
        else:
            continue
        if queries and queries not in mentioned:
            mentioned.append(queries)
    if not mentioned:
        return remaining
    if len(mentioned) > 1 and re.search(r"\bили\b", text, re.I):
        return [[q for group in mentioned for q in group][:24]]
    if len(mentioned) > 1:
        return advance(remaining, "добавь", mentioned)
    if remaining != active:
        return advance(remaining, text, mentioned)
    if not active:
        return mentioned
    return advance(remaining, "добавь" if wants_total(text) else text, mentioned)


def _payment_methods(text: str) -> list[str]:
    return [method for method, requested in (("наличными", quotes.asks_cash(text)), ("картой", quotes.asks_card(text)),
                                              ("переводом", quotes._TRANSFER.search(text))) if requested]


def split_payment(groups: Groups, text: str) -> list[str] | None:
    """Bind payment methods to items only when the buyer assigns them individually."""
    if len(groups) < 2 or len(_payment_methods(text)) < 2:
        return None
    methods = [""] * len(groups)
    assigned = False
    for part in re.split(r"[,;.!?\n]+|\s+(?:а|и)\s+", text, flags=re.I):
        choices = _payment_methods(part)
        if len(choices) != 1:
            continue
        targets = [i for i, group in enumerate(groups) if _mentions(part, group)]
        if not targets and (position := _ordinal_index(normalize(part))) is not None and position < len(groups):
            targets = [position]
        if not targets:
            continue
        assigned = True
        if len(targets) == 1:
            i, = targets
            method = choices[0]
            methods[i] = method if methods[i] in ("", method) else "?"
    return methods if assigned else None


def previous_split_payment(groups: Groups, history: list[tuple[str, str]]) -> list[str] | None:
    for author, message in reversed(history):
        if author == "client":
            if _payment_methods(message):
                return None
            continue
        rows = [m for line in message.splitlines() if " ₽ без trade-in" in line and (m := quotes._SENT_PRICE.fullmatch(line))]
        if not rows:
            continue
        if "Итого при такой оплате" in message and len(rows) == len(groups) and all(
            len(g) == 1 and (offered := catalog.listing_query(row["title"])) and _key(offered) == _key(g[0])
            for g, row in zip(groups, rows)
        ):
            return ["картой" if row["card"] else "переводом" if row["transfer"] else "наличными" for row in rows]
        break
    return None


async def quote_total(session, import_id: int | None, groups: Groups, palette: catalog.ImportColors,
                      card_markup: Decimal | None, credit: int | None, *, include_sum: bool = True,
                      include_cash: bool = False, transfer_terms: str = "", trade_device: str = "",
                      methods: list[str] | None = None, remaining_item: bool = False) -> tuple[str, list]:
    lines, results, missing = [], [], []
    amounts = []
    single = len(groups) == 1
    transfer_markup = quotes.transfer_markup(transfer_terms)
    if methods is not None:
        unclear = [g[0].model or "товар" for g, m in zip(groups, methods, strict=True)
                   if m not in {"картой", "наличными", "переводом"}]
        if unclear:
            return f"Каким способом будете платить за {' и '.join(unclear)}?", []
        if "переводом" in methods and transfer_markup is None:
            return "У меня нет подтверждённой цены для оплаты переводом. Посчитать этот товар наличными или картой?", []
    for index, group in enumerate(groups):
        q = group[0]
        method = methods[index] if methods else "картой"
        markup = {"картой": card_markup, "переводом": transfer_markup}.get(method)
        if len(group) > 1:
            models = list(dict.fromkeys(q.model for q in group if q.model))
            missing.append("Какой вариант включить в сумму — " + " или ".join(models[:4]) + "?")
            continue
        result = await catalog.search(session, import_id, q.model_copy(update={"model_id": None}), limit=32,
                                      allow_other_models=False, palette=palette)
        results.append(result)
        matches = [m for m in result.matches if m.relation == "exact"]
        prices = {int(m.item.price) for m in matches}
        if len(prices) != 1 or result.status != 'exact' or len(matches) == 32:
            if matches:
                missing.append(quotes.present_exact_quote([result], quotes.format_quote([result], markup, payment_method=method),
                                                          ask=True))
            else:
                missing.append(quotes.format_quote([result], markup, payment_method=method))
            continue
        price = prices.pop()
        amounts.append(quotes._card_total(price, markup) if methods and markup is not None else price)
        if single and (include_sum or remaining_item):
            line = quotes._line(matches[0], markup, payment_method=method, cash_label="наличными")
            lines.append(("Остаётся " if remaining_item else "") + line + ".")
        else:
            lines.append(quotes._line(matches[0], markup, payment_method=method))
    if missing:
        return "\n\n".join([*lines, *missing]), results
    subtotals = {}
    if methods:
        subtotals["при такой оплате"] = sum(amounts)
    elif include_cash or card_markup is None:
        subtotals["наличными"] = sum(amounts)
    if not methods and card_markup is not None:
        subtotals["картой"] = sum(quotes._card_total(p, card_markup) for p in amounts)
    if not methods and transfer_markup is not None:
        subtotals["переводом"] = sum(quotes._card_total(p, transfer_markup) for p in amounts)
    for method, subtotal in subtotals.items():
        # The item line already quotes cash and, when requested, its card price.
        if include_sum and (not single or method == "переводом"):
            lines.append(f"Итого {method} без обмена — {format_price(subtotal)} ₽.")
    if credit is not None:
        differences = [f"{method} — от {format_price(max(0, subtotal - credit))} ₽" for method, subtotal in subtotals.items()]
        if single and remaining_item and trade_device:
            lines.append(f"При обмене вашего {trade_device} доплата " + ", ".join(differences)
                         + ". Точную сумму подтвердим после осмотра.")
        else:
            device = f" за ваш {trade_device}" if trade_device else ""
            lines.append(f"По трейд-ину{device} можем предварительно зачесть до {format_price(credit)} ₽.")
            lines.append("С учётом обмена доплата " + ", ".join(differences) + ". Точная сумма — после осмотра.")
    return "\n".join(lines), results
