"""Exercise the default planner, catalog, writer and verifier together through the admin chat."""
import json
import os
import unittest
from unittest.mock import AsyncMock, patch, Mock
from uuid import uuid4

from src.app.api.routers.avito_bot import test_chat as preview
from src.app.core import avito_bot_service as bot, avito_dialogue, llm_client
from src.app.core.avito_bot_engine import ChatContext
from src.app.database.models.avito_bot import AvitoBotExample, AvitoBotRule, AvitoChat, AvitoMessage
from src.app.database.models.order import Order
from src.app.database.models.product import Product
from src.app.database.session import AsyncSessionFactory, engine
from src.app.schemas.avito_bot import AvitoBotConfig, TestIn as Preview


VISIBLE = "За синий iPhone наличными получится 73 250 ₽."
ROW = "iPhone 17 256 ГБ Blue SIM+eSIM — 73 250 ₽"
LISTING = "iPhone 17 256 ГБ Blue SIM+eSIM"


@unittest.skipUnless(os.environ.get("TAKESMART_CATALOG_INTEGRATION") == "1"
                     and engine.url.database == "takesmart_avito_test"
                     and engine.url.host in {"localhost", "127.0.0.1"}, "requires isolated local PostgreSQL")
class DialogueFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(price_list=ROW, llm_provider="deepseek", llm_api_key="local-test"))

    async def asyncTearDown(self):
        await engine.dispose()

    async def test_burgundy_keeps_both_sim_types_and_saves_chosen_phone_before_reply(self):
        model = "iPhone 18 Pro Max"
        chosen = f"{model} 512 ГБ Burgundy SIM + eSIM"
        other = f"{model} 512 ГБ Burgundy eSIM"
        price = "\n".join((
            f"{model} 256 ГБ Burgundy eSIM — 120 990 ₽", f"{model} 256 ГБ Burgundy SIM + eSIM — 130 990 ₽",
            f"{other} — 140 990 ₽", f"{chosen} — 153 990 ₽",
            f"{model} 1 ТБ Burgundy eSIM — 186 990 ₽", f"{model} 1 ТБ Burgundy SIM + eSIM — 195 990 ₽",
            f"{model} 512 ГБ Black SIM + eSIM — 147 990 ₽",
        ))
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(enabled=True, price_list=price, orders_enabled=True, human_mode=False))
            cards = [Product(name=name, slug=str(uuid4()), brand="Apple", price=1, stock_quantity=0)
                     for name in (chosen, other)]
            db.add_all(cards)
            await db.flush()
            card_id = cards[0].id

        history = []

        async def turn(text):
            result = await preview(Preview(item_title=f"{model} 256 ГБ eSIM", history=history, text=text))
            history.extend([{"author": "client", "text": text},
                            *({"author": "bot", **m.model_dump()} for m in result.messages)])
            return result, "\n".join(m.text for m in result.messages)

        result, answer = await turn("привет хочу купить 18 про макс бургунди")
        self.assertNotIn("sim", result.search[0]["query"]["attributes"])
        self.assertIn("140 990 ₽", answer)
        self.assertIn("153 990 ₽", answer)
        self.assertIn("SIM + eSIM", answer)
        self.assertNotIn("147 990 ₽", answer)

        _, answer = await turn("а сим есть?")
        self.assertIn("130 990 ₽", answer)
        self.assertIn("153 990 ₽", answer)
        self.assertNotIn("140 990 ₽", answer)
        result, answer = await turn("супер хочу с сим версию 512")
        self.assertIn("153 990 ₽", answer)
        self.assertNotIn("140 990 ₽", answer)
        self.assertEqual(result.messages[0].quoted_subject["attributes"]["sim"], "physical_esim")
        self.assertEqual(result.messages[0].quoted_subject["attributes"]["color"], "burgundy")
        history[-1]["text"] += "\nОформить бронь на этот вариант?"

        result, answer = await turn("да давай приеду через 30 минут в багазин")
        self.assertIn("номер телефона", answer)
        self.assertIsNone(result.order)
        history[-1]["text"] = "Уточните, пожалуйста, ваше ФИО и номер телефона для оформления брони"
        contact = "Проверкина Алла Тестовна +7 000 000-00-00"
        with patch.object(bot, "search_products", new=AsyncMock(return_value=[cards[1]])):
            unresolved = await preview(Preview(history=history, text=contact))
        self.assertEqual(unresolved.action, "handoff")
        self.assertIsNone(unresolved.order)
        self.assertNotIn("Заявка оформлена", unresolved.messages[0].text)
        async with AsyncSessionFactory() as db:
            await bot._load_catalog(db)
        result, answer = await turn(contact)
        self.assertEqual(result.order_status, "pending", answer)
        self.assertEqual(result.order["product_id"], str(card_id))
        self.assertEqual(result.order["price"], 153990)
        self.assertIn("Заявка оформлена", answer)

        async with AsyncSessionFactory.begin() as db:
            chat = AvitoChat(avito_chat_id=f"pickup-burgundy-{uuid4()}", is_simulated=True)
            db.add(chat)
            await db.flush()
            outgoing = AvitoMessage(chat_id=chat.id, author="bot", status="scheduled", text=answer, order_payload=result.order)
            db.add(outgoing)
            await db.flush()
            message_id = outgoing.id

        async def check_saved_before_send(cfg, chat, message, session):
            self.assertIn("Заявка оформлена", message.text)
            async with AsyncSessionFactory() as persisted:
                order = await persisted.get(Order, chat.order_id)
                self.assertIsNotNone(order)
                await persisted.refresh(order, attribute_names=["items"])
                self.assertEqual([(row.product_id, row.unit_price) for row in order.items], [(card_id, 153990)])
            return None

        with (patch.object(bot, "send_order_push", new=AsyncMock()),
              patch.object(bot, "_send", new=AsyncMock(side_effect=check_saved_before_send)) as send):
            await bot.deliver_due_message(message_id)
            send.assert_awaited_once()
        async with AsyncSessionFactory() as db:
            self.assertEqual((await db.get(AvitoMessage, message_id)).status, "sent")

    async def test_airpods_noise_cancellation_and_yes_to_a_prior_specific_question(self):
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(price_list="AirPods 4 — 10 990 ₽\nAirPods 4 ANC — 12 990 ₽",
                                                      llm_provider="none", human_mode=False))
        first = await preview(Preview(item_title=LISTING, text="привет хочу купить аирподс 4"))
        self.assertIn("10 990 ₽", first.messages[0].text)
        history = [{"author": "client", "text": "привет хочу купить аирподс 4"},
                   {"author": "bot", **first.messages[0].model_dump()}]
        question = "они с шумоподавлением ?"
        result = await preview(Preview(item_title=LISTING, history=history, text=question))
        self.assertIn("активного шумоподавления нет", result.messages[0].text)
        self.assertIn("AirPods 4 ANC", result.messages[0].text)
        self.assertIn("12 990 ₽", result.messages[0].text)
        self.assertNotIn("10 990 ₽", result.messages[0].text)

        history.extend([{"author": "client", "text": question},
                        {"author": "bot", "text": "Вам нужна версия с активным шумоподавлением?"}])
        result = await preview(Preview(item_title=LISTING, history=history, text="да"))
        self.assertIn("AirPods 4 ANC", result.messages[0].text)
        self.assertIn("12 990 ₽", result.messages[0].text)
        self.assertIsNone(result.order)

        result = await preview(Preview(item_title=LISTING, text="Сколько стоят аирподс 4 с шумодавом?"))
        self.assertIn("12 990 ₽", result.messages[0].text)
        self.assertNotIn("10 990 ₽", result.messages[0].text)

    async def test_short_mac_choice_then_acceptance_of_alternative_and_pickup_in_one_turn(self):
        alternative = "MacBook Pro 14 M5 Pro 24/1 ТБ, Black"
        price = (f"{alternative} — 225 990 ₽\nMacBook Pro 14 M5 16/512 Black — 171 990 ₽\n"
                 "MacBook Air 15 M5 16/512 Sky Blue — 124 990 ₽")
        cfg = AvitoBotConfig(enabled=True, price_list=price, orders_enabled=True, llm_provider="none", human_mode=False)
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, cfg)
            card = Product(name=alternative, slug=str(uuid4()), brand="Apple", price=1, stock_quantity=1)
            db.add(card)
            await db.flush()

        history = []

        async def turn(text):
            result = await preview(Preview(item_title=LISTING, history=history, text=text))
            history.extend([{"author": "client", "text": text},
                            *({"author": "bot", **m.model_dump()} for m in result.messages)])
            return result, "\n".join(m.text for m in result.messages)

        _, answer = await turn("мак на м5 512 гб")
        self.assertIn("M5 с накопителем 512 ГБ", answer)
        self.assertIn("MacBook Air, MacBook Pro", answer)
        _, answer = await turn("че такое?")
        self.assertIn("Какой Mac вам нужен", answer)
        _, answer = await turn("про")
        self.assertIn("171 990", answer)
        self.assertNotIn("124 990", answer)
        _, answer = await turn("мак про 14 м5 про 512")
        self.assertIn("225 990", answer)
        self.assertIn("1024 ГБ вместо 512 ГБ", answer)
        result, answer = await turn("да беру")
        self.assertIn("225 990", answer)
        self.assertIn("забрать в магазине", answer)
        self.assertEqual(result.messages[0].quoted_subject["attributes"]["storage_gb"], 1024)
        self.assertIsNone(result.order)

        with patch.object(bot, "search_products", AsyncMock(return_value=[card])):
            result, answer = await turn("заберу через 3 минуты - Тестов Максим Сергеевич +7 000 000-00-00")
        self.assertEqual(result.order_status, "pending", answer)
        self.assertEqual(result.order["product_id"], str(card.id))
        self.assertEqual(result.order["price"], 225990)
        self.assertEqual(result.order["comment"], "Покупатель: заберу через 3 минуты")
        self.assertIn("Заявка оформлена", answer)

        async with AsyncSessionFactory.begin() as db:
            chat = AvitoChat(avito_chat_id=f"pickup-alt-{uuid4()}", item_title=LISTING, is_simulated=True)
            db.add(chat)
            await db.flush()
            message = AvitoMessage(chat_id=chat.id, author="bot", status="scheduled", text=answer, order_payload=result.order)
            db.add(message)
            await db.flush()
            chat_id, message_id = chat.id, message.id
        with patch.object(bot, "send_order_push", new=AsyncMock()):
            await bot.deliver_due_message(message_id)
        async with AsyncSessionFactory() as db:
            self.assertEqual((await db.get(AvitoMessage, message_id)).status, "sent")
            chat = await db.get(AvitoChat, chat_id)
            order = await db.get(Order, chat.order_id)
            await db.refresh(order, attribute_names=["items"])
            self.assertEqual(order.items[0].product_id, card.id)
            self.assertEqual(order.total_amount, 225990)

    async def test_pickup_after_short_confirmation_preserves_selected_macbook_and_saves_order(self):
        mac = "MacBook Pro 14 M5 24/512 ГБ, Black"
        other = "MacBook Pro 14 M5 16/512 ГБ, Black"
        quote = f"{mac} — 177 990 ₽ без trade-in"
        cfg = AvitoBotConfig(enabled=True, orders_enabled=True, price_list=f"{mac} — 177 990 ₽\n{other} — 171 990 ₽",
                             llm_provider="deepseek", llm_api_key="local-test", human_mode=False)
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, cfg)
            cards = [Product(name=model, slug=str(uuid4()), brand="Apple", price=1, stock_quantity=1)
                     for model in (mac, other)]
            db.add_all(cards)
            await db.flush()
            card_id = cards[0].id
        # The writer's invitation is present in spoken history, but absent from factual price evidence.
        chosen = {"brand": "Apple", "category": "computer", "model": "MacBook Pro 14 M5",
                  "attributes": {"ram_gb": 24, "storage_gb": 512, "color": "Black"}}
        selection = {**chosen, "basket": [[chosen]], "dialogue_basis": quote}
        initial = [{"author": "client", "text": "24"}, {"author": "bot", "quoted_subject": selection,
                   "text": "Этот вариант за 177 990 ₽. Забронировать его за вами?"}]
        history = list(initial)
        options = dict(item_title=LISTING)

        async def turn(text):
            result = await preview(Preview(**options, history=history, text=text))
            history.extend([{"author": "client", "text": text},
                            *({"author": "bot", **m.model_dump()} for m in result.messages)])
            return result, "\n".join(m.text for m in result.messages)

        llm = AsyncMock(side_effect=AssertionError("pickup with verified selection must not call the model"))
        with patch.object(bot, "llm_call", llm), patch.object(bot, "search_products", AsyncMock(return_value=cards)):
            result, answer = await turn("да хочу - через 3 минуты подъеду")
            self.assertIn("имя и фамилию", answer)
            self.assertIn("номер телефона", answer)
            self.assertIsNone(result.order)
            result, answer = await turn("иванов максим иванович")
            self.assertIn("номер телефона", answer)
            self.assertNotIn("имя и фамилию", answer)
            self.assertIsNone(result.order)

            # Also resume a thread that already contains the older wording from the reported conversation.
            history[-1]["text"] = "Уточнить номер телефона для брони"
            result, answer = await turn("89990000001")
            self.assertEqual(result.order_status, "pending", answer)
            self.assertIn("Заявка оформлена", answer)
            self.assertNotIn("171 990", answer)
            self.assertEqual(result.order["product_id"], str(card_id))
            self.assertEqual(result.order["phone"], "+79990000001")
            self.assertEqual(result.order["name"], "Иванов Максим Иванович")
            self.assertEqual(result.order["price"], 177990)
            llm.assert_not_awaited()

        async with AsyncSessionFactory.begin() as db:
            chat = AvitoChat(avito_chat_id=f"pickup-{uuid4()}", item_title=LISTING, is_simulated=True)
            db.add(chat)
            await db.flush()
            outgoing = AvitoMessage(chat_id=chat.id, author="bot", status="scheduled", text=answer, order_payload=result.order)
            db.add(outgoing)
            await db.flush()
            chat_id, message_id = chat.id, outgoing.id
            self.assertIsNone(chat.order_id)
        with patch.object(bot, "send_order_push", new=AsyncMock()):
            await bot.deliver_due_message(message_id)
        async with AsyncSessionFactory() as db:
            chat = await db.get(AvitoChat, chat_id)
            outgoing = await db.get(AvitoMessage, message_id)
            self.assertEqual(outgoing.status, "sent")
            record = await db.get(Order, chat.order_id)
            await db.refresh(record, attribute_names=["items"])
            self.assertEqual(record.items[0].product_id, card_id)
            self.assertEqual(record.total_amount, 177990)

    def provider(self, replies, *, verdict=True):
        events = []

        async def respond(cfg, messages):
            instructions = messages[0]["content"]
            if instructions == avito_dialogue._WRITER:
                data = json.loads(messages[-1]["content"])
                events.append(("write", data))
                return json.dumps({"reply": next(replies)}, ensure_ascii=False)
            if instructions == avito_dialogue._VERIFIER:
                events.append(("verify", json.loads(messages[-1]["content"])))
                return json.dumps(dict.fromkeys(("grounded", "complete", "actions_safe", "contextual"), verdict))
            self.assertIn("goals", instructions)
            events.append(("plan", messages))
            return json.dumps({"queries": [{"reference": "listing"}], "price_requested": True,
                               "catalog_only": True, "goals": ["Подтвердить цену синего телефона наличными"]})
        return events, patch.object(bot, "llm_call", new=respond)

    async def test_verifiable_price_then_followup_preserves_the_actual_exchange(self):
        follow = "Да, 73 250 ₽ — итоговая цена наличными за синий iPhone."
        events, mock = self.provider(iter((VISIBLE, follow)))
        with mock:
            first = await preview(Preview(item_title=LISTING, item_price="50 000 ₽", text="Сколько за синий?"))
            self.assertEqual(first.source, "llm")
            self.assertIn(VISIBLE, first.messages[0].text)
            history = [{"author": "client", "text": "Сколько за синий?"},
                       {"author": "bot", **first.messages[0].model_dump()}]
            second = await preview(Preview(item_title=LISTING, history=history, text="Это финальная цена наличными?"))
        self.assertEqual([event[0] for event in events], ["plan", "write", "verify"] * 2)
        self.assertEqual([m.text for m in second.messages], [follow])
        self.assertIn(VISIBLE, events[4][1]["history"][-1][1])
        self.assertIn("73 250", events[4][1]["basis"])
        self.assertIn("dialogue_basis", first.messages[0].quoted_subject)

    async def test_wrong_amount_or_reviewer_veto_uses_current_catalog(self):
        for generated, verdict, n in [(VISIBLE.replace("73 250", "50 000"), True, 2),
                                       (VISIBLE, False, 3)]:
            with self.subTest(generated=generated):
                events, mock = self.provider(iter([generated]), verdict=verdict)
                with mock:
                    result = await preview(Preview(item_title=LISTING, item_price="50 000 ₽", text="Сколько за синий?"))
                self.assertEqual(result.source, "catalog")
                self.assertIn("73 250", result.messages[0].text)
                self.assertNotIn("50 000", result.messages[0].text)
                self.assertEqual(len(events), n)

    async def test_provider_outage_does_not_retry_the_same_customer_turn(self):
        with patch.object(bot, "llm_call", side_effect=llm_client.LlmError("test outage")) as model:
            result = await preview(Preview(item_title=LISTING, text="По чём?"))
        model.assert_awaited_once()
        self.assertEqual(result.source, "catalog")
        self.assertIn("73 250", result.messages[0].text)

    async def test_conversational_fallback_acknowledges_a_purchase_pause(self):
        rules = dict.fromkeys(("grounded", "complete", "actions_safe", "contextual"), True)
        async def model(cfg, messages):
            prompt = messages[0]["content"]
            if prompt == avito_dialogue._WRITER:
                return json.dumps({"reply": "По этому вопросу у меня пока нет подтверждённых данных."})
            if prompt == avito_dialogue._VERIFIER:
                return json.dumps({**rules, "contextual": False})
            return json.dumps({"queries": [], "goals": ["Покупатель пока думает"]})
        with patch.object(bot, "llm_call", new=model):
            result = await preview(Preview(
                item_title=LISTING, history=[{"author": "bot", "text": VISIBLE}],
                text="Спасибо, что разобрались. Мне надо с мужем посоветоваться, я пока просто смотрю."))
        self.assertEqual(result.action, "reply")
        self.assertEqual(len(result.messages), 1)
        self.assertIn("без спешки", result.messages[0].text)
        self.assertIsNone(result.order)

    async def test_no_customer_writer_for_handoff(self):
        events, mock = self.provider(iter(()))
        with mock:
            result = await preview(Preview(item_title=LISTING, text="Позовите менеджера"))
        self.assertEqual(result.action, "handoff")
        self.assertEqual([e[0] for e in events], ["plan"])

    async def test_macbook_shorthand_after_request_for_configuration(self):
        price = "\n".join((
            ROW,
            "MacBook Air 15 M4 16/512 Starlight — 140 990 ₽",
            "MacBook Air 15 M5 16/512 Sky Blue — 124 990 ₽",
            "MacBook Air 15 M5 16/256 Silver — 104 990 ₽",
            "MacBook Air 13 M5 16/512 Silver — 105 990 ₽",
            "MacBook Pro 14 M5 16/512 Silver — 177 990 ₽",
        ))
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(price_list=price, off_topic_silent=True,
                                                     llm_provider="deepseek", llm_api_key="local-test"))
        async def model(cfg, messages):
            prompt = messages[0]["content"]
            if prompt in {avito_dialogue._WRITER, avito_dialogue._VERIFIER}:
                raise llm_client.LlmError("exercise safe reply without model wording")
            return json.dumps({"queries": [], "goals": ["Интересуется покупкой"], "off_topic": True})

        with patch.object(bot, "llm_call", new=model):
            hello = await preview(Preview(item_title=LISTING, text="првиет"))
            self.assertEqual(hello.action, "reply")
            self.assertIn("Здравствуйте", hello.messages[0].text)
            history = [{"author": "client", "text": "я хочу заказать мак"},
                       {"author": "bot", "text": "Какой именно MacBook нужен — модель, диагональ экрана и память?"}]
            context = dict(item_title=LISTING, history=history)
            result = await preview(Preview(**context, text="эир 15 на 512 гб"))
            answer = result.messages[0].text
            for cost in ("140 990", "124 990"):
                self.assertIn(cost, answer)
            for cost in ("104 990", "105 990", "177 990", "73 250"):
                self.assertNotIn(cost, answer)
            self.assertIn("M4 или M5", answer)
            self.assertIsNone(result.order)
            next_history = [*history, {"author": "client", "text": "эир 15 на 512 гб"},
                            *({"author": "bot", **m.model_dump()} for m in result.messages)]
            follow = await preview(Preview(item_title=LISTING, history=next_history, text="а м5?"))
            self.assertIn("124 990", follow.messages[0].text)
            self.assertNotIn("140 990", follow.messages[0].text)
            self.assertIsNone(follow.order)

    async def test_macbook_pro_chip_and_storage_are_enough_after_a_model_question(self):
        price = "\n".join((
            ROW,
            "MacBook Pro 14 M5 16/512 Black — 171 990 ₽",
            "MacBook Pro 14 M5 24/512 Black — 177 990 ₽",
            "MacBook Pro 14 M5 16/1 ТБ Silver — 179 990 ₽",
            "MacBook Pro 14 M5 Pro 24/512 Black — 225 990 ₽",
            "MacBook Pro 16 M4 16/512 Silver — 200 990 ₽",
            "MacBook Air 15 M5 16/512 Sky Blue — 124 990 ₽",
        ))
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(price_list=price, llm_provider="deepseek", llm_api_key="local-test"))

        async def model(cfg, messages):
            if messages[0]["content"] in {avito_dialogue._WRITER, avito_dialogue._VERIFIER}:
                raise llm_client.LlmError("exercise the catalog answer")
            return json.dumps({"goals": ["Подобрать MacBook Pro M5 512 ГБ"], "topics": ["catalog"],
                               "queries": [{"model": "MacBook Pro M5", "attributes": {"storage_gb": 512}}]})

        history = [{"author": "client", "text": "привет"}, {"author": "bot", "text": "Чем могу помочь с покупкой?"},
                   {"author": "client", "text": "хочу мк"},
                   {"author": "bot", "text": "Вы имеете в виду MacBook? Какая модель интересует?"},
                   {"author": "client", "text": "да хочу мак"},
                   {"author": "bot", "text": "Какой именно MacBook вас интересует — модель и объём памяти?"}]
        with patch.object(bot, "llm_call", new=model):
            for pending in ("хочу про на 512 м5", "мак про м5 на 512 гб", "макбук про на м5 процессоре 512 гб"):
                with self.subTest(pending=pending):
                    result = await preview(Preview(item_title=LISTING, history=history, text=pending))
                    answer = "\n".join(m.text for m in result.messages)
                    self.assertIn("171 990", answer)
                    self.assertIn("177 990", answer)
                    for wrong_price in ("73 250", "179 990", "225 990", "200 990", "124 990"):
                        self.assertNotIn(wrong_price, answer)
                    self.assertNotIn("название модели", answer)
                    self.assertIsNone(result.order)
                    history.extend([{"author": "client", "text": pending},
                                    *({"author": "bot", **m.model_dump()} for m in result.messages)])
            absent = await preview(Preview(item_title=LISTING, history=history, text="макбук про м6 на 512"))
            answer = "\n".join(m.text for m in absent.messages)
            self.assertIn("MacBook Pro M6", answer)
            self.assertNotIn("171 990", answer)
            no_variant = await preview(Preview(item_title=LISTING, text="макбук про м5 на 256 гб"))
            answer = "\n".join(m.text for m in no_variant.messages)
            self.assertIn("171 990", answer)
            self.assertIn("512 ГБ вместо 256 ГБ", answer)

    async def test_short_model_answers_the_sellers_question_without_a_model_lookup_plan(self):
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(
                price_list=ROW + "\nDyson V15 Detect — 51 990 ₽\nDyson V12 Detect Slim — 41 990 ₽",
                llm_provider="deepseek", llm_api_key="local-test"))
        history = [{"author": "client", "text": "Хочу пылесос"},
                   {"author": "bot", "text": "Подскажите, пожалуйста, какую модель вы хотите?"}]
        with patch.object(bot, "llm_call", side_effect=llm_client.LlmError("test outage")) as model:
            result = await preview(Preview(item_title=LISTING, history=history, text="дайсон v15 detect"))
        model.assert_awaited_once()
        self.assertIn("51 990", result.messages[0].text)
        self.assertNotIn("41 990", result.messages[0].text)
        self.assertIsNone(result.order)

    async def test_invalid_writer_without_facts_does_not_send_a_generic_customer_reply(self):
        async def model(cfg, messages):
            if messages[0]["content"] == avito_dialogue._WRITER:
                return "invalid reply"
            return json.dumps({"queries": [], "goals": ["Покупатель возвращается к предложению"]})
        with patch.object(bot, "llm_call", new=model):
            result = await preview(Preview(item_title=LISTING, text="Тот вариант вчера всё же иначе показали"))
        self.assertEqual(result.action, "silent")
        self.assertEqual(result.messages, [])
        self.assertIn("уточнение не определено", result.reason)

    async def test_new_merchant_policy_can_answer_an_unseen_question(self):
        policy = "В примерочной можно настроить часы вместе с сотрудником за 12 минут."
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(
                knowledge=policy + "\nСтарый телефон — 57 000 ₽.", llm_provider="deepseek", llm_api_key="local-test"))
        expected = "Да, в примерочной помогут настроить часы. Это займёт 12 минут."
        async def model(cfg, messages):
            instructions = messages[0]["content"]
            if instructions == avito_dialogue._WRITER:
                self.assertIn(policy, json.loads(messages[-1]["content"])["basis"])
                return json.dumps({"reply": expected})
            if instructions == avito_dialogue._VERIFIER:
                return json.dumps(dict.fromkeys(("grounded", "complete", "actions_safe", "contextual"), True))
            evidence = json.loads(messages[-1]["content"])
            self.assertNotIn("57 000", json.dumps(evidence, ensure_ascii=False))
            index = next(key for key, fact in evidence["store_facts"].items() if fact == policy)
            return json.dumps({"queries": [], "policy_refs": [int(index)], "goals": ["Уточнить помощь с настройкой"]})
        with patch.object(bot, "llm_call", new=model):
            result = await preview(Preview(text="Если я застряну с настройкой часов, кто-нибудь покажет куда нажать и как долго это?"))
        self.assertIn(expected, result.messages[0].text)

    async def test_a_verbatim_rule_cannot_swallow_another_question(self):
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(
                knowledge="В магазине можно проверить экран до оплаты.\nНа новые смартфоны гарантия 12 месяцев.",
                llm_provider="deepseek", llm_api_key="local-test"))
            rule = AvitoBotRule(keywords=["гарантия"], verbatim=True, answer="Гарантия по талону.", sort=-100)
            db.add(rule)
        async def model(cfg, messages):
            if messages[0]["content"] == avito_dialogue._WRITER:
                data = json.loads(messages[-1]["content"])
                self.assertIn("проверить экран до оплаты", data["basis"])
                self.assertIn("12 месяцев", data["basis"])
                raise llm_client.LlmError("writer unavailable")
            return json.dumps({"queries": [], "topics": ["pickup", "warranty"],
                               "goals": ["Проверить экран", "Узнать срок гарантии"]})
        with patch.object(bot, "llm_call", new=model):
            result = await preview(Preview(item_title=LISTING,
                                           text="Проверить экран до оплаты можно лично? И гарантия на новый какая?"))
        self.assertIn("проверить экран до оплаты", result.messages[0].text)
        self.assertIn("12 месяцев", result.messages[0].text)
        self.assertIsNone(result.rule_id)

    async def test_planner_cannot_swap_an_explicit_purchase_for_another_real_sku(self):
        async with AsyncSessionFactory.begin() as db:
            await bot.save_config(db, AvitoBotConfig(price_list=ROW + "\nSamsung Galaxy A57 8/256 Black — 36 000 ₽",
                                                     llm_provider="deepseek", llm_api_key="local-test"))
        async def unreliable(cfg, messages):
            if messages[0]["content"] == avito_dialogue._WRITER:
                data = json.loads(messages[-1]["content"])
                self.assertIn("36 000", data["basis"])
                self.assertNotIn("73 250", data["basis"])
                return json.dumps({"reply": "За указанный Samsung — 36 000 ₽."})
            if messages[0]["content"] == avito_dialogue._VERIFIER:
                return json.dumps(dict.fromkeys(("grounded", "complete", "actions_safe", "contextual"), True))
            return json.dumps({"queries": [{"model": "iPhone 17", "brand": "Apple", "reference": "listing"}],
                               "price_requested": True, "goals": ["Узнать цену телефона"]})
        with patch.object(bot, "llm_call", new=unreliable):
            result = await preview(Preview(item_title=LISTING, text="Посмотрите Samsung Galaxy A57 8/256 Black, почём?"))
        self.assertIn("36 000", result.messages[0].text)
        self.assertNotIn("73 250", result.messages[0].text)


class Learning(unittest.IsolatedAsyncioTestCase):
    async def test_followup_from_employee_needs_review_before_becoming_an_example(self):
        spoken = [("client", "Почему вы предложили чёрный?"), ("bot", "Посмотрю другой цвет.")]
        ctx = ChatContext(history=spoken, spoken_history=spoken)
        db = Mock()
        await bot._learn(db, AvitoChat(is_simulated=False), bot.ChatState(ctx, "", None, None),
                         "Вы просили бордовый. Проверю именно его.")
        example = db.add.call_args.args[0]
        self.assertIsInstance(example, AvitoBotExample)
        self.assertFalse(example.is_active)
        self.assertEqual((example.question, example.bot_answer), tuple(t for _, t in spoken))
