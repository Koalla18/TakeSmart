from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException

from src.app.api.routers import avito_bot as router
from src.app.core import avito_bot_service as bot
from src.app.core.avito_catalog import ProductQuery
from src.app.schemas.avito_bot import AvitoBotConfig, TestIn as PreviewInput


class DialogueHistory(IsolatedAsyncioTestCase):
    async def test_preview_and_live_share_selection_and_the_two_versions_of_history(self):
        quote = ProductQuery(brand="Apple", category="smartphone", model="iPhone 18 Pro",
                             attributes={"storage_gb": 256, "color": "black"}).model_dump()
        price = "iPhone 18 Pro 256 ГБ, чёрный — 115 000 ₽ без trade-in"
        turns = [("client", "Привет! Чёрный сколько?", None), ("bot", "В чёрном он стоит 115 000 ₽.",
                 {**quote, "dialogue_basis": price}), ("client", "А до скольки работаете?", None),
                 ("bot", "Сегодня можно приехать до половины девятого.", {"dialogue_basis": "Работаем до 20:30."})]
        manual = [("staff", "Остался только синий.", {"dialogue_basis": "Нет такой модели."}),
                  ("client", "Спасибо", {"dialogue_basis": "Беру чёрный."}),
                  ("bot", "Пожалуйста.", {"dialogue_basis": "Пожалуйста!"})]
        legacy = [("client", "Беру чёрный", None), ("bot", price, quote)]
        for tail, expected, authored_by_bot in (
            ([], quote, False), (manual, None, False), (manual, None, True), (legacy, quote, False),
            ([("bot", "Ещё подбираю.", {})], {}, False),
        ):
            with self.subTest(tail=tail, edited_draft=authored_by_bot):
                pending = "А сколько картой?"
                messages = [*turns, *tail, ("client", pending, None)]
                rows = [SimpleNamespace(id=uuid4(), status="sent",
                        author="bot" if who == "staff" and authored_by_bot else who,
                        source="staff" if who == "staff" else None, text=text, quoted_subject=metadata)
                        for who, text, metadata in messages]
                session = AsyncMock()
                result = MagicMock()
                result.scalars.return_value.all.return_value = rows[::-1]
                session.execute.return_value = result
                chat = SimpleNamespace(id=uuid4(), item_title="iPhone", item_price=None, client_name=None)
                live = await bot.chat_state(session, chat)

                plan = AsyncMock(return_value=(bot.Decision("silent"), []))
                with (patch.object(router, "AsyncSessionFactory", return_value=MagicMock()),
                      patch.object(bot, "load_config", new=AsyncMock(return_value=AvitoBotConfig())),
                      patch.object(bot, "plan_chat_reply", new=plan)):
                    await router.test_chat(PreviewInput(item_title="iPhone", item_id=1, text=pending, history=[
                        {"author": who, "text": text, "quoted_subject": metadata} for who, text, metadata in messages[:-1]
                    ]))
                reconstructed = plan.await_args.args[2]
                self.assertEqual(reconstructed, live.ctx)
                self.assertEqual(reconstructed.quoted_subject, expected)
                self.assertEqual(reconstructed.spoken_history, [(who, text) for who, text, _ in messages])
                self.assertEqual(reconstructed.history[1], ("bot", price))
                self.assertEqual(reconstructed.history[3], ("bot", "Работаем до 20:30."))
                self.assertEqual(reconstructed.history[-1], ("client", pending))
                self.assertEqual(live.pending, pending)
                if tail == manual:
                    self.assertEqual(reconstructed.history[4:6], [("staff", manual[0][1]), ("client", manual[1][1])])

    async def test_preview_rejects_invalid_basis_for_a_bot_message(self):
        for value in (None, False, [], "", "   ", "а" * 8001):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(HTTPException) as failure:
                    await router.test_chat(PreviewInput(text="А дальше?", history=[
                        {"author": "bot", "text": "Текст", "quoted_subject": {"dialogue_basis": value}},
                    ]))
                self.assertEqual(failure.exception.status_code, 422)
