"""Run after Alembic upgrade against an isolated PostgreSQL database.

The database must be named takesmart_avito_test. Avito and the LLM are stubbed.
"""
from __future__ import annotations

import json
import asyncio
import os
import sys
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from sqlalchemy import func, select, update
from fastapi import BackgroundTasks, HTTPException, Request, Response
from httpx import ASGITransport, AsyncClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.app import app
from src.app.core import avito_bot_service as bot, avito_catalog as catalog, avito_client
from src.app.api.routers.avito_bot import (
    PriceApplyIn, PriceUpdateIn, connect, get_settings, list_listings, price_list_apply, price_list_preview, price_list_undo,
    put_settings,
    test_chat as preview_reply,
)
from src.app.database.models.avito_bot import AvitoChat, AvitoItemLink, AvitoMessage, AvitoWebhookEvent
from src.app.database.models.avito_catalog import imports, variants
from src.app.database.models.admin import Admin
from src.app.database.models.order import Order
from src.app.database.models.product import Product
from src.app.database.models.product_variant import ProductVariant
from src.app.database.session import AsyncSessionFactory, engine
from src.app.schemas.avito_bot import AvitoBotConfig, AvitoBotConfigIn, TestIn as PreviewInput
from src.app.schemas.order import OrderCreate

PRICE = """
Samsung S26 Ultra 16 256 Black 2 SIM — 80 000 ₽
Samsung S26 Ultra 16/256 Silver 2 SIM — 81 000 ₽
Samsung S26 Ultra 12/512 Black SIM + eSIM — 83 000 ₽
iPhone 17 Pro 256 Orange SIM+eSIM — 99 000 ₽
!|Dyson|vacuum|V15 Detect|50000|да|{"color":"yellow","kit":"absolute"}
!|Dyson|vacuum|V15 Detect|45000|да|{"color":"yellow","kit":"animal"}
iPhone Duo 256 GB White eSIM — 219 990 ₽
iPhone Duo 512 GB White eSIM — 239 990 ₽
iPhone Duo 512 GB Black eSIM — 234 990 ₽
iPhone Duo 1 TB White eSIM — 264 990 ₽
iPhone Duo 1 TB Black eSIM — 259 990 ₽
"""
SAMSUNG = "Samsung Galaxy S26 Ultra 16/256 Black 2 SIM"
IPHONE = "iPhone 17 Pro 256 Orange SIM+eSIM"


@unittest.skipUnless(
    os.environ.get("TAKESMART_CATALOG_INTEGRATION") == "1"
    and engine.url.database == "takesmart_avito_test" and engine.url.host in ("127.0.0.1", "localhost"),
    "requires an isolated local PostgreSQL database named takesmart_avito_test",
)
class CatalogIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await engine.dispose()

    async def save(self, cfg):
        async with AsyncSessionFactory() as session:
            # This suite checks the original catalog/action contracts, including zero model calls.
            # The default multi-stage provider contract is exercised in test_avito_dialogue_flow.
            await bot.save_config(session, cfg.model_copy(update={"dialogue_engine": "classic"}))
            await session.commit()

    async def test_current_price_from_listing_and_partial_tablet_model(self):
        # The 11-inch Wi-Fi price and the silver Mac price are from the audited December 3 import.
        price = "\n".join((
            "@|103990|MacBook Air 13 M5 16/512 ГБ, Silver|16/512 ГБ|Silver|серебристый|Индия|||",
            "@|78990|iPad Air 11 M4 2026 Wi-Fi 256 ГБ, Starlight|256 ГБ|Starlight|сияющая звезда||||",
            "@|100990|iPad Air 11 M4 2026 LTE 256 ГБ, Starlight|256 ГБ|Starlight|сияющая звезда||||",
            "@|97990|iPad Air 13 M4 2026 Wi-Fi 256 ГБ, Starlight|256 ГБ|Starlight|сияющая звезда||||",
            "@|96990|iPad Air 11 M4 2026 Wi-Fi 512 ГБ, Starlight|512 ГБ|Starlight|сияющая звезда||||",
        ))
        await self.save(AvitoBotConfig(price_list=price))
        ipad = "iPad Air 11 (M4, 2026) 256 ГБ Wi-Fi Starlight"
        mac = "MacBook Air 13 M5 2026 16/512Gb Silver"
        cases = (
            (mac, "Добрый день, цена актуальная?", "103 990 ₽", "91 990 ₽"),
            (ipad, "Добрый вечер, какая цена на iPad Air m4 256 ?", "78 990 ₽", "100 990 ₽"),
            (ipad, "Какая цена на iPad Air M4 512?", "96 990 ₽", "78 990 ₽"),
            (ipad, "Какая цена на iPad Air 13 M4 256 Wi-Fi?", "97 990 ₽", "78 990 ₽"),
        )
        for listing, question, expected, forbidden in cases:
            with self.subTest(question=question):
                result = await preview_reply(PreviewInput(item_title=listing, text=question))
                reply = result.messages[0].text
                self.assertIn(expected, reply)
                self.assertNotIn(forbidden, reply)
                self.assertEqual(result.search[0]["status"], "exact")
        ambiguous = await preview_reply(PreviewInput(item_title=mac, text="Какая цена на iPad Air M4 256?"))
        self.assertIn("размер экрана", ambiguous.messages[0].text)
        self.assertIn("11", ambiguous.messages[0].text)
        self.assertIn("13", ambiguous.messages[0].text)
        self.assertNotIn("103 990", ambiguous.messages[0].text)

    async def test_interpreted_price_only_question_does_not_generate_a_second_sales_answer(self):
        await self.save(AvitoBotConfig(price_list=PRICE, llm_provider="deepseek", llm_api_key="qa"))
        understood = {"price_requested": True, "catalog_only": True, "queries": [{
            "brand": "Samsung", "category": "smartphone", "model": "Galaxy S26 Ultra",
            "attributes": {"storage_gb": 256, "ram_gb": 16, "color": "black", "sim": "two_physical"},
        }]}
        model = AsyncMock(side_effect=[json.dumps(understood)])
        with patch.object(bot, "llm_call", new=model):
            result = await preview_reply(PreviewInput(item_title=SAMSUNG, text="Какой бюджет закладывать на покупку?"))
        self.assertEqual(result.source, "catalog")
        self.assertIn("80 000 ₽", result.messages[0].text)
        self.assertEqual(result.messages[0].text.count("80 000 ₽"), 1)
        model.assert_awaited_once()

    async def test_customer_correction_keeps_their_colour_and_the_reason_for_the_correction(self):
        listing = "iPhone 18 Pro Max 256 ГБ eSIM"
        await self.save(AvitoBotConfig(price_list=(
            "iPhone 18 Pro Max 256 ГБ Black eSIM — 117 990 ₽\n"
            "iPhone 18 Pro Max 256 ГБ Burgundy eSIM — 120 990 ₽"), llm_provider="deepseek", llm_api_key="qa"))
        past = [{"author": "client", "text": "Нужен бордовый"}, {"author": "bot", "text": "Чёрный стоит 117 990 ₽."}]
        correction = "Вы просили бордовый, а я назвал цену чёрного."
        for question in ("Вы опять посчитали чёрный. Я же просил бордовый. Сколько картой?",
                         "Я же просил бордовый, а вы опять посчитали чёрный. Сколько картой?"):
            async def model(_cfg, messages):
                if messages[0]["content"].startswith("Извлеки поисковые"):
                    return '{"queries":[]}'
                self.assertEqual(messages[-1]["content"], question)
                self.assertIn({"role": "assistant", "content": past[-1]["text"]}, messages)
                return json.dumps({"reply": correction}, ensure_ascii=False)

            with self.subTest(question=question), patch.object(bot, "llm_call", new=model):
                result = await preview_reply(PreviewInput(item_title=listing, text=question, history=past))
                answer = "\n".join(message.text for message in result.messages)
                self.assertEqual(result.action, "reply")
                self.assertIn(correction, answer)
                self.assertIn("140 348 ₽", answer)
                self.assertNotIn("136 868", answer)

    async def test_gift_exchange_answer_survives_unnecessary_model_handoff(self):
        await self.save(AvitoBotConfig(price_list=PRICE, llm_provider="deepseek", llm_api_key="qa"))
        question = "Сколько стоит оранжевый? В подарок беру. А если цвет не понравится, можно поменять?"
        policy = "Обмен подарка только из-за цвета заранее подтвердить не могу."

        async def model(_cfg, messages):
            if messages[0]["content"].startswith("Извлеки поисковые"):
                return '{"queries":[]}'
            self.assertEqual(messages[-1]["content"], question)
            return json.dumps({"reply": policy + " Уточню у коллеги.", "handoff": True})

        with patch.object(bot, "llm_call", new=model):
            result = await preview_reply(PreviewInput(item_title=IPHONE, text=question))
        answer = "\n".join(message.text for message in result.messages)
        self.assertIn("99 000 ₽", answer)
        self.assertIn(policy, answer)
        self.assertNotIn("коллег", answer)
        self.assertEqual(result.action, "reply")

    async def test_disputed_amount_without_two_figures_asks_one_specific_question(self):
        await self.save(AvitoBotConfig(price_list=PRICE, llm_provider="deepseek", llm_api_key="qa"))
        clarification = "Какие две суммы вы сравниваете?"
        model = AsyncMock(return_value=json.dumps({"queries": [], "clarification": clarification,
                                                    "price_requested": True, "needs_explanation": True}))
        with patch.object(bot, "llm_call", new=model):
            result = await preview_reply(PreviewInput(item_title=IPHONE, text="Опять какая-то другая сумма",
                                        history=[{"author": "bot", "text": "Сумма зависит от варианта и способа оплаты."}]))
        self.assertEqual([msg.text for msg in result.messages], [clarification])
        model.assert_awaited_once()

    async def test_confirm_card_total_after_a_saved_black_quote_and_confirmed_burgundy_choice(self):
        listing = "iPhone 18 Pro Max 256 ГБ eSIM"
        await self.save(AvitoBotConfig(price_list=(
            "iPhone 18 Pro Max 256 ГБ Black eSIM — 117 990 ₽\n"
            "iPhone 18 Pro Max 256 ГБ Burgundy eSIM — 120 990 ₽")))
        black = await preview_reply(PreviewInput(item_title=listing, text="Чёрный на 256 почём?"))
        self.assertIn("117 990 ₽", black.messages[0].text)
        self.assertTrue(black.messages[0].quoted_subject)
        question = "136.868 это стоимость с учетом оплаты через терминал без trade-in, верно?"
        selection = "IPhone 18 Pro Max, 256 ГБ, цвет бургунди, eSIM"
        for author in ("staff", "bot"):
            with self.subTest(author=author):
                history = [{"author": "client", "text": "Чёрный на 256 почём?"},
                           {"author": "bot", **black.messages[0].model_dump()},
                           {"author": "client", "text": selection},
                           {"author": author, "text": "Да, данный цвет в наличии"}]
                result = await preview_reply(PreviewInput(item_title=listing, text=question, history=history))
                self.assertEqual(result.search[0]["query"]["attributes"]["color"], "burgundy")
                self.assertTrue(result.messages[0].text.startswith("Нет,"))
                self.assertIn("140 348 ₽", result.messages[0].text)
                self.assertNotIn("136 868 ₽", result.messages[0].text)
        earlier = [{"author": "client", "text": selection}, {"author": "bot", "text": "Да, данный цвет в наличии"}]
        saved = [{"author": "client", "text": "Чёрный на 256 почём?"}, {"author": "bot", **black.messages[0].model_dump()}]
        for history in (
            [*earlier, *saved],
            [*saved, {"author": "client", "text": selection}, {"author": "bot", "text": "Такого цвета нет."}],
            [*saved, {"author": "client", "text": "Сдаю свой бордовый iPhone 14"}, earlier[1]],
        ):
            result = await preview_reply(PreviewInput(item_title=listing, text=question, history=history))
            self.assertEqual(result.search[0]["query"]["attributes"]["color"], "black")
            self.assertTrue(result.messages[0].text.startswith("Да,"))
            self.assertIn("136 868 ₽", result.messages[0].text)

    async def test_confirm_final_amount_for_selected_sim_after_complaint(self):
        listing = "iPhone 17 Pro 256 ГБ, Blue"
        await self.save(AvitoBotConfig(price_list=(
            "iPhone 17 Pro 256 ГБ Blue eSIM — 98 990 ₽\n"
            "iPhone 17 Pro 256 ГБ Blue SIM + eSIM — 101 990 ₽")))
        initial = await preview_reply(PreviewInput(item_title=listing, text="Синий на 256 по чём?"))
        offer = initial.messages[0]
        self.assertIn("98 990 ₽", offer.text)
        self.assertIn("101 990 ₽", offer.text)
        for stated, expected in (("101 990", "Да,"), ("98 990", "Нет,")):
            with self.subTest(stated=stated):
                question = (f"Вы мне опять про адрес. Мне нужна обычная симка. Так {stated} — окончательно, да? "
                            "Одной фразой, пожалуйста.")
                result = await preview_reply(PreviewInput(item_title=listing, text=question, history=[
                    {"author": "client", "text": "Синий на 256 по чём?"}, {"author": "bot", **offer.model_dump()},
                ]))
                self.assertEqual(result.search[0]["query"]["attributes"]["sim"], "has_physical")
                self.assertEqual(len(result.messages), 1)
                answer = result.messages[0].text
                self.assertTrue(answer.startswith(expected), answer)
                self.assertEqual(answer.count("101 990 ₽"), 1)
                self.assertNotIn("98 990", answer)
                self.assertNotIn("адрес", answer.lower())
                self.assertEqual(len(answer.splitlines()), 1, answer)

    async def test_webhook_deduplication_and_reply_lease_recovery(self):
        external = f"integration-{uuid4()}"
        message_id = str(uuid4())
        payload = {"payload": {"type": "message", "value": {"id": message_id, "chat_id": external,
                   "author_id": 999, "type": "text", "content": {"text": "По чём?"}}}}
        await self.save(AvitoBotConfig(enabled=True, mode="auto", collect_messages_seconds=0, price_list=PRICE))
        async with AsyncSessionFactory.begin() as session:
            session.add(AvitoChat(avito_chat_id=external, item_title=SAMSUNG))
            secret = (await bot.load_config(session)).webhook_secret
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as http:
            self.assertEqual((await http.post("/api/v1/avito-bot/webhook/wrong-secret", json=payload)).status_code, 404)
            for _ in range(2):
                response = await http.post(f"/api/v1/avito-bot/webhook/{secret}", json=payload)
                self.assertEqual(response.json(), {"ok": True})
            system_payload = {"payload": {"type": "message", "value": {"id": str(uuid4()), "chat_id": external,
                              "type": "system", "content": {"text": "Служебное сообщение"}}}}
            await http.post(f"/api/v1/avito-bot/webhook/{secret}", json=system_payload)
        claims = await bot.claim_webhook_events(10)
        self.assertEqual(len(claims), 1)
        self.assertEqual(await bot.claim_webhook_events(10), [])
        async with AsyncSessionFactory.begin() as session:
            await session.execute(update(AvitoWebhookEvent).values(due_at=bot._now() - timedelta(seconds=1)))
        self.assertEqual(await bot.claim_webhook_events(10), claims)
        await bot.process_webhook_event(*claims[0])
        subsequent = await bot.claim_webhook_events(10)
        self.assertEqual([event for _, event in subsequent], [system_payload])
        await bot.process_webhook_event(*subsequent[0])
        with patch.object(bot, "send_push_to_all", new=AsyncMock()):
            await bot.handle_webhook(payload)
        async with AsyncSessionFactory.begin() as session:
            chat = await session.scalar(select(AvitoChat).where(AvitoChat.avito_chat_id == external))
            chat_id = chat.id
            self.assertEqual(await session.scalar(select(func.count()).select_from(AvitoMessage).where(
                AvitoMessage.chat_id == chat_id, AvitoMessage.author == "client")), 1)
        expired = dict(await bot.claim_due_chats(100))[chat_id]
        self.assertNotIn(chat_id, dict(await bot.claim_due_chats(100)))
        async with AsyncSessionFactory.begin() as session:
            chat = await session.get(AvitoChat, chat_id)
            chat.reply_due_at = bot._now() - timedelta(seconds=1)
        fresh = dict(await bot.claim_due_chats(100))[chat_id]
        await bot._process_chat(chat_id, expired)
        await bot._process_chat(chat_id, fresh)
        async with AsyncSessionFactory() as session:
            self.assertIsNone((await session.get(AvitoChat, chat_id)).reply_due_at)
            answer = await session.scalar(select(AvitoMessage).where(
                AvitoMessage.chat_id == chat_id, AvitoMessage.status == "scheduled"))
            self.assertIn("80 000 ₽", answer.text)
            self.assertEqual(answer.decision_trace[0]["status"], "exact")

    async def test_physical_sim_and_trade_in_listing_in_preview(self):
        price = PRICE + "\nSamsung S26 Ultra 12/512 Black eSIM — 79 000 ₽"
        await self.save(AvitoBotConfig(enabled=True, price_list=price, trade_in_listing_ids=[123]))
        first = await preview_reply(PreviewInput(text="Только с физической SIM. Сколько за 256?", item_title=SAMSUNG, item_id=123))
        answer = first.messages[0]
        self.assertIn("Цена в объявлении действует при сдаче устройства по trade-in.", answer.text)
        self.assertIn("80 000 ₽", answer.text)
        self.assertEqual(answer.quoted_subject["attributes"]["sim"], "has_physical")
        second = await preview_reply(PreviewInput(text="А на 512?", item_title=SAMSUNG, item_id=123,
            history=[{"author": "client", "text": "Только с физической SIM. Сколько за 256?"},
                     {"author": "bot", **answer.model_dump()}]))
        self.assertIn("83 000 ₽", second.messages[0].text)
        self.assertNotIn("79 000 ₽", second.messages[0].text)
        self.assertNotIn("Цена в объявлении действует", second.messages[0].text)
        self.assertEqual(second.search[0]["query"]["required"], ["sim"])
        self.assertEqual(second.search[0]["query"]["attributes"]["sim"], "has_physical")

    async def test_ordinal_selects_the_option_that_was_displayed(self):
        await self.save(AvitoBotConfig(enabled=True, price_list=PRICE))
        first = await preview_reply(PreviewInput(text="Сколько стоит белый iPhone Duo?"))
        answer = first.messages[0]
        shown = [line for line in answer.text.splitlines() if "₽" in line]
        self.assertEqual(len(shown), 3)
        next_answer = await preview_reply(PreviewInput(text="А у второго?", history=[
            {"author": "client", "text": "Сколько стоит белый iPhone Duo?"}, {"author": "bot", **answer.model_dump()},
        ]))
        self.assertEqual([line for line in next_answer.messages[0].text.splitlines() if "₽" in line], [shown[1]])
        self.assertEqual(next_answer.search[0]["query"]["reference"], "conversation")

    async def test_booking_rechecks_retail_price_and_requires_separate_draft_approval(self):
        await self.save(AvitoBotConfig(enabled=True, mode="draft", price_list="Dyson HS08 Ceramic Pink — 34 990 ₽"))
        async with AsyncSessionFactory.begin() as session:
            product = Product(name="Dyson HS08 Ceramic Pink", slug=f"booking-{uuid4()}", price=1, stock_quantity=0)
            chat = AvitoChat(avito_chat_id=f"integration-{uuid4()}")
            session.add_all([product, chat])
            await session.flush()
            pid, cid = product.id, chat.id
            draft = AvitoMessage(chat_id=cid, author="bot", status="draft", text="Заявка оформлена.",
                quoted_subject={"dialogue_basis": "Заявка оформлена."},
                order_payload={"product_id": str(pid), "product_name": product.name, "price": 34000,
                               "price_source": "avito_price_list"})
            session.add(draft)
            await session.flush()
            mid = draft.id
        with patch.object(bot, "_send", new=AsyncMock(return_value=None)) as send:
            with self.assertRaisesRegex(bot.ActionError, "отдельно подтвердите"):
                await bot.approve_draft(mid, None)
            with self.assertRaisesRegex(bot.ActionError, "Уберите из текста подтверждение"):
                await bot.approve_draft(mid, "Заявка оформлена. Хорошего дня!")
            with self.assertRaisesRegex(bot.ActionError, "цена изменилась на 34 990 ₽"):
                await bot.approve_draft(mid, None, confirm_order=True)
            send.assert_not_awaited()
            async with AsyncSessionFactory.begin() as session:
                self.assertIsNone((await session.get(AvitoChat, cid)).order_id)
                draft = await session.get(AvitoMessage, mid)
                draft.status = "draft"
            await bot.approve_draft(mid, "Спасибо, давайте уточним детали.")
            send.assert_awaited_once()
        async with AsyncSessionFactory() as session:
            self.assertIsNone((await session.get(AvitoChat, cid)).order_id)
            edited = await session.get(AvitoMessage, mid)
            self.assertIsNone(edited.order_payload)
            self.assertIsNone(edited.quoted_subject)
            state = await bot.chat_state(session, await session.get(AvitoChat, cid))
            self.assertEqual(state.ctx.history[-1], ("staff", "Спасибо, давайте уточним детали."))
            self.assertEqual(state.ctx.history, state.ctx.spoken_history)

    async def test_uncertain_send_uses_avito_history_and_never_reposts(self):
        cfg = AvitoBotConfig(enabled=True, mode="auto", avito_user_id=42)
        await self.save(cfg)
        with (patch.object(bot, "_send", new=AsyncMock(side_effect=avito_client.SendUnconfirmed())) as send,
              patch.object(bot, "send_push_to_all", new=AsyncMock()),
              patch.object(avito_client, "list_messages", new=AsyncMock()) as remote):
            for was_sent in (True, False):
                async with AsyncSessionFactory.begin() as session:
                    chat = AvitoChat(avito_chat_id=f"integration-{uuid4()}")
                    session.add(chat)
                    await session.flush()
                    msg = AvitoMessage(chat_id=chat.id, author="bot", status="scheduled", text="Цена из прайса",
                                       send_at=bot._now(), send_started_at=bot._now())
                    session.add(msg)
                    await session.flush()
                    cid, mid = chat.id, msg.id
                    remote.return_value = ([{"id": str(uuid4()), "author_id": 42, "direction": "out",
                                            "created": int(msg.send_started_at.timestamp()),
                                            "content": {"text": msg.text}}] if was_sent else [])
                await bot.deliver_due_message(mid)
                await bot.deliver_due_message(mid)
                async with AsyncSessionFactory() as session:
                    self.assertEqual((await session.get(AvitoMessage, mid)).status, "sent" if was_sent else "failed")
                    self.assertEqual((await session.get(AvitoChat, cid)).needs_human, not was_sent)
            send.assert_not_awaited()

    async def test_checkout_keeps_variant_payment_and_shipping(self):
        from src.app.api.routers.orders import create_order

        async with AsyncSessionFactory.begin() as session:
            product = Product(name="Планшет для проверки корзины", slug=f"integration-{uuid4()}", price=50000, stock_quantity=0)
            session.add(product)
            await session.flush()
            red = ProductVariant(product_id=product.id, name="Красный", stock_quantity=1)
            blue = ProductVariant(product_id=product.id, name="Синий", stock_quantity=1)
            session.add_all([red, blue])
            await session.flush()
            pid, red_id, blue_id = product.id, red.id, blue.id
        body = OrderCreate(customer_name="Тестовый покупатель", customer_email="buyer@example.com",
            shipping_address="Тестовый адрес 1", shipping_city="Москва", payment_method="card", delivery_method="courier",
            expected_total=117000, items=[{"product_id": pid, "variant_id": variant_id, "quantity": 1}
                                         for variant_id in (red_id, blue_id)])
        failed = body.model_copy(update={"expected_total": 116000})
        with self.assertRaises(HTTPException) as mismatch:
            await create_order(failed, BackgroundTasks())
        self.assertEqual(mismatch.exception.status_code, 409)
        outcomes = await asyncio.gather(create_order(body, BackgroundTasks()), create_order(body, BackgroundTasks()),
                                        return_exceptions=True)
        order = next(result for result in outcomes if not isinstance(result, Exception))
        rejected = next(result for result in outcomes if isinstance(result, HTTPException))
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(order.total_amount, 117000)
        self.assertEqual(order.payment_surcharge, 16000)
        self.assertEqual(order.shipping_cost, 1000)
        self.assertEqual({line.variant_id for line in order.items}, {red_id, blue_id})
        self.assertEqual({line.product_name.split(" — ")[-1] for line in order.items}, {"Синий", "Красный"})

    async def test_checkout_preserves_the_total_displayed_in_an_old_cart(self):
        from src.app.api.routers.orders import create_order

        async with AsyncSessionFactory.begin() as session:
            product = Product(name="Товар старой корзины", slug=f"legacy-{uuid4()}", price=100000, stock_quantity=1)
            session.add(product)
            await session.flush()
            product_id = product.id
        body = OrderCreate(customer_name="Тестовый покупатель", customer_email="buyer@example.com",
            shipping_address="Тестовый адрес 1", shipping_city="Москва",
            customer_note="Оплата: Картой — к оплате 118 647 ₽ (включая налог 15% — 17 647 ₽) | Доставка: Курьер",
            items=[{"product_id": product_id, "quantity": 1}])
        order = await create_order(body, BackgroundTasks())
        self.assertEqual((order.payment_method, order.delivery_method), ("card", "courier"))
        self.assertEqual(order.total_amount, 118647)
        self.assertEqual(order.payment_surcharge, 17647)

    async def test_admin_refresh_is_single_use(self):
        from src.app.api.admin.endpoints import RefreshRequest, refresh_tokens
        from src.app.core.security import create_refresh_token

        username = f"session-{uuid4()}"
        async with AsyncSessionFactory.begin() as session:
            session.add(Admin(username=username, hashed_password="test-db-record"))
        token = create_refresh_token({"sub": username})
        self.assertNotEqual(token, create_refresh_token({"sub": username}))
        request = Request({"type": "http", "path": "/api/v1/admin/refresh", "headers": [(b"host", b"localhost")]})

        async def rotate(value):
            async with AsyncSessionFactory.begin() as session:
                response = Response()
                new = await refresh_tokens(request, response, RefreshRequest(refresh_token=value), session)
                self.assertIn("HttpOnly", response.headers["set-cookie"])
                return new

        attempts = await asyncio.gather(rotate(token), rotate(token), return_exceptions=True)
        reply = next(value for value in attempts if not isinstance(value, Exception))
        denial = next(value for value in attempts if isinstance(value, HTTPException))
        self.assertEqual(denial.status_code, 401)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as http:
            issued = await http.post("/api/v1/admin/refresh", json={"refresh_token": reply.refresh_token})
            self.assertEqual(issued.status_code, 200)
            response = await http.post("/api/v1/admin/refresh")
            self.assertEqual(response.status_code, 200)
            self.assertNotEqual(response.json()["refresh_token"], issued.json()["refresh_token"])
            self.assertEqual((await http.get("/api/v1/admin/me", headers={
                "Authorization": f"Bearer {response.json()['access_token']}",
            })).json()["username"], username)
            self.assertEqual((await http.post("/api/v1/admin/logout")).status_code, 204)
            self.assertEqual((await http.post("/api/v1/admin/refresh", json={
                "refresh_token": response.json()["refresh_token"],
            })).status_code, 401)

    async def test_routine_color_choice_and_store_visit_without_model(self):
        path = os.environ.get("TAKESMART_CATALOG_SNAPSHOT")
        price = Path(path).read_text() if path else (
            "iPhone 18 Pro Max 512 Black SIM + eSIM — 147 990 ₽\n"
            "iPhone 18 Pro Max 512 Black eSIM — 138 990 ₽\n"
            "iPhone 18 Pro Max 512 Silver SIM + eSIM — 153 990 ₽"
        )
        listing = "iPhone 18 Pro Max, 512 ГБ, SIM + eSIM"
        cfg = AvitoBotConfig(enabled=True, mode="auto", persona_name="Илья", price_list=price, llm_provider="deepseek",
                            llm_api_key="fake-test-key", pickup_address="ул. Барклая, 10, павильон А60",
                            knowledge="Работаем ежедневно с 10:30 до 20:30.")
        await self.save(cfg)
        no_model = AsyncMock(side_effect=AssertionError("routine reply must not require LLM"))
        with patch.object(bot, "llm_call", new=no_model):
            offered = await preview_reply(PreviewInput(text="че в итоге по цене ты мне скажешь на эту модель и когда можно приехать",
                                                 item_title=listing))
            self.assertEqual(offered.action, "reply", offered.reason)
            self.assertIn("147 990 ₽", offered.messages[0].text)
            self.assertIn("Наш адрес — ул. Барклая, 10, павильон А60.", offered.messages[0].text)
            self.assertIn("Работаем ежедневно с 10:30 до 20:30.", offered.messages[0].text)
            followup = await preview_reply(PreviewInput(text="мне надо черный", item_title=listing, history=[
                {"author": "client", "text": "По чём?"},
                {"author": "bot", "text": offered.messages[0].text},
            ]))
            self.assertEqual(followup.action, "reply", followup.reason)
            self.assertNotIn("могу предложить этот вариант", followup.messages[0].text.lower())
            self.assertIn("147 990 ₽", followup.messages[0].text)
            self.assertNotIn("138 990 ₽", followup.messages[0].text)
            self.assertNotIn("153 990 ₽", followup.messages[0].text)
            self.assertEqual(followup.search[0]["query"]["attributes"]["storage_gb"], 512)
            self.assertEqual(followup.search[0]["query"]["attributes"]["sim"], "physical_esim")

            unknown = await preview_reply(PreviewInput(text="мне надо черный"))
            self.assertEqual(unknown.action, "reply", unknown.reason)
            self.assertIn("какая модель вам нужна", unknown.messages[0].text)
            address = await preview_reply(PreviewInput(text="Подскажите, пожалуйста, адрес"))
            self.assertEqual(address.action, "reply", address.reason)
            self.assertIn("Наш адрес — ул. Барклая, 10, павильон А60.", address.messages[0].text)
            self.assertIn("во сколько вам удобно подъехать?", address.messages[0].text)
            colors = await preview_reply(PreviewInput(text="Какие цвета есть?", item_title=listing))
            self.assertEqual(colors.action, "reply", colors.reason)
            self.assertIn("147 990 ₽", colors.messages[0].text)
            self.assertIn("153 990 ₽", colors.messages[0].text)

            external = f"integration-{uuid4()}"
            async with AsyncSessionFactory.begin() as session:
                chat = AvitoChat(avito_chat_id=external, item_title=listing)
                session.add(chat)
                await session.flush()
                chat_id = chat.id
                session.add(AvitoMessage(chat_id=chat_id, author="bot", text=offered.messages[0].text,
                                         status="sent", sent_at=bot._now()))
            with patch.object(bot, "send_push_to_all", new=AsyncMock()) as push:
                await bot.handle_incoming(external, str(uuid4()), 999, "мне надо черный")
                await bot._process_chat(chat_id)
                push.assert_not_awaited()
            async with AsyncSessionFactory() as session:
                self.assertFalse((await session.get(AvitoChat, chat_id)).needs_human)
                planned = await session.scalar(select(AvitoMessage.text).where(
                    AvitoMessage.chat_id == chat_id, AvitoMessage.status == "scheduled",
                ))
                self.assertIn("147 990 ₽", planned)
            no_model.assert_not_awaited()

        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=[
            "Выбор вариантов в обсуждаемом объявлении.",
            '{"reply":"Подскажите, пожалуйста, какая модель вам нужна?"}',
        ])) as model:
            recovered = await preview_reply(PreviewInput(text="Я выбираю вариант"))
            self.assertEqual(recovered.action, "reply", recovered.reason)
            self.assertIn("какая модель вам нужна", " ".join(message.text for message in recovered.messages))
            self.assertEqual(model.await_count, 2)

    async def test_admin_password_changes_after_env_update(self):
        from src.app.api.admin.endpoints import authenticate_admin
        from src.app.core import admin_password
        from src.app.core.security import get_password_hash

        username = f"test-{uuid4()}"
        original = "existing-test-login"
        updated = "new-test-login"
        async with AsyncSessionFactory.begin() as session:
            session.add(Admin(username=username, hashed_password=get_password_hash(original)))
        with patch.object(admin_password.settings, "ADMIN_USERNAME", username):
            with patch.dict(os.environ, {"ADMIN_PASSWORD": "stale-test-value"}):
                await admin_password.sync_admin_password()
                await admin_password.sync_admin_password()
            async with AsyncSessionFactory() as session:
                self.assertIsNotNone(await authenticate_admin(username, original, session))
                self.assertIsNone(await authenticate_admin(username, "stale-test-value", session))
            with patch.dict(os.environ, {"ADMIN_PASSWORD": updated}):
                await admin_password.sync_admin_password()
            async with AsyncSessionFactory() as session:
                self.assertIsNone(await authenticate_admin(username, original, session))
                admin = await authenticate_admin(username, updated, session)
                self.assertIsNotNone(admin)
                current_hash = admin.hashed_password
            with patch.dict(os.environ, {"ADMIN_PASSWORD": ""}):
                await admin_password.sync_admin_password()
            async with AsyncSessionFactory() as session:
                admin = await authenticate_admin(username, updated, session)
                self.assertEqual(admin.hashed_password, current_hash)

    async def test_maks_removes_only_console_and_keeps_trade_offer_for_total(self):
        pixel = "Google Pixel 11 Pro XL 12/256 ГБ Obsidian"
        cfg = AvitoBotConfig(enabled=False, price_list=(
            pixel + " — 82 990 ₽\nPlayStation 5 Slim Disk CFI-2115A 1 ТБ — 78 990 ₽"))
        await self.save(cfg)
        history = []

        async def turn(text):
            reply = await preview_reply(PreviewInput(text=text, item_title=pixel, history=history))
            self.assertEqual(reply.action, "reply", reply.reason)
            self.assertIsNone(reply.order)
            history.append({"author": "client", "text": text})
            history.extend({"author": "bot", **message.model_dump()} for message in reply.messages)
            return "\n".join(message.text for message in reply.messages)

        both = await turn("Хочу чёрный Pixel 11 Pro XL 12/256 и ещё плойку с дисководом. Свой iPhone 14 могу сдать в зачёт?")
        self.assertIn("82 990", both)
        self.assertIn("78 990", both)
        assessment = await turn("У моего 128 гигов, аккум 99%, стекло родное, без ремонтов. Сколько дадите?")
        self.assertIn("до 15 000", assessment)
        remaining = await turn("плойку не беру, сколько в итоге?")
        self.assertTrue(remaining.startswith("Остаётся Google Pixel 11 Pro XL"), remaining)
        self.assertEqual(remaining.count("82 990 ₽"), 1)
        self.assertEqual(remaining.count("от 67 990 ₽"), 1)
        self.assertIn("iPhone 14 на 128 ГБ", remaining)
        self.assertIn("после осмотра", remaining)
        self.assertNotIn("PlayStation", remaining)
        self.assertNotIn("78 990", remaining)
        cancelled = await turn("Свой айфон не сдаю, сколько в итоге?")
        self.assertIn("82 990", cancelled)
        self.assertNotIn("67 990", cancelled)
        after = await turn("Итого сколько?")
        self.assertIn("82 990", after)
        self.assertNotIn("67 990", after)

    async def test_spoken_models_and_configuration_price_changes(self):
        price = """iPad Air 13 M4 2026 Wi-Fi 128 ГБ Blue — 86 990 ₽
iPad Air 13 M4 Wi-Fi 128 ГБ Space Gray — 79 990 ₽
iPad Air 13 M4 2026 LTE 128 ГБ Blue — 93 990 ₽
iPad Air 13 M4 2026 Wi-Fi 512 ГБ Blue — 126 990 ₽
Блок Apple 20w — 3 000 ₽
Блок Apple 35w — 4 500 ₽
AirPods 4 — 10 990 ₽
AirPods 4 ANC — 12 990 ₽
Apple Watch SE 3 40 2026 M/L Midnight — 23 990 ₽
Apple Watch SE 3 44 2025 M/L Starlight — 25 990 ₽
Dyson HS08 Ceramic Pink — 34 990 ₽
Mac mini M4 16/512 ГБ — 77 990 ₽
Mac mini M4 24/512 ГБ — 119 990 ₽
PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 78 990 ₽
Samsung Galaxy A57 5G 8/256 ГБ Gray — 35 990 ₽"""
        await self.save(AvitoBotConfig(enabled=True, price_list=price))
        for turns in (
            [("Ищу синий айпад Эйр 13 M4, вайфай, 128. Что за нал?", "86 990 ₽"),
             ("а на 512 тот же цвет?", "126 990 ₽")],
            [("Блок Apple 20w, цена?", "3 000 ₽"), ("А на 35 ватт что по цене?", "4 500 ₽")],
            [("AirPods 4 ANC, цена?", "12 990 ₽"), ("А без шумодава в какую цену?", "10 990 ₽")],
            [("Сколько стоит Apple Watch SE 3 40 мм Midnight?", "23 990 ₽"),
             ("А на 44 Starlight?", "25 990 ₽")],
            [("Сколько стоит серый Samsung Galaxy A57 8/256?", "35 990 ₽"), ("А Dyson HS08 картой?", "40 588 ₽")],
            [("По чём эта плойка с дисководом?", "78 990 ₽"),
             ("Могу в эту поставить свой диск с игрой?", "Да, это версия с дисководом.")],
            [("Лучше возьму мак мини м4 16/512. Сколько за эту версию?", "77 990 ₽"),
             ("и сколько картой за выбранный мак мини? И память какая была?", "90 468 ₽")],
        ):
            history = []
            for question, expected in turns:
                result = await preview_reply(PreviewInput(text=question, history=history, item_title=SAMSUNG))
                answer = result.messages[0].text
                self.assertIn(expected, answer, question)
                self.assertTrue(result.search and result.search[0]["status"] == "exact", question)
                history.extend([{"author": "client", "text": question}, {"author": "bot", "text": answer}])

    async def test_quote_ipad_dyson_followup_card_and_trade_in(self):
        listing = 'iPad Air (M4, 2026) 13" Wi-Fi 128 гб, «Blue»'
        price = """iPad Air 13 M4 2026 Wi-Fi 128 ГБ Blue — 86 990 ₽
iPad Air 13 M4 Wi-Fi 128 ГБ Space Gray Канада — 79 990 ₽
iPad Air 13 M4 2026 Wi-Fi 256 ГБ Blue — 97 990 ₽
iPad Air 13 M4 2026 Wi-Fi 512 ГБ Blue — 126 990 ₽
iPad Air 13 M4 2026 LTE 128 ГБ Blue — 93 990 ₽
Dyson HS08 Ceramic Pink — 34 990 ₽
Google Pixel 11 Pro XL 12/256 ГБ Fog — 82 990 ₽
Google Pixel 11 Pro XL 12/256 ГБ Obsidian — 82 990 ₽
"""
        if path := os.environ.get("TAKESMART_CATALOG_SNAPSHOT"):
            price = Path(path).read_text()
        cfg = AvitoBotConfig(enabled=True, mode="auto", persona_name="Илья", price_list=price)
        await self.save(cfg)
        call = AsyncMock(side_effect=AssertionError("grounded quotes do not require a model call"))
        with patch.object(bot, "llm_call", new=call):
            request = "по чем и хочу прямо сейчас купить, можно ли по карте? и хочу трейд ин сдать свою технику"
            first = await preview_reply(PreviewInput(text=request, item_title=listing, item_price="61990"))
            self.assertEqual(len(first.messages), 1)
            text = first.messages[0].text
            for expected in ("Илья", "86 990 ₽", "100 908 ₽", "trade-in", "состояние"):
                self.assertIn(expected, text)
            self.assertNotIn("16%", text)
            self.assertNotIn("Подскажу цену по прайсу", text)
            self.assertNotIn("61 990", text)
            self.assertNotIn("93 990", text)
            self.assertEqual(first.search[0]["status"], "exact")
            self.assertGreater(first.search[0]["matches"][0]["source_number"], 0)
            gray = await preview_reply(PreviewInput(
                text=request, item_title="iPad Air 13 (M4, 2026) Wi-Fi 128 гб, Space Gray", item_price="62990",
            ))
            gray_text = gray.messages[0].text
            self.assertEqual(gray.action, "reply", gray.reason)
            for expected in ("Илья", "79 990 ₽", "92 788 ₽", "128 ГБ", "trade-in", "состояние"):
                self.assertIn(expected, gray_text)
            self.assertNotIn("16%", gray_text)
            for unrelated in ("62 990 ₽", "86 990 ₽", "97 990 ₽", "не могу подтвердить"):
                self.assertNotIn(unrelated, gray_text)
            self.assertEqual(gray.search[0]["status"], "exact")
            self.assertIn("Space Gray", gray.search[0]["matches"][0]["source_line"])
            unavailable_color = await preview_reply(PreviewInput(
                text="по чем", item_title="iPad Air 13 (M4, 2026) Wi-Fi 256 гб, Space Gray",
            ))
            self.assertEqual(unavailable_color.search[0]["status"], "same_model")
            self.assertIn("97 990 ₽", unavailable_color.messages[0].text)
            self.assertNotIn("79 990 ₽", unavailable_color.messages[0].text)
            self.assertNotIn("86 990 ₽", unavailable_color.messages[0].text)
            async with AsyncSessionFactory() as session:
                chat = AvitoChat(avito_chat_id=f"integration-{uuid4()}", item_title=SAMSUNG)
                session.add(chat)
                await session.flush()
                session.add(AvitoMessage(chat_id=chat.id, author="bot", text="Вот предложение.",
                    quoted_subject=bot.avito_quotes.quoted_subject(first.search)))
                await session.flush()
                state = await bot.chat_state(session, chat)
                decision, _ = await bot.plan_chat_reply(session, cfg, state.ctx, "а на 512?", {})
                self.assertIn("126 990 ₽", decision.text)
                self.assertNotIn("93 990 ₽", decision.text)
                self.assertEqual(decision.search[0]["query"]["reference"], "conversation")
                context = bot.avito_quotes.quoted_subject(gray.search)
                context["attributes"] = {"color": "blue", "storage_gb": 512}
                result = await catalog.search(session, gray.search[0]["revision"], catalog.ProductQuery.model_validate(context))
                self.assertEqual(result.status, "exact")
                self.assertEqual(result.matches[0].item.price, 126990)

            dyson = await preview_reply(PreviewInput(
                text="Почём HS08 Ceramic Pink?", item_title=listing, item_price="61990",
            ))
            self.assertIn("34 990 ₽", dyson.messages[0].text)
            self.assertNotIn("86 990 ₽", dyson.messages[0].text)
            self.assertEqual(dyson.search[0]["status"], "exact")
            no_model = await preview_reply(PreviewInput(text="Сколько стоит Dyson HS99?", item_title=listing))
            self.assertNotIn("86 990", no_model.messages[0].text)

            pixel = await preview_reply(PreviewInput(
                text="по чем", item_title="Google Pixel 11 Pro XL, 12/256 ГБ, SIM + eSIM", item_price="72990",
            ))
            pixel_text = pixel.messages[0].text
            self.assertIn("82 990 ₽", pixel_text)
            self.assertIn("Тип SIM у конкретного экземпляра нужно подтвердить", pixel_text)
            self.assertNotIn("не могу подтвердить", pixel_text)
            self.assertNotIn("72 990", pixel_text)
            self.assertEqual(pixel.search[0]["matches"][0]["differences"]["sim"]["found"], None)

        await self.save(cfg.model_copy(update={"llm_provider": "deepseek", "llm_api_key": "fake-test-key"}))

        async def dyson_model(_cfg, messages):
            if messages[0]["content"].startswith("Извлеки поисковые"):
                return '{"queries":[]}'
            self.assertEqual(messages[-1]["content"], "А Dyson HS08 Ceramic Pink почём? И какая гарантия?")
            return json.dumps({"reply": "Dyson HS08 Ceramic Pink стоит 39 990 ₽, гарантия производителя — 12 месяцев. "
                                        "Цену уточню — передам менеджеру."})

        with patch.object(bot, "llm_call", new=dyson_model):
            dyson = await preview_reply(PreviewInput(text="А Dyson HS08 Ceramic Pink почём? И какая гарантия?", item_title=listing))
            self.assertEqual(dyson.action, "reply", dyson.reason)
            self.assertEqual(dyson.messages[0].text.count("34 990 ₽"), 1)
            self.assertNotIn("39 990", dyson.messages[0].text)
            self.assertNotIn("уточню", dyson.messages[0].text)
            self.assertIn("12 месяцев", dyson.messages[0].text)

    async def test_missing_sim_quotes_priced_alternative_and_answers_each_payment_question(self):
        pending = "по чем, есть ли трейдин, хочу оплатить картой, хочу кредит"
        title = "iPhone 17, 256 ГБ, eSIM"
        price = ("iPhone 17 256 ГБ Blue SIM + eSIM — 75 990 ₽\n"
                 "iPhone 17 512 ГБ Black SIM + eSIM — 70 000 ₽\n"
                 "iPhone 17 Pro 256 ГБ Blue eSIM — 90 000 ₽")
        cfg = AvitoBotConfig(enabled=True, persona_name="Илья", price_list=price,
                             llm_provider="deepseek", llm_api_key="fake-test-key",
                             knowledge="ОПЛАТА\nРассрочки нет. Кредит — плюс 15% к стоимости.")
        await self.save(cfg)
        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("quote must be deterministic"))):
            first = await preview_reply(PreviewInput(text=pending, item_title=title, item_price="65990"))
            self.assertEqual(first.action, "reply", first.reason)
            self.assertEqual(len(first.messages), 1)
            answer = first.messages[0]
            for expected in ("Илья", "75 990 ₽", "88 148 ₽", "SIM + eSIM вместо только eSIM",
                             "Кредит недоступен.", "устройства, которое хотите сдать"):
                self.assertIn(expected, answer.text)
            for wrong in ("65 990", "70 000", "90 000", "16%", "Рассрочки нет"):
                self.assertNotIn(wrong, answer.text)
            self.assertEqual(answer.text.count("напишите модель"), 1)
            shown, = [m for m in first.search[0]["matches"] if m.get("shown")]
            self.assertEqual(shown["price_rub"], 75990)
            self.assertEqual(answer.quoted_subject["attributes"]["sim"], "esim_only")

            history = [{"author": "client", "text": pending}, {"author": "bot", **answer.model_dump()}]
            repeated = await preview_reply(PreviewInput(text=pending, item_title=title, history=history))
            self.assertIn("зависит от оценки", repeated.messages[0].text)
            self.assertNotIn("напишите модель", repeated.messages[0].text)
            self.assertNotIn("устройство, которое хотите сдать", repeated.messages[0].text)

            await self.save(cfg.model_copy(update={"knowledge": "Кредит недоступен.", "card_markup_percent": Decimal("10")}))
            second = await preview_reply(PreviewInput(text=pending, item_title=title))
            self.assertIn("83 589 ₽", second.messages[0].text)
            self.assertNotIn("10%", second.messages[0].text)
            self.assertIn("Кредит недоступен.", second.messages[0].text)
            self.assertNotIn("15%", second.messages[0].text)
            credit_only = await preview_reply(PreviewInput(text="А в кредит?", item_title=title, history=history))
            self.assertEqual(credit_only.messages[0].text, "Кредит недоступен.")
            card_and_credit = await preview_reply(PreviewInput(
                text="Оплата по банковской карте и кредит возможны?", item_title=title, history=history,
            ))
            self.assertIn("картой — плюс 10%", card_and_credit.messages[0].text)
            self.assertIn("Кредит недоступен.", card_and_credit.messages[0].text)
            self.assertNotIn("₽", card_and_credit.messages[0].text)
            for question in ("Почему картой дороже?", "Какой процент по карте?"):
                fee = await preview_reply(PreviewInput(text=question, item_title=title, history=history))
                self.assertEqual(fee.messages[0].text.count("10%"), 1)
            with_fee = await preview_reply(PreviewInput(
                text="Сколько стоит iPhone 17 на 256 по карте и какая наценка?", item_title=title, history=history,
            ))
            self.assertIn("83 589 ₽", with_fee.messages[0].text)
            self.assertEqual(with_fee.messages[0].text.count("10%"), 1)
            credit_with_trade = await preview_reply(PreviewInput(text="Хочу кредит и трейд-ин", item_title=title))
            self.assertIn("Кредит недоступен.", credit_with_trade.messages[0].text)
            self.assertEqual(credit_with_trade.messages[0].text.count("напишите модель"), 1)
            repeated_trade = await preview_reply(PreviewInput(
                text="Хочу кредит и трейд-ин", item_title=title, history=history,
            ))
            self.assertIn("Сумма доплаты зависит от оценки.", repeated_trade.messages[0].text)
            self.assertNotIn("напишите модель", repeated_trade.messages[0].text)
            await self.save(cfg.model_copy(update={"knowledge": ""}))
            missing_policy = await preview_reply(PreviewInput(text=pending, item_title=title))
            self.assertIn("Кредит недоступен.", missing_policy.messages[0].text)
            self.assertNotIn("15%", missing_policy.messages[0].text)

        await self.save(cfg)
        model = AsyncMock(side_effect=['{"queries":[]}', json.dumps({"reply":
            "Гарантия магазина 12 месяцев. Кредит недоступен. "
            "Напишите, пожалуйста, вашу модель, объём, состояние аккумулятора, цвет, конфигурацию SIM "
            "и внешнее состояние — подскажу предварительную вилку."})])
        with patch.object(bot, "llm_call", new=model):
            mixed = await preview_reply(PreviewInput(text=pending + ". И какая гарантия?", item_title=title))
        self.assertEqual(model.call_args.args[1][-1]["content"], pending + ". И какая гарантия?")
        final = mixed.messages[0].text
        self.assertIn("Гарантия магазина 12 месяцев.", final)
        self.assertEqual(final.count("Кредит недоступен."), 1)
        self.assertNotIn("15%", final)
        self.assertNotIn("предварительную вилку", final)
        self.assertEqual(final.casefold().count("напишите"), 1)

    async def test_final_price_and_shorthand_model_change_in_same_dialog(self):
        listing = "iPhone 18 Pro, 1 ТБ, SIM + eSIM"
        original = (
            "iPhone 18 Pro 1 ТБ Blue SIM + eSIM — 175 000 ₽\n"
            "iPhone 18 Pro 1 ТБ Black SIM + eSIM — 176 990 ₽\n"
            "iPhone 18 Pro 512 ГБ Blue eSIM — 130 000 ₽\n"
            "iPhone 18 Pro Max 512 ГБ Black SIM + eSIM — 147 990 ₽\n"
            "iPhone 18 Pro Max 512 ГБ Silver eSIM — 140 990 ₽\n"
            "Dyson HS08 Ceramic Pink — 34 990 ₽"
        )
        cfg = AvitoBotConfig(enabled=True, price_list=original, llm_provider="deepseek", llm_api_key="fake-test-key",
                             trade_in_listing_ids=[123])
        await self.save(cfg)
        fields = {"item_title": listing, "item_id": 123, "item_price": "157990"}
        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("the dialog requires no model call"))):
            first = await preview_reply(PreviewInput(text="Сколько стоит?", **fields))
            self.assertEqual(first.action, "reply")
            self.assertIn("175 000 ₽", first.messages[0].text)
            history = [{"author": "client", "text": "Сколько стоит?"}, {"author": "bot", **first.messages[0].model_dump()}]
            ask = "Это финальная цена?"
            final = await preview_reply(PreviewInput(text=ask, history=history, **fields))
            self.assertTrue(final.messages[0].text.startswith("Да, указанные цены актуальны"), final.messages[0].text)
            self.assertNotIn("iPhone 18 Pro 1 ТБ", final.messages[0].text)
            history.extend([{"author": "client", "text": ask}, {"author": "bot", **final.messages[0].model_dump()}])
            for switch in ("супер - хочу вообще тогда 18 про макс на 512",
                           "посмотрите я хочу именно тогда 18 про макс - какие варианты на 512 есть?"):
                answer = await preview_reply(PreviewInput(text=switch, history=history, **fields))
                self.assertEqual(answer.action, "reply")
                text = answer.messages[0].text
                self.assertIn("iPhone 18 Pro Max 512 ГБ", text)
                self.assertIn("140 990 ₽", text)
                self.assertNotIn("130 000 ₽", text)
                self.assertNotIn("уточню", text)
                self.assertNotIn("адрес", text)
            other = await preview_reply(PreviewInput(
                text="А хочу Dyson HS08 Ceramic Pink, есть?", history=history, **fields,
            ))
            self.assertIn("34 990 ₽", other.messages[0].text)
            self.assertNotIn("iPhone 18", other.messages[0].text)
            from_ad = await preview_reply(PreviewInput(text="157 990 — это финальная цена в объявлении?", **fields))
            text = from_ad.messages[0].text
            self.assertIn("Нет, цена в объявлении действует при сдаче устройства", text)
            self.assertIn("175 000 ₽", text)
            self.assertNotIn("157 990 ₽", text)

            old_history = history[:2]
            await self.save(cfg.model_copy(update={"price_list": original.replace("175 000", "177 990")}))
            changed = await preview_reply(PreviewInput(text="Это фианльная цена?", history=old_history, **fields))
            text = changed.messages[0].text
            self.assertTrue(text.startswith("Нет,"), text)
            self.assertIn("177 990 ₽", text)
            self.assertNotIn("175 000 ₽", text)

    async def test_explicit_model_switches_use_catalog_and_keep_the_conversation_natural(self):
        title = "iPhone 18 Pro, 1 ТБ, SIM + eSIM"
        price = (
            "iPhone 18 Pro 1 ТБ Blue SIM + eSIM — 175 000 ₽\n"
            "@|81990|Samsung Galaxy S26 Ultra 12/256 ГБ, White|12/256 ГБ|White|белый|ОАЭ|||\n"
            "@|96990|Samsung Galaxy S26 Ultra 12/512 ГБ, Sky Blue|12/512 ГБ|Sky Blue|небесно-голубой|Панама|||\n"
            "PlayStation 5 Slim Digital 825 ГБ — 76 990 ₽\n"
            "PlayStation 5 Slim Digital 1 ТБ — 78 990 ₽\n"
            "PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 79 990 ₽\n"
            "PlayStation 5 Pro CFI-7121B 2 ТБ — 149 990 ₽\n"
            "PlayStation 5 Portal White — 24 990 ₽\n"
            "Dyson HS08 Ceramic Pink — 34 990 ₽\n"
        )
        cfg = AvitoBotConfig(enabled=True, persona_name="Илья", price_list=price,
                             llm_provider="deepseek", llm_api_key="fake-test-key")
        await self.save(cfg)
        history: list[dict] = []

        async def turn(text: str):
            reply = await preview_reply(PreviewInput(text=text, item_title=title, history=history))
            self.assertEqual(reply.action, "reply", reply.reason)
            self.assertEqual(len(reply.messages), 1)
            message = reply.messages[0]
            history.extend([{"author": "client", "text": text}, {"author": "bot", **message.model_dump()}])
            return message.text

        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("named products should reach the catalog"))):
            self.assertIn("175 000 ₽", await turn("По чём?"))
            samsung = await turn("А самсунг с26 ультра белый на 256 есть?")
            self.assertTrue(samsung.startswith("Да, этот вариант есть в наличии"))
            self.assertIn("81 990 ₽", samsung)
            self.assertNotIn("SIM + eSIM", samsung)
            self.assertNotIn("iPhone", samsung)
            more_storage = await turn("А на 512?")
            self.assertIn("96 990 ₽", more_storage)
            self.assertIn("В цвете «белый»", more_storage)
            self.assertIn("Могу предложить цвет «небесно-голубой».", more_storage)
            self.assertNotIn("81 990 ₽", more_storage)
            self.assertNotIn("регион —", more_storage)

            consoles = await turn("А плейстейшн есть?")
            self.assertIn("76 990 ₽", consoles)
            self.assertIn("79 990 ₽", consoles)
            self.assertIn("149 990 ₽", consoles)
            self.assertNotIn("Portal", consoles)
            self.assertNotIn("Samsung", consoles)
            self.assertIn("Какой из вариантов вам ближе?", consoles)
            disk = await turn("А с дисководом?")
            self.assertIn("79 990 ₽", disk)
            self.assertNotIn("Digital", disk)
            pro = await turn("А пc5 про почём?")
            self.assertIn("149 990 ₽", pro)
            self.assertNotIn("79 990 ₽", pro)
            self.assertIn("34 990 ₽", await turn("А дайсон HS08 есть?"))

        for reference in ("listing", "explicit"):
            stale_context = json.dumps({"queries": [{
                "brand": "Apple", "category": "smartphone", "model": "iPhone 18 Pro", "reference": reference,
            }]})
            with patch.object(bot, "llm_call", new=AsyncMock(return_value=stale_context)):
                unclear = await turn("А по Samsung какие варианты есть?")
                self.assertIn("какую именно модель", unclear)
                self.assertNotIn("₽", unclear)

    async def test_nearest_catalog_variant_explains_custom_attributes_and_memory_distance(self):
        price = PRICE + "\niPhone Duo 128 ГБ Black eSIM — 55 000 ₽"
        await self.save(AvitoBotConfig(enabled=True, price_list=price))
        async with AsyncSessionFactory() as session:
            revision = await catalog.active_import(session, price)
            for model, attrs, difference, expected in (
                ("V15 Detect", {"kit": "complete", "color": "yellow"}, "animal вместо complete", "45 000 ₽"),
                ("iPhone Duo", {"storage_gb": 768, "color": "white"}, "512 ГБ вместо 768 ГБ", "239 990 ₽"),
            ):
                result = await catalog.search(session, revision, catalog.ProductQuery(model=model, attributes=attrs),
                                              allow_other_models=False)
                self.assertEqual(result.status, "same_model")
                text = bot.avito_quotes.format_quote([result])
                self.assertIn(difference, text)
                self.assertIn(expected, text)
                self.assertEqual(text.count("₽"), 1)

    async def test_multi_question_sales_dialog_uses_verified_facts_even_without_llm(self):
        title = "iPhone 17 Pro, 256 ГБ, Orange, SIM + eSIM"
        knowledge = """ОПЛАТА
Переводом — плюс 3% к цене. Кредит — плюс 15% к стоимости.
ГАРАНТИЯ И ВОЗВРАТ
12 месяцев гарантии от производителя и 14 дней от магазина. По жалобам обращайтесь к менеджеру.
ДОСТАВКА
По Москве — от 1250 ₽. Оплата товара курьеру наличными.
В другие регионы — СДЭК по полной оплате. Попроси адрес ПВЗ СДЭК.
Самовывоз из магазина бесплатно.
МАГАЗИН
Работаем ежедневно с 10:30 до 20:30.
"""
        cfg = AvitoBotConfig(enabled=True, persona_name="Илья", price_list=PRICE, knowledge=knowledge,
                             llm_provider="deepseek", llm_api_key="unused-test-key", human_mode=False)
        await self.save(cfg)
        history = []

        async def turn(text):
            result = await preview_reply(PreviewInput(text=text, item_title=title, history=history))
            history.extend([{"author": "client", "text": text}, *[
                {"author": "bot", **message.model_dump()} for message in result.messages
            ]])
            return result, "\n".join(message.text for message in result.messages)

        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("routine tasks must not call the model"))):
            result, text = await turn("По чём? Можно картой? И какая гарантия? Доставка в Норильск есть?")
            self.assertEqual(result.action, "reply")
            for expected in ("Илья", "99 000 ₽", "114 840 ₽", "12 месяцев", "СДЭК", "пункт выдачи"):
                self.assertIn(expected, text)
            self.assertEqual(text.count("?"), 1)
            self.assertNotIn("1250", text)

            result, text = await turn("Хочу оплатить картой или переводом")
            self.assertEqual(result.action, "reply")
            self.assertIn("плюс 16%", text)
            self.assertIn("плюс 3%", text)
            self.assertNotIn("Илья", text)

            result, text = await turn("По чём? Пришлите номер счета и БИК")
            self.assertEqual(result.action, "handoff")
            self.assertIn("99 000 ₽", text)
            self.assertIn("реквизитам поможет менеджер", text)

            result, text = await turn("Вы живой человек?")
            self.assertEqual(result.action, "reply")
            self.assertIn("виртуальный помощник", text)
            result, _ = await turn("Ок")
            self.assertEqual(result.action, "silent")
            result, text = await turn("Можно поговорить с живым менеджером?")
            self.assertEqual(result.action, "handoff")
            self.assertIn("менеджеру", text)

    async def test_model_failures_preserve_the_sale_without_unnecessary_handoff(self):
        await self.save(AvitoBotConfig(enabled=True, price_list=PRICE, llm_provider="deepseek",
                                      llm_api_key="unused-test-key", human_mode=False))
        text = "Почём? И какая гарантия?"
        for raw in (
            '{"queries":[]}',
            '{"reply":"Могу ли я у вас оплатить?","handoff":true}',
            '{"reply":"К сожалению, ничего не получится. Позову коллегу","handoff":true}',
            '{"reply":"Мы всё уже оформили","handoff":true}',
            '{"reply": "Да", ',
            '{"reply":"Введите номер вашей карты и код из смс."}',
        ):
            model = AsyncMock(side_effect=['{"queries":[]}', raw])
            with patch.object(bot, "llm_call", new=model):
                answer = await preview_reply(PreviewInput(text=text, item_title=IPHONE))
            self.assertEqual(answer.action, "reply", raw)
            actual = " ".join(message.text for message in answer.messages)
            self.assertIn("99 000 ₽", actual)
            for unsafe in ("номер вашей карты", "позову коллегу", "могу ли я", "уже оформили", '{"reply"'):
                self.assertNotIn(unsafe, actual.lower())

        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=bot.llm_client.LlmError("timeout"))):
            manual = await preview_reply(PreviewInput(text="Купленный телефон не работает, хочу вернуть деньги"))
            self.assertEqual(manual.action, "handoff")
            ordinary = await preview_reply(PreviewInput(text="Белый?", item_title=IPHONE))
            self.assertEqual(ordinary.action, "reply")
            self.assertTrue(ordinary.messages)

    async def test_corrected_checkout_remembers_items_payment_and_card_confirmation(self):
        prices = ("Google Pixel 11 Pro XL 12/256 ГБ Obsidian — 82 990 ₽\n"
                  "PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 78 990 ₽\n"
                  "PlayStation 5 Slim Digital 825 ГБ — 76 990 ₽\n"
                  "PlayStation 5 Slim Digital 1 ТБ — 78 990 ₽")
        await self.save(AvitoBotConfig(enabled=True, price_list=prices))
        history = []

        async def turn(message):
            response = await preview_reply(PreviewInput(text=message, item_title=SAMSUNG, history=history))
            self.assertEqual(response.action, "reply", response.reason)
            self.assertIsNone(response.order)
            history.append({"author": "client", "text": message})
            history.extend({"author": "bot", **m.model_dump()} for m in response.messages)
            return "\n".join(m.text for m in response.messages)

        await turn("Почём чёрный Pixel 11 Pro XL 12/256 и PS5 Slim с дисководом?")
        answer = await turn("За первый картой, за вторую наличкой. Сколько вместе?")
        self.assertIn("175 258 ₽", answer)
        self.assertNotIn("187 896 ₽", answer)
        self.assertIn("175 258 ₽", await turn("Ещё раз, сколько за оба вместе?"))
        self.assertIn("161 980 ₽", await turn("А если оба наличкой?"))
        self.assertIn("96 268 ₽", await turn("Плойку пока не беру. Сколько только за телефон картой?"))
        self.assertIn("Да, 96 268 ₽", await turn("А комиссия уже включена?"))
        tomorrow = await turn("Если завтра приду, эти 96 268 по карте ещё будут?")
        self.assertIn("96 268 ₽", tomorrow)
        self.assertIn("может измениться", tomorrow)
        history.clear()
        await turn("PS5 Slim с дисководом сколько?")
        digital = await turn("Не с дисководом, передумал. Сколько самая недорогая цифровая Slim?")
        self.assertIn("Digital 825 ГБ", digital)
        self.assertIn("76 990 ₽", digital)
        self.assertNotIn("78 990 ₽", digital)

    async def test_live_macbook_wording_answers_trade_in_and_remembers_ram_and_storage(self):
        title = "MacBook Pro 14 M5"
        original = (
            "Здравствуйте! MacBook из объявления есть в наличии? Какая финальная цена наличными без "
            "трейд-ина, сколько будет картой и какая гарантия? И можно ли сдать мой iPhone 14 128 ГБ в трейд-ин?"
        )
        catalog_text = (
            "MacBook Pro 14 M5 16/512 ГБ, Black — 171 990 ₽\n"
            "MacBook Pro 14 M5 24/1 ТБ, Black — 194 990 ₽\n"
            "MacBook Pro 14 M5 24/1 ТБ, Silver — 209 990 ₽\n"
            "MacBook Pro 14 M5 Max 36/2 ТБ, Black — 344 990 ₽\n"
            "iPhone 14 128 ГБ Blue — 56 990 ₽"
        )
        if snapshot := os.environ.get("TAKESMART_CATALOG_SNAPSHOT"):
            catalog_text = Path(snapshot).read_text()
        await self.save(AvitoBotConfig(
            enabled=True, persona_name="Илья", price_list=catalog_text, trade_in_listing_ids=[1234],
            knowledge="ГАРАНТИЯ И ВОЗВРАТ\n12 месяцев гарантии производителя и 14 дней от магазина.",
            llm_provider="deepseek", llm_api_key="unused-test-key",
        ))
        fields = {"item_title": title, "item_price": "149990", "item_id": 1234}
        history = []

        async def turn(text):
            response = await preview_reply(PreviewInput(text=text, history=history, **fields))
            self.assertEqual(response.action, "reply", response.reason)
            self.assertEqual(len(response.messages), 1)
            message = response.messages[0]
            history.extend([{"author": "client", "text": text}, {"author": "bot", **message.model_dump()}])
            return response, message.text

        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("known turns should not depend on a model"))):
            condensed = await preview_reply(PreviewInput(
                text="макбук из объявы 24 и 1 тб черный почем налом и картой? свой айфон 14 128 примете в трейдин?",
                **fields,
            ))
            self.assertEqual(condensed.action, "reply")
            self.assertEqual(condensed.search[0]["query"]["attributes"]["ram_gb"], 24)
            condensed_text = condensed.messages[0].text
            self.assertIn("194 990 ₽", condensed_text)
            self.assertIn("226 188 ₽", condensed_text)
            self.assertIn("iPhone 14 на 128 ГБ", condensed_text)
            self.assertNotIn("16/1 ТБ", condensed_text)

            first, answer = await turn(original)
            self.assertEqual(first.source, "catalog")
            for expected in ("есть в наличии", "MacBook Pro 14 M5", "картой", "12 месяцев",
                             "iPhone 14 на 128 ГБ", "состояние"):
                self.assertIn(expected, answer)
            self.assertNotIn("56 990 ₽", answer)
            self.assertNotIn("16%", answer)
            self.assertNotIn("149 990 ₽", answer)
            self.assertFalse(any("iPhone" in row["query"].get("model", "") for row in first.search))

            refined, answer = await turn("24 и 1 тб")
            self.assertIn("194 990 ₽", answer)
            self.assertIn("209 990 ₽", answer)
            self.assertIn("226 188 ₽", answer)
            self.assertEqual(refined.search[0]["query"]["attributes"]["ram_gb"], 24)
            self.assertEqual(refined.search[0]["query"]["attributes"]["storage_gb"], 1024)
            self.assertNotIn("171 990 ₽", answer)

            picked, answer = await turn("черный думаю взять")
            self.assertIn("194 990 ₽", answer)
            self.assertIn("226 188 ₽", answer)
            self.assertNotIn("209 990 ₽", answer)
            self.assertIsNone(picked.order)
            self.assertEqual([match["attributes"]["color"] for match in picked.search[0]["matches"] if match.get("shown")],
                             ["black"])
            _, exchange = await turn("А с моим трейд-ином что?")
            self.assertIn("iPhone 14 на 128 ГБ", exchange)
            self.assertNotIn("MacBook", exchange)
            _, estimate = await turn("А сколько дадите за мой?")
            self.assertIn("до 15 000 ₽", estimate)
            self.assertNotIn("56 990 ₽", estimate)

            stale_history = [
                {"author": "client", "text": original},
                {"author": "bot", "text": "Подскажите, пожалуйста, какая комплектация MacBook Pro 14 M5 вам нужна?"},
                {"author": "client", "text": "24 и 1 тб"},
                {"author": "bot", "text": "Подскажите, пожалуйста, какой цвет вас интересует?"},
            ]
            resumed = await preview_reply(PreviewInput(text="черный думаю взять", history=stale_history, **fields))
            self.assertEqual(resumed.action, "reply")
            self.assertIn("194 990 ₽", resumed.messages[0].text)
            self.assertIn("226 188 ₽", resumed.messages[0].text)
            self.assertEqual(resumed.search[0]["query"]["attributes"]["storage_gb"], 1024)
            manual = await preview_reply(PreviewInput(text="Примете iPhone 14 на 512 ГБ в трейд-ин?", **fields))
            self.assertEqual(manual.action, "handoff")
            self.assertIn("согласовать с менеджером", manual.messages[0].text)
            self.assertNotIn("15 000 ₽", manual.messages[0].text)

    async def test_mac_and_blue_iphone_can_be_quoted_and_reserved_together(self):
        mac = "MacBook Pro 14 M5 16/512 ГБ, Black, Индия"
        blue = "iPhone 17 256 ГБ, Blue, Индия, SIM + eSIM"
        text = (f"{mac} — 171 990 ₽\n{blue} — 75 990 ₽\n"
                "iPhone 17 256 ГБ Sage Индия SIM + eSIM — 75 990 ₽\n"
                "iPhone 17 512 ГБ Sage Индия SIM + eSIM — 89 500 ₽")
        cfg = AvitoBotConfig(enabled=True, orders_enabled=True, price_list=text, human_mode=False,
                             knowledge="Бронь только день в день.",
                             llm_provider="deepseek", llm_api_key="unused-test-key")
        await self.save(cfg)
        async with AsyncSessionFactory.begin() as session:
            cards = [Product(name=name, slug=str(uuid4()), brand="Apple", price=100000, stock_quantity=1)
                     for name in (mac, blue)]
            session.add_all(cards)
            await session.flush()
            card_ids = [card.id for card in cards]

        history = []

        async def turn(message):
            response = await preview_reply(PreviewInput(text=message, item_title=mac, history=history))
            history.extend([{"author": "client", "text": message}, *[
                {"author": "bot", **reply.model_dump()} for reply in response.messages
            ]])
            return response, "\n".join(reply.text for reply in response.messages)

        async def cards_for_price(session, query, limit, **_options):
            return list(await session.scalars(select(Product).where(Product.id.in_(card_ids))))

        with (patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("grounded pickup should not need LLM"))),
              patch.object(bot, "search_products", new=cards_for_price)):
            unclear = await preview_reply(PreviewInput(
                text="А если сейчас подъеду, мак и айфон оформишь?", item_title=mac,
            ))
            self.assertIn("какую модель телефона", unclear.messages[0].text)
            self.assertIsNone(unclear.order)
            for message in ("Почём?", "хорошо - а еще хочу к нему посмотреть айфон 17", "а 256 есть?"):
                result, reply = await turn(message)
                self.assertEqual(result.action, "reply", reply)
            result, reply = await turn("хочу синий наверное")
            self.assertEqual(result.action, "reply", reply)
            self.assertIn("синий", reply)
            self.assertIn("75 990 ₽", reply)
            self.assertNotIn("шалфей", reply)

            result, reply = await turn("а если сейчас подъеду - ты мне мак и айфон оформишь?")
            self.assertIsNone(result.order)
            self.assertIn("MacBook Pro", reply)
            self.assertIn("iPhone 17", reply)
            self.assertIn("синий", reply)
            tomorrow = await preview_reply(PreviewInput(
                text="Забронируйте оба, самовывоз завтра", item_title=mac, history=history,
            ))
            self.assertIsNone(tomorrow.order)
            self.assertIn("Напишите, пожалуйста, в день визита", tomorrow.messages[0].text)

            exchange_in_progress = await preview_reply(PreviewInput(
                text="Забронируйте оба, самовывоз. Иванов Иван, +79990000001",
                item_title=mac,
                history=[*history, {"author": "client", "text": "Сдам мой iPhone 14 128 в трейд-ин"},
                         {"author": "bot", "text": "Для оценки iPhone 14 уточните состояние устройства."}],
            ))
            self.assertIsNone(exchange_in_progress.order)
            self.assertIn("сумму с обменом подтвердим перед оформлением", exchange_in_progress.messages[0].text)

            result, reply = await turn("Да, пожалуйста, забронируйте оба")
            self.assertIsNone(result.order)
            self.assertIn("Для брони обоих товаров", reply)
            self.assertIn("номер телефона", reply)
            result, reply = await turn("Иванов Иван, +79990000001")
            self.assertIsNotNone(result.order, reply)
            self.assertEqual(result.order["price"], 247980)
            self.assertEqual({item["product_id"] for item in result.order["items"]}, {str(value) for value in card_ids})

        async with AsyncSessionFactory.begin() as session:
            chat = AvitoChat(avito_chat_id=f"multi-{uuid4()}", item_title=mac, is_simulated=True)
            session.add(chat)
            await session.flush()
            altered = {**result.order, "items": [
                result.order["items"][0], {**result.order["items"][1], "price": 1},
            ]}
            self.assertIn("цена изменилась", await bot.create_chat_order(session, chat, altered))
            self.assertEqual(await session.scalar(select(func.count()).select_from(Order).where(
                Order.customer_note.contains(str(chat.id)))), 0)
            msg = AvitoMessage(chat_id=chat.id, author="bot", status="scheduled", text=reply, order_payload=result.order)
            session.add(msg)
            await session.flush()
            msg_id = msg.id

        with patch.object(bot, "send_order_push", new=AsyncMock()):
            await bot.deliver_due_message(msg_id)
        async with AsyncSessionFactory() as session:
            msg = await session.get(AvitoMessage, msg_id)
            self.assertEqual(msg.status, "sent")
            self.assertIn("Заявка оформлена", msg.text)
            actual = await session.get(Order, (await session.get(AvitoChat, msg.chat_id)).order_id)
            await session.refresh(actual, attribute_names=["items"])
            self.assertEqual(int(actual.total_amount), 247980)
            self.assertEqual({item.product_id for item in actual.items}, set(card_ids))

    async def test_cancellation_question_is_read_only_and_explicit_cancel_is_saved(self):
        external = f"cancellation-{uuid4()}"
        await self.save(AvitoBotConfig(enabled=True, orders_enabled=True, collect_messages_seconds=0, price_list=PRICE))
        async with AsyncSessionFactory.begin() as session:
            order = Order(order_number=f"TM-{uuid4().hex[:8]}", source="avito", customer_name="Тестовый клиент",
                          customer_email="", shipping_address="Самовывоз", shipping_city="Москва",
                          subtotal=99000, discount_amount=0, shipping_cost=0, total_amount=99000)
            session.add(order)
            await session.flush()
            chat = AvitoChat(avito_chat_id=external, item_title=IPHONE, item_id=333,
                             is_simulated=True, order_id=order.id, order_number=order.order_number)
            session.add(chat)
            await session.flush()
            order_id, chat_id = order.id, chat.id

        with patch.object(bot, "send_push_to_all", new=AsyncMock()):
            for message in ("Отмена брони платная?", "не передумал, приеду", "если не приеду, что будет с бронью?",
                            "я передумал насчёт цвета, хочу синий", "отмени доставку, сам заберу",
                            "я не хочу отменить бронь", "Отмена нужна?"):
                await bot.handle_incoming(external, str(uuid4()), 999, message)
                async with AsyncSessionFactory() as session:
                    self.assertEqual((await session.get(Order, order_id)).status, "pending", message)
            await bot.handle_incoming(external, str(uuid4()), 999, "Отмените бронь, пожалуйста.")
            await bot._process_chat(chat_id)
            async with AsyncSessionFactory() as session:
                self.assertEqual((await session.get(Order, order_id)).status, "cancelled")
                replies = list(await session.scalars(select(AvitoMessage.text).where(
                    AvitoMessage.chat_id == chat_id, AvitoMessage.author == "bot")))
                self.assertTrue(any("Заявка отменена" in reply for reply in replies), replies)

    async def test_colloquial_shopping_uses_the_catalog_across_topic_changes(self):
        await self.save(AvitoBotConfig(enabled=True, price_list=PRICE,
            knowledge="ДОСТАВКА\nВ другие регионы — только СДЭК по полной оплате.",
            llm_provider="deepseek", llm_api_key="unused-test-key"))
        history = []

        async def turn(text, expected, forbidden=()):
            result = await preview_reply(PreviewInput(text=text, history=history, item_title=IPHONE))
            answer = "\n".join(m.text for m in result.messages)
            history.extend([{"author": "client", "text": text},
                            *[{"author": "bot", **m.model_dump()} for m in result.messages]])
            self.assertEqual(result.action, "reply", (text, result.reason))
            self.assertIsNone(result.order)
            for fragment in expected:
                self.assertIn(fragment, answer, text)
            for fragment in forbidden:
                self.assertNotIn(fragment, answer, text)
            return result

        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("routine turn called the model"))):
            await turn("всё ещё продаёте?", ("99 000 ₽", "наличии"))
            await turn("это всё, сверху ничего?", ("Да,", "наличными"))
            await turn("ну а если по карте?", ("114 840 ₽",))
            await turn("то есть картой 99 000 ₽?", ("Нет,", "114 840 ₽"))
            await turn("а нал?", ("99 000 ₽",), ("114 840",))
            await turn("а айфон дуо на 512 есть?", ("iPhone Duo", "234 990 ₽"))
            await turn("любой цвет, главное 512", ("239 990 ₽", "234 990 ₽"))
            await turn("только не чёрный", ("239 990 ₽",), ("234 990 ₽",))
            await turn("нет, не белый, а чёрный", ("234 990 ₽",), ("239 990 ₽",))
            await turn("не 512, а 256", ("256 ГБ",), ("512 ГБ",))
            await turn("тот что в объяве почём?", ("iPhone 17 Pro", "99 000 ₽"), ("Duo",))
            await turn("до 90к что есть?", ("до 90 000 ₽", "нет"), ("99 000 ₽",))
            await turn("за 90 отдадите?", ("Скидку", "99 000 ₽"))
            await turn("в Норильск отправите?", ("СДЭК",))
            await turn("а сколько ехать будет?", ("срок",), ("99 000 ₽",))
            await turn("если я напишу «беру», уже забронируешь?", ("имя", "телефон"), ("оформлена",))

    async def test_listing_console_trade_and_delivery_stay_independent_across_turns(self):
        title = "Google Pixel 11 Pro XL, 12/256 ГБ, SIM + eSIM"
        await self.save(AvitoBotConfig(
            enabled=True, llm_provider="deepseek", llm_api_key="unused-test-key",
            price_list="Google Pixel 11 Pro XL 12/256 ГБ Obsidian — 82 990 ₽\n"
                       "PlayStation 5 Slim Digital 825 ГБ — 76 990 ₽\n"
                       "PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 78 990 ₽\n"
                       "iPhone 17 512 ГБ Sage SIM + eSIM — 89 500 ₽\n"
                       "iPhone 14 128 ГБ Blue SIM + eSIM — 48 990 ₽",
            knowledge="ДОСТАВКА\nВ другие регионы — только СДЭК по полной оплате.",
        ))
        history = []

        async def turn(text, included, excluded=()):
            result = await preview_reply(PreviewInput(text=text, history=history, item_title=title))
            answer = "\n".join(message.text for message in result.messages)
            self.assertEqual(result.action, "reply", (text, result.reason))
            self.assertIsNone(result.order)
            for phrase in included:
                self.assertIn(phrase, answer, text)
            for phrase in excluded:
                self.assertNotIn(phrase, answer, text)
            history.extend([{"author": "client", "text": text},
                            *[{"author": "bot", **message.model_dump()} for message in result.messages]])
            return result

        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("known turn called LLM"))):
            await turn("здарова - хочу взять эту модель и еще Плейстейшн и еще сдать в трейд ин свой айфон 14 и доставку в Казань",
                       ("Google Pixel", "82 990 ₽", "PlayStation", "76 990 ₽", "iPhone 14", "состояние", "СДЭК"),
                       ("48 990 ₽",))
            await turn("хорошо, я же хочу еще этот Гугл пиксель который тут в объявлении.\n\n"
                       "насчет 14 - он в идеале 99 аккум и родное стекло",
                       ("82 990 ₽", "Состояние iPhone 14 учёл", "сколько памяти"),
                       ("аксессуар", "76 990 ₽", "48 990 ₽"))
            await turn("128", ("iPhone 14 на 128 ГБ", "до 15 000 ₽", "осмотра"), ("Pixel", "PlayStation"))
            await turn("а плойку с дисководом", ("Slim Disk", "78 990 ₽"), ("Digital", "14 на 128"))
            await turn("оба отправите вместе?", ("СДЭК", "одной посылкой", "пункт"), ("оформлена", "Куда"))

            history.clear()
            await turn("Почем этот Pixel и PS5 Slim Digital? И мой айфон 14 примете?",
                       ("82 990 ₽", "76 990 ₽", "iPhone 14"), ("78 990 ₽", "48 990 ₽"))
            await turn("у айфона 128, на аккуме 99%, стекло родное. А Pixel чёрный",
                       ("82 990 ₽", "чёрный", "iPhone 14 на 128 ГБ"), ("аксессуар", "48 990 ₽"))
            await turn("а доплата с моим какая?", ("Доплата", "iPhone 14 на 128 ГБ", "после осмотра"), ("48 990 ₽",))

            history.clear()
            await turn("пиксель из объявы и ещё айфон 17 на 512, а свой айфон 14 128 могу сдать?",
                       ("82 990 ₽", "iPhone 17 512 ГБ", "89 500 ₽", "iPhone 14 на 128 ГБ"), ("48 990 ₽",))
            await turn("сдавать не буду", ("без трейд-ина",), ("48 990 ₽",))
            await turn("возьму этот и плейстейшн, айфон 14 сдавать не буду",
                       ("82 990 ₽", "PlayStation"), ("iPhone 14", "состояние"))
            await turn("плойку не надо, только пиксель", ("82 990 ₽",), ("PlayStation",))

            # The listing is unrelated. An employee echoed the second buyer message in Avito.
            history.clear()
            title = "iPhone Air, 256 ГБ"
            await turn("Привет! Хочу чёрный Google Pixel 11 Pro XL 12/256 и ещё плойку с дисководом. "
                       "Свой айфон 14 могу сдать в зачёт? Я в Казани, оба СДЭКом реально?",
                       ("82 990 ₽", "78 990 ₽", "iPhone 14", "СДЭК"))
            second = "У моего 128 гигов, аккум 99%, стекло родное. А сам пиксель по карте сколько выйдет?"
            history.append({"author": "staff", "text": second})
            await turn(second, ("96 268 ₽", "iPhone 14 на 128 ГБ", "до 15 000 ₽"), ("аксессуар",))
            await turn("а еще плейстшен ?", ("PlayStation", "78 990 ₽", "91 628 ₽"), ("что именно",))
            await turn("ну я еще беру еще Плейстейшн", ("вы выбрали", "Pixel", "PlayStation"), ("что именно",))
            await turn("ну что в итоге будет по цене все вместе с моим айфоном на трейд ин",
                       ("161 980 ₽", "от 146 980 ₽", "15 000 ₽", "после осмотра"), ("напишите", "уточните"))

        # The model resolves the indirect reference; the actual SKU and price come from PostgreSQL.
        for phrase, index, family, price in (
            ("А та, что к телевизору подключается, сколько будет?", 2, "PlayStation", "78 990 ₽"),
            ("А тот, на который звонить, почём?", 1, "Google Pixel", "82 990 ₽"),
        ):
            model = AsyncMock(return_value=json.dumps({"queries": [], "offer_refs": [index], "price_requested": True}))
            with patch.object(bot, "llm_call", new=model):
                await turn(phrase, (family, price), ("уточните",))
            model.assert_awaited_once()

    async def test_trade_condition_is_attached_only_to_the_device_being_offered(self):
        await self.save(AvitoBotConfig(enabled=True, price_list=PRICE))
        for condition, expected in (("у моего батарея 87%, экран не меняли", "reply"),
                                    ("акб 87%, дисплей родной, но экран меняли", "handoff")):
            history = [{"author": "client", "text": "сколько за айфон дуо, а мой айфон 14 128 примете?"},
                       {"author": "bot", "text": "iPhone 14 подходит. В каком он состоянии?"}]
            result = await preview_reply(PreviewInput(text=condition, history=history, item_title=IPHONE))
            answer = result.messages[0].text
            self.assertEqual(result.action, expected, condition)
            self.assertIn("iPhone 14 на 128 ГБ", answer)
            self.assertNotIn("напишите", answer)

    async def test_poll_recovers_messages_quietly_and_alerts_on_access_failure(self):
        now = bot._now()
        await self.save(AvitoBotConfig(enabled=True, avito_connected_at=now - timedelta(minutes=10), avito_user_id=42))
        message = {"id": "incoming", "author_id": 100, "direction": "in", "created": int(now.timestamp()),
                   "type": "text", "content": {"text": "Есть в наличии?"}}
        with (patch.object(avito_client, "list_chats", new=AsyncMock(return_value=[{"id": "chat"}])) as chats,
              patch.object(avito_client, "list_messages", new=AsyncMock(return_value=[message])),
              patch.object(bot, "handle_incoming", new=AsyncMock(return_value=True)) as handle,
              patch.object(bot, "send_push_to_all", new=AsyncMock()) as push):
            self.assertEqual(await bot.poll_unread(), 1)
            handle.assert_awaited_once()
            push.assert_not_awaited()
            async with AsyncSessionFactory() as session:
                self.assertGreaterEqual((await bot.load_health(session))["caught_by_poll"], 1)

            chats.side_effect = avito_client.AvitoError("no access")
            with patch.object(bot, "ALERT_EVERY", timedelta(0)):
                self.assertEqual(await bot.poll_unread(), 0)
            push.assert_awaited_once()
            self.assertEqual(push.await_args.kwargs["tag"], "avito-alert-poll")

    async def test_worker_saves_routine_draft_without_a_push(self):
        await self.save(AvitoBotConfig(enabled=True, mode="draft", price_list=PRICE))
        external = f"draft-qa-{uuid4()}"
        async with AsyncSessionFactory.begin() as session:
            chat = AvitoChat(avito_chat_id=external, client_name="Макс", item_id=22, item_title=IPHONE)
            session.add(chat)
            await session.flush()
            cid = chat.id
        await bot.handle_incoming(external, str(uuid4()), 123, "Почём?", account_id=42)
        with patch.object(bot, "send_push_to_all", new=AsyncMock()) as push:
            await bot._process_chat(cid)
            push.assert_not_awaited()
        async with AsyncSessionFactory() as session:
            msg = (await session.scalars(select(AvitoMessage).where(
                AvitoMessage.chat_id == cid, AvitoMessage.author == "bot"))).one()
            self.assertEqual(msg.status, "draft")
            self.assertIn("99 000 ₽", msg.text)

    async def test_worker_escalates_once_and_keeps_new_buyer_messages(self):
        cfg = AvitoBotConfig(enabled=True, mode="auto", collect_messages_seconds=0,
                             human_mode=False, handoff_message="Передам ваш вопрос менеджеру.", price_list=PRICE)
        await self.save(cfg)
        external = f"staff-qa-{uuid4()}"
        async with AsyncSessionFactory.begin() as session:
            chat = AvitoChat(avito_chat_id=external, client_name="Макс", item_id=22, item_title=IPHONE)
            session.add(chat)
            await session.flush()
            cid = chat.id
        await bot.handle_incoming(external, str(uuid4()), 123, "Позовите менеджера", account_id=42)
        with (patch.object(bot, "send_push_to_all", new=AsyncMock()) as push,
              patch.object(bot, "_send", new=AsyncMock(return_value=None)) as send):
            await bot._process_chat(cid)
            async with AsyncSessionFactory() as session:
                chat = await session.get(AvitoChat, cid)
                self.assertTrue(chat.needs_human)
                self.assertEqual(chat.human_question, "Позовите менеджера")
                msg = (await session.scalars(select(AvitoMessage).where(
                    AvitoMessage.chat_id == cid, AvitoMessage.author == "bot"))).one()
                mid = msg.id
            await bot.deliver_due_message(mid)
            await bot.handle_incoming(external, str(uuid4()), 123, "И ещё по цене вопрос", account_id=42)
            async with AsyncSessionFactory() as session:
                chat = await session.get(AvitoChat, cid)
                self.assertIsNone(chat.reply_due_at)
            await bot._process_chat(cid)
            send.assert_awaited_once()
            push.assert_awaited_once()
        async with AsyncSessionFactory() as session:
            rows = list(await session.scalars(select(AvitoMessage).where(AvitoMessage.chat_id == cid)))
            self.assertEqual(sum(m.author == "client" for m in rows), 2)
            self.assertEqual([m.status for m in rows if m.author == "bot"], ["sent"])

    async def test_replacement_color_and_stated_price_follow_the_selected_variant(self):
        await self.save(AvitoBotConfig(enabled=True, persona_name="Илья", human_mode=False, price_list=(
            "iPhone 17 256 ГБ Blue — 75 990 ₽\niPhone 17 256 ГБ Black — 76 990 ₽\n"
            "iPhone 17 512 ГБ Black — 89 500 ₽")))
        fields = {"item_title": "iPhone 17 256 ГБ Blue", "item_price": "65990"}
        history = []
        async def turn(question):
            response = await preview_reply(PreviewInput(text=question, history=history, **fields))
            self.assertEqual(response.action, "reply")
            history.extend([{"author": "client", "text": question},
                            *[{"author": "bot", **m.model_dump()} for m in response.messages]])
            self.assertEqual(len(response.messages), 1)
            return response.messages[0].text

        self.assertIn("75 990 ₽", await turn("Синий есть за 75 990?"))
        self.assertTrue((await turn("То есть это окончательно без старого телефона?")).startswith("Да, 75 990"))
        black = await turn("Не, чёрный вместо синего сколько?")
        self.assertIn("76 990 ₽", black)
        self.assertNotIn("75 990", black)
        self.assertNotIn("89 500", black)
        self.assertTrue((await turn("Это финальная цена?")).startswith("Да, 76 990"))
        self.assertIn("89 308 ₽", await turn("А сколько с карты спишут?"))
        different = await turn("Вместо чёрного хочу синий")
        self.assertIn("75 990 ₽", different)
        self.assertNotIn("76 990", different)

    async def test_confused_buyer_can_answer_a_question_with_just_the_ram_size(self):
        await self.save(AvitoBotConfig(enabled=True, price_list=(
            "MacBook Pro 14 M5 16/512 ГБ, Black — 171 990 ₽\n"
            "MacBook Pro 14 M5 24/1 ТБ, Black — 194 990 ₽")))
        history = []
        for text, expected in (("почём?", "171 990 ₽"), ("этот или тот?", "194 990 ₽"),
                               ("не понял какой именно", "Сколько оперативной памяти"), ("24", "194 990 ₽")):
            result = await preview_reply(PreviewInput(text=text, item_title="MacBook Pro 14 M5", history=history))
            self.assertEqual(result.action, "reply")
            self.assertIn(expected, result.messages[0].text)
            history.extend([{"author": "client", "text": text},
                            *[{"author": "bot", **m.model_dump()} for m in result.messages]])
        self.assertNotIn("171 990 ₽", result.messages[0].text)

    async def test_storefront_configuration_is_found_without_borrowing_any_price(self):
        title = 'iPad Air 13 (M4, 2026) Wi-Fi 128 гб Starlight'
        storefront = 'Планшет Apple iPad Air 13" (M4, 2026) 128 ГБ Wi-Fi, Starlight (Сияющая звезда)'
        price = ("iPad Air 13 M4 2026 Wi-Fi 128 ГБ Blue — 86 990 ₽\n"
                 "iPad Air 13 M4 2026 LTE 128 ГБ Starlight — 93 990 ₽")
        cfg = AvitoBotConfig(enabled=True, persona_name="Илья", price_list=price)
        await self.save(cfg)
        async with AsyncSessionFactory() as session:
            product = Product(name=storefront, slug=f"starlight-test-{uuid4()}", brand="Apple",
                              price=79990, stock_quantity=2)
            session.add(product)
            await session.flush()
            ctx = bot.ChatContext(title, "61990", None, [])
            with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("lookup must be deterministic"))):
                decision, _ = await bot.plan_chat_reply(session, cfg, ctx, "По чём?", {})
                self.assertEqual(decision.action, "reply")
                self.assertIn("Илья", decision.text)
                self.assertIn("Запрошенная комплектация отмечена в каталоге магазина как доступная.", decision.text)
                self.assertIn("Подтверждённой цены на неё в прайсе нет.", decision.text)
                self.assertIn("86 990 ₽", decision.text)
                self.assertIn("В цвете «сияющая звезда»", decision.text)
                self.assertIn("Могу предложить цвет «синий».", decision.text)
                self.assertNotIn("79 990 ₽", decision.text)
                self.assertNotIn("61 990 ₽", decision.text)
                self.assertEqual(decision.search[0]["storefront"], "in_stock")
                self.assertEqual(decision.quoted_subject["attributes"]["color"], "starlight")
                self.assertEqual([m["price_rub"] for m in decision.search[0]["matches"] if m.get("shown")], [86990])

                product.stock_quantity = 0
                await session.flush()
                decision, _ = await bot.plan_chat_reply(session, cfg, ctx, "По чём?", {})
                self.assertIn("Запрошенная комплектация есть в каталоге магазина.", decision.text)
                self.assertNotIn("в наличии", decision.text)

                wrong_ctx = bot.ChatContext(title.replace("128", "256"), None, None, [])
                decision, _ = await bot.plan_chat_reply(session, cfg, wrong_ctx, "По чём?", {})
                self.assertNotIn("storefront", decision.search[0])

        price += '\nПланшет Apple iPad Air 13 (M4, 2026) Wi-Fi 128 ГБ, Сияющая звезда — 83 990 ₽'
        await self.save(cfg.model_copy(update={"price_list": price}))
        preview = await preview_reply(PreviewInput(text="По чём?", item_title=title, item_price="61990"))
        self.assertEqual(preview.search[0]["status"], "exact")
        self.assertIn("83 990 ₽", preview.messages[0].text)
        self.assertNotIn("79 990 ₽", preview.messages[0].text)
        revision = preview.search[0]["revision"]
        async with AsyncSessionFactory.begin() as session:
            exact_key = preview.search[0]["matches"][0]["id"]
            await session.execute(update(variants).where(
                variants.c.import_id == revision, variants.c.key == exact_key,
            ).values(attributes={"storage_gb": 128, "color": "starlight сияющая звезда"}))
        await self.save(cfg.model_copy(update={
            "price_list": price, "llm_provider": "deepseek", "llm_api_key": "fake-test-key",
        }))
        model = AsyncMock(side_effect=[
            '{"queries":[]}',
            '{"reply":"Этой модели нет в наличии. Гарантия магазина 12 месяцев."}',
        ])
        with patch.object(bot, "llm_call", new=model):
            mixed = await preview_reply(PreviewInput(text="По чём? И какая гарантия?", item_title=title))
        self.assertEqual(mixed.search[0]["status"], "exact")
        self.assertIn("83 990 ₽", mixed.messages[0].text)
        self.assertIn("Гарантия магазина 12 месяцев.", mixed.messages[0].text)
        self.assertNotIn("нет в наличии", mixed.messages[0].text)

    async def test_ipad_year_alias_keeps_conflicting_years_and_hardware_apart(self):
        price = """iPad Air 13 M4 Wi-Fi 128 ГБ Space Gray — 79 990 ₽
iPad Air 13 M4 2025 Wi-Fi 128 ГБ Space Gray — 74 990 ₽
iPad Air 13 M4 2026 Wi-Fi 128 ГБ Blue — 86 990 ₽
iPad Air 11 M4 2026 Wi-Fi 128 ГБ Space Gray — 69 990 ₽
iPad Air 13 M4 2026 LTE 128 ГБ Space Gray — 99 990 ₽
iPad Air 13 M3 2026 Wi-Fi 128 ГБ Space Gray — 65 990 ₽
"""
        await self.save(AvitoBotConfig(enabled=True, price_list=price))
        response = await preview_reply(PreviewInput(
            text="по чем", item_title="iPad Air 13 (M4, 2026) Wi-Fi 128 гб, Space Gray",
        ))
        self.assertEqual(response.search[0]["status"], "same_model")
        self.assertEqual([match["price_rub"] for match in response.search[0]["matches"]], [86990])

    async def test_trade_in_duo_does_not_replace_selected_ipad_or_escalate(self):
        title = "iPad Air 13 (M4, 2026) Wi-Fi 128 гб, Space Gray"
        price = ("iPad Air 13 M4 2026 Wi-Fi 128 ГБ Blue — 86 990 ₽\n"
                 "iPad Air 13 M4 Wi-Fi 128 ГБ Space Gray — 79 990 ₽\n"
                 "iPhone Duo 256 ГБ White — 191 990 ₽")
        if path := os.environ.get("TAKESMART_CATALOG_SNAPSHOT"):
            price = Path(path).read_text()
        cfg = AvitoBotConfig(enabled=True, persona_name="Илья", price_list=price,
                            llm_provider="deepseek", llm_api_key="fake-test-key")
        await self.save(cfg)
        history = [
            {"author": "client", "text": "по чем, можно по карте? и хочу сдать свою технику"},
            {"author": "bot", "text": "iPad Air 13 M4 2026 Wi-Fi 128 ГБ, Blue — 86 990 ₽ без trade-in\n"
                                      "По trade-in напишите модель, объём памяти и состояние устройства."},
        ]
        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("known case must bypass LLM"))) as model:
            only_this = await preview_reply(PreviewInput(text="нет я только этот хочу", item_title=title, history=history))
            self.assertEqual(only_this.action, "reply", only_this.reason)
            self.assertIn("79 990 ₽", only_this.messages[0].text)
            self.assertNotIn("86 990 ₽", only_this.messages[0].text)
            history.append({"author": "client", "text": "нет я только этот хочу"})
            history.append({"author": "bot", "text": only_this.messages[0].text})

            for request in ("у меня айфон DUO 256gb", "новый айфон дуо", "нет я хочу сдать этот айфон дуо"):
                declined = await preview_reply(PreviewInput(text=request, item_title=title, history=history))
                self.assertEqual(declined.action, "reply", declined.reason)
                self.assertIn("iPhone Duo на 256 ГБ", declined.messages[0].text)
                self.assertIn("не принимаем по trade-in", declined.messages[0].text)
                self.assertNotIn("191 990", declined.messages[0].text)
                history.append({"author": "client", "text": request})
                history.append({"author": "staff", "text": "К сожалению, не можем принять."})

            again = await preview_reply(PreviewInput(text="А за этот сколько?", item_title=title, history=history))
            self.assertEqual(again.action, "reply", again.reason)
            self.assertIn("79 990 ₽", again.messages[0].text)
            self.assertNotIn("191 990", again.messages[0].text)

            mixed = await preview_reply(PreviewInput(text="По чём? И хочу сдать свой айфон Duo 256gb", item_title=title))
            self.assertEqual(mixed.action, "reply", mixed.reason)
            self.assertIn("79 990 ₽", mixed.messages[0].text)
            self.assertIn("не принимаем по trade-in", mixed.messages[0].text)
            model.assert_not_awaited()

        phone = bot.avito_quotes.trade_in_phone([], "хочу сдать iPhone Duo 256gb")
        self.assertIsNone(bot.avito_quotes.trade_in_rejection(phone, "iPhone Duo — 65 000–75 000 ₽"))
        for request in ("хочу купить iPhone Duo по trade-in", "не хочу сдавать iPhone Duo"):
            self.assertIsNone(bot.avito_quotes.trade_in_phone([], request))

        await self.save(cfg.model_copy(update={"trade_in_prices": "iPhone Duo — 65 000–75 000 ₽"}))
        with patch.object(bot, "llm_call", new=AsyncMock(return_value='{"reply":"Подскажите состояние телефона."}')) as accepted:
            reply = await preview_reply(PreviewInput(text="хочу сдать iPhone Duo 256gb", item_title=title))
            self.assertEqual(reply.action, "reply", reply.reason)
            accepted.assert_not_awaited()
            self.assertIn("iPhone Duo на 256 ГБ подходит по модели", reply.messages[0].text)

    async def test_shared_local_color_and_specific_shade_in_chat(self):
        await self.save(AvitoBotConfig(enabled=True, price_list="""
Google Pixel 11 Pro XL 12/256 Obsidian — 82 990 ₽
Google Pixel 11 Pro XL 12/256 Jet Black — 84 990 ₽
Google Pixel 11 Pro XL 12/256 Snow — 85 990 ₽
Google Pixel 11 Pro XL 12/512 Obsidian — 89 990 ₽
Google Pixel 11 Pro XL 12/512 Snow — 88 990 ₽
"""))
        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("catalog lookup required"))):
            first = await preview_reply(PreviewInput(text="по чем", item_title="Google Pixel 11 Pro XL 12/256, чёрный"))
            self.assertEqual(first.action, "reply", first.reason)
            self.assertEqual(first.search[0]["status"], "exact")
            text = first.messages[0].text
            self.assertIn("Здравствуйте", text)
            for name, price in (("Obsidian", "82 990 ₽"), ("Jet Black", "84 990 ₽")):
                self.assertTrue(any(name.lower() in line.lower() and price in line for line in text.splitlines()), text)
            for wrong in ("85 990 ₽", "89 990 ₽", "не могу подтвердить"):
                self.assertNotIn(wrong, text)
            followup = await preview_reply(PreviewInput(
                text="Только Obsidian", item_title="Google Pixel 11 Pro XL 12/256, чёрный",
                history=[{"author": "client", "text": "по чем"}, {"author": "bot", **first.messages[0].model_dump()}],
            ))
            self.assertEqual(followup.action, "reply", followup.reason)
            self.assertEqual(followup.search[0]["status"], "exact")
            self.assertIn("82 990 ₽", followup.messages[0].text)
            for wrong in ("84 990 ₽", "85 990 ₽", "89 990 ₽"):
                self.assertNotIn(wrong, followup.messages[0].text)
            from_text = await preview_reply(PreviewInput(
                text="А на 512?", item_title="Google Pixel 11 Pro XL 12/256, чёрный", history=[
                    {"author": "client", "text": "по чем"}, {"author": "bot", "text": first.messages[0].text},
                ],
            ))
            self.assertEqual(from_text.action, "reply", from_text.reason)
            self.assertIn("89 990 ₽", from_text.messages[0].text)
            self.assertNotIn("88 990 ₽", from_text.messages[0].text)

    async def test_price_file_teaches_new_shade_to_listing_and_followup(self):
        await self.save(AvitoBotConfig(enabled=True, price_list="""
@|31100|Dyson HS08, Lunar Mist||Lunar Mist|лунный туман||||
@|32200|Dyson HS08, Ceramic Pink||Ceramic Pink|розовый||||
!|Acme|speaker|Pulse V2|41400|да|{"color":"Lunar Mist","color_ru":"лунный туман"}
!|Acme|speaker|Pulse V2|42800|да|{"color":"White"}
"""))
        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("catalog lookup required"))):
            for label in ("Lunar Mist", "лунный туман", "Lunar Mist (лунный туман)", "лунный туман (Lunar Mist)"):
                first = await preview_reply(PreviewInput(text="по чем", item_title=f"Dyson HS08, {label}"))
                self.assertEqual(first.action, "reply", label)
                self.assertEqual(first.search[0]["status"], "exact", label)
                self.assertIn("31 100 ₽", first.messages[0].text)
                self.assertNotIn("32 200 ₽", first.messages[0].text)

            listing = "Dyson HS08, Ceramic Pink"
            previous = await preview_reply(PreviewInput(text="по чем", item_title=listing))
            followup = await preview_reply(PreviewInput(
                text="А лунный туман?", item_title=listing, history=[
                    {"author": "client", "text": "по чем"}, {"author": "bot", **previous.messages[0].model_dump()},
                ],
            ))
            self.assertEqual(followup.action, "reply", followup.reason)
            self.assertEqual(followup.search[0]["status"], "exact")
            self.assertIn("31 100 ₽", followup.messages[0].text)
            self.assertNotIn("32 200 ₽", followup.messages[0].text)

            speaker = await preview_reply(PreviewInput(text="по чем", item_title="Acme Pulse V2, лунный туман"))
            self.assertEqual(speaker.action, "reply", speaker.reason)
            self.assertEqual(speaker.search[0]["status"], "exact")
            self.assertIn("41 400 ₽", speaker.messages[0].text)
            for wrong in ("42 800 ₽", "31 100 ₽", "32 200 ₽"):
                self.assertNotIn(wrong, speaker.messages[0].text)

    async def test_spoken_finishes_and_nearest_colour_precede_cheapest(self):
        raw = """iPhone 18 Pro 256 Black — 89 000 ₽
iPhone 18 Pro 256 Burgundy — 95 000 ₽
iPhone 18 Pro 256 Glacier — 97 000 ₽
iPhone 18 Pro 512 Blue — 99 000 ₽
Google Pixel 11 Pro 256 Obsidian — 69 000 ₽
Google Pixel 11 Pro 256 Frost — 71 000 ₽
MacBook Air 15 M5 16/512 Midnight — 99 000 ₽
MacBook Air 15 M5 16/512 Sky Blue — 103 000 ₽
iPhone 18 Pro Max 256 White eSIM — 110 000 ₽
iPhone 18 Pro Max 256 Black SIM+eSIM — 113 000 ₽
iPhone 18 Pro Max 256 Silver SIM+eSIM — 118 000 ₽
iPhone 18 Pro Max 256 Burgundy eSIM — 119 000 ₽
iPhone 18 Pro Max 512 Burgundy eSIM — 125 000 ₽"""
        palette = catalog.import_colors(raw)
        self.assertEqual(palette.mentions("А Бургунди есть?"), ["burgundy"])
        self.assertEqual(palette.mentions("в цвете бордо"), ["burgundy"])
        self.assertEqual(palette.mentions("у вас есть скай блю?"), ["sky blue"])
        self.assertEqual(palette.mentions("слушаю блюз"), [])
        await self.save(AvitoBotConfig(enabled=False, price_list=raw))
        async with AsyncSessionFactory() as session:
            revision = await catalog.active_import(session, raw)
            for title, requested, expected, status in (
                ("iPhone 18 Pro 256", "Бургунди", "burgundy", "exact"),
                ("iPhone 18 Pro 256", "БОРДОВУЮ", "burgundy", "exact"),
                ("iPhone 18 Pro 256", "синий", "glacier", "same_model"),
                ("iPhone 18 Pro 512", "Blue", "blue", "exact"),
                ("Google Pixel 11 Pro 256", "синем", "frost", "same_model"),
                ("MacBook Air 15 M5 16/512", "Blue", "sky blue", "same_model"),
            ):
                with self.subTest(title=title, requested=requested):
                    base = catalog.listing_query(title, palette)
                    size = base.attributes.get("storage_gb")
                    self.assertIsNotNone(size)
                    query = base.model_copy(update={"attributes": {**base.attributes, "color": requested}})
                    result = await catalog.search(session, revision, query, limit=1, palette=palette)
                    self.assertEqual(result.status, status)
                    match, = result.matches
                    attrs = match.item.attributes["catalog_attributes"]
                    self.assertEqual(attrs["color"], expected)
                    self.assertEqual(attrs["storage_gb"], size)
                    self.assertEqual(set(match.differences), {"color"} if status == "same_model" else set())
                    if status == "same_model":
                        strict = query.model_copy(update={"required": ["color", "storage_gb"]})
                        self.assertFalse((await catalog.search(session, revision, strict, palette=palette)).matches)

        title = "iPhone 18 Pro Max 256 ГБ, eSIM"
        for text, wanted, status, price in (
            ("айфон про Макс 18 на 256 белый с симкой?", {"sim": "has_physical", "storage_gb": 256}, "same_model", "118 000"),
            ("А Бургунди в наличии?", {"color": "burgundy", "storage_gb": 256}, "exact", "119 000"),
            ("18 про Макс 512 гб есим", {"sim": "esim_only", "storage_gb": 512}, "exact", "125 000"),
        ):
            with self.subTest(text=text):
                reply = await preview_reply(PreviewInput(text=text, item_title=title))
                self.assertEqual(reply.action, "reply", reply.reason)
                result, = reply.search
                self.assertEqual(result["status"], status)
                self.assertTrue(wanted.items() <= result["query"]["attributes"].items())
                answer = "\n".join(message.text for message in reply.messages)
                self.assertIn(price, answer)
                self.assertNotIn("113 000", answer)
                if status == "same_model":
                    self.assertIn("серебрист", answer.lower())

    async def test_model_switch_inherits_only_requested_colour(self):
        await self.save(AvitoBotConfig(enabled=False, price_list="""iPhone 18 Pro Max 256 Black — 141 110 ₽
iPhone 18 Pro Max 256 Burgundy — 142 110 ₽
iPhone 18 Pro 256 Black — 120 110 ₽
iPhone 18 Pro 256 Burgundy — 129 110 ₽
Samsung Galaxy S26 Ultra 12/256 Black — 80 110 ₽
Samsung Galaxy S26 Ultra 12/256 Burgundy — 83 110 ₽
Google Pixel 11 Pro XL 12/256 Snow — 79 110 ₽
Google Pixel 11 Pro XL 12/256 Obsidian — 84 110 ₽"""))
        title = "iPhone 18 Pro Max, 256 ГБ, Black"
        first_text = "А Бургунди в наличии?"
        first = await preview_reply(PreviewInput(text=first_text, item_title=title))
        self.assertIn("142 110 ₽", first.messages[0].text)
        history = [{"author": "client", "text": first_text}, {"author": "bot", **first.messages[0].model_dump()}]
        for text, model, colour, prices in (
            ("Ок, а если обычный 18 про на 256 в этом же цвете?", "iPhone 18 Pro", "burgundy", {"129 110"}),
            ("А обычный 18 про на 256?", "iPhone 18 Pro", None, {"120 110", "129 110"}),
            ("А Samsung Galaxy S26 Ultra на 256 такого же цвета", "Galaxy S26 Ultra", "burgundy", {"83 110"}),
            ("А Samsung Galaxy S26 Ultra чёрный на 256?", "Galaxy S26 Ultra", "черный", {"80 110"}),
        ):
            with self.subTest(text=text):
                reply = await preview_reply(PreviewInput(text=text, item_title=title, history=history))
                result, = reply.search
                self.assertEqual(catalog.model_key(result["query"]["model"], result["query"]["brand"]),
                                 catalog.model_key(model, result["query"]["brand"]))
                self.assertEqual(result["query"]["attributes"].get("color"), colour)
                self.assertEqual({val for val in ("141 110", "142 110", "120 110", "129 110", "80 110", "83 110")
                                  if val in reply.messages[0].text}, prices)
        options = await preview_reply(PreviewInput(text="А обычный 18 про на 256?", item_title=title, history=history))
        history += [{"author": "client", "text": "А обычный 18 про на 256?"},
                    {"author": "bot", **options.messages[0].model_dump()}]
        unclear = await preview_reply(PreviewInput(text="А S26 Ultra в том же цвете?", item_title=title, history=history))
        self.assertFalse(unclear.search)
        self.assertIn("цвет", unclear.messages[0].text.lower())
        # Pixel is identified from the catalog, independently of the iPhone/Samsung shorthand parser.
        phone = await preview_reply(PreviewInput(text="Чёрный сколько?", item_title=title))
        pixel = await preview_reply(PreviewInput(
            text="А Google Pixel 11 Pro XL 12/256 такого же цвета?", item_title=title,
            history=[{"author": "client", "text": "Чёрный сколько?"}, {"author": "bot", **phone.messages[0].model_dump()}],
        ))
        self.assertEqual(pixel.search[0]["query"]["model"], "Google Pixel 11 Pro XL")
        self.assertIn("84 110", pixel.messages[0].text)
        self.assertNotIn("79 110", pixel.messages[0].text)

    async def test_customer_correction_prices_the_requested_edition_and_keeps_it_for_card(self):
        await self.save(AvitoBotConfig(enabled=False, price_list="""PlayStation 5 Slim Digital 1 ТБ — 44 990 ₽
PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 49 250 ₽
iPhone 18 Pro Max 256 Black — 109 500 ₽
Samsung Galaxy S26 Ultra 12/512 Black — 85 000 ₽"""))
        listing = "PlayStation 5 Slim Digital 1 ТБ"
        history = [{"author": "client", "text": "Добрый день, хочу PS5 для игр на дисках."},
                   {"author": "bot", "text": listing + " — 44 990 ₽ без trade-in"}]
        corrected = "Я же просил с приводом, а мне опять Digital показываете. Можно просто цену той, куда диск вставляется?"
        returned = "Знаете, всё-таки вернусь к той, с приводом. Сколько с карты спишут за неё? Бронировать пока не надо."
        for question, expected in ((corrected, "49 250 ₽"), (returned, "57 130 ₽")):
            with self.subTest(question=question):
                reply = await preview_reply(PreviewInput(item_title=listing, text=question, history=history))
                self.assertEqual(reply.action, "reply")
                self.assertIsNone(reply.order)
                answer = "\n".join(m.text for m in reply.messages)
                self.assertIn(expected, answer)
                self.assertNotIn("44 990", answer)
                self.assertNotIn("52 188", answer)
                shown = [m for r in reply.search for m in r["matches"] if m["shown"]]
                self.assertTrue(shown)
                self.assertEqual({(m["price_rub"], m["relation"]) for m in shown}, {(49250, "exact")})
                history += [{"author": "client", "text": question}, *[{"author": "bot", **m.model_dump()} for m in reply.messages]]
        other = await preview_reply(PreviewInput(item_title="iPhone 18 Pro Max 256 Black",
            text="Я же просил Samsung S26 Ultra на 512, а вы мне опять iPhone 18 показываете. Какая цена?"))
        self.assertIn("85 000 ₽", other.messages[0].text)
        self.assertNotIn("109 500", other.messages[0].text)

    async def test_full_price_snapshot(self):
        path = os.environ.get("TAKESMART_CATALOG_SNAPSHOT")
        if not path:
            self.skipTest("set TAKESMART_CATALOG_SNAPSHOT to an offline price snapshot")
        raw = Path(path).read_text()
        rows, errors = catalog.prepare(raw)
        self.assertFalse(errors, errors)
        self.assertTrue(rows)
        cfg = AvitoBotConfig(enabled=True, persona_name="Илья", price_list=raw)
        await self.save(cfg)
        palette = catalog.import_colors(raw)
        async with AsyncSessionFactory() as session:
            revision = await catalog.active_import(session, raw)
            published = (await session.execute(catalog.rows_for(revision))).all()
            self.assertEqual({row["key"] for row in rows}, {row.key for row in published})
            imported = {row["key"]: row["item"] for row in rows}
            misses = []
            for row in published:
                if not row.available:
                    continue
                query = catalog.ProductQuery(model_id=row.model_id,
                    attributes={key: value for key, value in row.attributes.items() if key != "few"})
                result = await catalog.search(session, revision, query, allow_other_models=False)
                matched = next((m for m in result.matches if m.item.key == row.key and m.item.price == row.price
                                and m.relation == "exact"), None)
                self.assertIsNotNone(matched, row.name)
                old_reply = bot.avito_quotes._line(matched)
                recovered, _ = bot.avito_quotes.conversation_subject(
                    bot.ChatContext(history=[("bot", old_reply)]), palette,
                )
                self.assertIsNotNone(recovered, old_reply)
                self.assertEqual(catalog.model_key(recovered.model, row.brand_key), row.model_key, old_reply)
                self.assertEqual(recovered.attributes, query.attributes, old_reply)
                item = imported[row.key]
                entered_title = ", ".join([item.name] + [
                    item.attributes[key] for key in ("country", "sim") if item.attributes.get(key)
                ])
                foreign_listing = IPHONE if row.brand_key == "dyson" else "Dyson HS08 Ceramic Pink"
                switched, _ = await bot.plan_chat_reply(
                    session, cfg, bot.ChatContext(item_title=foreign_listing), f"Сколько стоит {entered_title}?", {},
                )
                shown = [m for result in switched.search for m in result["matches"] if m.get("shown")]
                self.assertEqual(switched.action, "reply", entered_title)
                self.assertTrue(any(m["id"] == row.key and m["price_rub"] == row.price for m in shown), entered_title)
                self.assertEqual({m["name"] for m in shown}, {item.name}, entered_title)
                color, russian = item.attributes.get("color"), item.attributes.get("color_ru")
                names = [(item.name, True)]
                if color and russian:
                    model, separator, suffix = item.name.rpartition(color)
                    self.assertTrue(separator, f"{color!r} missing in source name {item.name!r}")
                    names.extend((model + label + suffix, specific) for label, specific in (
                        (russian, False), (f"{color} ({russian})", True), (f"{russian} ({color})", True),
                    ))
                for name, specific in names:
                    title = ", ".join([name] + [
                        item.attributes[key] for key in ("country", "sim") if item.attributes.get(key)
                    ])
                    decision, replies = await bot.plan_chat_reply(session, cfg, bot.ChatContext(item_title=title),
                                                                   "по чем", {})
                    self.assertEqual(decision.action, "reply", title)
                    self.assertEqual(len(replies), 1, title)
                    reply_text = replies[0].text
                    self.assertIn("Илья", reply_text, title)
                    for denial in ("нет в наличии", "нет точной комплектации", "не могу подтвердить"):
                        self.assertNotIn(denial, reply_text.casefold(), title)
                    trace = decision.search[0] if decision.search else {}
                    exact = [m for m in trace.get("matches", []) if m["relation"] == "exact"]
                    if color and specific:
                        self.assertEqual({m["attributes"].get("color") for m in exact} - {row.attributes["color"]},
                                         set(), title)
                    if specific:
                        self.assertIn(f"{int(row.price):,} ₽".replace(",", " "), reply_text, title)
                    found_original = any(m["id"] == row.key and m["price_rub"] == row.price for m in exact)
                    shown_prices = [f"{m['price_rub']:,} ₽".replace(",", " ") for m in exact if m.get("shown")]
                    kept_color = not color or trace.get("query", {}).get("attributes", {}).get("color")
                    if not (found_original and kept_color and any(price in reply_text for price in shown_prices)):
                        misses.append((title, trace.get("query"), reply_text))
            self.assertEqual(len(misses), 0, f"Position title lookup failures (first 12): {misses[:12]}")

    async def test_catalog_and_pilot_through_runtime(self):
        cfg = AvitoBotConfig(
            enabled=True, listing_scope="selected", allowed_listing_ids=[1001], collect_messages_seconds=15,
            mode="auto", human_mode=False, orders_enabled=True, price_list=PRICE,
            llm_provider="deepseek", llm_api_key="fake-test-key",
            first_message="Здравствуйте! Цена по объявлению {price}",
        )
        await self.save(cfg.model_copy(update={"price_list": "iPhone 16 128 White — 59 990 ₽"}))
        await self.save(cfg)
        async with AsyncSessionFactory() as session:
            known_old = await catalog.active_import(session, "iPhone 16 128 White — 59 990 ₽")
            self.assertIsNotNone(known_old)
            revision = await catalog.active_import(session, PRICE)
            source = await session.scalar(select(imports.c.source).where(imports.c.id == revision))
            self.assertIn("Samsung S26 Ultra 16 256", source)
            position_count = len((await session.execute(
                select(variants.c.key).where(variants.c.import_id == revision)
            )).all())
            self.assertEqual(position_count, 11)

            query = catalog.ProductQuery(brand="Samsung", category="smartphone", model="С26 ультра",
                attributes={"ram_gb": 16, "storage_gb": 256, "sim": "two_physical", "color": "чёрный"},
                required=["sim"])
            result = await catalog.search(session, revision, query)
            self.assertEqual(result.status, "exact")
            self.assertEqual([m.item.price for m in result.matches], [80000, 81000])
            self.assertEqual(result.matches[1].differences["color"]["found"], "silver")
            result = await catalog.search(session, revision, query.model_copy(update={
                "attributes": {**query.attributes, "color": "blue"},
            }))
            self.assertEqual(result.status, "same_model")
            self.assertEqual({m.item.price for m in result.matches}, {80000, 81000})
            vacuum = await catalog.search(session, revision, catalog.ProductQuery(
                brand="Dyson", category="vacuum", model="V15 Detect", attributes={"kit": "Absolute"},
            ))
            self.assertEqual(vacuum.status, "exact")
            self.assertNotIn("sim", vacuum.context()["matches"][0]["attributes"])
            self.assertEqual(vacuum.matches[1].differences["kit"]["found"], "animal")

            iphone_card = Product(name=IPHONE, slug="avito-integration-iphone", price=1, stock_quantity=3)
            samsung_card = Product(name=SAMSUNG, slug="avito-integration-samsung", price=2, stock_quantity=3)
            session.add_all([iphone_card, samsung_card])
            await session.flush()
            iphone_id, samsung_id = iphone_card.id, samsung_card.id
            session.add(AvitoItemLink(item_id=1001, item_title=SAMSUNG, product_id=samsung_id))
            chats = [
                AvitoChat(avito_chat_id=f"integration-{uuid4()}", item_id=listing_id, item_title=SAMSUNG,
                          client_name="Тестовый Покупатель")
                for listing_id in (1001, 1002, None)
            ]
            session.add_all(chats)
            await session.commit()
            selected_id, excluded_id, unknown_id = [chat.id for chat in chats]
            selected_external, excluded_external, unknown_external = [chat.avito_chat_id for chat in chats]

        update = PriceUpdateIn(text="Samsung S26 Ultra 16/256 Black 2 SIM — 82 000 ₽", mode="add")
        diff = await price_list_preview(update)
        self.assertFalse(diff["errors"])
        self.assertEqual(len(diff["changes"]), 1)
        self.assertEqual(diff["changes"][0]["old_price"], 80000)
        updated = await price_list_apply(PriceApplyIn(**update.model_dump(), base_hash=diff["base_hash"]))
        async with AsyncSessionFactory() as session:
            new_revision = await catalog.active_import(session, updated.price_list)
            self.assertNotEqual(new_revision, revision)
            new_result = await catalog.search(session, new_revision, query)
            self.assertEqual([match.item.price for match in new_result.matches], [82000, 81000])
            self.assertEqual((await catalog.search(session, revision, query)).matches[0].item.price, 80000)
            source = await session.scalar(select(imports.c.source).where(imports.c.id == new_revision))
            self.assertEqual(source, update.text)
        undone = await price_list_undo()
        self.assertEqual(undone.price_list, PRICE)

        listing_id = 9007199254740993
        with patch.object(avito_client, "_request", new=AsyncMock(return_value={"resources": [
            {"id": listing_id, "title": "Активное объявление", "status": "active"},
        ]})) as request:
            listings = await list_listings(page=2, source="avito")
            self.assertEqual(listings["items"][0]["id"], str(listing_id))
            self.assertEqual(request.await_args.args[1:], ("GET", "/core/v1/items"))
            self.assertEqual(request.await_args.kwargs["params"], {"page": 2, "per_page": 50, "status": "active"})
        listing_ids = {item["id"] for item in (await list_listings(page=1, source="chats"))["items"]}
        self.assertTrue({"1001", "1002"}.issubset(listing_ids))

        async def samsung_model(_config, messages):
            if messages[0]["content"].startswith("Извлеки поисковые"):
                return json.dumps({"queries": [query.model_dump()]})
            return json.dumps({"reply": "Чёрный Samsung Galaxy S26 Ultra 16/256 ГБ, две физические SIM — 81 000 ₽."})

        with patch.object(bot, "llm_call", new=samsung_model):
            samsung = await preview_reply(PreviewInput(
                text="Samsung S26 Ultra 16 256 2 SIM чёрный сколько стоит?", item_id=1001, item_title=SAMSUNG,
            ))
            self.assertEqual(samsung.action, "reply", samsung.reason)
            self.assertTrue(any("80 000 ₽" in message.text for message in samsung.messages))
            self.assertFalse(any("81 000 ₽" in message.text for message in samsung.messages))

        async def samsung_short(_config, messages):
            if messages[0]["content"].startswith("Извлеки поисковые"):
                return json.dumps({"queries": [query.model_dump()]})
            return json.dumps({"reply": "Да, в наличии — 81 000 ₽."})

        with patch.object(bot, "llm_call", new=samsung_short):
            samsung = await preview_reply(PreviewInput(
                text="Samsung S26 Ultra 16 256 2 SIM чёрный сколько стоит?", item_id=1001,
                item_title="Samsung Galaxy S26 Ultra",
            ))
            self.assertEqual(samsung.action, "reply", samsung.reason)
            self.assertTrue(any("80 000 ₽" in message.text for message in samsung.messages))

        async def dyson_model(_config, messages):
            if messages[0]["content"].startswith("Извлеки поисковые"):
                return json.dumps({"queries": [{
                    "brand": "Dyson", "category": "vacuum", "model": "V15 Detect",
                    "attributes": {"kit": "absolute"},
                }]})
            return json.dumps({"reply": "Dyson V15 Detect Absolute есть за 45 000 ₽."})

        with patch.object(bot, "llm_call", new=dyson_model):
            dyson = await preview_reply(PreviewInput(text="А Dyson V15 Detect Absolute сколько?", item_id=1001, item_title=SAMSUNG))
            self.assertEqual(dyson.action, "reply", dyson.reason)
            self.assertTrue(any("50 000 ₽" in message.text for message in dyson.messages))

        buyer_text = "А iPhone 17 Pro 256 оранжевый есть? Беру, самовывоз. Иванов Иван +79990000001"
        calls = []

        async def model(_config, messages):
            system = messages[0]["content"]
            calls.append(system)
            if system.startswith("Извлеки поисковые"):
                self.assertIn("Samsung", system)
                return json.dumps({"queries": [{
                    "brand": "Apple", "category": "smartphone", "model": "iPhone 17 Pro",
                    "attributes": {"storage_gb": 256, "color": "orange"},
                }], "booking_requested": True})
            self.assertNotIn("80000", system)
            self.assertNotIn("81000", system)
            self.assertIn("99000", system)
            self.assertIn("[1]", system)
            return json.dumps({"reply": "Оранжевый iPhone 17 Pro 256 ГБ — 99 000 ₽. Заявка оформлена.",
                "order": {"item": 1, "method": "pickup", "name": "Иванов Иван", "phone": "+79990000001"}})

        async def verified_send(_cfg, chat, msg, _session):
            async with AsyncSessionFactory() as verifier:
                persisted_chat = await verifier.get(AvitoChat, chat.id)
                order = await verifier.get(Order, persisted_chat.order_id)
                self.assertEqual(int(order.total_amount), 99000)
                self.assertEqual((await verifier.get(Product, iphone_id)).stock_quantity, 3)
                self.assertEqual((await verifier.get(Product, samsung_id)).stock_quantity, 3)
            self.assertNotIn("80 000", msg.text)
            return None

        with (patch.object(bot, "llm_call", new=model),
              patch.object(bot, "_send", new=AsyncMock(side_effect=verified_send)) as send,
              patch.object(bot, "send_order_push", new=AsyncMock()),
              patch.object(bot, "send_push_to_all", new=AsyncMock())):
            await bot.handle_incoming(selected_external, str(uuid4()), 999, "Добрый день")
            async with AsyncSessionFactory() as session:
                first_due = (await session.get(AvitoChat, selected_id)).reply_due_at
                self.assertGreater(first_due - bot._now(), timedelta(seconds=13))
            await bot.handle_incoming(selected_external, str(uuid4()), 999, buyer_text)
            await bot.handle_incoming(excluded_external, str(uuid4()), 999, buyer_text)
            await bot.handle_incoming(unknown_external, str(uuid4()), 999, buyer_text)
            async with AsyncSessionFactory() as session:
                self.assertGreater((await session.get(AvitoChat, selected_id)).reply_due_at, first_due)
                self.assertIsNone((await session.get(AvitoChat, excluded_id)).reply_due_at)
                self.assertIsNone((await session.get(AvitoChat, unknown_id)).reply_due_at)
            denied = await preview_reply(PreviewInput(text=buyer_text, item_id=1002, item_title=SAMSUNG))
            self.assertEqual(denied.action, "silent")
            self.assertFalse(calls)
            preview = await preview_reply(PreviewInput(text=buyer_text, item_id=1001, item_title=SAMSUNG))
            self.assertEqual(preview.search[0]["status"], "exact")
            self.assertEqual(preview.order["product_id"], str(iphone_id))
            await bot._process_chat(selected_id)
            async with AsyncSessionFactory() as session:
                queued = (await session.execute(select(AvitoMessage).where(
                    AvitoMessage.chat_id == selected_id, AvitoMessage.status == "scheduled",
                ))).scalar_one()
                queued_id = queued.id
                self.assertEqual(queued.text, preview.messages[0].text)
            await bot.deliver_due_message(queued_id)
            send.assert_awaited_once()

            async with AsyncSessionFactory() as session:
                late = AvitoMessage(chat_id=selected_id, author="bot", status="scheduled", text="Ещё ответ")
                session.add(late)
                await session.commit()
                late_id = late.id
            await self.save(cfg.model_copy(update={"allowed_listing_ids": []}))
            await bot.deliver_due_message(late_id)
            async with AsyncSessionFactory() as session:
                self.assertEqual((await session.get(AvitoMessage, late_id)).status, "discarded")
            send.assert_awaited_once()

    async def test_duo_contextual_price_and_mixed_transfer(self):
        cfg = AvitoBotConfig(
            enabled=True, listing_scope="selected", allowed_listing_ids=[1001, 1003], collect_messages_seconds=5,
            mode="auto", human_mode=False, orders_enabled=False, price_list=PRICE, greeting="",
            llm_provider="deepseek", llm_api_key="fake-test-key",
        )
        await self.save(cfg)

        async def duo_model(_config, messages):
            if messages[0]["content"].startswith("Извлеки поисковые"):
                if "а на 512?" in messages[0]["content"].lower():
                    return json.dumps({"queries": [{
                        "brand": "Apple", "category": "smartphone", "model": "iPhone Duo",
                        "attributes": {"storage_gb": 512, "color": "white", "sim": "esim"},
                    }]})
                return json.dumps({"queries": [{
                    "brand": "Apple", "category": "smartphone", "model": "iPhone Duo",
                    "attributes": {"storage_gb": 1024, "color": "white", "sim": "esim"},
                }]})
            return json.dumps({"reply": (
                "Илья, добрый вечер! Подскажите, пожалуйста, есть ли в наличии iPhone Duo 1 ТБ белый? "
                "И можно ли оплатить переводом на расчётный счёт (юрлицо)?"
            )})

        listing = "iPhone Duo, 1 ТБ, eSIM"
        buyer_mixed = (
            "Здравствуйте, айфон duo 1tb белый какая цена? Могу ли я вам сделать банковский перевод? "
            "Номер счета получателя, банк получателя и БИК"
        )
        async with AsyncSessionFactory() as session:
            live = AvitoChat(avito_chat_id=f"integration-{uuid4()}", item_id=1003, item_title=listing)
            session.add(live)
            await session.commit()
            live_id, live_external = live.id, live.avito_chat_id
        started = bot._now()
        await bot.handle_incoming(live_external, str(uuid4()), 999, "Белый на терабайт сколько?")
        async with AsyncSessionFactory() as session:
            due = (await session.get(AvitoChat, live_id)).reply_due_at
            self.assertGreater(due - started, timedelta(seconds=4))
            self.assertLess(due - started, timedelta(seconds=7))

        with patch.object(bot, "llm_call", new=duo_model):
            price = await preview_reply(PreviewInput(
                text="белый на терабайт сколько?", item_id=1003, item_title=listing,
            ))
            self.assertEqual(price.action, "reply", price.reason)
            self.assertTrue(any("264 990 ₽" in message.text for message in price.messages))
            self.assertFalse(any("259 990 ₽" in message.text for message in price.messages))
            self.assertEqual(len(price.messages), 1)
            self.assertIn("Здравствуйте", price.messages[0].text)

            white = await preview_reply(PreviewInput(text="Белый сколько?", item_id=1003, item_title=listing))
            white_text = white.messages[0].text
            self.assertIn("219 990 ₽", white_text)
            self.assertIn("239 990 ₽", white_text)
            self.assertIn("264 990 ₽", white_text)
            self.assertNotIn("259 990 ₽", white_text)

            followup = await preview_reply(PreviewInput(
                text="а на 512?", item_id=1001, item_title=SAMSUNG,
                history=[
                    {"author": "client", "text": "Белый на терабайт сколько?"},
                    {"author": "bot", "text": price.messages[0].text},
                ],
            ))
            self.assertEqual(followup.action, "reply", followup.reason)
            self.assertTrue(any("239 990 ₽" in message.text for message in followup.messages),
                            (price.messages[0].text, followup.search, [message.text for message in followup.messages]))
            self.assertFalse(any("234 990 ₽" in message.text for message in followup.messages))

            no_call = AsyncMock(side_effect=AssertionError("clear catalog price should not call the model"))
            with patch.object(bot, "llm_call", new=no_call):
                fallback = await preview_reply(PreviewInput(
                    text="iPhone Duo 1 ТБ белый сколько стоит?", item_id=1003, item_title=listing,
                ))
            no_call.assert_not_awaited()
            self.assertEqual(fallback.action, "reply", fallback.reason)
            self.assertTrue(any("264 990 ₽" in message.text for message in fallback.messages))
            self.assertFalse(any("259 990 ₽" in message.text for message in fallback.messages))

            greeting_call = AsyncMock(side_effect=AssertionError("non-price greeting should not call the model"))
            with patch.object(bot, "llm_call", new=greeting_call):
                greeting = await preview_reply(PreviewInput(
                    text="Привет, я сейчас приеду", item_id=1003, item_title=listing,
                ))
            greeting_call.assert_not_awaited()
            greeting_text = " ".join(message.text for message in greeting.messages)
            self.assertNotIn("264 990 ₽", greeting_text)
            self.assertNotIn("259 990 ₽", greeting_text)

            extraction_calls = []

            async def malformed_then_delivery(_config, messages):
                system = messages[0]["content"]
                extraction_calls.append(system)
                if system.startswith("Извлеки поисковые"):
                    return "Уточню запрос: белый Duo 1 ТБ, цена и доставка."
                return json.dumps({"reply": "Белый iPhone Duo 1 ТБ — 264 990 ₽. Доставка есть."})

            with patch.object(bot, "llm_call", new=malformed_then_delivery):
                delivery = await preview_reply(PreviewInput(
                    text="Белый Duo 1 ТБ сколько, и доставка есть?", item_id=1003, item_title=listing,
                ))
            self.assertEqual(len(extraction_calls), 2)
            self.assertTrue(extraction_calls[0].startswith("Извлеки поисковые"))
            delivery_text = " ".join(message.text for message in delivery.messages)
            self.assertEqual(delivery_text.count("264 990 ₽"), 1)
            self.assertIn("достав", delivery_text.lower())

            echo = await preview_reply(PreviewInput(
                text="Белый Duo 1 ТБ сколько, и доставка есть?", item_id=1003, item_title=listing,
            ))
            self.assertEqual(echo.action, "reply", echo.reason)
            self.assertIn("264 990 ₽", echo.messages[0].text)
            self.assertNotIn("Илья, добрый вечер", echo.messages[0].text)

            mixed = await preview_reply(PreviewInput(
                text=buyer_mixed, item_id=1003, item_title=listing,
            ))
            self.assertIn(mixed.action, ("reply", "handoff"), mixed.reason)
            mixed_text = " ".join(message.text for message in mixed.messages)
            self.assertIn("264 990 ₽", mixed_text)
            self.assertNotIn("Илья, добрый вечер", mixed_text)
            self.assertNotIn("расчётный счёт", mixed_text)
            self.assertNotIn("Номер счета", mixed_text)
            self.assertIn("переводу", mixed_text)

    async def test_enable_setting_survives_in_flight_reconnect(self):
        await self.save(AvitoBotConfig(
            enabled=False, listing_scope="selected", allowed_listing_ids=[5001], collect_messages_seconds=5,
            avito_client_id="fake-id", avito_client_secret="fake-secret", webhook_secret="fake-hook",
        ))

        async def enable_while_connecting(_creds, _url):
            response = await put_settings(AvitoBotConfigIn(enabled=True))
            self.assertTrue(response.enabled)

        with (patch.object(avito_client, "get_self", new=AsyncMock(return_value={"id": 42})),
              patch.object(avito_client, "subscribe_webhook", new=enable_while_connecting)):
            connected = await connect()
        self.assertTrue(connected.ok, connected.detail)
        settings = await get_settings()
        self.assertTrue(settings.enabled)
        self.assertIsNotNone(settings.avito_connected_at)
        self.assertEqual(settings.allowed_listing_ids, ["5001"])
        self.assertEqual(settings.collect_messages_seconds, 5)

        await put_settings(AvitoBotConfigIn(enabled=False))
        settings = await get_settings()
        self.assertFalse(settings.enabled)
        self.assertIsNotNone(settings.avito_connected_at)
        self.assertEqual(settings.avito_user_id, 42)

    async def test_a57_short_price_and_first_greeting_in_new_listing_chat(self):
        title = "Samsung Galaxy A57, 8/256 ГБ"
        await self.save(AvitoBotConfig(
            enabled=True, listing_scope="selected", allowed_listing_ids=[4001], mode="auto",
            persona_name="Илья", greeting="", human_mode=False, orders_enabled=False,
            llm_provider="qwen", llm_api_key="fake-test-key",
            price_list=(
                "Samsung A57 5G 8/256 Black — 31 990 ₽\n"
                "Samsung A17 4G 8/256 Gray — 22 990 ₽\n"
                "Samsung A17 5G 8/256 Gray — 25 990 ₽"
            ),
        ))
        async with AsyncSessionFactory() as session:
            old = AvitoChat(avito_chat_id=f"integration-{uuid4()}", item_id=4002, client_avito_id=555)
            new = AvitoChat(avito_chat_id=f"integration-{uuid4()}", item_id=4001, client_avito_id=555, item_title=title)
            session.add_all([old, new])
            await session.flush()
            session.add(AvitoMessage(chat_id=old.id, author="bot", status="sent", text="Здравствуйте!"))
            await session.commit()
            new_id, external = new.id, new.avito_chat_id

        no_model = AsyncMock(side_effect=AssertionError("catalog price uses the listing directly"))
        with (patch.object(bot, "llm_call", new=no_model), patch.object(bot, "_send", new=AsyncMock(return_value=None))):
            await bot.handle_incoming(external, str(uuid4()), 555, "по чем")
            await bot._process_chat(new_id)
            async with AsyncSessionFactory() as session:
                first = (await session.execute(select(AvitoMessage).where(
                    AvitoMessage.chat_id == new_id, AvitoMessage.status == "scheduled",
                ))).scalar_one()
                self.assertTrue(first.text.startswith("Здравствуйте! Меня зовут Илья"), first.text)
                self.assertIn("A57 5G 8/256", first.text)
                self.assertIn("31 990 ₽", first.text)
                self.assertNotIn("A17", first.text)
                self.assertEqual(first.source, "catalog")
                first_id = first.id
            await bot.deliver_due_message(first_id)

            await bot.handle_incoming(external, str(uuid4()), 555, "по чём?")
            await bot._process_chat(new_id)
            async with AsyncSessionFactory() as session:
                followup = (await session.execute(select(AvitoMessage).where(
                    AvitoMessage.chat_id == new_id, AvitoMessage.status == "scheduled",
                ))).scalar_one()
                self.assertIn("31 990 ₽", followup.text)
                self.assertNotIn("Здравствуйте", followup.text)
                self.assertFalse((await session.get(AvitoChat, new_id)).needs_human)

            missing = await preview_reply(PreviewInput(text="по чем", item_id=4001, item_title="Samsung Galaxy A56, 8/256 ГБ"))
            self.assertEqual(missing.search[0]["matches"], [])
            self.assertNotIn("A17", missing.messages[0].text)
            explicit = await preview_reply(PreviewInput(text="Почём A17 5G 8/256?", item_id=4001, item_title=title))
            self.assertIn("25 990 ₽", explicit.messages[0].text)
            self.assertNotIn("22 990 ₽", explicit.messages[0].text)
        no_model.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
