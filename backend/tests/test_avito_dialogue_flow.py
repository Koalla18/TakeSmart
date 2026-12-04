"""Exercise the default planner, catalog, writer and verifier together through the admin chat."""
import json
import os
import unittest
from unittest.mock import patch, Mock

from src.app.api.routers.avito_bot import test_chat as preview
from src.app.core import avito_bot_service as bot, avito_dialogue, llm_client
from src.app.core.avito_bot_engine import ChatContext
from src.app.database.models.avito_bot import AvitoBotExample, AvitoChat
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
            self.assertNotIn("57 000", instructions)
            import re
            index = re.search(r'"(\d+)": "' + re.escape(policy), instructions).group(1)
            return json.dumps({"queries": [], "policy_refs": [int(index)], "goals": ["Уточнить помощь с настройкой"]})
        with patch.object(bot, "llm_call", new=model):
            result = await preview(Preview(text="Если я застряну с настройкой часов, кто-нибудь покажет куда нажать и как долго это?"))
        self.assertIn(expected, result.messages[0].text)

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
