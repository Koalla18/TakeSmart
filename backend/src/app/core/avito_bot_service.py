"""
Авито-бот: приём сообщений, решение, очередь отправки, бронь, действия сотрудников.

Поток (всё через базу — переживает перезапуск и несколько процессов):
  1. Вебхук сначала сохраняет событие, а затем очередь или опрос сохраняют сообщение покупателя и ставят
     диалогу срок «подумать» (reply_due_at = сейчас + пара секунд). Ещё сообщение подряд —
     срок сдвигается, ответ будет один на все.
  2. Обработчик (avito_bot_worker) забирает диалоги со сроком → process_chat решает
     (avito_bot_engine) и кладёт ответ: черновик сотруднику или запланированное сообщение
     (status=scheduled, send_at — пауза «как у человека»); или зовёт человека (push).
  3. Обработчик отправляет запланированные сообщения; при явной ошибке повторяет, при неясном
     результате сверяется с историей Авито. Если покупатель успел написать ещё —
     запланированный ответ отменяется и бот думает заново.
  4. Бронь: модель может приложить к ответу заказ — он создаётся в общей таблице заказов,
     до отправки покупателю (в режиме черновиков — когда сотрудник
     нажал «Оформить бронь и отправить»).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from cryptography.fernet import InvalidToken
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.app.core import (
    avito_basket, avito_catalog, avito_client, avito_exchange_context, avito_listing_price, avito_quotes, avito_turn_plan, llm_client,
)
from src.app.core.avito_bot_engine import (
    MSK, ChatContext, PiiMasker, PromptConfig, build_messages, build_reminder_messages, build_system_prompt,
    human_delay, in_window, match_rule, parse_llm_answer, pick_examples, render_reminder,
    render_template, rule_covers, starts_with_refusal, wants_opt_out, is_first_reply, greeting_text,
    split_reply, typing_delay, classify_avito_message, normalize_phone, valid_email, valid_full_name,
    order_note_for_prompt, wants_cancel, CatalogItem, SearchIndex, family_name, catalog_vocab, query_segments, search_catalog,
    is_refusal, strip_greeting, sanitize_reply, price_lines,
    audit_reply_prices, trade_in_amounts, mentions_other_city, normalize, is_closing_message, bot_farewelled, format_price,
    farewell_wish,
    audit_reply_colors, is_own_repeat, unsupported_variant_fact, without_staff_promises,
)
from src.app.core.config import settings
from src.app.core.integration_secrets import open_sealed, seal
from src.app.core.avito_purchase import PickupDraft, PurchaseState, stored_purchase
from src.app.core.avito_routine import (
    booking_details_reply, booking_history, timed_booking_prompt, without_empty_questions,
    asks_for_staff, booking_consent, booking_question_reply, clarification_for, contains_payment_secret,
    customer_phones, customer_pickup_contacts, delivery_in_context,
    asks_store_visit, declines_booking, incomplete_delivery_address_reply, is_acknowledgement, pauses_purchase, pickup_booking,
    pickup_contact_turn, pickup_method_details,
    requires_staff, shop_answers, social_reply, unverified_prize_reply,
)
from src.app.core.logger import get_logger
from src.app.core.push_service import send_order_push, send_push_to_all
from src.app.database.models.avito_bot import AvitoBotEvent, AvitoBotExample, AvitoBroadcast, AvitoBroadcastRecipient, AvitoBotRule, AvitoChat, AvitoItemLink, AvitoMessage, AvitoWebhookEvent
from src.app.database.models.order import Order, OrderComment, OrderItem
from src.app.database.models.product import Product
from src.app.database.models.site_setting import SiteSetting
from src.app.database.repositories.site_setting_repository import SiteSettingRepository
from src.app.database.session import AsyncSessionFactory
from src.app.schemas.avito_bot import DEFAULT_GREETING, SECRET_FIELDS, AvitoBotConfig

logger = get_logger(__name__)

CONFIG_KEY = "avito_bot_config"
HEALTH_KEY = "avito_bot_health"
SIM_DEBOUNCE_SECONDS = 1
SIMULATED_MAX_DELAY = 2       # тренировочные диалоги — без долгих пауз
HISTORY_LIMIT = 30
# These cues only select the dialogue path. The model decides what, if anything, to say.
_CONVERSATIONAL_CONTEXT = re.compile(
    r"\b(?:я (?:же|уже|ведь) (?:писал\w*|просил\w*|говорил\w*|спрашивал\w*)|вы (?:опять|снова|перепутали)|"
    r"перепутал\w*|запутал\w*|сомнева\w*|пережива\w*|волнуюсь|боюсь|обидно|"
    r"не (?:понимаю|разобрал\w*|хочу переплатить)|посоветуйте|помогите выбрать|"
    r"что лучше|потому что|мне важно|на подарок|в подарок)\b"
)
SEND_RETRIES = 3
_BOOKING_CONFIRMED = re.compile(
    r"\b(?:забронировал\w*|зарезервировал\w*|(?:заявк\w*|брон\w*|заказ\w*)\s+(?:оформлен\w*|подтвержден\w*|сохранен\w*)|"
    r"(?:оформил\w*|подтвердил\w*|сохранил\w*)\s+(?:брон\w*|заявк\w*|заказ\w*)|"
    r"все\s+(?:уже\s+)?(?:оформлено|оформил[аи]?)|(?:товар|устройство)\s+(?:для вас\s+)?отложен\w*|"
    r"отложил[аи]?\s+(?:для вас|до\b)|бронь\s+за\s+вами)\b"
)
_CANCEL_CONFIRMED = re.compile(
    r"\b(?:отменил[аи]?|(?:заявк\w*|брон\w*|заказ\w*)\s+(?:уже\s+)?отменен\w*|"
    r"снял[аи]?\s+(?:бронь|резерв))\b"
)
LLM_ALERT_STREAK = 3
ALERT_EVERY = timedelta(hours=1)
POLL_WINDOW = timedelta(hours=1)   # опрос подбирает только свежие сообщения
_VISIT = re.compile(
    r"^(?:(?:привет|здравствуйте|добрый день|добрый вечер) )?(?:да )?(?:я )?"
    r"(?:(?:сейчас|скоро) )?(?:приеду|подъеду|зайду)(?: (?:сейчас|скоро|сегодня))?$",
)
_STORE_VISIT = re.compile(
    r"\b(?:(?:где\s+(?:можно\s+)?(?:забрать|самовывоз)|(?:забрать|самовывоз)\s+где)|"
    r"адрес\s+где\s+можно\s+(?:увидеть|посмотреть)(?:\s+сегодня)?|"
    r"до скольки(?:\s+(?:вы\s+)?(?:работаете|открыты))?|где\s+вы\s+(?:(?:именно|конкретно)\s+)?(?:находитесь|расположены)|где\s+ваш\s+магазин|"
    r"какой\s+(?:у\s+вас\s+)?адрес(?:\s+у\s+вас)?|(?:ваш|точный)\s+адрес|"
    r"куда\s+(?:можно\s+|мне\s+)?(?:подъехать|приехать|зайти|подойти)|"
    r"(?:когда|во\s+сколько)\s+(?:можно\s+|лучше\s+|мне\s+)?(?:к\s+вам\s+)?"
    r"(?:приехать|подъехать|зайти|подойти)|до\s+скольки\s+(?:вы\s+)?(?:работаете|открыты))\b",
    re.IGNORECASE,
)
_VISIT_FILLER = re.compile(r"\b(?:а|и|привет|здравствуйте|подскажите|скажите|пожалуйста|сегодня|спасибо|к\s+вам)\b")
_STORE_VISIT_SHORT = re.compile(r"(?:адрес|где вы|куда ехать|часы работы|режим работы|до скольки)")
_STORE_HOURS = re.compile(
    r"\bработаем\s+(?:(ежедневно|каждый день)\s+)?с\s+([01]?\d:[0-5]\d|2[0-3]:[0-5]\d)"
    r"\s+до\s+([01]?\d:[0-5]\d|2[0-3]:[0-5]\d)\b",
    re.IGNORECASE,
)
_ARRIVAL_TIME = re.compile(r"\b(?:к|в|после|до)\s+(?:[0-2]?\d(?::[0-5]\d)?|(?:двум|трем|четырем|пяти|шести|семи|восьми))\b", re.I)
_VISIT_TIME_ASK = re.compile(r"(?:а |я |если |сегодня |сейчас )*(?:(?:подъеду|приеду|подойти|подъехать) "
                             r"(?:сегодня )?(?:к|в) \d{1,2}(?: \d{2})?|за полчаса до закрытия)(?: успею| норм| можно)?")
_FUTURE_VISIT_WORDS = frozenset(("а и я мы если тогда вы к вам там будет будем можно ли смогу купить забрать приехать "
                                "подъехать подъеду приеду зайду приду завтра послезавтра его ее это").split())
_DECLINED_DISCOUNT = re.compile(
    r"\b(?:без (?:скидки|торга)|не про (?:торг|скидку)|не торгуюсь|скидк[аиу] (?:мне )?не (?:надо|нужн[аы]))\b", re.I,
)
_COMPARE_COLOR_PRICE = re.compile(
    r"\b(?:дешевле\b.{0,40}\b(?:друг\w*\s+цвет\w*|цвет\w*\s+подешевле)|друг\w*\s+цвет\w*\b.{0,40}\bдешевле)", re.I,
)
_OTHER_FUTURE_QUESTIONS = re.compile(
    r"[;\n]|[.!?]\s+\w|\b(?:цен\w*|поч[её]м|сколько\s+стоит|карт\w*|достав\w*|трейд|брон\w*|гарант\w*)\b", re.I,
)


def store_visit_reply(cfg: AvitoBotConfig, pending: str) -> tuple[str | None, str]:
    address = cfg.pickup_address.strip().rstrip(".")
    brief = " ".join(_VISIT_FILLER.sub(" ", normalize(pending)).split())
    if re.fullmatch(r"(?:(?:какой|у вас|ваш|какой у вас)\s+)?(?:график|режим|часы)(?: работы)?"
                    r"\s+(?:в|на|по)\s+(?:выходны[ехм]|суббот[ау]|воскресенье)", brief):
        hours = _STORE_HOURS.search(cfg.knowledge)
        if hours and hours[1]:
            return f"В выходные работаем с {hours[2]} до {hours[3]}.", ""
        return "Отдельный график на выходные у меня пока не подтверждён.", ""
    future_day = re.search(r"\b(завтра|послезавтра)\b", brief)
    words = set(brief.split())
    if (future_day and words & {"можно", "смогу"} and words & {"купить", "забрать", "приехать", "подъехать", "приеду", "подъеду", "зайду", "приду"}
            and words <= _FUTURE_VISIT_WORDS):
        hours = _STORE_HOURS.search(cfg.knowledge)
        reply = (f"Да, можно приехать {future_day[1]} с {hours[2]} до {hours[3]}. "
                 if hours and hours[1] else "")
        return reply + "Перед поездкой напишите сюда, пожалуйста, чтобы проверить наличие выбранной комплектации.", ""
    if not address:
        return None, pending
    timing = _VISIT_TIME_ASK.fullmatch(normalize(pending))
    if _STORE_VISIT_SHORT.fullmatch(brief) or timing or asks_store_visit(pending):
        remaining = ""
    elif _STORE_VISIT.search(pending):
        remaining = _STORE_VISIT.sub(" ", pending)
        if not _VISIT_FILLER.sub(" ", normalize(remaining)).strip():
            remaining = ""
    else:
        return None, pending
    answer = f"Наш адрес — {address}."
    if hours := _STORE_HOURS.search(cfg.knowledge):
        daily = " ежедневно" if hours[1] else ""
        answer += f" Работаем{daily} с {hours[2]} до {hours[3]}."
        if timing:
            opening = datetime.strptime(hours[2], "%H:%M")
            closing = datetime.strptime(hours[3], "%H:%M")
            if opening < closing and "за полчаса" in timing[0] and opening <= closing - timedelta(minutes=30):
                answer = f"Да, можно подъехать к {closing - timedelta(minutes=30):%H:%M}. {answer}"
            elif opening < closing and (clock := re.search(r"\b(?:к|в) ([01]?\d|2[0-3])(?::([0-5]\d))?\b", pending, re.I)):
                hour = int(clock[1])
                visit = opening.replace(hour=hour, minute=int(clock[2] or 0))
                if opening <= visit < closing:
                    answer = f"Да, к {visit:%H:%M} можно подъехать. {answer}"
                elif hour < 12 and not clock[2] and opening <= visit + timedelta(hours=12) < closing:
                    answer = f"Если вы про {visit + timedelta(hours=12):%H:%M}, успеете. {answer}"
                else:
                    answer = f"В {visit:%H:%M} магазин закрыт. {answer}"
    if not remaining and not timing and not _ARRIVAL_TIME.search(pending):
        answer += " Подскажите, пожалуйста, во сколько вам удобно подъехать?"
    return answer, remaining


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── Шифрование секретов ──────────────────────────────────────────────────────

def encrypt_secret(value: str) -> str:
    return seal(value, "avito-bot") if value else ""


def decrypt_secret(value: str) -> str:
    if not value or not value.startswith("enc:"):
        return value or ""   # старое значение открытым текстом — перешифруется при сохранении
    try:
        return open_sealed(value, "avito-bot")
    except InvalidToken:
        logger.error("avito_bot_secret_undecryptable")
        raise ActionError("Проверьте ключ шифрования настроек Авито") from None


# ── Настройки ────────────────────────────────────────────────────────────────

async def load_config(session: AsyncSession, *, lock: bool | str = False) -> AvitoBotConfig:
    row = await session.get(SiteSetting, CONFIG_KEY, with_for_update={"read": True} if lock == "read" else bool(lock))
    if row is not None and not isinstance(row.value, dict):
        raise ActionError("Сохранённые настройки Авито требуют исправления")
    raw = dict(row.value) if row is not None else {}
    for f in SECRET_FIELDS:
        raw[f] = decrypt_secret(str(raw.get(f) or ""))
    try:
        cfg = AvitoBotConfig(**raw)
    except ValueError as exc:
        logger.warning("avito_bot_config_invalid")
        raise ActionError("Сохранённые настройки Авито требуют исправления") from exc
    if not cfg.webhook_secret:
        cfg.webhook_secret = secrets.token_urlsafe(24)
        await save_config(session, cfg)
    return cfg


async def save_config(session: AsyncSession, cfg: AvitoBotConfig, *, price_source: str | None = None) -> None:
    row = await session.get(SiteSetting, CONFIG_KEY, with_for_update=True)
    previous_price = (row.value or {}).get("price_list", "") if row else ""
    if cfg.price_list != previous_price:
        connection = await session.connection()
        await connection.run_sync(avito_catalog.publish, cfg.price_list, source=price_source)
    value = cfg.model_dump(mode="json")
    for f in SECRET_FIELDS:
        value[f] = encrypt_secret(value.get(f) or "")
    await SiteSettingRepository(session).set(CONFIG_KEY, value)


def webhook_url(cfg: AvitoBotConfig) -> str:
    return f"{settings.PUBLIC_SITE_URL.rstrip('/')}/api/avito-bot/webhook/{cfg.webhook_secret}"


def llm_settings(cfg: AvitoBotConfig) -> llm_client.LlmSettings:
    return llm_client.LlmSettings(
        provider=cfg.llm_provider, base_url=cfg.llm_base_url, model=cfg.llm_model,
        api_key=cfg.llm_api_key, folder_id=cfg.llm_folder_id, temperature=cfg.llm_temperature,
    )


def avito_creds(cfg: AvitoBotConfig) -> avito_client.AvitoCreds:
    return avito_client.AvitoCreds(cfg.avito_client_id, cfg.avito_client_secret, cfg.avito_user_id)


def listing_allowed(cfg: AvitoBotConfig, item_id: int | None) -> bool:
    return cfg.listing_scope == "all" or (item_id is not None and item_id in cfg.allowed_listing_ids)


def is_trade_in_listing(cfg: AvitoBotConfig, item_id: int | None, title: str | None) -> bool:
    return avito_listing_price.price_policy(cfg.knowledge, title, item_id in cfg.trade_in_listing_ids) is True


def automatic_allowed(cfg: AvitoBotConfig, chat: AvitoChat) -> bool:
    return chat.is_simulated or (cfg.enabled and listing_allowed(cfg, chat.item_id))


async def active_rules(session: AsyncSession) -> list[AvitoBotRule]:
    res = await session.execute(select(AvitoBotRule).order_by(AvitoBotRule.sort, AvitoBotRule.created_at))
    return list(res.scalars().all())


# ── Здоровье и тревоги ───────────────────────────────────────────────────────

async def load_health(session: AsyncSession) -> dict[str, Any]:
    row = await session.get(SiteSetting, HEALTH_KEY)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else {}


async def update_health(**changes: Any) -> dict[str, Any]:
    """Пишет отметки здоровья отдельной транзакцией. Значение-функция получает старое значение."""
    async with AsyncSessionFactory() as session:
        health = await load_health(session)
        for k, v in changes.items():
            health[k] = v(health.get(k)) if callable(v) else v
        await SiteSettingRepository(session).set(HEALTH_KEY, health)
        await session.commit()
    return health


async def alert(kind: str, title: str, body: str) -> None:
    """Push сотрудникам, но не чаще раза в час на один вид проблемы."""
    now = _now()
    async with AsyncSessionFactory() as session:
        health = await load_health(session)
        alerts = dict(health.get("alerts") or {})
        last = alerts.get(kind)
        if last and now - datetime.fromisoformat(last) < ALERT_EVERY:
            return
        alerts[kind] = now.isoformat()
        health["alerts"] = alerts
        await SiteSettingRepository(session).set(HEALTH_KEY, health)
        await session.commit()
    logger.warning("avito_bot_alert", kind=kind, body=body)
    await send_push_to_all(title, body, url="/admin?tab=avito&view=settings", tag=f"avito-alert-{kind}", kind="avito_error")


async def record_llm_usage(result: llm_client.LlmResult | None) -> None:
    """Счётчик вызовов модели по московским дням: None — вызов с ошибкой."""
    day = _now().astimezone(MSK).date()
    async with AsyncSessionFactory() as session:
        await session.execute(text(
            "INSERT INTO avito_bot_llm_usage (day, calls, errors, prompt_tokens, completion_tokens) "
            "VALUES (:day, 1, :err, :pin, :pout) ON CONFLICT (day) DO UPDATE SET "
            "calls = avito_bot_llm_usage.calls + 1, errors = avito_bot_llm_usage.errors + :err, "
            "prompt_tokens = avito_bot_llm_usage.prompt_tokens + :pin, "
            "completion_tokens = avito_bot_llm_usage.completion_tokens + :pout"
        ), {"day": day, "err": 0 if result else 1,
            "pin": result.prompt_tokens if result else 0, "pout": result.completion_tokens if result else 0})
        await session.commit()


async def llm_call_result(cfg: AvitoBotConfig, messages: list[dict[str, str]]) -> llm_client.LlmResult:
    """Вызов модели с учётом расхода и тревогой после нескольких ошибок подряд."""
    try:
        result = await llm_client.complete(llm_settings(cfg), messages)
    except llm_client.LlmError as exc:
        logger.warning("avito_bot_llm_failed", error=str(exc))
        await record_llm_usage(None)
        health = await update_health(llm_fail_streak=lambda v: int(v or 0) + 1, last_llm_error=str(exc)[:200])
        if cfg.enabled and health["llm_fail_streak"] >= LLM_ALERT_STREAK:
            await alert("llm", "Авито-бот: модель не отвечает", str(exc)[:150])
        raise
    await record_llm_usage(result)
    await update_health(llm_fail_streak=0)
    return result


async def llm_call(cfg: AvitoBotConfig, messages: list[dict[str, str]]) -> str:
    return (await llm_call_result(cfg, messages)).text


def log_event(session: AsyncSession, chat_id: UUID | None, kind: str, detail: str | None = None) -> None:
    session.add(AvitoBotEvent(chat_id=chat_id, kind=kind, detail=(detail or None) and detail[:300]))


# ── Каталог ──────────────────────────────────────────────────────────────────

def _rub(value: Decimal | float | None) -> str:
    return f"{int(value or 0):,}".replace(",", " ") + " ₽"


async def linked_product(session: AsyncSession, item_id: int | None) -> Product | None:
    if not item_id:
        return None
    link = await session.get(AvitoItemLink, item_id)
    if link is None:
        return None
    product = await session.get(Product, link.product_id)
    return product if product is not None and product.is_active else None


CATALOG_TTL = 60          # секунд: каталог считается свежим минуту; потом обновляется в фоне
_CATALOG: dict[str, Any] = {"at": 0.0}
_CATALOG_LOCK = asyncio.Lock()


async def _load_catalog(session: AsyncSession) -> None:
    from src.app.database.models.category import Category
    rows = (await session.execute(
        select(Product, Category.name).outerjoin(Category, Category.id == Product.category_id)
        .where(Product.is_active.is_(True))
    )).all()
    items: list[CatalogItem] = []
    by_key: dict[Any, Product] = {}
    for p, cat in rows:
        items.append(CatalogItem(
            name=p.name, category=cat or "Другое", price=float(p.discount_price or p.price),
            old_price=float(p.price) if p.discount_price and p.discount_price < p.price else None,
            stock=p.stock_quantity, preorder=p.is_preorder, preorder_note=p.preorder_note,
            used=p.condition == "used", attributes=p.attributes if isinstance(p.attributes, dict) else {}, key=p.id,
        ))
        by_key[p.id] = p
    _CATALOG.update(items=items, products=by_key, vocab=catalog_vocab(items),
                    index=SearchIndex(items), at=time.monotonic())


async def _refresh_catalog_bg() -> None:
    if _CATALOG_LOCK.locked():
        return
    async with _CATALOG_LOCK:
        try:
            async with AsyncSessionFactory() as session:
                await _load_catalog(session)
        except Exception as exc:  # старый каталог остаётся — бот продолжает отвечать
            logger.warning("avito_bot_catalog_refresh_failed", error=str(exc)[:200])


async def catalog_snapshot(session: AsyncSession) -> dict[str, Any]:
    """Каталог сайта для бота: товары, словарь слов, индекс поиска и справочник для модели.
    Ответ не ждёт базу: устаревший каталог отдаётся сразу, а обновляется в фоне; ждём только самый первый раз."""
    if "items" not in _CATALOG:
        async with _CATALOG_LOCK:
            if "items" not in _CATALOG:
                await _load_catalog(session)
    elif time.monotonic() - _CATALOG["at"] >= CATALOG_TTL and not _CATALOG_LOCK.locked():
        asyncio.get_running_loop().create_task(_refresh_catalog_bg())
    return _CATALOG


async def search_products(session: AsyncSession, item_title: str | None, question: str | None = None,
                          limit: int = 12) -> list[Product]:
    """Поиск карточек для ручной привязки в админке."""
    snap = await catalog_snapshot(session)
    texts = ([item_title] if item_title else []) + query_segments(question or "")
    if item_title and question:
        texts.append(f"{item_title} {question}")
    found = search_catalog(snap["items"], texts, snap["vocab"], limit=limit, index=snap["index"])
    return [snap["products"][it.key] for it in found if it.key in snap["products"]]


async def listing_price_info(session: AsyncSession, cfg: AvitoBotConfig, item_title: str | None
                             ) -> tuple[str | None, str | None, str | None]:
    import_id = await avito_catalog.active_import(session, cfg.price_list)
    items = await avito_catalog.listing_items(session, import_id, item_title, avito_catalog.import_colors(cfg.price_list))
    if len(items) != 1:
        return None, None, None
    hit = items[0]
    a = hit.attributes
    label = hit.name + "".join(f" · {a[k]}" for k in ("country", "sim") if a.get(k))
    return _rub(hit.price), "прайс", label


async def test_listing_suggestions(session: AsyncSession, cfg: AvitoBotConfig, limit: int = 200) -> list[str]:
    import_id = await avito_catalog.active_import(session, cfg.price_list)
    if import_id is None:
        return []
    from src.app.database.models.avito_catalog import variants
    statement = select(variants.c.name).where(variants.c.import_id == import_id).distinct()
    return list(await session.scalars(statement.order_by(variants.c.name).limit(limit)))


async def test_item_id(session: AsyncSession, title: str | None) -> int | None:
    """В тесте находим привязку по полному названию, если оно однозначно."""
    if not title:
        return None
    ids = (await session.execute(
        select(AvitoChat.item_id).where(
            AvitoChat.item_id.is_not(None), func.lower(AvitoChat.item_title) == title.strip().lower()
        ).union(select(AvitoItemLink.item_id).where(
            func.lower(AvitoItemLink.item_title) == title.strip().lower()
        )).limit(2)
    )).scalars().all()
    return ids[0] if len(ids) == 1 else None


async def price_variants_for_card(session: AsyncSession, import_id: int | None, card: Product,
                                  palette: avito_catalog.ImportColors | None = None) -> list[CatalogItem]:
    query = avito_catalog.listing_query(card.name, palette)
    if not query:
        return []
    attrs = card.attributes or {}
    features = dict(query.attributes)
    if not features.get("color") and (attrs.get("color") or card.color):
        features["color"] = attrs.get("color") or card.color
    for key in ("ram_gb", "storage_gb", "region", "sim"):
        if key not in features and attrs.get(key) is not None:
            features[key] = attrs[key]
    query = query.model_copy(update={"attributes": features})
    result = await avito_catalog.search(session, import_id, query, limit=2, palette=palette)
    return [match.item for match in result.matches if match.relation == "exact"]


async def booking_price(session: AsyncSession, import_id: int | None, product: Product,
                        palette: avito_catalog.ImportColors | None = None) -> int | None:
    exact = await price_variants_for_card(session, import_id, product, palette)
    return int(exact[0].price) if len(exact) == 1 else None


async def bookable_products(session: AsyncSession, cfg: AvitoBotConfig, item_id: int | None,
                            requested: CatalogContext) -> tuple[list[Product], dict[UUID, int]]:
    import_id = await avito_catalog.active_import(session, cfg.price_list)
    target_keys = {match.item.key for result in requested.results for match in result.matches
                   if match.relation == "exact"}
    if not requested.results:
        target_keys = {item.key for item in requested.listing}
    if not target_keys:
        return [], {}

    linked = await linked_product(session, item_id)
    cards = {linked.id: linked} if linked else {}
    if requested.intent.booking_requested:
        for item in requested.items:
            if item.key not in target_keys:
                continue
            for candidate in await search_products(session, item.name, limit=8):
                cards.setdefault(candidate.id, candidate)
    products = []
    prices = {}
    for card in cards.values():
        exact = await price_variants_for_card(session, import_id, card, avito_catalog.import_colors(cfg.price_list))
        if len(exact) == 1 and exact[0].key in target_keys:
            products.append(card)
            prices[card.id] = int(exact[0].price)
    return products, prices


async def staff_examples(session: AsyncSession, limit: int = 300) -> list[tuple[str, str]]:
    res = await session.execute(
        select(AvitoBotExample.question, AvitoBotExample.answer, AvitoChat.client_name)
        .outerjoin(AvitoChat, AvitoChat.id == AvitoBotExample.chat_id)
        .where(AvitoBotExample.is_active.is_(True)).order_by(AvitoBotExample.created_at.desc()).limit(limit)
    )
    result = []
    for question, answer, participant in res.all():
        masker = PiiMasker(participant)
        redacted = (masker.mask(question), masker.mask(answer))
        # Метки из других диалогов не должны совпасть с обратимыми метками покупателя.
        result.append(tuple(re.sub(r"\[(телефон|карта|почта|адрес|имя) \d+\]", r"[скрыто: \1]", text_) for text_ in redacted))
    return result


# ── Решение ──────────────────────────────────────────────────────────────────

@dataclass
class Decision:
    action: str                     # reply | handoff | silent
    text: str | None = None
    source: str | None = None       # rule | llm | catalog
    rule: AvitoBotRule | None = None
    reason: str | None = None
    delay_seconds: int = 0
    catalog: list[str] = field(default_factory=list)
    order: dict[str, Any] | None = None
    examples_used: int = 0
    cancel_order: bool = False
    search: list[dict[str, Any]] = field(default_factory=list)
    price_reply: bool = False
    quoted_subject: dict[str, Any] | None = None
    purchase_state: PurchaseState | None = None


def cancellation_decision(order_info: tuple[str, str]) -> Decision:
    number, status = order_info
    if status == "cancelled":
        return Decision("reply", "Заявка отменена. Спасибо, что предупредили.", "rule")
    if status in CANCELABLE:
        return Decision("reply", "Заявка отменена. Спасибо, что предупредили.", "rule", cancel_order=True)
    return Decision("handoff", "Передам запрос на отмену менеджеру.", "rule",
                    reason=f"Просит отменить заказ {number}, статус — {STATUS_RU.get(status, status)}")


@dataclass
class CatalogContext:
    intent: avito_catalog.SearchIntent
    results: list[avito_catalog.SearchResult]
    listing: list[CatalogItem] = field(default_factory=list)
    quote: avito_quotes.QuoteRequest | None = None
    search_parse_failed: bool = False

    @property
    def items(self) -> list[CatalogItem]:
        items = {match.item.key: match.item for result in self.results for match in result.matches}
        return list(items.values())


async def basket_reply(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext, pending: str,
                       item_id: int | None, order_info: tuple[str, str] | None, *,
                       card_markup: Decimal | None = None) -> Decision | None:
    purchase_text = avito_quotes.retail_part(pending)
    consent = booking_consent(pending, ctx.history)
    categories = avito_quotes.basket_categories(ctx, purchase_text, consent)
    if not categories:
        if consent and avito_quotes.asks_for_both(purchase_text):
            return Decision("reply", "Подскажите, пожалуйста, какие два товара и в каких комплектациях отложить?", "rule")
        return None
    palette = avito_catalog.import_colors(cfg.price_list)
    import_id = await avito_catalog.active_import(session, cfg.price_list)
    subjects = avito_quotes.basket_subjects(ctx, categories, palette)
    # An explicit model in the current message takes priority over an earlier offer for that category.
    for clause in re.split(r"\s+и\s+|[\n;]", purchase_text, flags=re.I):
        mentions = await avito_catalog.models_in_text(session, import_id, clause)
        if len(mentions) == 1 and mentions[0].category in categories:
            subject = mentions[0]
            earlier = subjects.get(subject.category)
            same_model = earlier and avito_catalog.model_key(
                earlier.model or "", earlier.brand or ""
            ) == avito_catalog.model_key(
                subject.model or "", subject.brand or ""
            )
            explicit = avito_quotes.query_from_words(subject, clause, palette)
            if same_model and earlier:
                explicit = earlier.model_copy(update={"attributes": {**earlier.attributes, **explicit.attributes}})
            subjects[subject.category] = explicit
    results = []
    for category in dict.fromkeys((*subjects, *sorted(categories))):
        query = subjects.get(category)
        if query:
            result = await avito_catalog.search(session, import_id, query, limit=2, allow_other_models=False,
                                                palette=palette)
            exact = [match for match in result.matches if match.relation == "exact"]
            if len(exact) == 1:
                results.append(result)
                continue
            if len(exact) > 1 and query.model:
                prompt = avito_quotes.present_exact_quote([result], avito_quotes.format_quote([result], card_markup),
                                                          ask=True)
                return Decision("reply", f"Для оформления обоих товаров уточним вариант {query.model}.\n\n{prompt}",
                                "catalog", search=avito_quotes.quote_trace([result], True), price_reply=True)
        question = (f"Подскажите, пожалуйста, какая комплектация {query.model} вам нужна?"
                    if query and query.model else
                    f"Подскажите, пожалуйста, какую модель {avito_quotes.basket_category_label(category)} вы хотите?")
        return Decision("reply", question, "rule")

    trace = avito_quotes.quote_trace(results, True)
    price_text = avito_quotes.format_quote(results, card_markup)
    pickup = avito_quotes.pickup_plan(pending, ctx.history)
    if not consent:
        lead = "Да, оба товара можно оформить при самовывозе." if pickup else "Вот цены на оба выбранных товара."
        return Decision("reply", f"{lead}\n\n{price_text}", "catalog", search=trace, price_reply=True)
    if not pickup and avito_quotes.requests_delivery(pending):
        return Decision("handoff", f"{price_text}\n\nПередам менеджеру запрос на доставку обоих товаров.",
                        "catalog", reason="Нужно согласовать доставку двух товаров", search=trace, price_reply=True)
    if not pickup:
        return Decision("reply", f"{price_text}\n\nПодскажите, вам удобнее самовывоз или доставка?",
                        "catalog", search=trace, price_reply=True)
    if avito_quotes.reserve_on_day_of_pickup(pickup, cfg.knowledge):
        return Decision("reply", f"{price_text}\n\nБронь оформляем в день покупки. Напишите, пожалуйста, в день визита.",
                        "catalog", search=trace, price_reply=True)
    if not cfg.orders_enabled or (order_info and order_info[1] in CANCELABLE):
        return Decision("handoff", f"{price_text}\n\nПередам менеджеру, чтобы он помог оформить оба товара.",
                        "catalog", reason="Требуется оформить оба товара в диалоге", search=trace, price_reply=True)
    buyer_messages = [text for author, text in booking_history([*ctx.history, ("client", pending)]) if author == "client"]
    name, phone = customer_pickup_contacts(buyer_messages)
    missing = [label for label, value in (("ФИО", name), ("номер телефона", phone)) if not value]
    if missing:
        target = "обоих товаров" if len(results) > 1 else "выбранного товара"
        return Decision("reply", f"{price_text}\n\nДля брони {target} напишите, пожалуйста, {' и '.join(missing)}.",
                        "catalog", search=trace, price_reply=True)
    items = []
    for result in results:
        booking = CatalogContext(avito_catalog.SearchIntent(queries=[], booking_requested=True), [result])
        cards, prices = await bookable_products(session, cfg, item_id, booking)
        if len(cards) != 1:
            return Decision("handoff", f"{price_text}\n\nПередам менеджеру подбор карточек для брони обоих товаров.",
                            "catalog", reason="Одна из комплектаций не привязана к однозначной карточке брони",
                            search=trace, price_reply=True)
        card = cards[0]
        items.append({"product_id": str(card.id), "product_name": card.name, "price": prices[card.id],
                      "price_source": "avito_price_list"})
    order = {
        "items": items, "method": "pickup", "address": cfg.pickup_address,
        "product_name": " и ".join(item["product_name"] for item in items), "price": sum(item["price"] for item in items),
        "name": name, "phone": phone, "email": "", "comment": "",
    }
    pickup_label = "обоих товаров" if len(results) > 1 else "выбранного товара"
    return Decision("reply", f"Самовывоз для {pickup_label}.\n\n{price_text}", "catalog",
                    search=trace, price_reply=True, order=order)


async def _answer_basket_turn(session: AsyncSession, cfg: AvitoBotConfig, revision: int | None, state: PurchaseState,
                              turn: avito_basket.BasketTurn, palette: avito_catalog.ImportColors, *,
                              confirm_delivery_method: bool = False, card: bool = False, cash: bool = False,
                              transfer: str = "", credit: int | None = None, trade_device: str = "") -> Decision:
    groups = turn.groups
    quote_positions = list(turn.positions)
    if turn.money_question:
        if avito_basket.wants_total(turn.money_question):
            quote_positions = list(range(len(groups)))
        else:
            scope = avito_basket.total_scope(turn.money_question, groups, palette)
            if scope != groups:
                quote_positions = [index for index, group in enumerate(groups) if group in scope]
    scope = [groups[index] for index in quote_positions]
    if not scope:
        reply = turn.clarification or "За какой из выбранных товаров посчитать цену?"
        return Decision("reply", reply, "rule", quoted_subject={"basket": avito_basket.dump_groups(groups)})
    methods = avito_basket.split_payment(scope, turn.money_question)
    reply, results = await avito_basket.quote_total(
        session, revision, scope, palette, cfg.card_markup_percent if card else None, credit,
        include_sum=not turn.clarification, include_cash=cash, transfer_terms=transfer,
        trade_device=trade_device, methods=methods, remaining_item=turn.removed and scope == groups,
    )
    trace = avito_quotes.quote_trace(results, True)
    for index, result in zip((i for i in quote_positions if len(groups[i]) == 1), results):
        row = avito_quotes.quote_trace([result], True)
        if offered := avito_basket.quoted_groups(row, ""):
            groups[index] = offered[0]
    purchase = avito_basket.update_purchase(state.model_copy(update={"pickup": None}), groups, trace)
    selected = [purchase.positions[index] for index in quote_positions]
    booking_ready = (2 <= len(selected) <= 5 and len(results) == len(selected) and all(item.price for item in selected)
                     and all(sum(match.relation == "exact" for match in result.matches) == 1 for result in results))
    if turn.clarification:
        reply += f"\n\n{turn.clarification}"
    elif confirm_delivery_method and cfg.orders_enabled and booking_ready:
        draft = PickupDraft(positions=selected, stage="method")
        purchase = purchase.model_copy(update={"pickup": draft})
        reply += "\n\nКак вам удобнее — забрать в магазине или оформить доставку?"
    subject = {**avito_quotes.quoted_subject(trace), "basket": avito_basket.dump_groups(groups)}
    return Decision("reply", reply, "catalog", search=trace, price_reply=bool(trace), quoted_subject=subject,
                    purchase_state=purchase)


async def _purchase_pickup_reply(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext, pending: str,
                                 state: PurchaseState, item_id: int | None,
                                 order_info: tuple[str, str] | None) -> Decision | None:
    """Continue an explicitly requested pickup for the verified purchase positions."""
    draft = state.pickup
    if not cfg.orders_enabled:
        return None
    history = ctx.spoken_history if ctx.spoken_history is not None else ctx.history
    if draft is None:
        if (order_info or not 2 <= len(state.positions) <= 5 or not all(item.price for item in state.positions)
                or not avito_quotes.asks_for_both(pending) or not booking_consent(pending, history)
                or not re.fullmatch(r"(?:да |ну |так )*(?:забронируй(?:те)?|отложи(?:те)?|"
                                   r"давай(?:те)? (?:забронируем|отложим|оформим)) (?:мне )?(?:оба|обе)(?: товара)?"
                                   r"(?: пожалуйста)?", normalize(pending))):
            return None
        draft = PickupDraft(positions=state.positions, stage="method")
        return Decision("reply", "Как вам удобнее получить оба товара — забрать в магазине или оформить доставку?", "rule",
                        purchase_state=state.model_copy(update={"pickup": draft}))

    cleared = state.model_copy(update={"pickup": None})
    pickup_label = "обоих товаров" if len(draft.positions) == 2 else "выбранных товаров"
    if order_info and order_info[1] in CANCELABLE:
        return Decision("reply", "Заявка уже оформлена.", "rule", purchase_state=cleared)
    if declines_booking(pending) or pauses_purchase(pending) or re.fullmatch(r"(?:нет )?(?:я )?передумал[аи]?", normalize(pending)):
        return Decision("reply", "Хорошо, пока оставим товары без брони.", "rule", purchase_state=cleared)
    if draft.stage == "method":
        if avito_quotes.requests_delivery(pending):
            return Decision("handoff", "Передам сотруднику запрос на доставку выбранных товаров.", "rule",
                            reason="Покупатель выбрал доставку нескольких товаров", purchase_state=cleared)
        if (choice := pickup_method_details(pending)) is None:
            return None
        visit, name, phone = choice
        if avito_quotes.reserve_on_day_of_pickup(visit, cfg.knowledge):
            return Decision("reply", "Бронь оформляем в день покупки. Напишите, пожалуйста, в день визита.", "rule",
                            purchase_state=cleared)
        draft = draft.model_copy(update={"stage": "contacts", "visit": visit})
    else:
        contacts = pickup_contact_turn(pending, history, confirming_price=draft.stage == "price")
        if contacts is None:
            return None
        name, phone = contacts
    waiting = state.model_copy(update={"pickup": draft})
    missing = [label for label, value in (("имя и фамилию", name), ("номер телефона", phone)) if not value]
    if missing:
        return Decision("reply", f"Для брони {pickup_label} напишите, пожалуйста, {' и '.join(missing)}.", "rule",
                        purchase_state=waiting)
    if avito_quotes.booking_needs_trade_quote(pending, ctx.history):
        return Decision("reply", "Итоговую сумму с обменом подтвердим перед оформлением.", "rule", purchase_state=waiting)

    revision = await avito_catalog.active_import(session, cfg.price_list)
    lines = []
    refreshed = []
    for position in draft.positions:
        proof = position.price
        result = await avito_catalog.lookup_variant(session, revision, proof.variant_key, position.options[0])
        if result.status != "exact":
            return Decision("handoff", f"Для брони нужно подтвердить наличие {position.options[0].model}.", "rule",
                            reason="Выбранной комплектации больше нет в актуальном прайсе", purchase_state=cleared)
        refreshed.append(result)
    amounts = [int(result.matches[0].item.price) for result in refreshed]
    if any(amount != position.price.amount for amount, position in zip(amounts, draft.positions, strict=True)):
        positions = [position.model_copy(update={"price": position.price.model_copy(update={"revision": revision, "amount": amount})})
                     for amount, position in zip(amounts, draft.positions, strict=True)]
        next_draft = draft.model_copy(update={"stage": "price", "positions": positions})
        estimate = avito_quotes.format_quote(refreshed)
        return Decision("reply", f"Цена изменилась.\n\n{estimate}\n\nИтого {format_price(sum(amounts))} ₽. Подходит вам эта цена?",
                        "rule", purchase_state=state.model_copy(update={"pickup": next_draft}))
    for result in refreshed:
        request = CatalogContext(avito_catalog.SearchIntent(queries=[], booking_requested=True), [result])
        cards, prices = await bookable_products(session, cfg, item_id, request)
        if len(cards) != 1:
            return Decision("handoff", f"Передам сотруднику заявку, чтобы он проверил карточку {result.query.model} для брони.",
                            "rule", reason="Нет однозначной карточки для выбранной комплектации", purchase_state=cleared)
        card = cards[0]
        lines.append({"product_id": str(card.id), "product_name": card.name, "price": prices[card.id],
                      "price_source": "avito_price_list", "variant_key": result.matches[0].item.key})
    total = sum(item["price"] for item in lines)
    order = {"items": lines, "product_name": " и ".join(item["product_name"] for item in lines), "price": total,
             "method": "pickup", "address": cfg.pickup_address, "name": name, "phone": phone, "email": "",
             "comment": f"Покупатель: {draft.visit}"}
    return Decision("reply", f"Самовывоз для {pickup_label}. Итого {format_price(total)} ₽ без trade-in.\n"
                    f"Наш адрес — {cfg.pickup_address.rstrip('.')}.", "rule", order=order, purchase_state=cleared)


async def _pickup_booking_reply(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext, pending: str,
                                item_id: int | None, order_info: tuple[str, str] | None) -> Decision | None:
    if not cfg.orders_enabled:
        return None
    history = ctx.spoken_history if ctx.spoken_history is not None else ctx.history
    booking = pickup_booking(pending, history)
    if not booking:
        return None
    palette = avito_catalog.import_colors(cfg.price_list)
    groups = avito_basket.selections(ctx, palette)
    if order_info and order_info[1] in CANCELABLE:
        return Decision("reply", "Заявка уже оформлена. Ждём вас в магазине.", "rule")
    visit, name, phone = booking
    if not groups:
        subject, discussed = avito_quotes.conversation_subject(ctx, palette)
        if discussed and subject and subject.model:
            groups = [[subject]]
    if len(groups) != 1 or len(groups[0]) != 1:
        if name and phone and len(groups) <= 1:
            return Decision("handoff", "Спасибо, данные получил. Передам их сотруднику, чтобы он подтвердил комплектацию и оформил бронь.",
                            "rule", reason="В диалоге не определилась одна комплектация для самовывоза")
        return None
    if avito_quotes.reserve_on_day_of_pickup(visit, cfg.knowledge):
        return Decision("reply", "Бронь оформляем в день покупки. Напишите, пожалуйста, в день визита.", "rule")
    if avito_quotes.booking_needs_trade_quote(pending, ctx.history):
        return Decision("reply", "Итоговую сумму с обменом подтвердим перед оформлением.", "rule")
    missing = [label for label, value in (("имя и фамилию", name), ("номер телефона", phone)) if not value]
    if missing:
        return Decision("reply", f"Для брони напишите, пожалуйста, {' и '.join(missing)}.", "rule")

    query = groups[0][0]
    import_id = await avito_catalog.active_import(session, cfg.price_list)
    result = await avito_catalog.search(session, import_id, query, limit=2, allow_other_models=False, palette=palette)
    exact = [match for match in result.matches if match.relation == "exact"]
    if len(exact) != 1:
        return Decision("handoff", f"Контакты получил. Для брони нужно проверить выбранную комплектацию {query.model}.",
                        "rule", reason="Точная комплектация для самовывоза больше не подтверждается прайсом")
    requested = CatalogContext(avito_catalog.SearchIntent(queries=[], booking_requested=True), [result])
    products, prices = await bookable_products(session, cfg, item_id, requested)
    if len(products) != 1:
        return Decision("handoff", "Контакты получил. Передам выбранную комплектацию сотруднику для оформления.",
                        "rule", reason="Нет однозначной карточки для брони выбранной комплектации")
    card = products[0]
    price = prices[card.id]
    if (previous := avito_quotes.recent_retail_prices(ctx.history)) and price not in previous:
        return Decision("reply", f"Сейчас этот вариант стоит {format_price(price)} ₽ без trade-in. Подходит вам эта цена?", "rule")
    order = {"product_id": str(card.id), "product_name": card.name, "price": price,
             "price_source": "avito_price_list", "method": "pickup", "address": cfg.pickup_address,
             "name": name, "phone": phone, "email": "", "comment": f"Покупатель: {visit}"}
    return Decision("reply", f"Самовывоз · {card.name}.\nНаш адрес — {cfg.pickup_address.rstrip('.')}.", "rule", order=order)


async def _accept_alternative_reply(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext,
                                    pending: str) -> Decision | None:
    accepted = avito_basket.accepted_alternative(ctx, pending)
    if not accepted:
        return None
    query, offered_price = accepted
    import_id = await avito_catalog.active_import(session, cfg.price_list)
    result = await avito_catalog.search(session, import_id, query, limit=2, allow_other_models=False,
                                        palette=avito_catalog.import_colors(cfg.price_list))
    exact = [match for match in result.matches if match.relation == "exact"]
    if len(exact) != 1:
        return Decision("reply", "Не могу подтвердить выбранную комплектацию по актуальному прайсу. "
                        "Подобрать другой вариант?", "rule")
    price = int(exact[0].item.price)
    followup = (f"Сейчас этот вариант стоит {format_price(price)} ₽ без trade-in. Подходит вам эта цена?"
                if price != offered_price else "Как вам удобнее получить товар — забрать в магазине или оформить доставку?")
    reply = f"{avito_quotes.format_quote([result])}\n\n{followup}"
    return Decision("reply", reply, "catalog", search=avito_quotes.quote_trace([result], True), price_reply=True)


async def _planned_queries(session: AsyncSession, import_id: int | None, plan: avito_catalog.SearchIntent,
                           ctx: ChatContext, purchase: str, palette: avito_catalog.ImportColors) -> list[avito_catalog.ProductQuery]:
    """Resolve model-selected subjects against purchase words or a real conversation/listing reference."""
    named = await avito_catalog.models_in_text(session, import_id, purchase)
    subject, _ = avito_quotes.conversation_subject(ctx, palette)
    listing = avito_catalog.listing_query(ctx.item_title, palette)
    result = []
    for request in plan.queries:
        references = [q for q in named if avito_catalog.model_identity_matches(request, q)]
        if not references and request.reference in {"listing", "conversation"}:
            candidate = listing if request.reference == "listing" else subject or listing
            if candidate and (not request.model or avito_catalog.model_identity_matches(request, candidate)):
                # A named purchase always takes precedence over implicit context.
                brands = avito_catalog.mentioned_brands(purchase)
                if ((not named or any(avito_catalog.model_identity_matches(candidate, q) for q in named))
                        and (not brands or avito_catalog.brand_key(candidate.brand or "") in brands)):
                    references = [candidate]
        if len(references) != 1:
            return []
        anchor = references[0]
        attrs = {**anchor.attributes, **request.attributes}
        if len(plan.queries) == 1:
            # A model-normalized query can add a hint, but it cannot change a stated size or finish.
            attrs.update(avito_quotes.query_from_words(anchor, purchase, palette).attributes)
        result.append(request.model_copy(update={"model": anchor.model, "brand": anchor.brand,
                                                  "category": anchor.category, "model_id": anchor.model_id,
                                                  "attributes": attrs}))
    return result


_RULE_FILLERS = frozenset(
    "а и ну добрый день здравствуйте привет пожалуйста подскажите скажите можно ли у вас какая какой какие как где сколько"
    .split()
)


def _rule_answers_turn(keyword: str, buyer_turn: str, plan: avito_catalog.SearchIntent | None) -> bool:
    """A matched word can authorize a verbatim reply only if the entire turn is covered."""
    if not rule_covers(buyer_turn) or buyer_turn.count("?") > 1:
        return False
    if plan and (sum(t != "social" for t in set(plan.topics)) > 1 or len(plan.goals) > 1):
        return False
    phrase = normalize(keyword).split()
    if not phrase:
        return False
    pattern = " ".join(re.escape(word.removesuffix("*")) + (r"\w*" if word.endswith("*") else "") for word in phrase)
    words = normalize(buyer_turn)
    rest = re.sub(rf"(?<!\w){pattern}(?!\w)", " ", words, count=1)
    return rest != words and set(rest.split()) <= _RULE_FILLERS


async def quote_product(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext,
                        pending: str, masker: PiiMasker, planned: avito_catalog.SearchIntent | None = None) -> CatalogContext:
    """Единый путь от исходной реплики к предложениям текущего прайса Авито."""
    palette = avito_catalog.import_colors(cfg.price_list)
    quote = (avito_basket.offer_reference(ctx, pending, palette)
             or avito_quotes.price_request(ctx, pending, palette))
    compare_colors = False
    if _COMPARE_COLOR_PRICE.search(pending) and not avito_quotes.mentions_product(pending):
        subject, discussed = avito_quotes.conversation_subject(ctx, palette)
        if discussed and subject and subject.model and subject.attributes.get("storage_gb"):
            query = subject.model_copy(update={"attributes": {
                key: value for key, value in subject.attributes.items() if key != "color"
            }, "excluded_colors": []})
            quote = avito_quotes.QuoteRequest([query], contextual_product=True)
            compare_colors = True
    if chosen := avito_basket.repeated_choice(ctx, pending, palette):
        quote = avito_quotes.QuoteRequest([chosen], contextual_product=True)
    ready = llm_settings(cfg).ready
    intent = planned or avito_catalog.SearchIntent(queries=[])
    purchase = avito_quotes.retail_part(pending)
    if avito_basket.descriptive_reference(purchase) and (groups := avito_basket.selections(ctx, palette)):
        if ready and planned is None:
            try:
                intent = await extract_search_intent(cfg, ctx, purchase, masker)
            except (ValueError, llm_client.LlmError) as exc:
                logger.info("avito_offer_reference_unresolved", error_type=type(exc).__name__)
        if len(intent.offer_refs) == 1 and len(intent.queries) == 1:
            quote = avito_quotes.QuoteRequest(intent.queries, contextual_product=True)
        else:
            names = list(dict.fromkeys(q.model for g in groups for q in g if q.model))
            prompt = "Вам посчитать " + " или ".join(names[:4]) + "?"
            return CatalogContext(avito_catalog.SearchIntent(queries=[]), [], quote=avito_quotes.QuoteRequest([], clarification=prompt))
    if quote and quote.catalog_words:
        purchase = quote.catalog_words
    clauses = avito_quotes.purchase_clauses(purchase)
    if quote is None:
        subject = ctx.quoted_subject or {}
        previous_models = [q.get("model") or "" for q in (subject.get("options") or [subject])]
        family = {avito_catalog.console_family_request(model, purchase) for model in previous_models}
        if len(family) == 1 and None not in family:
            purchase = family.pop()
            quote = avito_quotes.QuoteRequest([])
    product_options = quote is None and avito_quotes.asks_for_product_options(purchase)
    explicit_product = avito_quotes.mentions_product(purchase)
    anchored_listing = bool(quote and quote.contextual_product)
    title = avito_quotes.asked_title(purchase) if not clauses and not anchored_listing else ""
    new_item = avito_quotes.names_another_item(title, palette) or avito_quotes.has_model_identifier(purchase)
    clarification_reply = not clauses and not (quote and quote.queries) and avito_quotes.answers_product_question(ctx, purchase)
    if not ready and quote is None and not (product_options or clauses or clarification_reply):
        return CatalogContext(intent, [])
    if quote and quote.clarification and not (clarification_reply or planned and planned.price_requested and planned.queries):
        return CatalogContext(intent, [], quote=quote)
    import_id = await avito_catalog.active_import(session, cfg.price_list)
    semantic = []
    if planned and planned.queries and (planned.price_requested or planned.catalog_only):
        semantic = await _planned_queries(session, import_id, planned, ctx, purchase, palette)
    if clarification_reply:
        resolved = await avito_catalog.models_in_text(session, import_id, purchase)
        if len(resolved) == 1:
            query = avito_quotes.query_from_words(resolved[0], purchase, palette)
            quote = avito_quotes.QuoteRequest([query], variant_choice=True, contextual_product=True)
            anchored_listing = True
    if quote and quote.clarification:
        if not semantic:
            return CatalogContext(intent, [], quote=quote)
        quote = avito_quotes.QuoteRequest(semantic, contextual_product=True)
        anchored_listing = True
    grounded = []
    variant = await avito_catalog.exact_variant_title(session, import_id, title) if title else None
    if variant:
        # A complete price-list row wins over both the listing and inferred attributes.
        quote = quote or avito_quotes.QuoteRequest([])
        quote.queries = grounded = [variant]
        quote.has_separate_product = False
    if clauses:
        queries = []
        missing = 0
        listing = avito_catalog.listing_query(ctx.item_title, palette)
        for clause in clauses:
            part = avito_quotes.price_request(ctx, clause, palette, product_options=True)
            explicit_listing = avito_quotes.refers_to_listing(clause)
            if explicit_listing or (listing and avito_quotes.points_at_product(clause) and (
                not avito_quotes.mentions_product(clause) or avito_quotes.refers_to_listing_family(clause, listing)
            )):
                matches = part.queries if part and part.queries else []
                if listing and not explicit_listing:
                    extra = avito_quotes.query_from_words(listing, clause, palette)
                    matches = [listing.model_copy(update={"attributes": {**listing.attributes, **extra.attributes}})]
            else:
                named = await avito_catalog.models_in_text(session, import_id, clause)
                matches = [avito_quotes.query_from_words(query, clause, palette) for query in named]
                if not matches and part:
                    matches = [query for query in part.queries if query.reference == "explicit" or part.contextual_product
                               or (listing and avito_quotes.refers_to_listing_family(clause, listing))]
            if not matches:
                missing += 1
            queries.extend(query for query in matches if query not in queries)
        if queries:
            # Each requested product gets a slot before a family can fill the six-result budget.
            queries = sorted(queries, key=lambda query: query.category == "console")
            quote = avito_quotes.QuoteRequest(queries[:6])
            if missing:
                quote.followup = "Подскажите, пожалуйста, точную модель товара, который хотите добавить."
        else:
            quote = avito_quotes.QuoteRequest([], clarification="Подскажите, пожалуйста, какие модели хотите купить?")
    if not (grounded or clauses or anchored_listing) and (product_options or (quote and avito_quotes.can_resolve_from_words(purchase) and (
        not quote.queries or quote.queries[0].reference != "explicit"
    ) and (explicit_product or new_item or re.search(r"[a-zA-Z0-9]", purchase)))):
        grounded = await avito_catalog.models_in_text(session, import_id, purchase)
        # A partially repeated model can refer to the exact configuration already under discussion.
        # Only inherit details from a model independently found in the buyer's own words.
        subject, discussed = avito_quotes.conversation_subject(ctx, palette)
        if not discussed:
            subject = avito_catalog.listing_query(ctx.item_title, palette)
        if subject and grounded and subject.category in {"tablet", "computer"}:
            key = avito_catalog.model_key(subject.model or "", avito_catalog.brand_key(subject.brand or ""))
            candidates = [q for q in grounded if q.category == subject.category and
                          avito_catalog.model_key(q.model or "", avito_catalog.brand_key(q.brand or "")) == key]
            if len(candidates) == 1:
                explicit = avito_quotes.query_from_words(candidates[0], purchase, palette)
                carried = dict(subject.attributes)
                if re.search(r"\b(?:каки[ех]\s+цвета?|люб(?:ой|ого)\s+цвет|цвет\s+неважен)\b", purchase, re.I):
                    carried.pop("color", None)
                grounded = [explicit.model_copy(update={"attributes": {**carried, **explicit.attributes}})]
        usable_grounding = len(grounded) == 1 or bool(grounded and all(q.category == "console" for q in grounded))
        if product_options and usable_grounding:
            quote = avito_quotes.price_request(ctx, pending, palette, product_options=True)
        if quote and usable_grounding:
            quote.queries = [query if query.attributes else avito_quotes.query_from_words(query, purchase, palette)
                             for query in grounded]
        elif quote and grounded:
            if all(avito_catalog.model_key(q.model or "").startswith("ipad ") for q in grounded):
                models = [q.model for q in grounded if q.model]
                screens = sorted({size for model in models for size in re.findall(r"\b1[0-6]\b", model)})
                if len(screens) > 1:
                    quote.clarification = f"Какой размер экрана вам нужен — {' или '.join(screens)} дюймов?"
                else:
                    choices = " или ".join(dict.fromkeys(models)) if len(models) <= 3 else None
                    quote.clarification = (f"Какой iPad вы ищете — {choices}?" if choices
                                           else "Какая у вас версия iPad — Wi-Fi или с мобильной связью?")
                return CatalogContext(intent, [], quote=quote)
            quote.queries = []
    if new_item and (quote or product_options) and not (variant or clauses or anchored_listing or quote and quote.catalog_words):
        quote = quote or avito_quotes.QuoteRequest([])
        target = avito_catalog.listing_query(title, palette)
        usable = [q for q in quote.queries if q.reference == "explicit" and not avito_catalog.contradicts_named_model(target, q)]
        if not usable and semantic and not any(avito_catalog.contradicts_named_model(target, q) for q in semantic):
            usable = semantic
        if not usable:
            quote.queries = []
            if target and target.brand and target.model and len(target.model) <= 100:
                quote.clarification = f"Цену на {target.model} по актуальному прайсу не могу подтвердить."
            else:
                quote.clarification = "Уточните, пожалуйста, точное название модели. Я проверю цену по прайсу."
            return CatalogContext(intent, [], quote=quote)
        quote.queries = usable
        explicit_product = True
    if not ready and quote is None and not (product_options and explicit_product):
        return CatalogContext(intent, [])
    search_parse_failed = False
    if planned is None and ready and not (quote and quote.queries and not quote.supplement):
        try:
            intent = await extract_search_intent(cfg, ctx, pending, masker)
        except ValueError as exc:
            search_parse_failed = True
            logger.warning("avito_bot_search_intent_invalid", error_type=type(exc).__name__)
        except llm_client.LlmError as exc:
            if quote is None:
                raise
            logger.warning("avito_bot_quote_intent_fallback", error_type=type(exc).__name__)
    if quote is None and intent.offer_refs and intent.queries:
        quote = avito_quotes.QuoteRequest(intent.queries, contextual_product=True)
        anchored_listing = True
    if intent.clarification and not intent.queries and not (quote and (quote.queries or quote.clarification)):
        return CatalogContext(intent, [])
    if quote is None and (intent.price_requested or (product_options and explicit_product)):
        quote = avito_quotes.QuoteRequest([], supplement=intent.price_requested and (
            not intent.catalog_only or bool(avito_quotes.supplemental_question(pending))))
    if semantic and not variant and (not quote or not quote.queries or len(semantic) > len(quote.queries)):
        quote = quote or avito_quotes.QuoteRequest([])
        quote.queries = semantic
        quote.clarification = None
        quote.followup = None
        anchored_listing = True
    if planned and quote and not quote.payment and planned.payment in {"card", "transfer"}:
        quote.payment = planned.payment
    if planned and quote and not quote.queries and planned.queries and not semantic and not planned.offer_refs:
        # An SKU can be real and still belong to a different buyer request.
        quote.clarification = planned.clarification or "Как называется модель, для которой посмотреть цену?"
        return CatalogContext(intent, [], quote=quote)
    queries = quote.queries if quote and quote.queries else intent.queries
    if explicit_product and not (clauses or anchored_listing) and avito_quotes.can_resolve_from_words(purchase):
        brands = avito_catalog.mentioned_brands(purchase)
        queries = [query for query in queries if query.reference == "explicit"]
        if len(brands) == 1:
            matching_queries = []
            for query in queries:
                query_brands = ({avito_catalog.brand_key(query.brand)} if query.brand
                                else avito_catalog.mentioned_brands(query.model or ""))
                if not query_brands or query_brands & brands:
                    matching_queries.append(query)
            queries = matching_queries
        if not queries and (quote or product_options):
            quote = quote or avito_quotes.QuoteRequest([])
            quote.clarification = "Подскажите, пожалуйста, какую именно модель вы рассматриваете?"
    if quote and quote.has_separate_product and not grounded:
        # Телефон после «чехол для …» и модель в запросе ремонта не являются предметом цены.
        if re.search(r"\b(?:ремонт\w*|замен\w*\s+экран\w*)\b", purchase, re.IGNORECASE):
            queries = []
        elif re.search(r"\b(?:чехол\w*|стекл\w*|кабел\w*|адаптер\w*|зарядк\w*)\b", purchase, re.IGNORECASE):
            queries = [query for query in queries if query.reference == "explicit"
                       and query.category and avito_catalog.category_key(query.category) == "accessory"]
    if quote and not quote.queries and len(queries) == 1 and avito_quotes.can_resolve_from_words(purchase):
        shades = palette.mentions(purchase)
        if len(shades) == 1 and "color" in queries[0].attributes:
            queries = [queries[0].model_copy(update={"attributes": {**queries[0].attributes, "color": shades[0]}})]
    if (quote and queries and not clauses and avito_quotes.wants_previous_colour(purchase)
            and not palette.mentions(purchase)):
        reference, discussed = avito_quotes.conversation_subject(ctx, palette)
        if not discussed:
            reference = avito_catalog.listing_query(ctx.item_title, palette)
        colour = reference.attributes.get("color") if reference else None
        if not colour:
            target = queries[0].model if len(queries) == 1 else None
            quote.clarification = f"Какой цвет {target} вам посмотреть?" if target else "Какой цвет вам посмотреть?"
            return CatalogContext(intent, [], quote=quote)
        queries = [q.model_copy(update={"attributes": {**q.attributes, "color": colour}}) for q in queries]
    results = []
    cash_limit = avito_quotes.cash_budget(purchase)
    cheapest = quote and not clauses and (compare_colors or avito_quotes.wants_cheapest(pending))
    for query in queries:
        if cash_limit is not None:
            query = query.model_copy(update={"max_cash_price": cash_limit})
        if not query.model and query.reference in ("listing", "conversation"):
            subject, discussed = avito_quotes.conversation_subject(ctx, palette)
            reference = subject if query.reference == "conversation" or discussed else avito_catalog.listing_query(ctx.item_title, palette)
            if reference and (not query.brand or
                    avito_catalog.brand_key(query.brand) == avito_catalog.brand_key(reference.brand or "")):
                query = query.model_copy(update={
                    "brand": query.brand or reference.brand,
                    "category": query.category or reference.category,
                    "model": reference.model,
                    "model_id": reference.model_id,
                    "attributes": {**reference.attributes, **query.attributes},
                    "required": list(dict.fromkeys((*reference.required, *query.required))),
                })
        if quote:
            result = await avito_catalog.search(
                session, import_id, query, spread_storage=not cheapest, allow_other_models=False, palette=palette,
            )
        else:
            result = await avito_catalog.search(session, import_id, query, palette=palette)
        results.append(result)
    if cheapest and results and all(r.status == "exact" for r in results):
        result, match = min(((r, m) for r in results for m in r.matches if m.relation == "exact"),
                            key=lambda pair: pair[1].item.price)
        result.matches = [match]
        results = [result]
    if quote:
        await avito_catalog.confirm_storefront_variants(session, results, palette)
    listing = await avito_catalog.listing_items(session, import_id, ctx.item_title, palette) if not results and quote is None else []
    return CatalogContext(intent, results, listing, quote, search_parse_failed)


def _masked_history_for_turn(ctx: ChatContext, pending: str, masker: PiiMasker) -> list[tuple[str, str]]:
    """Workers include pending messages in history. Direct callers can supply just the previous turns."""
    history = ctx.history
    start = len(history)
    while start and history[start - 1][0] == "client":
        start -= 1
    tail = "\n".join(text for _, text in history[start:])
    if pending and not (tail == pending or tail.endswith("\n" + pending)):
        history = [*history, ("client", pending)]
    return [(author, masker.mask(value)) for author, value in booking_history(history)]


def _dialogue_store_facts(cfg: AvitoBotConfig) -> list[str]:
    # Offer prices, trade-in values and payment rates have dedicated, current sources.
    facts = [cfg.pickup_address.strip(), "Кредит и рассрочка недоступны."]
    for line in re.split(r"\n|(?<=[.!?])\s+", cfg.knowledge):
        line = line.strip()
        if not line or len(line) > 400 or not any(c.isalpha() for c in line):
            continue
        if (re.search(r"₽|%|\b(?:руб\w*|тысяч\w*|миллион\w*|кредит\w*|рассроч\w*|в наличии|в продаже)\b", line, re.I)
                or avito_quotes._buyer_amounts(line)):
            continue
        facts.append(line)
    return list(dict.fromkeys(filter(None, facts)))


async def extract_search_intent(cfg: AvitoBotConfig, ctx: ChatContext, pending: str,
                                masker: PiiMasker, *, plan_dialogue: bool = False) -> avito_catalog.SearchIntent:
    system = (
        "Извлеки поисковые запросы на покупку техники из последних реплик покупателя. "
        "Не отвечай покупателю. price_requested=true, если просят цену, её подтверждение или уточнение. "
        "«Почём?», «а на 512?», «а белый?» после разговора о цене требуют поиск. "
        "«Мне нужен чёрный» после списка цветов — выбор варианта обсуждаемой модели, а не просьба оформить бронь. "
        "Сначала товар из новой реплики, затем последний обсуждаемый товар, затем объявление. "
        "«Белый на терабайт сколько?» — укажи цвет «белый» и storage_gb=1024, модель возьми из разговора "
        "или объявления. При смене товара не переноси характеристики предыдущей модели. "
        "«Я сейчас приеду» — сама по себе не просьба назвать цену. Для вопроса без поиска верни queries=[]. "
        "Не включай сдаваемый в trade-in товар, если о покупке именно его не спросили. "
        "catalog_only=true, если весь вопрос покупателя сводится к цене, наличию или выбору варианта "
        "и полностью закрывается предложением из прайса. При любом отдельном вопросе о магазине, "
        "свойствах товара, обмене, доставке, гарантии или оформлении укажи false. "
        "needs_explanation=true, если кроме результата поиска нужно объяснить расхождение, учесть "
        "личную причину выбора, ответить на сомнение или поправку. Определи это по смыслу всей переписки. "
        "Не выдумывай незаданные параметры. На каждый запрошенный вариант — отдельный запрос. "
        "Производитель латиницей, category коротким ключом: smartphone, tablet, computer, headphones, watch, "
        "vacuum, console, camera, accessory или подходящий тип для иной техники. "
        "Модель пиши как в запросе, убери из неё объём, цвет, SIM. В color сохраняй название цвета покупателя на исходном языке. "
        "Для смартфона используй ram_gb, storage_gb (целые числа), color, sim, region. "
        "SIM: two_physical, one_physical, physical_esim, esim_only, has_physical. "
        "Для другой техники используй её свойства, не добавляй поля телефона. "
        "booking_requested=true при явном согласии купить, просьбе о брони или продолжении оформления. "
        "В required перечисли ключи условий «только», «обязательно», «без этого не подойдёт». "
        "Если важный параметр неоднозначен, поставь один короткий вопрос в clarification. "
        'Строго JSON: {"queries":[{"brand":"Samsung","category":"smartphone","model":"Galaxy S26 Ultra",'
        '"attributes":{"ram_gb":16,"storage_gb":256,"sim":"two_physical"},"required":["sim"],'
        '"reference":"explicit"}],"clarification":null,"booking_requested":false,"price_requested":true,'
        '"catalog_only":true,"needs_explanation":false}. '
        "reference: explicit, conversation или listing."
    )
    visible = ctx.spoken_history if ctx.spoken_history is not None else ctx.history
    history = _masked_history_for_turn(ChatContext(history=visible), pending, masker)
    palette = avito_catalog.import_colors(cfg.price_list)
    purchase = avito_basket.purchase_state(ctx, palette)
    offer_data = []
    offers = []
    for position, item in enumerate(purchase.positions, 1):
        for query in item.options:
            offers.append(query)
            offer_data.append({"ref": len(offers), "position": position, "model": masker.mask(query.model or ""),
                               "category": query.category, "attributes": query.attributes,
                               "focused": purchase.focus == position - 1, "verified_variant": item.price is not None})
    listing = masker.mask(ctx.item_title or "")
    if plan_dialogue:
        first_pending = len(history)
        while first_pending and history[first_pending - 1][0] == "client":
            first_pending -= 1
        messages = avito_turn_plan.messages(
            history=history[:first_pending][-HISTORY_LIMIT:],
            buyer_turn="\n".join(line for _, line in history[first_pending:]),
            listing=listing, offers=offer_data,
            store_facts={i: masker.mask(fact) for i, fact in enumerate(_dialogue_store_facts(cfg), 1)},
        )
    else:
        meta = f"Объявление: {listing or 'неизвестно'}."
        if offers:
            meta += ("\nРанее обсуждавшиеся варианты покупки с номерами. Для явной ссылки или опечатки "
                     "верни offer_refs с номерами подходящих вариантов и price_requested=true; "
                     "для нового товара или вопроса об условиях оставь offer_refs пустым.\n"
                     + json.dumps(offer_data, ensure_ascii=False))
        messages = build_messages(system + "\n" + meta, ChatContext(None, None, None, history), HISTORY_LIMIT)
    raw = await llm_call(cfg, messages)
    raw = raw.strip()
    if fenced := re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.+?)\r?\n```", raw, re.I | re.S):
        raw = fenced[1]
    intent = avito_catalog.SearchIntent.model_validate_json(raw)
    if intent.topics:
        topics = set(intent.topics)
        intent.off_topic = intent.off_topic and topics <= {"other"}
        intent.catalog_only = intent.catalog_only and topics <= {"catalog", "social"}
        if "catalog" in topics and (intent.queries or intent.offer_refs):
            intent.price_requested = True
    intent.queries = [query.model_copy(update={"model_id": None}) for query in intent.queries]
    refs = list(dict.fromkeys(intent.offer_refs))
    if (refs and not intent.queries and not intent.clarification and intent.price_requested
            and all(1 <= i <= len(offers) for i in refs)):
        brands = avito_catalog.mentioned_brands(pending)
        selected = [offers[i - 1] for i in refs]
        if not brands or brands == {avito_catalog.brand_key(q.brand or "") for q in selected}:
            intent.queries = [avito_basket.adjust_query(q, pending, palette).model_copy(
                update={"reference": "conversation", "model_id": None}) for q in selected]
            return intent
    intent.offer_refs = []
    return intent


def checked_reply_prices(cfg: AvitoBotConfig, reply: str, item_title: str | None,
                         question: str | None = None, *, items: list[CatalogItem],
                         authored_terms: str = "") -> tuple[str, list[int], bool]:
    return audit_reply_prices(
        reply, items, catalog_vocab(items), SearchIndex(items), trade_in_amounts(cfg.trade_in_prices),
        anchor=item_title, question=question, fee_policy="\n".join((cfg.knowledge, authored_terms)),
    )


def _order_payload(cfg: AvitoBotConfig, raw: dict[str, Any], products: list[Product],
                   masker: PiiMasker, prices: dict[UUID, int], buyer_messages: list[str],
                   ) -> tuple[dict | None, str | None, list[str]]:
    """Проверяет бронь от модели. Возвращает (payload, причина отказа, каких контактов не хватает)."""
    name = " ".join(masker.unmask(str(raw.get("name") or "")).split())[:120]
    phone = normalize_phone(masker.unmask(str(raw.get("phone") or "")))
    email = masker.unmask(str(raw.get("email") or "")).strip()[:255]
    verified_name = valid_full_name(name) and any(f" {normalize(name)} " in f" {normalize(message)} "
                                                 for message in buyer_messages)
    verified_phone = phone is not None and phone in {normalize_phone(value) for value in customer_phones(buyer_messages)}
    missing = [label for label, ok in (("ФИО", verified_name), ("номер телефона", verified_phone)) if not ok]
    if missing:
        return None, None, missing
    payload, problem = _order_item(cfg, raw, products, masker, prices)
    if payload is not None:
        if payload["method"] == "delivery" and not any(
            normalize(payload["address"]) in normalize(message) for message in buyer_messages
        ):
            return None, None, ["адрес доставки"]
        verified_email = valid_email(email) and any(email.casefold() in message.casefold() for message in buyer_messages)
        payload.update(name=name, phone=phone, email=email if verified_email else "")
    return payload, problem, []


def _order_item(cfg: AvitoBotConfig, raw: dict[str, Any], products: list[Product], masker: PiiMasker, prices: dict[UUID, int]) -> tuple[dict | None, str | None]:
    try:
        idx = int(raw.get("item")) - 1
    except (TypeError, ValueError):
        return None, "Модель пыталась оформить бронь, но не указала товар"
    if not 0 <= idx < len(products):
        return None, "Модель пыталась оформить бронь на товар не из списка"
    p = products[idx]
    method = "delivery" if str(raw.get("method")).lower() == "delivery" else "pickup"
    address = masker.unmask(str(raw.get("address") or "").strip())[:300]
    if method == "delivery" and len(address) < 5:
        return None, "Бронь с доставкой без адреса"
    price = prices.get(p.id)
    if price is None:
        return None, f"Бронь не оформлена: не найдена точная цена для «{p.name}» в прайсе"
    return {
        "product_id": str(p.id),
        "product_name": p.name,
        "price": price,
        "price_source": "avito_price_list",
        "method": method,
        "address": address or cfg.pickup_address,
        "comment": masker.unmask(str(raw.get("comment") or "").strip())[:300],
    }, None


async def decide(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext, pending_text: str,
                 rule_hits: dict[str, Any], now: datetime | None = None, item_id: int | None = None,
                 order_info: tuple[str, str] | None = None, greet: bool | None = None,
                 requested: CatalogContext | None = None, *, planned: avito_catalog.SearchIntent | None = None) -> Decision:
    inquiry = avito_listing_price.inquiry(pending_text, first_turn=is_first_reply(ctx))
    if inquiry is None:
        return await _decide(session, cfg, ctx, pending_text, rule_hits, now, item_id, order_info, greet, requested,
                             planned=planned)
    applies = avito_listing_price.price_policy(cfg.knowledge, ctx.item_title, item_id in cfg.trade_in_listing_ids)
    explanation = avito_listing_price.explain(inquiry, applies, ctx.item_price)
    decision = Decision("reply", source="rule")
    if inquiry.remainder:
        decision = await _decide(session, cfg, ctx, inquiry.remainder, rule_hits, now, item_id, order_info, greet,
                                 requested, original_pending=pending_text, planned=planned)
        if decision.action == "silent":
            decision = Decision("reply", source="rule")
    if inquiry.amount is None or decision.price_reply:
        decision.text = "\n\n".join(filter(None, (explanation, decision.text)))
        return decision
    # Compare with the cash price of this listing. Keep a selected finish if the model still matches.
    palette = avito_catalog.import_colors(cfg.price_list)
    listing = avito_catalog.listing_query(ctx.item_title or "", palette)
    chosen, discussed = avito_quotes.conversation_subject(ctx, palette)
    same_model = bool(discussed and chosen and listing and normalize(chosen.model or "") == normalize(listing.model or ""))
    question = "Сколько стоит наличными?" if same_model else "Сколько стоит товар из объявления наличными?"
    if requested is None:
        try:
            requested = await quote_product(session, cfg, ctx, question, PiiMasker(ctx.client_name))
        except llm_client.LlmError:
            logger.warning("avito_listing_price_lookup_failed")
    results = requested.results if requested else []
    retail = avito_quotes.format_quote(results) if results else "Розничную цену за эту комплектацию пока не могу подтвердить."
    decision.text = "\n\n".join(filter(None, (explanation, retail, decision.text)))
    if results:
        decision.source = "catalog"
        decision.search = avito_quotes.quote_trace(results, True)
        decision.price_reply = True
    return decision


async def _decide(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext, pending_text: str,
                  rule_hits: dict[str, Any], now: datetime | None = None, item_id: int | None = None,
                  order_info: tuple[str, str] | None = None, greet: bool | None = None,
                  requested: CatalogContext | None = None, *, original_pending: str | None = None,
                  planned: avito_catalog.SearchIntent | None = None) -> Decision:
    """order_info — (номер, статус) заявки этого диалога: модель знает о ней и может её отменить."""
    now = now or _now()
    if order_info and wants_cancel(pending_text):
        return cancellation_decision(order_info)
    status = order_info[1] if order_info else None
    if booking_answer := booking_question_reply(pending_text, status, status in CANCELABLE):
        return Decision("reply", booking_answer, "rule")
    if booking_answer := booking_details_reply(pending_text, ctx.history):
        return Decision("reply", booking_answer, "rule")
    if (not order_info and not _OTHER_FUTURE_QUESTIONS.search(pending_text)
            and re.search(r"\b(?:будет\s+(?:меня\s+)?ждать|сохранится\s+наличие|будет\s+в\s+наличии)\b",
                                     pending_text, re.I)
            and (date := re.search(r"\b(завтра|послезавтра|к\s+выходным)\b", pending_text, re.I))):
        day = normalize(date[1])
        deadline = day if day.startswith("к ") else f"на {day}"
        return Decision("reply", f"Наличие {deadline} пока не могу подтвердить. Напишите перед поездкой, пожалуйста — проверим.",
                        "rule")
    if prize_reply := unverified_prize_reply(pending_text, ctx.history):
        return Decision("reply", prize_reply, "rule")
    if asks_for_staff(pending_text):
        return Decision("handoff", cfg.handoff_message.strip() or "Хорошо, передам диалог менеджеру.", "rule",
                        reason="Покупатель попросил менеджера")
    if re.fullmatch(r"(?:нет |спасибо )?(?:менеджера (?:пока )?не (?:надо|нужно)|без менеджера)(?: спасибо)?",
                    normalize(pending_text)):
        return Decision("reply", "Хорошо, продолжим здесь.", "rule")
    if social := social_reply(pending_text):
        return Decision("reply", social, "rule")
    if pauses_purchase(pending_text):
        return Decision("reply", "Конечно, без спешки. Спасибо, что написали! Если понадобится помощь, я на связи.", "rule")
    if is_acknowledgement(pending_text) and not is_first_reply(ctx):
        return Decision("silent", reason="Покупатель подтвердил, что прочитал ответ")
    if is_closing_message(pending_text.splitlines()[-1] if pending_text else "") and len(pending_text.splitlines()) == 1:
        if bot_farewelled(ctx):
            return Decision("silent", reason="Покупатель ответил на прощание — молчим")
        return Decision("reply", f"Спасибо, что написали. Желаю {farewell_wish(now)}!", "rule")
    past = ctx.history
    tail = len(past)
    while tail and past[tail - 1][0] == "client":
        tail -= 1
    if tail < len(past) and "\n".join(text for _, text in past[tail:]) == pending_text:
        past = past[:tail]
    if address_reply := incomplete_delivery_address_reply(pending_text, past):
        return Decision("reply", address_reply, "rule")
    if _VISIT.fullmatch(normalize(pending_text)):
        return Decision("reply", "Хорошо, будем ждать.", "rule")
    visit_text, search_text = store_visit_reply(cfg, pending_text)
    services = shop_answers(search_text, cfg.knowledge, past)
    search_text = avito_quotes.chosen_color_after_correction(services.remaining, avito_catalog.import_colors(cfg.price_list))
    service_text = "\n\n".join(filter(None, (visit_text, " ".join(services.facts))))
    subject_name = (ctx.quoted_subject or {}).get("model") or ctx.item_title

    def clarify(*, answered: bool = False) -> str:
        question = clarification_for(search_text, subject_name)
        if question:
            return question
        if answered or service_text:
            return ""
        groups = avito_basket.selections(ctx, avito_catalog.import_colors(cfg.price_list))
        names = list(dict.fromkeys(q.model for g in groups for q in g if q.model))
        return _subject_question(names)

    if not search_text and (service_text or services.question):
        return Decision("reply", "\n\n".join(filter(None, (service_text, services.question))), "rule")
    if _DECLINED_DISCOUNT.search(search_text):
        search_text = _DECLINED_DISCOUNT.sub(" ", search_text).strip(" .,!?—-") or "Какая розничная цена?"
    if question := avito_exchange_context.direction_question(search_text):
        return Decision("reply", "\n\n".join(filter(None, (service_text, question))), "rule")
    past, topic_text = avito_exchange_context.resolve(past, search_text)
    search_text = topic_text
    retail, trade = avito_quotes.separate_trade_in(topic_text, past)
    if trade:
        search_text = retail
    finance = avito_quotes.financing_reply(search_text)
    if not finance and avito_quotes.monthly_payment_followup(search_text, past):
        return Decision("reply", "\n\n".join(filter(None, (
            "Кредит и рассрочка недоступны, поэтому ежемесячного платежа нет.", service_text, services.question,
        ))), "rule")
    transfer = avito_quotes.transfer_reply(search_text, cfg.knowledge)
    if not transfer and planned and planned.payment == "transfer":
        transfer = avito_quotes.transfer_reply("переводом", cfg.knowledge)
    transfer_details = avito_quotes.asks_transfer_details(search_text)
    card_terms = f"При оплате картой — плюс {cfg.card_markup_percent:g}% к розничной цене."
    basket_total = avito_basket.wants_total(pending_text) or bool(planned and planned.basket_total)
    prior_offer = basket_total and avito_quotes.booking_needs_trade_quote(topic_text, past)
    exchange = avito_basket.wants_exchange(topic_text, include_prior_offer=prior_offer) or bool(planned and planned.apply_trade_in)
    trade_assessment = avito_quotes.assess_trade_in(past, topic_text, cfg.trade_in_prices, recall_offer=exchange)
    trade_device = trade_assessment.phone
    trade_rejection = trade_assessment.rejection
    trade_callback = bool(trade_device and not trade and avito_quotes.contextual_trade_in(topic_text)
                          and not avito_quotes.mentions_product(retail) and not avito_quotes.refers_to_listing(retail))
    trade_needs_inspection = trade_assessment.needs_inspection

    def trade_terms() -> str:
        if trade_rejection:
            return trade_rejection
        if trade_device:
            details = "состояние устройства" if "storage_gb" in trade_device.attributes else "объём памяти и состояние устройства"
            size = trade_device.attributes.get("storage_gb")
            device = f"{trade_device.model} на {size} ГБ" if size else trade_device.model
            limit = trade_assessment.limit_rub
            if avito_quotes.asks_trade_price_effect(topic_text):
                return (f"Розничная цена покупки останется прежней. Состояние {device} влияет на оценку "
                        "по трейд-ину и сумму доплаты. Точную оценку подтвердим после осмотра.")
            if trade_needs_inspection:
                return f"Оценку {device} по трейд-ину нужно согласовать с менеджером."
            if avito_quotes.asks_fixed_trade_value(topic_text):
                maximum = f" Предварительный максимум для {device} — {format_price(limit)} ₽." if limit else ""
                return f"Заранее гарантировать сумму нельзя.{maximum} Точную оценку подтвердим после осмотра."
            if avito_quotes.asks_trade_difference(topic_text):
                return (f"Доплата — это цена покупки за вычетом оценки {device}. "
                        "Точную сумму сможем назвать после осмотра.")
            condition_known = trade_assessment.condition_known
            if condition_known and not size:
                return f"Состояние {device} учёл. Уточните, пожалуйста, сколько памяти в вашем {device}?"
            if limit and (avito_quotes.asks_trade_in_estimate(topic_text) or condition_known):
                intro = f"Предварительная оценка {device} по трейд-ину — до {format_price(limit)} ₽."
            elif limit:
                intro = f"{device} подходит по модели для трейд-ина."
            else:
                intro = f"Можем проверить условия трейд-ина для {device}."
            if condition_known:
                return f"{intro} Точную сумму подтвердим после осмотра."
            return f"{intro} Для оценки напишите, пожалуйста, {details}."
        if avito_quotes.asked_for_trade_in_details(ctx.history):
            return "Да, можно сдать устройство в trade-in. Сумма доплаты зависит от оценки."
        return "По trade-in напишите модель, объём памяти и состояние устройства, которое хотите сдать. Уточним оценку."

    wants_trade_in = avito_quotes.asks_trade_in(topic_text) or bool(trade and trade_device) or trade_callback
    asks_card = avito_quotes.asks_card(search_text) or bool(planned and planned.payment == "card")
    asks_card_fee = avito_quotes.mentions_card_fee(search_text)
    balance_requested = exchange and trade_device is not None and (avito_basket.asks_balance_due(topic_text)
                                                                   or bool(planned and planned.apply_trade_in))
    total_requested = basket_total or balance_requested
    palette = avito_catalog.import_colors(cfg.price_list)
    active = avito_basket.selections(ctx, palette)
    if active and not transfer_details and len(avito_basket.basket_segments(retail)) > 1:
        revision = await avito_catalog.active_import(session, cfg.price_list)
        state = avito_basket.purchase_state(ctx, palette)
        compound = await avito_basket.resolve_basket_turn(session, revision, ctx, state, retail, palette)
        if compound:
            credit = (trade_assessment.limit_rub if balance_requested and trade_device and trade_assessment.condition_known
                      and trade_device.attributes.get("storage_gb") else None)
            device_label = f"{trade_device.model} на {trade_device.attributes['storage_gb']} ГБ" if credit else ""
            decision = await _answer_basket_turn(
                session, cfg, revision, state, compound, palette, card=asks_card, cash=avito_quotes.asks_cash(retail),
                transfer=transfer, credit=credit, trade_device=device_label,
            )
            decision.text = "\n\n".join(filter(None, (
                decision.text, trade_terms() if wants_trade_in and not credit else None, service_text, services.question, finance,
                card_terms if asks_card_fee else None,
            )))
            if trade_needs_inspection:
                decision.action = "handoff"
                decision.reason = "Нужна оценка сдаваемого устройства"
            return decision
    if avito_basket.asks_color_price_difference(pending_text):
        revision = await avito_catalog.active_import(session, cfg.price_list)
        comparison, results = await avito_basket.color_price_difference(
            session, revision, ctx, palette, cfg.card_markup_percent if asks_card else None)
        trace = avito_quotes.quote_trace(results, True)
        return Decision("reply", comparison, "catalog", search=trace, price_reply=bool(results),
                        quoted_subject={**avito_quotes.quoted_subject(trace), "basket": avito_basket.dump_groups(active)}
                        if results else None)
    replacement = avito_basket.purchase_replacement(retail, palette) if active else None
    purchase_change = bool(replacement) or avito_basket.wants_item_changes(retail, active)
    offers = [q for group in active for q in group]
    removed = []
    if planned and planned.remove_refs and not (replacement or avito_basket.hypothetical_removal(retail)):
        if all(1 <= i <= len(offers) for i in planned.remove_refs):
            # A model can suggest a reference. The buyer's explicit change must independently authorize it.
            retained = avito_basket.apply_removals(active, retail)
            removed = [offers[i - 1] for i in planned.remove_refs if not any(offers[i - 1] in group for group in retained)]
    if (total_requested or purchase_change or removed) and not transfer_details and not re.search(
        r"\b(?:оформите|забронируйте|отложите)\b", normalize(pending_text)
    ):
        import_id = await avito_catalog.active_import(session, cfg.price_list)
        if replacement:
            groups = await avito_basket.replace_position(session, import_id, active, *replacement, palette)
            if groups is None:
                reply = "Подскажите, пожалуйста, какую позицию заменить и на какую модель?"
                return Decision("reply", "\n\n".join(filter(None, (
                    reply, trade_terms() if wants_trade_in else None, service_text, services.question,
                ))), "rule", quoted_subject={"basket": avito_basket.dump_groups(active)})
        else:
            groups = avito_basket.apply_removals(active, retail)
        if removed:
            groups = [g for g in groups if not any(q in removed for q in g)]
            if not groups:
                return Decision("reply", "В подборке больше ничего не осталось.", "rule",
                                quoted_subject={"basket": []})
        removed_item = len(groups) < len(active)
        target = (avito_basket.named_balance_target(retail, groups, palette)
                  if balance_requested and not (replacement or removed and len(groups) == 1) else "")
        target_scope = None
        if target:
            target = re.split(r"\s+при\s+(?:\w+\s+)?оценке\b", target, maxsplit=1, flags=re.I)[0]
            named = avito_catalog.listing_query(target, palette)
            target_scope = [g for g in groups if named and all(
                (q.brand, q.model) == (named.brand, named.model) for q in g)]
            if not target_scope:
                selected = await quote_product(session, cfg, ctx, f"Сколько стоит {target}?", PiiMasker(ctx.client_name))
                if not selected.results:
                    reply = f"Цену на «{target}» по прайсу подтвердить не могу, поэтому доплату за эту модель пока не назову."
                    return Decision("reply", reply, "catalog")
                groups = avito_basket.advance(active, target, [[r.query for r in selected.results]])
        elif not (removed or replacement) and (purchase_change or avito_quotes.purchase_clauses(retail) or not groups or (
            total_requested and re.search(r"\b(?:slim|disk|digital|pro|на \d+|замени\w*)\b", retail, re.I)
        )):
            groups = await avito_basket.turn_groups(session, import_id, ctx, retail, active, palette)
        if groups and (active or len(groups) > 1 or balance_requested):
            if total_requested and avito_basket.needs_second_item(retail, groups):
                return Decision("reply", f"Вижу {groups[0][0].model}. Какой второй товар включить в сумму?", "rule")
            scope = target_scope or (avito_basket.total_scope(retail, groups, palette) if total_requested else groups)
            if balance_requested and len(scope) == 1 and not replacement:
                revised = [avito_basket.adjust_query(q, retail, palette) for q in scope[0]]
                groups = [revised if g == scope[0] else g for g in groups]
                scope = [revised]
            if not scope:
                names = " или ".join(g[0].model for g in groups if g[0].model)
                return Decision("reply", f"Для какого товара посчитать доплату — {names}?", "rule")
            credit = (trade_assessment.limit_rub if (total_requested or not replacement) and exchange
                      and trade_device and trade_assessment.condition_known
                      and trade_device.attributes.get("storage_gb") else None)
            device_label = f"{trade_device.model} на {trade_device.attributes['storage_gb']} ГБ" if credit else ""
            methods = avito_basket.split_payment(scope, retail)
            if not (asks_card or avito_quotes.asks_cash(retail) or transfer or purchase_change):
                methods = avito_basket.previous_split_payment(scope, past)
            transfer_terms = transfer
            if methods and "переводом" in methods and not transfer_terms:
                transfer_terms = avito_quotes.transfer_reply("переводом", cfg.knowledge)
            summary, results = await avito_basket.quote_total(
                session, import_id, scope, palette, cfg.card_markup_percent if methods or asks_card else None,
                credit, include_sum=total_requested, include_cash=avito_quotes.asks_cash(topic_text) or bool(planned and planned.payment == "cash"),
                transfer_terms=transfer_terms, trade_device=device_label, methods=methods,
                remaining_item=removed_item and scope == groups and not avito_basket.hypothetical_removal(retail))
            if (exchange or wants_trade_in and not total_requested) and (not credit or not results or
                    not all(r.status == "exact" for r in results)):
                summary += "\n\n" + trade_terms()
            if (total_requested and not avito_quotes.pickup_plan(pending_text, past)
                    and delivery_in_context(pending_text, past)):
                summary += "\n\nЭто расчёт за товары. Стоимость доставки в него не входит."
            trace = avito_quotes.quote_trace(results, True)
            retained = active if avito_basket.hypothetical_removal(retail) else groups
            return Decision("handoff" if exchange and trade_needs_inspection else "reply",
                            "\n\n".join(filter(None, (summary, card_terms if asks_card_fee else None,
                                                     service_text, services.question, finance, transfer))), "catalog",
                            reason="Нужна оценка сдаваемого устройства" if exchange and trade_needs_inspection else None,
                            search=trace, price_reply=bool(results),
                            quoted_subject={**avito_quotes.quoted_subject(trace), "basket": avito_basket.dump_groups(retained)})
    if (avito_quotes.trade_in_only(topic_text) or trade_callback or (trade and not retail)) and not (finance or transfer or asks_card):
        return Decision("handoff" if trade_needs_inspection else "reply",
                        "\n\n".join(filter(None, (trade_terms() if wants_trade_in else "Хорошо, продолжим без трейд-ина.",
                                                   service_text, services.question))), "rule",
                        reason="Нужна оценка сдаваемого устройства" if trade_needs_inspection else None)
    basket = None
    if not avito_quotes.purchase_clauses(search_text) or booking_consent(search_text, ctx.history):
        basket = await basket_reply(
            session, cfg, ctx, search_text, item_id, order_info,
            card_markup=cfg.card_markup_percent if asks_card else None,
        )
    if basket:
        booking_waits_for_trade = basket.order is not None and avito_quotes.booking_needs_trade_quote(topic_text, past)
        if booking_waits_for_trade:
            basket.order = None
        basket.text = "\n\n".join(filter(None, (
            basket.text, service_text, trade_terms() if wants_trade_in else None, finance, transfer,
            card_terms if asks_card_fee or (asks_card and not basket.price_reply) else None,
            "Итоговую сумму с обменом подтвердим перед оформлением." if booking_waits_for_trade else None,
        )))
        if trade_needs_inspection and not basket.order and basket.action == "reply":
            basket.action = "handoff"
            basket.reason = "Нужна оценка сдаваемого устройства"
        return basket

    if not order_info and not wants_trade_in:
        hours = _STORE_HOURS.search(cfg.knowledge)
        if prompt := timed_booking_prompt(pending_text, ctx.history, (hours[2], hours[3]) if hours else None):
            return Decision("reply", prompt, "rule")

    if avito_quotes.payment_only(search_text):
        staff_reason = ("Покупатель просит реквизиты или счёт" if transfer_details else
                        "Нужна оценка сдаваемого устройства" if trade_needs_inspection else None)
        return Decision("handoff" if staff_reason else "reply", "\n\n".join(filter(None, (
            card_terms if asks_card else None,
            finance,
            transfer,
            trade_terms() if wants_trade_in else None,
            service_text,
            services.question,
            "По переводу и реквизитам поможет менеджер." if transfer_details else None,
        ))), "rule", reason=staff_reason)
    trade_only = trade_device is not None and (not trade or not retail)
    if trade_rejection and trade_only:
        if ctx.item_title or ctx.quoted_subject:
            trade_rejection += " Выбранный товар можно купить без обмена."
        return Decision("reply", trade_rejection, "rule")
    rules = await active_rules(session)
    llm = llm_settings(cfg)
    match = match_rule(rules, pending_text, rule_hits, now)
    if match and is_closing_message(match.keyword) and not is_closing_message(pending_text):
        match = None
    agent_rules = cfg.dialogue_engine == "agent" and (planned is not None or not llm.ready)
    rule_complete = bool(match and (not agent_rules or _rule_answers_turn(match.keyword, pending_text, planned)))

    greet = is_first_reply(ctx) if greet is None else greet
    # Отказ — по последнему сообщению: «не интересует», а потом «где вы находитесь?» — это уже вопрос
    refusal = is_refusal(pending_text.strip().split("\n")[-1])
    if refusal:
        match = None  # «Спасибо, не интересует» — не повод для автоответа «Желаете оформить доставку?»
    if match and match.rule.verbatim and "сдэк" not in normalize(match.rule.answer) and mentions_other_city(pending_text):
        match = None  # «доставите в Питер?» — это скрипт региона (СДЭК), а не московский: отвечает модель
    if match and is_closing_message(pending_text):
        match = None  # завершение диалога — тепло прощается модель, а не автоответ «Желаете оформить…»
    if is_closing_message(pending_text) and bot_farewelled(ctx):
        # На прощание ответили «спасибо»/«и вам» — молчим, не тратя вызов модели
        return Decision("silent", reason="Покупатель ответил на прощание — молчим")

    async def rule_decision(rule: AvitoBotRule) -> Decision:
        import_id = await avito_catalog.active_import(session, cfg.price_list)
        items = await avito_catalog.listing_items(session, import_id, ctx.item_title, avito_catalog.import_colors(cfg.price_list))
        policy_checked = avito_quotes.check_financing_claims(rule.answer.strip())
        text_, unknown, _ = checked_reply_prices(cfg, policy_checked, ctx.item_title, pending_text,
                                                  items=items, authored_terms=rule.answer)
        if unknown:
            return Decision("handoff", reason=f"Цена в автоответе не подтверждена прайсом ({unknown[0]} ₽)")
        cleaned = without_staff_promises(text_)
        if cleaned != text_:
            if manual_required:
                return Decision("handoff", text_, "rule", rule, reason="Вопрос требует сотрудника")
            text_ = cleaned or clarify() or service_text
        if not greet:
            text_ = strip_greeting(text_) or text_
        return Decision("reply", text_, "rule", rule, delay_seconds=rule.delay_seconds)

    manual_required = transfer_details or trade_needs_inspection or requires_staff(search_text, cfg.handoff_topics)
    masker = PiiMasker(ctx.client_name)
    if requested is None and trade_only:
        requested = CatalogContext(avito_catalog.SearchIntent(queries=[]), [])
    if requested is None:
        try:
            if planned is None:
                requested = await quote_product(session, cfg, ctx, search_text, masker)
            else:
                requested = await quote_product(session, cfg, ctx, search_text, masker, planned)
        except llm_client.LlmError as exc:
            logger.warning("avito_bot_request_failed", error_type=type(exc).__name__)
            if match and rule_complete and match.rule.verbatim and rule_covers(pending_text):
                return await rule_decision(match.rule)
            if manual_required:
                return Decision("handoff", service_text or None, reason="Вопрос требует сотрудника")
            return Decision("reply", "\n\n".join(filter(None, (
                trade_terms() if wants_trade_in else None, service_text, services.question or clarify(answered=wants_trade_in),
            ))), "rule")
    quote = requested.quote
    if finance and not (quote or requested.results or transfer_details or manual_required or
                        avito_quotes.mentions_product(search_text) or avito_quotes.asks_card(search_text)):
        return Decision("reply", "\n\n".join(filter(None, (finance, service_text, services.question))), "rule")
    buyer_turn = original_pending or pending_text
    # Even an unfamiliar second question deserves a turn with the model. Known service
    # questions already have their own answers (card, trade-in, delivery, etc.).
    _, _, follow_on = buyer_turn.partition("?")
    open_follow_on = bool(quote and requested.results and not (quote.clarification or finance or wants_trade_in or service_text or transfer)
                          and follow_on.strip() and not is_closing_message(follow_on)
                          and not avito_quotes.payment_only(follow_on))
    conversational = bool(planned is None and cfg.human_mode and llm.ready and not manual_required and
                          (open_follow_on or requested.intent.needs_explanation
                           or _CONVERSATIONAL_CONTEXT.search(normalize(buyer_turn))))
    if quote and conversational:
        quote.supplement = True
    if quote is None and wants_trade_in:
        service_text = "\n\n".join(filter(None, (service_text, trade_terms())))
    search_data = avito_quotes.quote_trace(requested.results, bool(quote and not quote.clarification))
    if quote and quote.purchase_position is not None and len(search_data) == 1:
        search_data[0]["purchase_position"] = quote.purchase_position
    compare_card = (quote and not (avito_quotes.asks_cash(search_text) or transfer or finance)
                    and avito_basket.comparing_card(ctx, search_text))
    card_markup = (cfg.card_markup_percent if quote and
                   (asks_card or quote.payment == "card" or compare_card or avito_quotes.carry_card_quote(ctx, quote, search_text)) else None)
    transfer_rate = avito_quotes.transfer_markup(transfer) if quote and quote.payment == "transfer" else None
    price_text = None
    if quote:
        if quote.payment == "transfer" and transfer:
            price_text = quote.clarification or avito_quotes.format_quote(
                requested.results, transfer_rate, payment_method="переводом")
        else:
            price_text = quote.clarification or avito_quotes.format_quote(requested.results, card_markup)
    if quote and quote.has_separate_product and not requested.results:
        price_text = clarify()
    exact = bool(requested.results) and all(result.status == "exact" for result in requested.results)
    if exact and not conversational and (explanation := avito_quotes.explain_options(search_text, requested.results)) and not service_text and not services.question:
        return Decision("reply", explanation, "catalog")
    availability = exact and avito_quotes.asks_availability(search_text)
    if quote and (quote.confirmation or avito_quotes.asks_future_price(search_text)) and not quote.clarification and price_text:
        price_text = avito_quotes.confirm_price(
            ctx, search_text, requested.results, price_text,
            trade_in_listing=is_trade_in_listing(cfg, item_id, ctx.item_title), card_markup=card_markup,
            transfer_rate=transfer_rate,
        )
        if availability:
            price_text = f"Да, есть в наличии.\n\n{price_text}"
    elif quote and price_text and exact:
        confirmed = ""
        if len(requested.results) == 1 and sum(m.relation == "exact" for m in requested.results[0].matches) == 1:
            confirmed = avito_basket.joined_selection(
                ctx, search_text, requested.results[0].query, avito_catalog.import_colors(cfg.price_list))
        if confirmed:
            price_text = f"{confirmed}\n\n{price_text}"
        else:
            price_text = avito_quotes.console_drive_answer(search_text, requested.results, price_text) or avito_quotes.present_exact_quote(
                requested.results, price_text, availability=availability,
                cash=avito_quotes.asks_cash(search_text) and not asks_card,
                ask=not (quote.supplement or wants_trade_in or quote.followup or quote.payment or finance
                         or services.question or requested.intent.booking_requested),
            )
    if quote and price_text and asks_card and (asks_card_fee or not any(
        match.get("shown") for row in search_data for match in row["matches"]
    )):
        price_text += f"\n\n{card_terms}"
    if quote and quote.introduction and price_text and not quote.clarification:
        price_text = f"{quote.introduction}\n\n{price_text}"
    if quote and price_text and avito_quotes.bargaining(search_text):
        price_text = "Скидку заранее обещать не могу.\n\n" + price_text
    if quote and price_text and finance:
        price_text += f"\n\n{finance}"
    if quote and price_text and wants_trade_in:
        price_text += f"\n\n{trade_terms()}"
    if quote and price_text and quote.followup and not wants_trade_in:
        price_text += f"\n\n{quote.followup}"
    service_question = services.question if not requested.intent.booking_requested else None
    if price_text and (service_text or service_question):
        price_text = "\n\n".join(filter(None, (price_text, service_text, service_question)))
    if quote and price_text and transfer and (transfer_rate is None or "переводом —" not in price_text) and transfer not in price_text:
        price_text += f"\n\n{transfer}"
    if quote and price_text and transfer_details:
        price_text += "\n\nПо переводу и реквизитам поможет менеджер."
        if not quote.supplement and not requested.intent.booking_requested:
            return Decision("handoff", price_text, "catalog",
                            reason="Покупатель просит уточнить условия по переводу", search=search_data, price_reply=True)
    if quote and not (quote.supplement or requested.intent.booking_requested):
        if trade_needs_inspection:
            return Decision("handoff", price_text, "catalog", reason="Нужна оценка сдаваемого устройства",
                            search=search_data, price_reply=True)
        return Decision("reply", price_text, "catalog", search=search_data, price_reply=True)
    has_product_request = bool(quote or requested.results or requested.intent.clarification)
    if (match and rule_complete and match.rule.verbatim and not has_product_request
            and not conversational and (not llm.ready or rule_covers(pending_text))):
        return await rule_decision(match.rule)

    if (planned is not None and not (manual_required or planned.booking_requested or order_info or
                                     booking_consent(pending_text, ctx.history))):
        # For ordinary conversation only collect evidence here. The common dialogue writer
        # sees the original turn, including questions outside product search.
        if price_text:
            return Decision("reply", price_text, "catalog", search=search_data, price_reply=True)
        if match and rule_complete and not (service_text or service_question or requested.intent.clarification):
            return await rule_decision(match.rule)
        if cfg.off_topic_silent and planned.off_topic and not (service_text or has_product_request):
            return Decision("silent", reason="Вопрос вне темы магазина")
        return Decision("reply", "\n\n".join(filter(None, (
            service_text, service_question or requested.intent.clarification,
        ))), "rule")

    if not llm.ready:
        if refusal and not (price_text or service_text or finance or transfer or wants_trade_in):
            return Decision("silent", reason="Покупатель отказался")
        if manual_required:
            return Decision("handoff", price_text or service_text or None, reason="Вопрос требует сотрудника",
                            search=search_data, price_reply=bool(price_text))
        if quote:
            return Decision("reply", price_text, "catalog", search=search_data, price_reply=True)
        if match and rule_complete:
            return await rule_decision(match.rule)
        return Decision("reply", "\n\n".join(filter(None, (
            service_text, service_question or clarify(answered=wants_trade_in),
        ))), "rule")

    examples = pick_examples(pending_text, await staff_examples(session))

    products, booking_prices = await bookable_products(session, cfg, item_id, requested) if cfg.orders_enabled else ([], {})
    lines = [p.name for p in products]
    items = requested.items
    if not quote and requested.intent.clarification and not requested.results:
        clarification, replaced = sanitize_reply(masker.unmask(requested.intent.clarification))
        clarification = avito_quotes.check_financing_claims(avito_quotes.remove_buyer_voice(clarification, pending_text))
        clarification = without_staff_promises(clarification)
        if clarification and not replaced and not checked_reply_prices(cfg, clarification, None, items=[])[1]:
            if not greet:
                clarification = strip_greeting(clarification)
            if clarification:
                clarification = without_empty_questions(clarification) or clarify(answered=wants_trade_in)
                return Decision("reply", "\n\n".join(filter(None, (service_text, clarification))), "llm")
        return Decision("reply", "Подскажите, пожалуйста, какая модель вам нужна?", "rule")
    anchor = None
    if len(requested.results) == 1 and items and requested.results[0].status in ("exact", "same_model"):
        exact = [match.item for match in requested.results[0].matches if match.relation == "exact"]
        if len(exact) == 1:
            item = exact[0]
            anchor = " ".join(value for value in (item.name, item.attributes.get("country"), item.attributes.get("sim"))
                              if value)
        else:
            anchor = items[0].name if len(items) == 1 else family_name(items[0])
    if not requested.results:
        items = requested.listing
        anchor = ctx.item_title

    def outcome(action: str, reply: str | None = None, *args, **kwargs) -> Decision:
        kwargs.setdefault("search", search_data)
        if price_text:
            lead_with_reply = (conversational and not greet and action == "reply" and reply
                               and "?" not in reply and not kwargs.get("order"))
            parts = (reply, price_text) if lead_with_reply else (price_text, reply)
            reply = "\n\n".join(part for part in parts if part)
            kwargs["price_reply"] = True
            if action == "silent":
                action = "reply"
        elif service_text or service_question:
            reply = "\n\n".join(part for part in (service_text, reply, service_question) if part)
            if action == "silent":
                action = "reply"
        return Decision(action, reply, *args, **kwargs)

    def recover(reason: str) -> Decision:
        logger.warning("avito_bot_reply_recovered", reason=reason, needs_staff=manual_required)
        if manual_required:
            return outcome("handoff", reason="Вопрос требует сотрудника", catalog=lines)
        reply = None if price_text or service_question else clarify(answered=wants_trade_in)
        return outcome("reply", reply, "catalog" if price_text else "rule", catalog=lines)

    masked_ctx = ChatContext(ctx.item_title, None if price_text else ctx.item_price, None,
                             _masked_history_for_turn(ctx, buyer_turn, masker))
    omitted_match_fields = {"source_line", "source_number"} | ({"price_rub"} if price_text else set())
    system = build_system_prompt(
        PromptConfig(cfg.persona_name, cfg.style, avito_quotes.current_payment_knowledge(cfg.knowledge), cfg.handoff_topics, cfg.greeting,
                     cfg.human_mode, cfg.allow_emoji, cfg.off_topic_silent),
        rules, masked_ctx, lines, now, hint=match.rule.answer if match else None,
        examples=examples,
        orders_enabled=cfg.orders_enabled, pickup_address=cfg.pickup_address,
        order_note=order_note_for_prompt(*order_info) if order_info else None,
        greet=greet,
        price_overview=[] if price_text else price_lines(items),
        search_context=[{**result, "matches": [
            {key: value for key, value in match.items() if key not in omitted_match_fields}
            for match in result["matches"]
        ]} for result in search_data],
        trade_in=cfg.trade_in_prices,
    )
    if trade_device:
        size = trade_device.attributes.get("storage_gb")
        device = f"{trade_device.model}, {size} ГБ" if size else trade_device.model
        system += f"\nУстройство покупателя для сдачи по trade-in: {device}. Это отдельный товар. Не подставляй его в запрос покупки."
    if service_text or service_question:
        covered = masker.mask("\n".join(filter(None, (service_text, service_question))))
        system += "\nЭту часть бэкенд уже добавит к ответу. Не повторяй её:\n" + covered
    if quote and quote.clarification:
        system += ("\nБэкенд уже добавит уточнение по товару. Цена для этой версии пока не подтверждена. "
                   "Ответь на оставшиеся вопросы, не повторяя уточнение.")
    elif quote:
        system += ("\nБэкенд уже включит результат проверки цены, условия распознанного способа оплаты и следующий шаг по trade-in. "
                   "В поле reply пиши только ответы на остальные вопросы покупателя. Не вставляй строку товара с ценой, "
                   "даже если она есть в истории, результатах поиска или примерах. Для совпадения exact цена уже подтверждена. "
                   "Не обещай уточнить цену или передать вопрос о цене менеджеру. "
                   "Учти также причину покупки, поправку или сомнение, если они есть. "
                   "Если проверенные данные уже отвечают на всё, оставь reply пустым.")
        if finance:
            system += "\nОтвет об условиях кредита или рассрочки также уже включён."
        if any(result.storefront for result in requested.results):
            system += ("\nЗапрошенная комплектация найдена в каталоге магазина. "
                       "Бэкенд отдельно сообщит, что известно о наличии и цене для Авито. "
                       "Не делай выводов о наличии этой комплектации и не повторяй эту часть ответа.")
    system += ("\nДействующие условия магазина: кредит и рассрочка недоступны. "
               "Упоминания кредитной наценки в старых скриптах и истории устарели."
               "\nТы отвечаешь как сотрудник магазина. Не обращайся к продавцу от лица покупателя, "
               "не пересказывай его сообщение вместо ответа и не придумывай банковские реквизиты.")
    try:
        messages = build_messages(system, masked_ctx, HISTORY_LIMIT)
        raw = await llm_call(cfg, messages)
    except llm_client.LlmError as exc:
        return recover(type(exc).__name__)

    verdict = parse_llm_answer(raw)
    if verdict.malformed:
        return recover("malformed_response")
    consent = verdict.order is not None and booking_consent(pending_text, ctx.history)
    if consent and avito_quotes.booking_needs_trade_quote(topic_text, past):
        return outcome("handoff" if trade_needs_inspection else "reply",
                       "Итоговую сумму с обменом подтвердим перед оформлением.", "rule",
                       reason="Нужна оценка сдаваемого устройства" if trade_needs_inspection else None)
    if verdict.order and not consent:
        logger.warning("avito_bot_booking_without_consent")
        verdict.order = None
    reply = avito_quotes.check_financing_claims(masker.unmask(verdict.reply)) if verdict.reply else ""
    if reply and (not greet or quote):
        reply = strip_greeting(reply)   # сегодня уже здоровались — второй раз не надо
    if verdict.handoff and not (manual_required or verdict.order):
        # Escalation and customer-facing prose are independent. Keep a useful, checked answer.
        verdict.handoff = False
        if not reply:
            return recover("unnecessary_handoff")
    if reply and not (verdict.handoff or verdict.order or transfer_details or trade_needs_inspection):
        cleaned = without_staff_promises(reply)
        if cleaned != reply:
            if manual_required or not cleaned:
                return recover("unperformed_handoff")
            reply = cleaned
    filtered = avito_quotes.remove_buyer_voice(reply, pending_text)
    if reply and not filtered:
        return recover("copied_buyer")
    reply = filtered
    if reply and not without_empty_questions(reply):
        return recover("generic_clarification")
    if contains_payment_secret(reply):
        return recover("unverified_payment_details")
    if _CANCEL_CONFIRMED.search(normalize(reply)) and not (order_info and order_info[1] == "cancelled"):
        return recover("unconfirmed_cancellation")
    if cfg.off_topic_silent and verdict.off_topic and not verdict.order:
        # Сообщение целиком не по теме: как живой менеджер — прочитал и промолчал.
        return outcome("silent", reason="Не по теме магазина — бот не отвечает", catalog=lines,
                        examples_used=len(examples))
    reply, replaced = sanitize_reply(reply)
    if replaced:
        logger.warning("avito_bot_reply_replaced", reason="off_topic_or_too_long")
    if replaced and reply:
        verdict.order = None
        if cfg.off_topic_silent:
            return outcome("silent", reason="Ответ модели ушёл в сторону от магазина — бот промолчал",
                            catalog=lines, examples_used=len(examples))
    previous_finishes: set[str] = set()
    if conversational:
        last_offer = next((t for a, t in reversed(ctx.history) if a in ("staff", "bot")), "")
        previous_finishes = set(avito_quotes.color_mentions(last_offer))
    if price_text and reply:
        availability_confirmed = bool(requested.results) and all(
            result.status == "exact" or (result.storefront == "in_stock" and result.status != "unavailable")
            for result in requested.results
        )
        reply = avito_quotes.without_retail_prices(reply, availability_confirmed=availability_confirmed,
                                                   financing_answered=bool(finance), card_answered=card_markup is not None,
                                                   previous_finishes=previous_finishes)
        if quote and wants_trade_in:
            reply = avito_quotes.without_trade_in_restatement(reply)
    if reply:
        # Контроль цен: каждая названная розничная цена — из прайса; устаревшую исправляем,
        # выдуманную не отправляем вовсе — зовём человека
        prices = {"items": items, "vocab": catalog_vocab(items), "index": SearchIndex(items)}
        if prices["items"]:
            # Контроль цветов: цвет, которого нет у этой модели в прайсе, — выдумка, зовём человека
            current_claims = avito_quotes.without_past_finish_mentions(reply, previous_finishes)
            bad_colors = audit_reply_colors(current_claims, prices["items"], prices["vocab"], prices["index"],
                                            anchor=anchor)
            if bad_colors:
                logger.warning("avito_bot_color_not_in_list", colors=bad_colors)
                return recover("unsupported_color")
        reply, unknown_prices, price_fixed = checked_reply_prices(cfg, reply, anchor, pending_text, items=items)
        if unknown_prices:
            logger.warning("avito_bot_price_not_in_list", prices=unknown_prices)
            return recover("unsupported_price")
        if price_fixed:
            logger.warning("avito_bot_price_corrected", hint="цена в ответе заменена на актуальную из прайса")
        fact = unsupported_variant_fact(reply, items, anchor, prices["vocab"], prices["index"])
        if fact:
            return outcome("reply", f"По прайсу пока не могу подтвердить {fact}. Подскажите, пожалуйста, это обязательное условие?",
                           "rule", catalog=lines)
        if is_own_repeat(reply, ctx):
            # Дословный повтор своего же сообщения — не шлём дубль
            logger.warning("avito_bot_repeat", hint="модель повторила своё прошлое сообщение дословно")
            return outcome("silent", reason="Модель повторила своё прошлое сообщение — дубль не шлём",
                            catalog=lines, examples_used=len(examples))
    first_part = (split_reply(reply) or [reply])[0] if cfg.human_mode else reply
    delay = (typing_delay(first_part, cfg.reply_delay_min, cfg.reply_delay_max) if cfg.human_mode
             else human_delay(cfg.reply_delay_min, cfg.reply_delay_max))
    rule = match.rule if match else None
    order, order_problem, missing = (None, None, [])
    if verdict.order:
        if cfg.orders_enabled and products:
            buyer_messages = [text for author, text in ctx.history if author == "client"]
            order, order_problem, missing = _order_payload(
                cfg, verdict.order, products, masker, booking_prices, [*buyer_messages, pending_text],
            )
        else:
            order_problem = "Для выбранного варианта нет карточки, доступной для оформления брони"
    if missing:
        # Модель поспешила с заявкой: без ФИО и телефона не оформляем и не говорим «забронировала»
        ask = "Для брони напишите, пожалуйста, " + " и ".join(missing) + "."
        return outcome("reply", ask, "llm", rule, delay_seconds=delay, catalog=lines, examples_used=len(examples))
    if order and (previous_prices := avito_quotes.recent_retail_prices(ctx.history)) and order["price"] not in previous_prices:
        ask = f"Сейчас этот вариант стоит {format_price(order['price'])} ₽ без trade-in. Подходит вам эта цена?"
        return outcome("reply", ask, "rule", catalog=lines)
    if _BOOKING_CONFIRMED.search(normalize(reply)) and not order and not (order_info and order_info[1] in CANCELABLE):
        if declines_booking(pending_text):
            return outcome("reply", None if price_text else "Хорошо, оформление пока отложим.", "rule")
        if not order_problem:
            return recover("unconfirmed_booking")
        reply = ""
    if verdict.handoff and not (manual_required or order_problem):
        return recover("unnecessary_handoff")
    if order:
        reply = without_staff_promises(reply)
    if verdict.handoff or order_problem or transfer_details or trade_needs_inspection:
        if not reply and cfg.handoff_message:
            reply, unknown, _ = checked_reply_prices(cfg, cfg.handoff_message, anchor, items=items,
                                                     authored_terms=cfg.handoff_message)
            if unknown:
                reply = ""
        # Сбой с заявкой — молча зовём человека; сам покупатель попросил менеджера — короткая фраза модели
        decision = outcome("handoff", None if order_problem else (reply or None), "llm", rule,
                            reason=order_problem or ("Нужна оценка сдаваемого устройства" if trade_needs_inspection else "")
                            or verdict.reason or "Модель просит сотрудника", delay_seconds=delay,
                            catalog=lines, examples_used=len(examples))
    elif not reply and not order:
        if not (price_text or service_question or service_text) and (
            "?" in pending_text or avito_quotes.mentions_product(pending_text)
            or re.search(r"\b(?:не понял[аи]?|нужен|хочу|чехол\w*|подскажите)\b", pending_text, re.I)
        ):
            return recover("empty_answer_to_question")
        if requested.search_parse_failed and not price_text and not visit_text:
            decision = outcome("reply", "Подскажите, пожалуйста, какая модель вас интересует или что хотите узнать?", "rule")
        else:
            decision = outcome("silent", reason="Модель решила, что отвечать не нужно", catalog=lines, examples_used=len(examples))
    else:
        decision = outcome("reply", reply, "llm", rule, delay_seconds=delay, catalog=lines, order=order,
                            examples_used=len(examples))
    return decision


@dataclass
class ChatState:
    ctx: ChatContext
    pending: str
    last_client_id: UUID | None
    bot_draft: str | None


def restore_chat_context(item_title: str | None, item_price: str | None, client_name: str | None,
                         turns: list[tuple[str, str, dict | None]]) -> ChatContext:
    """Recover factual and spoken history from the same ordered, delivered messages."""
    spoken = [(author, message) for author, message, _ in turns]
    history = []
    subject = None
    subject_index = 0
    for index, (author, message, metadata) in enumerate(turns):
        basis = metadata.get("dialogue_basis") if author == "bot" and metadata else None
        history.append((author, basis if isinstance(basis, str) and basis.strip() else message))
        if author == "staff":
            subject = None
        elif author == "bot" and metadata is not None:
            quote = {key: value for key, value in metadata.items() if key != "dialogue_basis"}
            # A basis-only acknowledgement carries no change of product. Legacy {} explicitly clears it.
            if quote or "dialogue_basis" not in metadata:
                subject = quote
                subject_index = index
    if subject:
        confirmed = avito_quotes.confirmed_variant_after_quote(subject, history[subject_index + 1:])
        if confirmed != subject and (purchase := stored_purchase(subject)) and "basket" in confirmed:
            adjusted = avito_basket.update_purchase(purchase, avito_basket.validate_groups(confirmed["basket"]), [])
            confirmed["purchase_state"] = adjusted.model_dump(mode="json", exclude_none=True)
        subject = confirmed
    return ChatContext(item_title, item_price, client_name, history, subject, spoken_history=spoken)


async def chat_state(session: AsyncSession, chat: AvitoChat) -> ChatState:
    """История диалога и сообщения покупателя, на которые ещё нет ответа."""
    res = await session.execute(
        select(AvitoMessage)
        .where(AvitoMessage.chat_id == chat.id, AvitoMessage.status.in_(("sent", "draft")))
        .order_by(AvitoMessage.created_at.desc())
        .limit(HISTORY_LIMIT)
    )
    msgs = list(reversed(res.scalars().all()))
    pending: list[str] = []
    last_client: UUID | None = None
    draft: str | None = None
    msgs = [m for m in msgs if m.author != "system"]  # системные сообщения Авито не часть разговора
    for m in msgs:
        if m.status == "draft":
            draft = m.text
            continue
        if m.author == "client":
            pending.append(m.text)
            last_client = m.id
        else:
            pending = []
    turns = [("staff" if m.author == "bot" and m.source == "staff" else m.author, m.text, m.quoted_subject)
             for m in msgs if m.status == "sent"]
    ctx = restore_chat_context(chat.item_title, chat.item_price, chat.client_name, turns)
    return ChatState(ctx, "\n".join(pending), last_client, draft)


async def _cancel_pending_bot(session: AsyncSession, chat_id: UUID) -> None:
    """Неотправленные ответы бота больше не к месту — покупатель написал новое или ответил человек."""
    await session.execute(
        update(AvitoMessage).where(AvitoMessage.chat_id == chat_id, AvitoMessage.status.in_(("draft", "scheduled")))
        .values(status="discarded")
    )


# ── Обработка диалога (вызывает avito_bot_worker) ────────────────────────────

async def process_chat(chat_id: UUID, lease: datetime | None = None) -> None:
    """Ответ в диалоге. Любой сбой — бот молчит, отмечает прочитанным и зовёт менеджера."""
    try:
        await _process_chat(chat_id, lease)
    except Exception as exc:  # noqa: BLE001
        logger.exception("avito_bot_process_failed", chat_id=str(chat_id), error=str(exc)[:300])
        await _fail_to_human(chat_id, exc, lease)


async def _fail_to_human(chat_id: UUID, exc: Exception, lease: datetime | None = None) -> None:
    try:
        async with AsyncSessionFactory() as session:
            cfg = await load_config(session)
            chat = await session.get(AvitoChat, chat_id, with_for_update=True)
            if chat is None or chat.needs_human or not automatic_allowed(cfg, chat):
                return
            if lease is not None and chat.reply_due_at != lease:
                return
            chat.needs_human = True
            chat.human_reason = "Сбой бота — ответьте покупателю сами"
            chat.reply_due_at = None
            if not chat.is_simulated:
                log_event(session, chat.id, "handoff", f"Сбой бота: {exc}"[:200])
            name, item, avito_id, simulated = chat.client_name, chat.item_title, chat.avito_chat_id, chat.is_simulated
            await session.commit()
        if simulated:
            return
        if cfg.avito_connected_at:
            try:
                await avito_client.mark_read(avito_creds(cfg), avito_id)
            except Exception:  # noqa: BLE001
                pass
        await send_push_to_all("⚠️ Авито: сбой бота", f"{name or 'Покупатель'} · {item or ''} · ответьте сами",
                               url=f"/admin?tab=avito&chat={chat_id}", tag=f"avito-{chat_id}", kind="avito_error")
    except Exception as exc2:  # noqa: BLE001 — даже база недоступна: только в лог
        logger.error("avito_bot_fail_to_human_failed", chat_id=str(chat_id), error=str(exc2)[:300])


@dataclass
class PlannedReply:
    text: str
    source: str | None
    decision: Decision | None
    whole: bool = False


def _subject_question(names: list[str]) -> str:
    return "Вы про " + " или про ".join(names[:3]) + "?" if len(names) > 1 else ""


async def _check_clarification(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext,
                               pending: str, decision: Decision) -> None:
    if decision.action != "reply" or not decision.text:
        return
    original = decision.text
    cleaned = without_empty_questions(original)
    if cleaned != original and strip_greeting(cleaned):
        decision.text = cleaned
        return
    if cleaned == original and not original.endswith("?"):
        return
    recent = [normalize(message) for author, message in ctx.history[-10:] if author == "bot"][-3:]
    if cleaned == original and not any(normalize(original) in message for message in recent):
        return
    palette = avito_catalog.import_colors(cfg.price_list)
    groups = avito_basket.selections(ctx, palette)
    names = list(dict.fromkeys(q.model for g in groups for q in g if q.model))
    listing = (ctx.quoted_subject or {}).get("model") or ctx.item_title
    subject_question = _subject_question(names)
    if cleaned == original and cleaned != subject_question:
        return
    question = clarification_for(pending, listing) or subject_question
    if question and not any(normalize(question) in message for message in recent):
        decision.text = question
        return
    waiting_for_answer = bool(question or (recent and not without_empty_questions(recent[-1])))
    if not waiting_for_answer:
        decision.text = None
        return
    if not groups and (item := avito_catalog.listing_query(ctx.item_title, palette)):
        groups = [[item]]
    if groups:
        revision = await avito_catalog.active_import(session, cfg.price_list)
        answer, results = await avito_basket.quote_total(session, revision, groups, palette, None, None, include_sum=False)
        decision.text = answer
        decision.source = "catalog"
        decision.search = avito_quotes.quote_trace(results, True)
        decision.price_reply = bool(results)
        decision.quoted_subject = {**avito_quotes.quoted_subject(decision.search), "basket": avito_basket.dump_groups(groups)}
    else:
        decision.text = "Пришлите название модели или ссылку на объявление, и я проверю её по прайсу."


async def _understand_turn(cfg: AvitoBotConfig, ctx: ChatContext, pending: str) -> avito_catalog.SearchIntent | None:
    if cfg.dialogue_engine != "agent" or not llm_settings(cfg).ready:
        return None
    try:
        async with asyncio.timeout(25):
            plan = await extract_search_intent(cfg, ctx, pending, PiiMasker(ctx.client_name), plan_dialogue=True)
    except (llm_client.LlmError, ValueError, TimeoutError) as exc:
        logger.info("avito_dialogue_plan_fallback", reason=type(exc).__name__)
        return None
    if not plan.goals:
        logger.info("avito_dialogue_plan_fallback", reason="missing_goals")
        return None
    if plan.booking_requested and not booking_consent(pending, ctx.history):
        plan.booking_requested = False
    return plan


def _reply_offer_prices(cfg: AvitoBotConfig, search: list[dict[str, Any]], basis: str) -> dict[str, list[int]]:
    card_prices: set[int] = set()
    transfer_prices: set[int] = set()
    cash_prices: set[int] = set()
    for line in basis.splitlines():
        start = 0
        for mention, amount in sorted(avito_quotes._buyer_amounts(line), key=lambda part: part[0].start()):
            prefix = normalize(line[start:mention.start()])
            if re.search(r"\b(?:картой|по карте)\b", prefix):
                card_prices.add(amount)
            elif re.search(r"\b(?:переводом|по переводу)\b", prefix):
                transfer_prices.add(amount)
            else:
                cash_prices.add(amount)
            start = mention.end()
    transfer_rate = avito_quotes.transfer_markup(avito_quotes.transfer_reply("переводом", cfg.knowledge))
    offers: dict[str, set[int]] = {}
    for row in search:
        for match in row["matches"]:
            model = match.get("model")
            if not model or not match.get("shown"):
                continue
            price = match["price_rub"]
            card = avito_quotes._card_total(price, cfg.card_markup_percent)
            amounts = {price} & cash_prices | {card} & card_prices
            if transfer_rate is not None:
                amounts |= {avito_quotes._card_total(price, transfer_rate)} & transfer_prices
            if amounts:
                offers.setdefault(model, set()).update(amounts)
    return {model: sorted(amounts) for model, amounts in offers.items()}


async def _write_customer_reply(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext, pending: str,
                                decision: Decision, plan: avito_catalog.SearchIntent) -> None:
    from src.app.core.avito_dialogue import compose

    masker = PiiMasker(ctx.client_name)
    spoken = ctx.spoken_history if ctx.spoken_history is not None else ctx.history
    history = _masked_history_for_turn(ChatContext(history=spoken), pending, masker)
    start = len(history)
    while start and history[start - 1][0] == "client":
        start -= 1
    question = "\n".join(line for _, line in history[start:])
    active_examples = await staff_examples(session)
    examples = []
    for intent in (question, *plan.goals):
        for example in pick_examples(intent, active_examples):
            if example not in examples:
                examples.append(example)
    examples = examples[:4]
    facts = decision.text or ""
    available = _dialogue_store_facts(cfg)
    policy_facts = [available[i - 1] for i in dict.fromkeys(plan.policy_refs) if i <= len(available)]
    evidence = "\n".join([facts, *(f for f in policy_facts if f not in facts)]).strip()
    if len(evidence) > 8000:
        return
    policy = "Коммерческие и справочные факты разрешено брать только из basis."
    if not cfg.allow_emoji:
        policy += " Без эмодзи."
    offers = {masker.mask(model): amounts for model, amounts in
              _reply_offer_prices(cfg, decision.search or [], facts).items()}

    async def call(messages):
        return await llm_call(cfg, messages)

    try:
        async with asyncio.timeout(65):
            answer = await compose(call=call, history=history[:start][-HISTORY_LIMIT:], pending=question,
                                   listing=masker.mask(ctx.item_title or ""), basis=masker.mask(evidence),
                                   policy=masker.mask(policy), style=masker.mask(cfg.style),
                                   examples=examples, goals=[masker.mask(goal) for goal in plan.goals], offers=offers)
    except (llm_client.LlmError, TimeoutError) as exc:
        logger.info("avito_dialogue_answer_fallback", reason=type(exc).__name__)
        answer = None
    if answer:
        clean, replaced = sanitize_reply(masker.unmask(answer))
        clean = strip_greeting(clean)
        if (clean and not replaced and not contains_payment_secret(clean)
                and not _BOOKING_CONFIRMED.search(normalize(clean)) and not _CANCEL_CONFIRMED.search(normalize(clean))
                and avito_quotes.check_financing_claims(clean).split() == clean.split()
                and without_staff_promises(clean) == clean
                and avito_quotes.remove_buyer_voice(clean, pending).split() == clean.split()):
            decision.text = clean
            decision.source = "llm"
            decision.examples_used = len(examples)
            if evidence:
                decision.quoted_subject = {**(decision.quoted_subject or {}), "dialogue_basis": evidence}
            logger.info("avito_dialogue_reply", accepted=True, goals=len(plan.goals))
            return
    logger.info("avito_dialogue_reply", accepted=False, goals=len(plan.goals), has_basis=bool(evidence))
    if not facts:
        subject = (ctx.quoted_subject or {}).get("model") or ctx.item_title
        question = clarification_for(pending, subject)
        recent = [normalize(text) for who, text in history[-8:] if who == "bot"]
        if question and not any(normalize(question) in text for text in recent):
            decision.text = question
            decision.source = "rule"
        else:
            decision.action = "silent"
            decision.reason = "Модель не дала проверяемого ответа, уточнение не определено"


async def plan_chat_reply(session: AsyncSession, cfg: AvitoBotConfig, ctx: ChatContext, pending: str,
                          rule_hits: dict[str, Any], *, item_id: int | None = None,
                          order_info: tuple[str, str] | None = None,
                          greet: bool | None = None) -> tuple[Decision, list[PlannedReply]]:
    greet = is_first_reply(ctx) if greet is None else greet
    palette = avito_catalog.import_colors(cfg.price_list)
    purchase = avito_basket.purchase_state(ctx, palette)
    decision = await _purchase_pickup_reply(session, cfg, ctx, pending, purchase, item_id, order_info)
    if (decision is None and not order_info and purchase.positions and "?" not in pending and booking_consent(pending, [])
            and not (avito_quotes.asks_card(pending) or avito_quotes.requests_delivery(pending) or avito_quotes.asks_trade_in(pending))
            and len(avito_basket.basket_segments(pending)) > 1):
        revision = await avito_catalog.active_import(session, cfg.price_list)
        compound = await avito_basket.resolve_basket_turn(session, revision, ctx, purchase, pending, palette)
        if compound and not (compound.money_question or compound.clarification):
            decision = await _answer_basket_turn(session, cfg, revision, purchase, compound, palette,
                                                 confirm_delivery_method=True)
    if decision is None:
        decision = await _pickup_booking_reply(session, cfg, ctx, pending, item_id, order_info)
    if decision is None and not order_info:
        decision = await _accept_alternative_reply(session, cfg, ctx, pending)
    plan = None
    if decision is None:
        plan = await _understand_turn(cfg, ctx, pending)
        # A failed or invalid plan should not trigger another round of calls to a failing provider.
        business_cfg = (cfg.model_copy(update={"llm_provider": "none"})
                        if not plan and cfg.dialogue_engine == "agent" and llm_settings(cfg).ready else cfg)
        decision = await decide(session, business_cfg, ctx, pending, rule_hits, item_id=item_id,
                                order_info=order_info, greet=greet, **({"planned": plan} if plan else {}))
    await _check_clarification(session, cfg, ctx, pending, decision)
    if decision.price_reply and decision.quoted_subject is None:
        decision.quoted_subject = avito_quotes.quoted_subject(decision.search)
    purchase = decision.purchase_state if decision.purchase_state is not None else purchase
    previous_groups = purchase.groups
    quote_metadata = decision.quoted_subject
    explicit_groups = (quote_metadata or {}).get("basket")
    if explicit_groups is not None:
        selected = avito_basket.validate_groups(explicit_groups)
    else:
        offers = avito_basket.quoted_groups(decision.search, pending) if decision.price_reply else []
        position = decision.search[0].get("purchase_position") if len(decision.search) == 1 else None
        if position is not None and position < len(purchase.positions) and len(offers) == 1:
            selected = purchase.groups
            selected[position] = offers[0]
        else:
            selected = avito_basket.advance(purchase.groups, pending, offers)
    if decision.purchase_state is None and purchase.pickup and selected != purchase.groups:
        purchase = purchase.model_copy(update={"pickup": None})
    purchase = avito_basket.update_purchase(purchase, selected, decision.search if decision.price_reply else [])
    prior_metadata = ctx.quoted_subject or {}
    persist_purchase = (decision.price_reply or decision.purchase_state is not None or explicit_groups is not None
                        or "purchase_state" in prior_metadata or selected != previous_groups)
    if persist_purchase:
        if quote_metadata is None:
            quote_metadata = {key: value for key, value in prior_metadata.items() if key != "dialogue_basis"}
        decision.quoted_subject = {**quote_metadata, "basket": avito_basket.dump_groups(purchase.groups),
                                   "purchase_state": purchase.model_dump(mode="json", exclude_none=True)}
    exact_script = decision.source == "rule" and decision.rule and decision.rule.verbatim
    sim_comparison = any(len({match["attributes"].get("sim") for match in row["matches"]
                              if match.get("shown") and match["attributes"].get("sim")}) > 1
                         for row in decision.search)
    if (plan and decision.action == "reply" and not (decision.order or decision.cancel_order or order_info
                                                    or exact_script or plan.booking_requested or sim_comparison
                                                    or (decision.purchase_state is not None and decision.price_reply))):
        await _write_customer_reply(session, cfg, ctx, pending, decision, plan)
    if decision.order and not _BOOKING_CONFIRMED.search(normalize(decision.text or "")):
        decision.text = "\n\n".join(part for part in (decision.text, "Заявка оформлена.") if part)
    if decision.action not in ("reply", "handoff"):
        return decision, []
    if decision.action == "handoff" and not decision.text:
        if not cfg.handoff_message.strip():
            return decision, []
        decision.text = cfg.handoff_message.strip()
    if greet:
        greeting = greeting_text(cfg.greeting.strip() or DEFAULT_GREETING, cfg.persona_name)
        separator = "\n\n" if cfg.human_mode else "\n"
        body = strip_greeting(decision.text) if decision.text else ""
        trade_in_ad = is_trade_in_listing(cfg, item_id, ctx.item_title)
        notice = ("Цена в объявлении действует при сдаче устройства по trade-in."
                  if trade_in_ad and "цена в объявлении действует" not in normalize(body) else "")
        decision.text = separator.join(part for part in (greeting, notice, body) if part)
    if not decision.text:
        return decision, []
    return decision, [PlannedReply(decision.text, decision.source, decision, whole=decision.price_reply)]


async def _process_chat(chat_id: UUID, lease: datetime | None = None) -> None:
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        chat = await session.get(AvitoChat, chat_id)
        if chat is not None and lease is not None and chat.reply_due_at != lease:
            return
        # Позвали человека — бот в этом диалоге молчит, пока сотрудник не вернёт его
        if chat is None or chat.mode != "bot" or chat.needs_human or not automatic_allowed(cfg, chat):
            await clear_reply_lease(session, chat_id, lease)
            return
        state = await chat_state(session, chat)
        if not state.pending.strip():
            await clear_reply_lease(session, chat_id, lease)
            return
        if cfg.human_mode and not chat.is_simulated and cfg.avito_connected_at:
            # Как человек: сначала «прочитано», потом печатает ответ
            await avito_client.mark_read(avito_creds(cfg), chat.avito_chat_id)
        order_info = await _order_info(session, chat)
        decision, planned = await plan_chat_reply(
            session, cfg, state.ctx, state.pending, dict(chat.rule_hits or {}), item_id=chat.item_id,
            order_info=order_info, greet=not await _greeted_recently(session, chat),
        )
        await session.commit()

    push: tuple[str, str] | None = None
    read_now = False
    extra_pushes: list[tuple[str, str]] = []
    async with AsyncSessionFactory() as session:
        current_cfg = await load_config(session)
        chat = await session.get(AvitoChat, chat_id, with_for_update=True)
        if chat is not None and lease is not None and chat.reply_due_at != lease:
            return
        if chat is None or chat.mode != "bot" or chat.needs_human or not automatic_allowed(current_cfg, chat):
            await clear_reply_lease(session, chat_id, lease)
            return
        # Пока думали, покупатель дописал — новый срок уже стоит, ответим на всё сразу
        if (await chat_state(session, chat)).last_client_id != state.last_client_id:
            return
        chat.reply_due_at = None
        await _cancel_pending_bot(session, chat.id)

        if decision.cancel_order:
            cancel_push = await cancel_chat_order(session, chat, state.pending)
            if cancel_push and not chat.is_simulated:
                extra_pushes.append(cancel_push)
            saved = await _order_info(session, chat)
            if not saved or saved[1] != "cancelled":
                decision = Decision("handoff", reason="Отмена заявки не подтверждена")
                planned = []

        if decision.action == "handoff":
            chat.needs_human = True
            chat.human_reason = (decision.reason or "Нужен сотрудник")[:200]
            chat.human_question = state.pending[:500]
            if not chat.is_simulated:
                log_event(session, chat.id, "handoff", chat.human_reason)
                push = ("⚠️ Авито: нужен менеджер", f"{chat.client_name or 'Покупатель'} · {chat.item_title or ''} · {chat.human_reason}")
            read_now = not cfg.human_mode and not chat.is_simulated and bool(cfg.avito_connected_at)
            avito_chat_id = chat.avito_chat_id

        send_at = None
        base_time = _now()
        debounce = SIM_DEBOUNCE_SECONDS if chat.is_simulated else cfg.collect_messages_seconds
        for n, plan in enumerate(planned):
            text_, source, dec = plan.text, plan.source, plan.decision
            rule_id = dec.rule.id if dec and dec.rule else None
            order = dec.order if dec else None
            item_base = base_time + timedelta(milliseconds=100 * n)   # порядок: шаблон раньше ответа
            if cfg.mode == "draft" and not chat.is_simulated:
                # Черновик — одним сообщением; ответ модели разделится на части при отправке
                draft_source = "llm_open" if plan.whole and source == "llm" else source
                session.add(AvitoMessage(chat_id=chat.id, author="bot", text=text_, source=draft_source, rule_id=rule_id,
                                         order_payload=order, quoted_subject=dec.quoted_subject if dec else None,
                                         decision_trace=dec.search if dec and dec.search else None,
                                         status="draft", created_at=item_base))
                continue
            # Пауза «печати»: первое сообщение — после паузы решения, следующее — после набора своего текста
            if send_at is None:
                own_delay = dec.delay_seconds if dec else typing_delay(text_, cfg.reply_delay_min, cfg.reply_delay_max)
                delay = min(own_delay, SIMULATED_MAX_DELAY) if chat.is_simulated else own_delay
                send_at = _now() + timedelta(seconds=max(0, delay - debounce))
            else:
                send_at += timedelta(seconds=_next_part_delay(cfg, text_, chat.is_simulated))
            parts = planned_parts(cfg, plan)
            for i, part in enumerate(parts):
                if i:
                    send_at += timedelta(seconds=_next_part_delay(cfg, part, chat.is_simulated))
                message = _part_message(chat.id, part, i, len(parts), source, rule_id, order,
                                        "scheduled", send_at, item_base)
                if dec and i == 0:
                    message.quoted_subject = dec.quoted_subject
                    message.decision_trace = dec.search or None
                session.add(message)
        await session.commit()

    if read_now:   # позвали человека — сообщение покупателя отмечаем прочитанным
        try:
            await avito_client.mark_read(avito_creds(cfg), avito_chat_id)
        except Exception:  # noqa: BLE001
            pass
    for title, body in extra_pushes:
        await send_push_to_all(title, body, url="/app", tag=f"avito-order-{chat_id}", kind="avito")
    if push:
        await send_push_to_all(push[0], push[1], url=f"/admin?tab=avito&chat={chat_id}", tag=f"avito-{chat_id}",
                               kind="avito_error")


def planned_parts(cfg: AvitoBotConfig, plan: PlannedReply) -> list[str]:
    if plan.whole or (plan.decision and (plan.decision.order or (plan.decision.quoted_subject or {}).get("dialogue_basis"))):
        return [plan.text]
    return _parts(cfg, plan.text, plan.source)


def _parts(cfg: AvitoBotConfig, text_: str, source: str | None = "llm") -> list[str]:
    """На короткие сообщения делим только ответы модели. Шаблон и скрипты магазина уходят
    целиком — как они написаны, с пустыми строками внутри."""
    return (split_reply(text_) or [text_]) if cfg.human_mode and source == "llm" else [text_]


def _next_part_delay(cfg: AvitoBotConfig, part: str, simulated: bool) -> int:
    """Пауза перед следующим сообщением: человек допечатывает его."""
    if simulated:
        return 1
    return typing_delay(part, 2, max(4, min(cfg.reply_delay_max, 25)))


def _part_message(chat_id: UUID, text_: str, index: int, total: int, source: str | None, rule_id: UUID | None,
                  order: dict | None, status: str, send_at: datetime | None,
                  base_time: datetime | None = None) -> AvitoMessage:
    """Правило засчитывается по первой части, бронь оформляется после последней.
    created_at растёт на миллисекунду с каждой частью — по нему соблюдается порядок отправки."""
    return AvitoMessage(chat_id=chat_id, author="bot", text=text_, source=source,
                        rule_id=rule_id if index == 0 else None,
                        order_payload=order if index == total - 1 else None,
                        status=status, send_at=send_at,
                        created_at=(base_time or _now()) + timedelta(milliseconds=index))


async def create_test_order() -> Order:
    """Тестовая заявка с Авито: появится в «Заказах» и PWA с пометкой «Заявка с Авито» и пушем,
    остаток не списывает. Создаёт тренировочный диалог, из которого «пришла» заявка."""
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        products = (await session.scalars(
            select(Product).join(AvitoItemLink, AvitoItemLink.product_id == Product.id)
            .where(Product.is_active.is_(True))
            .order_by(Product.is_featured.desc(), Product.updated_at.desc())
        )).unique()
        import_id = await avito_catalog.active_import(session, cfg.price_list)
        match = None
        for product in products:
            price = await booking_price(session, import_id, product, avito_catalog.import_colors(cfg.price_list))
            if price is not None:
                match = product, price
                break
        if match is None:
            raise ActionError("Нет привязанной карточки с точной ценой из прайса")
        product, price = match
        chat = AvitoChat(id=uuid4(), avito_chat_id=f"sim-{uuid4().hex[:12]}", is_simulated=True,
                         client_name="Тестовый покупатель", item_title=product.name)
        session.add(chat)
        await session.flush()
        result = await create_chat_order(session, chat, {
            "product_id": str(product.id), "method": "pickup", "address": "",
            "name": "Тестов Тест Тестович", "phone": "+79990000000", "email": "", "comment": "Проверка пометки в PWA",
            "price": price, "price_source": "avito_price_list",
        })
        if isinstance(result, str):
            raise ActionError(f"Не получилось: {result}")
        chat.order_id, chat.order_number = result.id, result.order_number
        session.add(AvitoMessage(chat_id=chat.id, author="client", text="Беру, забронируйте. Тестов Тест Тестович, +79990000000",
                                 sent_at=_now()))
        _touch(chat, "Беру, забронируйте")
        await session.commit()
    await send_order_push(result)
    return result


# ── Отмена заявки ────────────────────────────────────────────────────────────

CANCELABLE = ("pending", "confirmed", "processing")
STATUS_RU = {"shipped": "отправлен", "delivered": "доставлен", "refunded": "оформлен возврат", "cancelled": "отменён"}


async def _order_info(session: AsyncSession, chat: AvitoChat) -> tuple[str, str] | None:
    if chat.order_id is None:
        return None
    order = await session.get(Order, chat.order_id)
    return (order.order_number, order.status) if order else None


async def _phrase_cancel(session: AsyncSession, chat: AvitoChat, text_: str) -> tuple[str, str] | None:
    return await cancel_chat_order(session, chat, text_) if chat.order_id and wants_cancel(text_) else None


async def cancel_chat_order(session: AsyncSession, chat: AvitoChat, customer_text: str) -> tuple[str, str] | None:
    """Покупатель отменил заявку в чате: заказ → «Отменён», в заказе — комментарий.
    Возвращает текст пуша менеджеру (None — отменять нечего).
    Отправленный или доставленный заказ не трогаем — зовём человека."""
    if chat.order_id is None:
        return None
    order = await session.get(Order, chat.order_id, with_for_update=True)
    if order is None or order.status == "cancelled":
        return None
    quote = " ".join(customer_text.split())[:200]
    who = order.customer_name or chat.client_name or "Покупатель"
    if order.status not in CANCELABLE:
        chat.needs_human = True
        state_ru = STATUS_RU.get(order.status, order.status)
        chat.human_reason = f"Просит отменить заказ {order.order_number}, а он уже {state_ru}"[:200]
        log_event(session, chat.id, "cancel_blocked", order.order_number)
        return ("Авито: просят отменить заказ", f"{order.order_number} · {who} · заказ уже {state_ru} — нужен менеджер")
    order.status = "cancelled"
    session.add(OrderComment(order_id=order.id, author_name="Авито-бот",
                             body=f"Покупатель отменил заявку в чате Авито: «{quote}»"))
    if not chat.is_simulated:
        log_event(session, chat.id, "order_cancel", f"{order.order_number} · {quote[:100]}")
    logger.info("avito_order_cancelled", order=order.order_number, chat=str(chat.id))
    return ("Заявка с Авито отменена", f"{order.order_number} · {who} · «{quote[:80]}»")


# ── Отправка ─────────────────────────────────────────────────────────────────

def order_number() -> str:
    return f"TM-{uuid4().hex[:8].upper()}"


class _GiftUow:
    """gift_product_ids из раздела GTA VI ждёт UnitOfWork — ему нужен только site_settings."""
    def __init__(self, session: AsyncSession) -> None:
        self.site_settings = SiteSettingRepository(session)


async def create_chat_order(session: AsyncSession, chat: AvitoChat, payload: dict[str, Any]) -> Order | str:
    """Сохраняет заявку из чата по актуальной цене. Остаток ведёт магазин. Строка — ошибка."""
    from src.app.api.routers.gta6 import GIFT_NAME, gift_product_ids  # поздний импорт: роутеры тянут много

    requested_items = payload["items"] if "items" in payload else [payload]
    if not isinstance(requested_items, list) or not 1 <= len(requested_items) <= 5:
        return "не удалось определить состав заявки"
    identifiers = [UUID(item["product_id"]) for item in requested_items]
    if len(set(identifiers)) != len(identifiers):
        return "в заявке повторяется одна и та же позиция"
    locked = await session.scalars(
        select(Product).where(Product.id.in_(identifiers)).order_by(Product.id).with_for_update()
    )
    products = {product.id: product for product in locked}
    cfg = await load_config(session)
    import_id = await avito_catalog.active_import(session, cfg.price_list)
    palette = avito_catalog.import_colors(cfg.price_list)
    gifts = await gift_product_ids(_GiftUow(session))  # type: ignore[arg-type]
    validated = []
    for product_id, item in zip(identifiers, requested_items, strict=True):
        product = products.get(product_id)
        if product is None or not product.is_active:
            return "товар больше не продаётся"
        exact = await price_variants_for_card(session, import_id, product, palette)
        if len(exact) != 1:
            return "не найдена точная цена в прайсе"
        if item.get("variant_key") and item["variant_key"] != exact[0].key:
            return "комплектация карточки изменилась"
        price = int(exact[0].price)
        planned_price = item.get("price") if item.get("price_source") == "avito_price_list" else None
        if planned_price is not None and Decimal(str(planned_price)) != price:
            return f"цена изменилась на {format_price(price)} ₽ — согласуйте с покупателем"
        validated.append((product, Decimal(price), GIFT_NAME if product_id in gifts else None))
    total = sum(price for _, price, _ in validated)
    pickup = payload.get("method") != "delivery"
    note = (["ТЕСТ — тренировочный диалог, остаток не списан, заказ можно удалить."] if chat.is_simulated else []) + [
            f"Заявка из Авито по объявлению «{chat.item_title or 'объявление'}»"
            + (f", покупатель в Авито: {chat.client_name}" if chat.client_name else "") + ".",
            "Самовывоз." if pickup else "Доставка.",
            payload.get("comment") or "",
            f"Переписка: {settings.PUBLIC_SITE_URL.rstrip('/')}/admin?tab=avito&chat={chat.id}"]
    order = Order(
        order_number=order_number(),
        source="avito",
        customer_name=payload.get("name") or chat.client_name or "Покупатель с Авито",
        customer_email=payload.get("email") or "",
        customer_phone=payload.get("phone") or None,
        shipping_address=("Самовывоз: " if pickup else "") + (payload.get("address") or ""),
        shipping_city="Москва",
        subtotal=total, discount_amount=Decimal("0"), shipping_cost=Decimal("0"), total_amount=total,
        is_preorder=any(product.is_preorder for product, _, _ in validated),
        gift=GIFT_NAME if any(gift for _, _, gift in validated) else None,
        customer_note=" ".join(x for x in note if x).strip(),
    )
    session.add(order)
    await session.flush()
    session.add_all(OrderItem(order_id=order.id, product_id=product.id, product_name=product.name, product_sku=product.sku,
                              quantity=1, unit_price=price, total_price=price, gift=gift)
                    for product, price, gift in validated)
    await session.flush()
    await session.refresh(order, attribute_names=["items", "comments"])
    return order


async def _send(cfg: AvitoBotConfig, chat: AvitoChat, msg: AvitoMessage, session: AsyncSession | None = None) -> str | None:
    """Отправить в Авито (тренировочные — только в базу). None — успех, иначе текст ошибки."""
    if chat.is_simulated:
        return None
    try:
        resp = await avito_client.send_text(avito_creds(cfg), chat.avito_chat_id, msg.text)
    except avito_client.SendUnconfirmed:
        if msg.send_started_at is not None:
            raise
        return "Авито не подтвердил отправку. Проверьте переписку перед повтором."
    except avito_client.AvitoError as exc:
        return str(exc)[:300]
    sent_id = str(resp.get("id")) if resp.get("id") else None
    # Сообщение уже ушло — запись в базу не должна упасть из-за id, иначе обработчик отправит его ещё раз.
    # id мог успеть записаться из эха вебхука в чужую строку — тогда просто не храним его здесь.
    if sent_id and session is not None:
        taken = await session.execute(select(AvitoMessage.id).where(AvitoMessage.avito_message_id == sent_id))
        if taken.first():
            sent_id = None
    msg.avito_message_id = sent_id
    return None


async def _verify_outgoing(session: AsyncSession, cfg: AvitoBotConfig, chat: AvitoChat, msg: AvitoMessage) -> bool:
    if msg.avito_message_id:
        return True
    try:
        recent = await avito_client.list_messages(avito_creds(cfg), chat.avito_chat_id)
    except avito_client.AvitoError:
        return False
    possible = []
    for remote in recent:
        message_id = remote.get("id")
        created = remote.get("created")
        own = remote.get("direction") == "out" or avito_client.same_id(remote.get("author_id"), cfg.avito_user_id)
        if (message_id and own and isinstance(created, (int, float))
                and int(msg.send_started_at.timestamp()) <= created <= msg.send_started_at.timestamp() + 45
                and (remote.get("content") or {}).get("text") == msg.text):
            possible.append(str(message_id))
    if len(possible) != 1 or await session.scalar(select(AvitoMessage.id).where(
        AvitoMessage.avito_message_id == possible[0]
    )):
        return False
    msg.avito_message_id = possible[0]
    return True


async def deliver_message(session: AsyncSession, cfg: AvitoBotConfig, chat: AvitoChat, msg: AvitoMessage) -> tuple[str | None, Order | None]:
    """Фиксирует заявку, отправляет сообщение и засчитывает правило. Возвращает (ошибка, заказ)."""
    if not automatic_allowed(cfg, chat):
        msg.status = "discarded"
        return "Автоответы по объявлению отключены", None
    order = None
    if msg.order_payload:
        # Блокировка диалога и фиксация заявки до отправки позволяют безопасно повторить
        # отправку при сетевой ошибке без второй заявки.
        chat = await session.get(AvitoChat, chat.id, with_for_update=True)
        chat_id, message_id = chat.id, msg.id
        try:
            if chat.order_id is None:
                result = await create_chat_order(session, chat, msg.order_payload)
                if isinstance(result, str):
                    chat.needs_human = True
                    chat.human_reason = f"Бронь не оформилась: {result}"[:200]
                    msg.status = "failed"
                    msg.error = chat.human_reason
                    return msg.error, None
                order = result
                chat.order_id = order.id
                chat.order_number = order.order_number
                msg.order_payload = {**msg.order_payload, "saved_order_id": str(order.id)}
                if not chat.is_simulated:
                    names = ", ".join(item.product_name for item in order.items)
                    log_event(session, chat.id, "order", f"{order.order_number} · {names}")
            elif msg.order_payload.get("saved_order_id") != str(chat.order_id):
                chat.needs_human = True
                chat.human_reason = "Бронь не оформлена: в диалоге уже есть заявка"
                msg.status = "failed"
                msg.error = chat.human_reason
                return msg.error, None
            await session.commit()
        except Exception:
            logger.exception("avito_bot_order_save_failed", chat_id=str(chat_id))
            await session.rollback()
            msg = await session.get(AvitoMessage, message_id, with_for_update=True)
            chat = await session.get(AvitoChat, chat_id, with_for_update=True)
            chat.needs_human = True
            chat.human_reason = "Бронь не оформилась: ошибка сохранения"
            msg.status = "failed"
            msg.error = chat.human_reason
            return msg.error, None
        # После фиксации проверяем, что сотрудник или покупатель не отменил сообщение.
        cfg = await load_config(session, lock="read")
        chat = await session.get(AvitoChat, chat_id, with_for_update=True)
        msg = await session.get(AvitoMessage, message_id, with_for_update=True)
        if msg is None or chat is None:
            raise ActionError("Сообщение или диалог удалены")
        if msg.status not in ("draft", "scheduled"):
            return "Сообщение отменено", order
        saved_order = await session.get(Order, chat.order_id)
        if saved_order is None or saved_order.status == "cancelled":
            msg.status = "discarded"
            return "Заявка отменена до отправки", order
    if not automatic_allowed(cfg, chat):
        msg.status = "discarded"
        return "Автоответы по объявлению отключены", order
    if chat.is_simulated:
        error = await _send(cfg, chat, msg, session)
    else:
        try:
            if msg.send_started_at is not None:
                if msg.status == "draft" and _now() - msg.send_started_at < timedelta(seconds=60):
                    return "Отправка уже выполняется. Проверьте статус через минуту.", order
                raise avito_client.SendUnconfirmed()
            chat_id, message_id = chat.id, msg.id
            msg.send_started_at = _now()
            await session.commit()
            cfg = await load_config(session, lock="read")
            chat = await session.get(AvitoChat, chat_id, with_for_update=True, populate_existing=True)
            msg = await session.get(AvitoMessage, message_id, with_for_update=True, populate_existing=True)
            if msg is None or chat is None:
                raise ActionError("Сообщение или диалог удалены")
            if msg.status not in ("draft", "scheduled"):
                return "Сообщение отменено до отправки", order
            if not automatic_allowed(cfg, chat):
                msg.status = "discarded"
                return "Сообщение отменено до отправки", order
            error = await _send(cfg, chat, msg, session)
        except avito_client.SendUnconfirmed:
            error = None
            if not await _verify_outgoing(session, cfg, chat, msg):
                error = "Авито не подтвердил отправку. Проверьте переписку перед повтором."
                msg.status = "failed"
                msg.error = error
                chat.needs_human = True
                chat.human_reason = error
                log_event(session, chat.id, "send_failed", error)
                await session.flush()
                await _cancel_pending_bot(session, chat.id)
                return error, order
        msg.send_started_at = None
    if error:
        return error, order
    msg.status = "sent"
    msg.sent_at = _now()
    msg.error = None
    _touch(chat, msg.text)
    if msg.rule_id is not None:
        hits = dict(chat.rule_hits or {})
        hits[str(msg.rule_id)] = int(hits.get(str(msg.rule_id), 0)) + 1
        chat.rule_hits = hits
        await session.execute(update(AvitoBotRule).where(AvitoBotRule.id == msg.rule_id).values(hits=AvitoBotRule.hits + 1))
    return None, order


async def deliver_due_message(message_id: UUID) -> None:
    """Отправка одного запланированного сообщения (обработчик уже взял его в работу)."""
    push: tuple[str, str] | None = None
    order: Order | None = None
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session, lock="read")
        chat_id = await session.scalar(select(AvitoMessage.chat_id).where(AvitoMessage.id == message_id))
        chat = await session.get(AvitoChat, chat_id, with_for_update=True) if chat_id else None
        msg = await session.get(AvitoMessage, message_id, with_for_update=True)
        if msg is None or msg.status != "scheduled":
            return
        if chat is None or chat.mode != "bot":
            msg.status = "discarded"
            await session.commit()
            return
        # Части ответа уходят строго по порядку: если предыдущая ещё не ушла (например, ждёт
        # повтора после ошибки), эта ждёт её
        earlier = (await session.execute(
            select(func.max(AvitoMessage.send_at)).where(
                AvitoMessage.chat_id == chat.id, AvitoMessage.status == "scheduled",
                AvitoMessage.created_at < msg.created_at, AvitoMessage.id != msg.id)
        )).scalar()
        if earlier is not None:
            msg.send_at = max(earlier, _now()) + timedelta(seconds=2)
            await session.commit()
            return
        error, order = await deliver_message(session, cfg, chat, msg)
        if error and msg.status in ("failed", "discarded"):
            if chat.needs_human:
                push = ("Авито: проверьте диалог", f"{chat.client_name or 'Покупатель'} · {chat.human_reason}")
        elif error:
            msg.attempts += 1
            msg.error = error
            if msg.attempts < SEND_RETRIES:
                msg.send_at = _now() + timedelta(seconds=15 * msg.attempts)
            else:
                msg.status = "failed"
                chat.needs_human = True
                chat.human_reason = "Не удалось отправить ответ в Авито"
                log_event(session, chat.id, "send_failed", error)
                push = ("⚠️ Авито: ответ не отправился", f"{chat.client_name or 'Покупатель'}: {error[:120]}")
        elif chat.needs_human and chat.human_reason and chat.human_reason.startswith("Бронь"):
            push = ("⚠️ Авито: бронь не оформилась", f"{chat.client_name or 'Покупатель'} · {chat.human_reason}")
        await session.commit()
        chat_id = chat.id
        if chat.is_simulated:
            push = None
    if order is not None:
        await send_order_push(order)
    if push:
        await send_push_to_all(push[0], push[1], url=f"/admin?tab=avito&chat={chat_id}", tag=f"avito-{chat_id}",
                               kind="avito_error")


def _touch(chat: AvitoChat, text_: str) -> None:
    chat.last_message_text = text_[:300]
    chat.last_message_at = _now()


# ── Входящие ─────────────────────────────────────────────────────────────────

def _system_patterns(cfg: AvitoBotConfig) -> list[str]:
    return [p.strip() for p in cfg.system_patterns.splitlines() if p.strip()]


async def enqueue_webhook(session: AsyncSession, payload: dict[str, Any]) -> None:
    body = payload.get("payload")
    if not isinstance(body, dict) or body.get("type") not in (None, "message"):
        return
    value = body.get("value")
    if not isinstance(value, dict) or not value.get("chat_id"):
        return
    chat_id = str(value["chat_id"])
    if len(chat_id) > 120:
        return
    identity = [chat_id, str(value["id"])] if value.get("id") else value
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    await session.execute(insert(AvitoWebhookEvent).values(key=key, chat_id=chat_id, payload=payload).on_conflict_do_nothing())


async def claim_webhook_events(limit: int) -> list[tuple[str, dict]]:
    async with AsyncSessionFactory.begin() as session:
        result = await session.execute(text(
            "UPDATE avito_webhook_events SET due_at = now() + interval '3 minutes' WHERE key IN ("
            " SELECT e.key FROM avito_webhook_events e WHERE e.due_at <= now()"
            " AND NOT EXISTS (SELECT 1 FROM avito_webhook_events prior WHERE prior.chat_id = e.chat_id"
            "                 AND (prior.created_at, prior.key) < (e.created_at, e.key))"
            " ORDER BY e.created_at, e.key LIMIT :limit FOR UPDATE OF e SKIP LOCKED) RETURNING key, payload"
        ), {"limit": limit})
        return [(row.key, row.payload) for row in result]


async def process_webhook_event(key: str, payload: dict) -> None:
    await handle_webhook(payload)
    async with AsyncSessionFactory.begin() as session:
        await session.execute(delete(AvitoWebhookEvent).where(AvitoWebhookEvent.key == key))


async def handle_webhook(payload: dict[str, Any]) -> None:
    body = (payload or {}).get("payload") or {}
    value = body.get("value") or {}
    if body.get("type") not in (None, "message") or not value.get("chat_id"):
        return
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        await session.commit()
    kind = classify_avito_message(value, cfg.avito_user_id, _system_patterns(cfg))
    if kind is None:
        return
    await update_health(last_webhook_at=_now().isoformat())
    # user_id в сообщении — наш аккаунт, которому принадлежит чат: по нему и узнаём свои сообщения
    account_id = value.get("user_id")
    await handle_incoming(str(value["chat_id"]), str(value.get("id") or "") or None, value.get("author_id"), kind[1],
                          system=kind[0] == "system", account_id=account_id,
                          own=avito_client.same_id(value.get("author_id"), account_id) or None)


GREET_EVERY = timedelta(hours=24)


async def _greeted_recently(session: AsyncSession, chat: AvitoChat) -> bool:
    """В новом диалоге представляемся, даже если уже писали покупателю по другому объявлению."""
    since = _now() - GREET_EVERY
    res = await session.execute(
        select(AvitoMessage.id).where(
            AvitoMessage.chat_id == chat.id, AvitoMessage.author.in_(("bot", "staff")),
            AvitoMessage.status == "sent", AvitoMessage.created_at >= since,
        ).limit(1)
    )
    return res.first() is not None


async def _import_history(session: AsyncSession, cfg: AvitoBotConfig, chat: AvitoChat, account_id: Any,
                          skip_id: str | None) -> None:
    """Новый для бота чат мог начаться в Авито раньше: подтягиваем последние сообщения, чтобы бот
    видел разговор и не повторял приветствие в том же чате."""
    creds = avito_creds(cfg)
    try:
        creds.user_id = int(account_id) if account_id not in (None, "") else creds.user_id
        messages = await avito_client.list_messages(creds, chat.avito_chat_id, limit=30)
    except (avito_client.AvitoError, TypeError, ValueError) as exc:
        logger.warning("avito_history_import_failed", chat=chat.avito_chat_id, error=str(exc)[:200])
        return
    for m in sorted(messages, key=lambda x: x.get("created") or 0):
        mid = str(m.get("id") or "") or None
        if not mid or mid == skip_id:
            continue
        kind = classify_avito_message(m, creds.user_id, _system_patterns(cfg))
        if kind is None:
            continue
        direction = m.get("direction")
        own = direction == "out" if direction in ("in", "out") else avito_client.same_id(m.get("author_id"), creds.user_id)
        author = "system" if kind[0] == "system" else ("staff" if own else "client")
        created = datetime.fromtimestamp(int(m.get("created") or 0), tz=timezone.utc) if m.get("created") else _now()
        session.add(AvitoMessage(chat_id=chat.id, avito_message_id=mid, author=author, text=kind[1],
                                 source="avito" if author != "client" else None, sent_at=created, created_at=created))
    await session.flush()


async def _fill_meta(cfg: AvitoBotConfig, chat: AvitoChat, account_id: Any) -> None:
    """Ник покупателя и объявление. Пробуем при каждом сообщении, пока не получится."""
    creds = avito_creds(cfg)
    try:
        creds.user_id = int(account_id) if account_id not in (None, "") else creds.user_id
    except (TypeError, ValueError):
        pass
    try:
        meta = avito_client.chat_meta(await avito_client.get_chat(creds, chat.avito_chat_id), creds.user_id)
    except avito_client.AvitoError as exc:
        logger.warning("avito_chat_meta_failed", chat=chat.avito_chat_id, error=str(exc))
        return
    for k, v in meta.items():
        if v is not None:
            setattr(chat, k, v)


async def handle_incoming(avito_chat_id: str, avito_message_id: str | None, author_id: int | None, text_: str,
                          system: bool = False, account_id: Any = None, own: bool | None = None) -> bool:
    """Сохраняет сообщение. True — оно новое (не дубль). system — служебное сообщение Авито:
    сохраняем для сотрудников, но бот на него не отвечает и не учитывает в разговоре."""
    cancel_push = None
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        # Both the webhook and polling can deliver the same chat, including the first message.
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:chat_key, 0))"),
                              {"chat_key": f"avito-incoming:{avito_chat_id}"})
        if avito_message_id:
            exists = await session.execute(select(AvitoMessage.id).where(AvitoMessage.avito_message_id == avito_message_id))
            if exists.first():
                return False
        chat = (await session.execute(
            select(AvitoChat).where(AvitoChat.avito_chat_id == avito_chat_id).with_for_update()
        )).scalar_one_or_none()
        new_chat = chat is None
        if chat is None:
            chat = AvitoChat(id=uuid4(), avito_chat_id=avito_chat_id)
            session.add(chat)
        if (not chat.client_name or chat.item_id is None or not chat.item_title) and avito_creds(cfg).ready and not chat.is_simulated:
            await _fill_meta(cfg, chat, account_id or cfg.avito_user_id)
        await session.flush()
        if new_chat and avito_creds(cfg).ready and cfg.avito_connected_at:
            await _import_history(session, cfg, chat, account_id or cfg.avito_user_id, avito_message_id)

        if system:
            session.add(AvitoMessage(chat_id=chat.id, avito_message_id=avito_message_id, author="system",
                                     text=text_, source="avito", sent_at=_now()))
            await session.commit()
            return False

        if own is None:
            own = avito_client.same_id(author_id, account_id) or avito_client.same_id(author_id, cfg.avito_user_id)
        if own:
            # Эхо нашего же ответа (id ещё не успели записать) — просто привязываем id
            echo = (await session.execute(
                select(AvitoMessage).where(
                    AvitoMessage.chat_id == chat.id, AvitoMessage.author.in_(("bot", "staff")),
                    AvitoMessage.status == "sent", AvitoMessage.avito_message_id.is_(None), AvitoMessage.text == text_,
                ).order_by(AvitoMessage.created_at.desc()).limit(1)
            )).scalar_one_or_none()
            if echo is not None:
                echo.avito_message_id = avito_message_id
                await session.commit()
                return False
            # Сотрудник ответил прямо из приложения Авито — диалог ведёт человек, ответ идёт в обучение
            state = await chat_state(session, chat)
            await _learn(session, chat, state, text_)
            await _cancel_pending_bot(session, chat.id)
            session.add(AvitoMessage(chat_id=chat.id, avito_message_id=avito_message_id, author="staff",
                                     text=text_, source="avito", sent_at=_now()))
            if cfg.staff_takes_over:
                chat.mode = "human"
                chat.needs_human = False
                chat.reply_due_at = None
            _touch(chat, text_)
            await session.commit()
            return True

        await _cancel_pending_bot(session, chat.id)
        session.add(AvitoMessage(chat_id=chat.id, avito_message_id=avito_message_id, author="client", text=text_, sent_at=_now()))
        _touch(chat, text_)
        if not chat.opted_out and wants_opt_out(text_):
            chat.opted_out = True
            log_event(session, chat.id, "opt_out", text_[:200])
        # Явная отмена заявки — сразу, даже если бот выключен или диалог ведёт сотрудник
        if listing_allowed(cfg, chat.item_id):
            cancel_push = await _phrase_cancel(session, chat, text_)
        if chat.mode == "bot" and not chat.needs_human and automatic_allowed(cfg, chat):
            chat.reply_due_at = _now() + timedelta(seconds=cfg.collect_messages_seconds)
        else:
            chat.reply_due_at = None
        await session.commit()
    if cancel_push:
        await send_push_to_all(cancel_push[0], cancel_push[1], url="/app", tag=f"avito-order-{avito_chat_id}", kind="avito")
    return True


async def poll_unread() -> int:
    """Догонялка: забирает свежие непрочитанные сообщения через API, если вебхук их не донёс."""
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        await session.commit()
    if not (cfg.enabled and cfg.avito_connected_at):
        return 0
    creds = avito_creds(cfg)
    since = max(cfg.avito_connected_at, _now() - POLL_WINDOW)
    caught = 0
    try:
        for chat in (await avito_client.list_chats(creds, unread_only=True))[:30]:
            chat_id = str(chat.get("id") or "")
            if not chat_id:
                continue
            for m in sorted(await avito_client.list_messages(creds, chat_id), key=lambda x: x.get("created") or 0):
                created = datetime.fromtimestamp(int(m.get("created") or 0), tz=timezone.utc)
                kind = classify_avito_message(m, cfg.avito_user_id, _system_patterns(cfg))
                if created < since or kind is None:
                    continue
                direction = m.get("direction")
                if await handle_incoming(chat_id, str(m.get("id") or "") or None, m.get("author_id"), kind[1],
                                         system=kind[0] == "system", account_id=cfg.avito_user_id,
                                         own=(direction == "out") if direction in ("in", "out") else None):
                    caught += 1
    except avito_client.AvitoError as exc:
        await update_health(last_poll_at=_now().isoformat(), last_poll_error=str(exc)[:200])
        await alert("poll", "Авито-бот: нет доступа к Авито", str(exc)[:150])
        return 0
    await update_health(last_poll_at=_now().isoformat(), last_poll_error=None,
                        caught_by_poll=lambda v: int(v or 0) + caught)
    if caught:
        logger.warning("avito_bot_poll_caught", count=caught)
    return caught


async def simulate(text_: str, chat_id: UUID | None, client_name: str, item_title: str | None, item_price: str | None) -> UUID:
    """Тренировочный диалог в админке: всё как в жизни, но в Авито ничего не уходит."""
    async with AsyncSessionFactory() as session:
        chat = await session.get(AvitoChat, chat_id) if chat_id else None
        if chat is None or not chat.is_simulated:
            chat = AvitoChat(id=uuid4(), avito_chat_id=f"sim-{uuid4().hex[:12]}", is_simulated=True,
                             client_name=client_name, item_title=item_title, item_price=item_price,
                             item_id=await test_item_id(session, item_title))
            session.add(chat)
            await session.flush()
        await _cancel_pending_bot(session, chat.id)
        session.add(AvitoMessage(chat_id=chat.id, author="client", text=text_, sent_at=_now()))
        _touch(chat, text_)
        await _phrase_cancel(session, chat, text_)   # как в настоящем чате
        if chat.mode == "bot" and not chat.needs_human:
            chat.reply_due_at = _now() + timedelta(seconds=SIM_DEBOUNCE_SECONDS)
        cid = chat.id
        await session.commit()
    return cid


# ── Напоминания ──────────────────────────────────────────────────────────────

async def claim_reminder_chats(cfg: AvitoBotConfig, limit: int = 10) -> list[UUID]:
    """Диалоги, где последнее слово за нами, покупатель молчит дольше заданного, но не дольше окна.
    Отметка reminder_sent_at ставится сразу — второй раз диалог не рассматривается."""
    async with AsyncSessionFactory() as session:
        res = await session.execute(text(
            "UPDATE avito_chats SET reminder_sent_at = now() WHERE id IN ("
            " SELECT c.id FROM avito_chats c"
            " WHERE c.reminder_sent_at IS NULL AND c.mode = 'bot' AND NOT c.needs_human AND c.order_id IS NULL"
            "   AND c.reply_due_at IS NULL AND (c.is_simulated OR (:live AND"
            "            (:all_items OR c.item_id = ANY(CAST(:item_ids AS bigint[])))))"
            "   AND c.last_message_at <= now() - make_interval(mins => :after)"
            "   AND c.last_message_at >= now() - make_interval(hours => :window)"
            "   AND (SELECT m.author || ':' || coalesce(m.source, '') FROM avito_messages m"
            "        WHERE m.chat_id = c.id AND m.status = 'sent' AND m.author <> 'system' ORDER BY m.created_at DESC LIMIT 1)"
            "       IN ('bot:rule', 'bot:llm', 'bot:catalog', 'staff:staff', 'staff:avito')"  # после рассылки не напоминаем
            "   AND EXISTS (SELECT 1 FROM avito_messages m WHERE m.chat_id = c.id AND m.author = 'client')"
            "   AND NOT EXISTS (SELECT 1 FROM avito_messages m WHERE m.chat_id = c.id AND m.status IN ('draft', 'scheduled'))"
            " ORDER BY c.last_message_at LIMIT :limit FOR UPDATE SKIP LOCKED) RETURNING id"
        ), {"live": cfg.enabled, "all_items": cfg.listing_scope == "all", "item_ids": cfg.allowed_listing_ids, "after": cfg.reminder_after_minutes, "window": cfg.reminder_window_hours, "limit": limit})
        ids = [row[0] for row in res.all()]
        await session.commit()
    return ids


async def run_reminders() -> int:
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        await session.commit()
    if not cfg.reminders_enabled or not in_window(_now(), cfg.reminder_from, cfg.reminder_to):
        return 0
    done = 0
    for chat_id in await claim_reminder_chats(cfg):
        try:
            done += await process_reminder(chat_id, cfg)
        except Exception as exc:  # noqa: BLE001
            logger.exception("avito_bot_reminder_failed", chat_id=str(chat_id), error=str(exc))
    return done


async def process_reminder(chat_id: UUID, cfg: AvitoBotConfig) -> int:
    async with AsyncSessionFactory() as session:
        chat = await session.get(AvitoChat, chat_id)
        if chat is None or not automatic_allowed(cfg, chat):
            return 0
        import_id = await avito_catalog.active_import(session, cfg.price_list)
        items = await avito_catalog.listing_items(session, import_id, chat.item_title, avito_catalog.import_colors(cfg.price_list))
        state = await chat_state(session, chat)
        last_client = next((t for a, t in reversed(state.ctx.history) if a == "client"), "")
        text_: str | None = None
        reason: str | None = None
        if is_refusal(last_client):
            reason = "покупатель отказался"
        elif cfg.reminder_use_llm and llm_settings(cfg).ready:
            masker = PiiMasker(chat.client_name)
            ctx = ChatContext(chat.item_title, chat.item_price, None, [(a, masker.mask(t)) for a, t in state.ctx.history])
            try:
                raw = await llm_call(cfg, build_reminder_messages(
                    PromptConfig(cfg.persona_name, cfg.style, avito_quotes.current_payment_knowledge(cfg.knowledge), cfg.handoff_topics), ctx,
                    price_lines(items), _now()))
                verdict = parse_llm_answer(raw)
                text_ = without_staff_promises(masker.unmask(verdict.reply)) or None
                reason = None if text_ else (verdict.reason or "модель решила не напоминать")
            except llm_client.LlmError as exc:
                reason = f"модель не ответила: {exc}"
        else:
            text_ = render_reminder(cfg.reminder_template, chat.item_title, chat.client_name)

        if text_:
            text_, unknown, _ = checked_reply_prices(cfg, text_, chat.item_title, items=items,
                authored_terms="" if cfg.reminder_use_llm and llm_settings(cfg).ready else cfg.reminder_template)
            if unknown:
                text_, reason = None, "Цена в напоминании не подтверждена прайсом"
        if not text_:
            if not chat.is_simulated:
                log_event(session, chat.id, "reminder_skip", reason)
            await session.commit()
            return 0
        msg = AvitoMessage(chat_id=chat.id, author="bot", text=text_, source="reminder")
        if cfg.mode == "draft" and not chat.is_simulated:
            msg.status = "draft"
        else:
            msg.status = "scheduled"
            msg.send_at = _now()
        session.add(msg)
        if not chat.is_simulated:
            log_event(session, chat.id, "reminder", text_[:120])
        await session.commit()
    return 1


# ── Рассылки ─────────────────────────────────────────────────────────────────

# Ошибки «не у покупателя, а у нас»: ключи, подключение, сеть — рассылка встаёт на паузу, получатели ждут
_PAUSE_PROBLEMS = ("токен", "не подключён", "Нет связи", "401", "403", "429")


async def broadcast_step() -> bool:
    """Одно сообщение одной идущей рассылки, если подошла её очередь. True — что-то сделали."""
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        res = await session.execute(text(
            "UPDATE avito_broadcasts SET next_send_at = now() + make_interval(secs => :iv) WHERE id = ("
            " SELECT id FROM avito_broadcasts WHERE status = 'sending' AND (next_send_at IS NULL OR next_send_at <= now())"
            " ORDER BY started_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id"
        ), {"iv": cfg.broadcast_interval_seconds})
        bid = res.scalar()
        if bid is None:
            await session.commit()
            return False
        b = await session.get(AvitoBroadcast, bid)
        rec = (await session.execute(
            select(AvitoBroadcastRecipient)
            .where(AvitoBroadcastRecipient.broadcast_id == bid, AvitoBroadcastRecipient.status == "pending")
            .limit(1).with_for_update(skip_locked=True)
        )).scalar_one_or_none()
        if rec is None:
            b.status = "done"
            b.finished_at = _now()
            await session.commit()
            logger.info("avito_broadcast_done", id=str(bid), sent=b.sent, failed=b.failed)
            return True
        chat = await session.get(AvitoChat, rec.chat_id)
        if chat is None or chat.opted_out:
            rec.status = "skipped"
            rec.error = "покупатель просил не писать" if chat else "диалог удалён"
            b.skipped += 1
            b.next_send_at = _now()  # пропуск не тратит паузу
            await session.commit()
            return True
        msg = AvitoMessage(chat_id=chat.id, author="staff", text=render_template(b.text, chat.item_title, chat.client_name),
                           source="broadcast")
        error = await _send(cfg, chat, msg, session)
        if error:
            rec.status = "failed"
            rec.error = error[:300]
            b.failed += 1
            stuck = any(p in error for p in _PAUSE_PROBLEMS)
            if stuck:
                rec.status = "pending"   # этого получателя попробуем снова после возобновления
                b.failed -= 1
            if stuck or (b.failed >= 3 and b.sent == 0):
                # Авито не пускает или всё подряд падает — нет смысла жечь остальных получателей
                b.status = "paused"
                await session.commit()
                await alert("broadcast", "Рассылка на паузе", f"«{b.title}»: {error[:120]}")
                return True
        else:
            msg.status = "sent"
            msg.sent_at = _now()
            session.add(msg)
            _touch(chat, msg.text)
            chat.last_broadcast_at = _now()
            rec.status = "sent"
            rec.sent_at = _now()
            b.sent += 1
        await session.commit()
    return True


async def create_broadcast(title: str, text_: str, chat_ids: list[UUID], created_by: str | None) -> UUID:
    async with AsyncSessionFactory() as session:
        chats = (await session.execute(select(AvitoChat.id, AvitoChat.opted_out).where(AvitoChat.id.in_(chat_ids)))).all()
        ok = [cid for cid, opted in chats if not opted]
        if not ok:
            raise ActionError("Некому отправлять: выбранные покупатели просили не писать или диалоги удалены")
        b = AvitoBroadcast(title=title.strip() or text_.strip()[:60], text=text_.strip(), total=len(ok), created_by=created_by)
        session.add(b)
        await session.flush()
        session.add_all(AvitoBroadcastRecipient(broadcast_id=b.id, chat_id=cid) for cid in ok)
        await session.commit()
        return b.id


async def set_broadcast_status(broadcast_id: UUID, action: str) -> None:
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        b = await session.get(AvitoBroadcast, broadcast_id, with_for_update=True)
        if b is None:
            raise ActionError("Рассылка не найдена")
        if action == "start":
            if b.status not in ("draft", "paused"):
                raise ActionError("Рассылку уже нельзя запустить")
            live = (await session.execute(
                select(func.count()).select_from(AvitoBroadcastRecipient)
                .join(AvitoChat, AvitoChat.id == AvitoBroadcastRecipient.chat_id)
                .where(AvitoBroadcastRecipient.broadcast_id == b.id, AvitoBroadcastRecipient.status == "pending",
                       AvitoChat.is_simulated.is_(False))
            )).scalar_one()
            if live and not cfg.avito_connected_at:
                raise ActionError("Сначала подключите Авито в настройках бота")
            b.status = "sending"
            b.started_at = b.started_at or _now()
            b.next_send_at = _now()
        elif action == "pause":
            if b.status != "sending":
                raise ActionError("Рассылка сейчас не идёт")
            b.status = "paused"
        elif action == "cancel":
            if b.status in ("done", "cancelled"):
                raise ActionError("Рассылка уже завершена")
            b.status = "cancelled"
            b.finished_at = _now()
            await session.execute(
                update(AvitoBroadcastRecipient)
                .where(AvitoBroadcastRecipient.broadcast_id == b.id, AvitoBroadcastRecipient.status == "pending")
                .values(status="skipped", error="рассылка отменена")
            )
        await session.commit()


async def set_opt_out(chat_id: UUID, value: bool) -> None:
    async with AsyncSessionFactory() as session:
        chat = await session.get(AvitoChat, chat_id)
        if chat is None:
            raise ActionError("Диалог не найден")
        chat.opted_out = value
        await session.commit()


# ── Действия сотрудника ──────────────────────────────────────────────────────

class ActionError(Exception):
    pass


async def _learn(session: AsyncSession, chat: AvitoChat, state: ChatState, answer: str, bot_answer: str | None = None) -> None:
    """Learn from edited drafts; a follow-up to an already delivered reply needs staff review."""
    if not answer.strip() or chat.is_simulated:
        return
    question = state.pending.strip()
    bot_answer = bot_answer if bot_answer is not None else state.bot_draft
    active = True
    if not question and not bot_answer:
        turns = state.ctx.spoken_history if state.ctx.spoken_history is not None else state.ctx.history
        start = len(turns)
        while start and turns[start - 1][0] == "bot":
            start -= 1
        if start == len(turns):
            return
        buyer_start = start
        while buyer_start and turns[buyer_start - 1][0] == "client":
            buyer_start -= 1
        question = "\n".join(t for _, t in turns[buyer_start:start])
        bot_answer = "\n".join(t for _, t in turns[start:])
        active = False
    if not question or not (bot_answer or chat.needs_human or chat.human_question):
        return
    if bot_answer and bot_answer.strip() == answer.strip():
        return  # сотрудник согласился с ботом — учить нечему
    session.add(AvitoBotExample(question=question[:2000], bot_answer=bot_answer, answer=answer.strip(),
                                item_title=chat.item_title, chat_id=chat.id, is_active=active))
    chat.human_question = None


async def staff_send(chat_id: UUID, text_: str) -> None:
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session)
        chat = await session.get(AvitoChat, chat_id, with_for_update=True)
        if chat is None:
            raise ActionError("Диалог не найден")
        state = await chat_state(session, chat)
        msg = AvitoMessage(chat_id=chat.id, author="staff", text=text_, source="staff")
        error = await _send(cfg, chat, msg, session)
        if error:
            raise ActionError(error)
        await _learn(session, chat, state, text_)
        await _cancel_pending_bot(session, chat.id)
        msg.status = "sent"
        msg.sent_at = _now()
        session.add(msg)
        chat.mode = "human"
        chat.needs_human = False
        chat.human_reason = None
        chat.reply_due_at = None
        _touch(chat, text_)
        await session.commit()


async def approve_draft(message_id: UUID, text_: str | None, confirm_order: bool = False) -> None:
    order: Order | None = None
    async with AsyncSessionFactory() as session:
        cfg = await load_config(session, lock="read")
        chat_id = await session.scalar(select(AvitoMessage.chat_id).where(AvitoMessage.id == message_id))
        chat = await session.get(AvitoChat, chat_id, with_for_update=True) if chat_id else None
        msg = await session.get(AvitoMessage, message_id, with_for_update=True)
        if chat is None or msg is None or msg.status != "draft":
            raise ActionError("Черновик уже отправлен или устарел")
        original = msg.text
        edited = bool(text_ and text_.strip() != msg.text)
        if msg.order_payload and not confirm_order and not edited:
            raise ActionError("Для этого черновика отдельно подтвердите оформление брони")
        if confirm_order and (not msg.order_payload or edited):
            raise ActionError("Бронь подтверждается только по исходному черновику")
        if edited:
            if msg.order_payload and _BOOKING_CONFIRMED.search(normalize(text_)):
                raise ActionError("Уберите из текста подтверждение брони или оформите её из исходного черновика")
            state = await chat_state(session, chat)
            msg.text = text_.strip()
            msg.source = "staff"
            msg.quoted_subject = None
            msg.order_payload = None
            msg.decision_trace = None
            await _learn(session, chat, state, msg.text, bot_answer=original)
        # Как человек: первая часть уходит сейчас, остальные — следом, с паузой «печати»
        parts = [msg.text] if msg.order_payload or (msg.quoted_subject or {}).get("dialogue_basis") else _parts(cfg, msg.text, msg.source)
        if msg.source == "llm_open":
            msg.source = "llm"
        order_payload = msg.order_payload
        msg.text = parts[0]
        if len(parts) > 1:
            msg.order_payload = None
        error, order = await deliver_message(session, cfg, chat, msg)
        if error:
            if msg.status in ("failed", "discarded"):
                await session.commit()
            else:
                await session.rollback()
            if order is not None:
                await send_order_push(order)
            raise ActionError(error)
        msg.created_at = _now()
        send_at = _now()
        for i, part in enumerate(parts[1:], 1):
            send_at += timedelta(seconds=_next_part_delay(cfg, part, chat.is_simulated))
            session.add(_part_message(chat.id, part, i, len(parts), msg.source, None, order_payload, "scheduled",
                                      send_at, msg.created_at))
        await session.commit()
    if order is not None:
        await send_order_push(order)


async def discard_message(message_id: UUID) -> None:
    async with AsyncSessionFactory() as session:
        msg = await session.get(AvitoMessage, message_id, with_for_update=True)
        if msg is None or msg.status not in ("draft", "scheduled"):
            raise ActionError("Сообщение уже отправлено или отменено")
        msg.status = "discarded"
        await session.commit()


async def set_mode(chat_id: UUID, mode: str) -> None:
    async with AsyncSessionFactory() as session:
        chat = await session.get(AvitoChat, chat_id, with_for_update=True)
        if chat is None:
            raise ActionError("Диалог не найден")
        chat.mode = mode
        chat.needs_human = False
        chat.human_reason = None
        if mode == "human":
            await _cancel_pending_bot(session, chat.id)
            chat.reply_due_at = None
        else:
            # Вернули боту — если покупатель ждёт ответа, бот подумает над ним сейчас
            state = await chat_state(session, chat)
            chat.reply_due_at = _now() if state.pending.strip() else None
        await session.commit()


# ── Счётчики ─────────────────────────────────────────────────────────────────

async def chat_counts(session: AsyncSession) -> tuple[int, int, int]:
    total = (await session.execute(select(func.count(AvitoChat.id)))).scalar_one()
    human = (await session.execute(select(func.count(AvitoChat.id)).where(AvitoChat.needs_human.is_(True)))).scalar_one()
    drafts = (await session.execute(select(func.count(func.distinct(AvitoMessage.chat_id))).where(AvitoMessage.status == "draft"))).scalar_one()
    return total, human, drafts


async def draft_chat_ids(session: AsyncSession) -> set[UUID]:
    res = await session.execute(select(AvitoMessage.chat_id).where(AvitoMessage.status == "draft").distinct())
    return set(res.scalars().all())


async def queue_sizes(session: AsyncSession) -> tuple[int, int]:
    replies = (await session.execute(select(func.count(AvitoChat.id)).where(AvitoChat.reply_due_at.is_not(None)))).scalar_one()
    sends = (await session.execute(select(func.count(AvitoMessage.id)).where(AvitoMessage.status == "scheduled"))).scalar_one()
    return replies, sends


# ── Очередь для обработчика: взять в работу атомарно (несколько процессов не возьмут одно и то же) ──

async def clear_reply_lease(session: AsyncSession, chat_id: UUID, lease: datetime | None) -> None:
    if lease is not None:
        await session.execute(update(AvitoChat).where(AvitoChat.id == chat_id, AvitoChat.reply_due_at == lease)
                              .values(reply_due_at=None))
        await session.commit()


async def claim_due_chats(limit: int = 5, lease_seconds: int = 180) -> list[tuple[UUID, datetime]]:
    async with AsyncSessionFactory() as session:
        res = await session.execute(text(
            "UPDATE avito_chats SET reply_due_at = now() + make_interval(secs => :lease) WHERE id IN ("
            " SELECT id FROM avito_chats WHERE reply_due_at <= now() ORDER BY reply_due_at"
            " LIMIT :limit FOR UPDATE SKIP LOCKED) RETURNING id, reply_due_at"
        ), {"limit": limit, "lease": lease_seconds})
        claims = [(row.id, row.reply_due_at) for row in res.all()]
        await session.commit()
    return claims


async def claim_due_messages(limit: int = 10, lease_seconds: int = 60) -> list[UUID]:
    """Сдвигаем send_at на время аренды: если процесс упадёт посреди отправки, сообщение вернётся в очередь."""
    async with AsyncSessionFactory() as session:
        res = await session.execute(text(
            "UPDATE avito_messages SET send_at = now() + make_interval(secs => :lease) WHERE id IN ("
            " SELECT id FROM avito_messages WHERE status = 'scheduled' AND send_at <= now() ORDER BY send_at"
            " LIMIT :limit FOR UPDATE SKIP LOCKED) RETURNING id"
        ), {"limit": limit, "lease": lease_seconds})
        ids = [row[0] for row in res.all()]
        await session.commit()
    return ids
