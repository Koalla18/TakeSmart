import os
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

from src.app.core import avito_bot_service as bot, avito_exchange_context as roles, avito_quotes as quotes
from src.app.core.avito_bot_engine import ChatContext, DEFAULT_TRADE_IN_PRICES
from src.app.api.routers.avito_bot import test_chat as preview_reply
from src.app.database.session import AsyncSessionFactory, engine
from src.app.schemas.avito_bot import AvitoBotConfig, TestIn as PreviewInput


OFFER = "Интересует обмен на 17 про Макс оранжевый 100% аккумулятор"
WANTED = "18 про Макс 512 гб есим"
QUESTION = "Касательно вашего 17 Pro Max: подскажите, пожалуйста, объём памяти у него?"
PIXEL = "Google Pixel 11 Pro XL 12/256 Obsidian"
PIXEL_ORDER = "Мне этот Пиксель и плойку с приводом. Свой айфон 14 на 128 сдаю, аккум 97%, без ремонта."
PIXEL_ONLY = ("Плойку вычёркиваем. Скажите отдельно, сколько просто за Pixel налом и сколько минимум "
              "доплатить, если всё же сдам свой айфон?")


class ExchangeRoles(IsolatedAsyncioTestCase):
    def test_conditional_offer_keeps_the_purchase_separate_and_uses_the_current_policy(self):
        history = [("client", PIXEL_ORDER), ("bot", "Старая оценка — до 20 000 ₽.")]
        for pending in (PIXEL_ONLY, "Сколько за Pixel, если сдам свой iPhone?",
                        "Если сдам свой айфон, сколько за Pixel?", "А Pixel сколько если я решу сдать свой айфон?"):
            with self.subTest(pending=pending):
                retail, offer = quotes.separate_trade_in(pending, history)
                self.assertIn("Pixel", retail)
                self.assertNotIn("Pixel", offer)
                for policy, cap in ((DEFAULT_TRADE_IN_PRICES, 15000), ("iPhone 14 — 10 000–12 500 ₽", 12500)):
                    appraisal = quotes.assess_trade_in(history, pending, policy, recall_offer=True)
                    self.assertEqual((appraisal.phone.model, appraisal.phone.attributes["storage_gb"]),
                                     ("iPhone 14", 128))
                    self.assertTrue(appraisal.condition_known)
                    self.assertEqual(appraisal.limit_rub, cap)

    def test_withdrawal_and_replacement_stop_old_condition_and_capacity_from_leaking(self):
        first = [("client", PIXEL_ORDER)]
        pending = "С учётом моего сколько доплаты?"
        for withdrawal in ("Свой оставлю себе", "Оставляю айфон себе", "Я не сдам старый", "Сдавать не буду"):
            with self.subTest(withdrawal=withdrawal):
                assessed = quotes.assess_trade_in([*first, ("client", withdrawal), ("staff", "За 14-й до 15 000 ₽.")],
                                                  pending, DEFAULT_TRADE_IN_PRICES, recall_offer=True)
                self.assertIsNone(assessed.phone)
        hypothetical = quotes.assess_trade_in([*first, ("client", "Сколько будет, если я не сдам айфон?")],
                                               pending, DEFAULT_TRADE_IN_PRICES, recall_offer=True)
        self.assertEqual(hypothetical.limit_rub, 15000)
        for change in ("Вместо него сдаю свой iPhone 16.", "Другой iPhone 14 сдам вместо него."):
            assessed = quotes.assess_trade_in([*first, ("client", change)], pending,
                                              DEFAULT_TRADE_IN_PRICES, recall_offer=True)
            self.assertIsNotNone(assessed.phone)
            self.assertFalse(assessed.condition_known)
            self.assertNotIn("storage_gb", assessed.phone.attributes)
        for change in ("Вместо него сдам другой телефон", "Вместо него сдам свой Pixel", "Сдам свой самсунг"):
            assessed = quotes.assess_trade_in([*first, ("client", change)], pending,
                                              DEFAULT_TRADE_IN_PRICES, recall_offer=True)
            self.assertIsNone(assessed.phone)
        self.assertIsNone(quotes.assess_trade_in([("client", "Сдам Galaxy S24 256 ГБ, без царапин.")],
                                                 "Сколько за Pixel, если сдам свой айфон?",
                                                 DEFAULT_TRADE_IN_PRICES, recall_offer=True).phone)

    async def test_direction_question_then_different_model_and_memory_of_old_phone(self):
        cfg = AvitoBotConfig()
        ctx = ChatContext(item_title="iPhone 18 Pro Max 512 ГБ eSIM")
        first, _ = await bot.plan_chat_reply(None, cfg, ctx, OFFER, {}, greet=False)
        self.assertEqual(first.action, "reply")
        self.assertFalse(first.price_reply)
        self.assertIn("iPhone 17 Pro Max", first.text)
        self.assertIn("взамен", first.text)
        ctx.history = [("client", OFFER), ("bot", first.text)]
        history, text = roles.resolve(ctx.history, WANTED)
        retail, trade = quotes.separate_trade_in(text, history)
        self.assertIn("iPhone 18 Pro Max", retail)
        self.assertIn("512", retail)
        self.assertNotIn("17", retail)
        self.assertIn("iPhone 17 Pro Max", trade)
        self.assertIn("100%", trade)
        self.assertNotIn("512", trade)
        ctx.history.extend([("client", WANTED), ("bot", QUESTION)])
        for reply in ("1 тб", "1 TB", "терабайт"):
            with self.subTest(reply=reply):
                decision, _ = await bot.plan_chat_reply(None, cfg, ctx, reply, {}, greet=False)
                self.assertFalse(decision.price_reply)
                self.assertFalse(decision.search)
                self.assertIn("iPhone 17 Pro Max", decision.text)
                self.assertRegex(decision.text, r"1024 ГБ|1 ТБ")
                self.assertNotIn("18 Pro Max", decision.text)

    async def test_storage_refers_to_old_phone_in_existing_thread_even_after_wrong_catalog_reply(self):
        history = [("client", OFFER), ("bot", "iPhone 17 Pro Max 256 ГБ — 99 990 ₽ без trade-in"),
                   ("client", WANTED), ("bot", QUESTION)]
        ctx = ChatContext(item_title="iPhone 18 Pro Max 512 ГБ eSIM", history=history)
        cfg = AvitoBotConfig()
        with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("no model needed"))):
            result, _ = await bot.plan_chat_reply(None, cfg, ctx, "1 тб", {}, greet=False)
        self.assertFalse(result.search)
        self.assertIn("iPhone 17 Pro Max", result.text)
        self.assertRegex(result.text, r"1024 ГБ|1 ТБ")
        history.extend([("client", "1 тб"), ("bot", result.text)])
        preceding, pending = roles.resolve(history, "А с моим сколько доплатить?")
        assessment = quotes.assess_trade_in(preceding, pending, DEFAULT_TRADE_IN_PRICES, recall_offer=True)
        self.assertEqual(assessment.phone.model, "iPhone 17 Pro Max")
        self.assertEqual(assessment.phone.attributes["storage_gb"], 1024)
        self.assertTrue(assessment.condition_known)

    def test_purchase_question_cancellation_and_unmentioned_device_do_not_set_trade_capacity(self):
        for previous, question in (
            ("Сдам свой iPhone 14", "Какую память хотите на новом телефоне?"),
            ("Сдам свой iPhone 14", "Какой объём нужен для покупки?"),
            ("Хочу купить iPhone 17 Pro Max", QUESTION),
            ("Свою оставляю. Не буду сдавать", QUESTION),
        ):
            with self.subTest(previous=previous):
                turns = [("client", previous), ("bot", question)]
                self.assertEqual(roles.resolve(turns, "1 тб")[1], "1 тб")
        self.assertIsNone(roles.direction_question("Сдаю свой iPhone 12, хочу обмен на iPhone 17"))
        self.assertIsNone(roles.direction_question("Обмен на карту возможен?"))

    def test_customer_can_correct_either_direction_of_an_exchange(self):
        history = [("client", OFFER), ("bot", roles.direction_question(OFFER))]
        for reply in ("нет, я хочу его купить", "его беру", "хочу взять его"):
            with self.subTest(reply=reply):
                _, text = roles.resolve(history, reply)
                purchase, trade = quotes.separate_trade_in(text)
                self.assertIn("iPhone 17 Pro Max", purchase)
                self.assertFalse(trade)
        for reply in ("да", "да, я его сдаю", "сдам его"):
            with self.subTest(reply=reply):
                _, text = roles.resolve(history, reply)
                purchase, trade = quotes.separate_trade_in(text)
                self.assertFalse(purchase)
                self.assertIn("iPhone 17 Pro Max", trade)


@skipUnless(os.environ.get("TAKESMART_CATALOG_INTEGRATION") == "1"
            and engine.url.database == "takesmart_avito_test" and engine.url.host in {"localhost", "127.0.0.1"},
            "requires the local disposable catalog database")
class ExchangeRoleIntegration(IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await engine.dispose()

    async def test_removing_the_console_compares_cash_with_the_net_after_appraisal(self):
        price = ("Google Pixel 11 Pro XL 12/256 Obsidian — 63 450 ₽\n"
                 "PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 49 250 ₽")
        cfg = AvitoBotConfig(enabled=False, price_list=price, trade_in_prices=DEFAULT_TRADE_IN_PRICES)
        async with AsyncSessionFactory.begin() as session:
            await bot.save_config(session, cfg)
        history = [{"author": "client", "text": PIXEL_ORDER},
                   {"author": "bot", "text": "Google Pixel 11 Pro XL 12/256 ГБ, чёрный (Obsidian) — 63 450 ₽ без trade-in\n"
                                            "PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 49 250 ₽ без trade-in\n\n"
                                            "За ваш iPhone 14 128 ГБ предварительная оценка — до 15 000 ₽."}]
        result = await preview_reply(PreviewInput(text=PIXEL_ONLY, item_title=PIXEL, history=history))
        text = "\n".join(m.text for m in result.messages)
        self.assertIn("63 450 ₽", text)
        self.assertIn("от 48 450 ₽", text)
        self.assertIn("после осмотра", text)
        self.assertNotIn("49 250", text)
        self.assertNotIn("напишите модель", text.lower())

    async def test_quote_only_wanted_18_and_assess_only_offered_17(self):
        cfg = AvitoBotConfig(enabled=False, price_list=(
            "iPhone 17 Pro Max 1 ТБ Orange eSIM — 149 990 ₽\n"
            "iPhone 18 Pro Max 512 ГБ Black eSIM — 168 990 ₽\n"
            "iPhone 18 Pro Max 1 ТБ Black eSIM — 196 990 ₽"))
        async with AsyncSessionFactory.begin() as session:
            await bot.save_config(session, cfg)
        history = []

        async def turn(text):
            reply = await preview_reply(PreviewInput(text=text, item_title="iPhone 18 Pro Max 512 ГБ eSIM", history=history))
            history.append({"author": "client", "text": text})
            history.extend({"author": "bot", **message.model_dump()} for message in reply.messages)
            return reply, "\n".join(message.text for message in reply.messages)

        first, initial = await turn(OFFER)
        self.assertFalse(first.search)
        self.assertIn("взамен", initial)
        purchase, price = await turn(WANTED)
        self.assertTrue(purchase.search, price)
        self.assertIn("168 990 ₽", price)
        self.assertNotIn("149 990 ₽", price)
        self.assertNotIn("196 990 ₽", price)
        self.assertIn("17 Pro Max", price)
        self.assertIn("памяти", price)
        outcome, estimate = await turn("1 тб")
        self.assertFalse(outcome.search, estimate)
        self.assertIn("iPhone 17 Pro Max", estimate)
        self.assertRegex(estimate, r"1024 ГБ|1 ТБ")
