from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from src.app.core import avito_bot_service as bot, avito_catalog as catalog
from src.app.core.avito_bot_engine import CatalogItem, ChatContext
from src.app.core.avito_routine import without_empty_questions
from src.app.schemas.avito_bot import AvitoBotConfig


def test_drop_empty_questions_without_losing_a_price_or_a_specific_question():
    for text in ("Что вы хотите уточнить?", "Подскажите, пожалуйста, что именно хотите уточнить?",
                 "Уточните, пожалуйста, ваш вопрос.", "Что бы вы хотели узнать?", "Не совсем понял. Что вы имеете в виду?",
                 "По MacBook Pro 14 M5 вам подсказать цену или доступные комплектации?"):
        assert without_empty_questions(text) == ""
    for text in ("Какой объём памяти у вашего iPhone?", "Уточните, в какой город нужна доставка?",
                 "Что именно вас интересует в гарантии — срок или условия возврата?"):
        assert without_empty_questions(text) == text
    assert without_empty_questions("Картой — 96 268 ₽. Что именно вас интересует?") == "Картой — 96 268 ₽."


class OutgoingClarificationTests(IsolatedAsyncioTestCase):
    async def test_rule_and_model_cannot_send_empty_questions(self):
        cfg = AvitoBotConfig()
        ctx = ChatContext(item_title="iPhone Air", quoted_subject={"basket": [
            [{"model": "Google Pixel 11 Pro XL", "brand": "Google", "category": "smartphone"}],
            [{"model": "PlayStation 5 Slim Disk", "brand": "Sony", "category": "console"}],
        ]})
        for source in ("rule", "llm", "catalog"):
            decision = bot.Decision("reply", "Что именно вы хотите уточнить?", source)
            with patch.object(bot, "decide", new=AsyncMock(return_value=decision)):
                _, plans = await bot.plan_chat_reply(None, cfg, ctx, "ну так как", {}, greet=False)
            self.assertEqual(plans[0].text, "Вы про Google Pixel 11 Pro XL или про PlayStation 5 Slim Disk?")

    async def test_generic_question_after_specific_prompt_rechecks_price(self):
        cfg = AvitoBotConfig()
        query = catalog.ProductQuery(model="Google Pixel 11 Pro XL", brand="Google", category="smartphone")
        ctx = ChatContext(item_title="iPhone Air", quoted_subject={"basket": [[query.model_dump()]]},
                          history=[("bot", "По Google Pixel 11 Pro XL вам подсказать цену или доступные комплектации?")])
        result = catalog.SearchResult(query, [catalog.Match(CatalogItem(query.model, "smartphone", 82990,
                                                                         key="pixel"), "exact")], "exact", 8)
        with patch.object(catalog, "active_import", new=AsyncMock(return_value=8)), \
             patch.object(catalog, "search", new=AsyncMock(return_value=result)) as lookup:
            decision = bot.Decision("reply", "Уточните, пожалуйста, ваш вопрос.", "llm")
            await bot._check_clarification(None, cfg, ctx, "ну?", decision)
            lookup.assert_awaited_once()
        self.assertIn("82 990 ₽", decision.text)
        self.assertEqual(decision.source, "catalog")
        self.assertIsNone(decision.order)


def test_paraphrases_with_no_subject_are_removed_from_mixed_replies():
    variants = (
        "Не совсем понимаю, что вы хотите уточнить.",
        "Можете, пожалуйста, уточнить ваш запрос?",
        "Что конкретно вам подсказать?",
        "Не могли бы вы уточнить, что именно вас интересует?",
        "Я не совсем понял ваш вопрос.",
        "О чём именно речь?",
        "Что бы вы хотели узнать?",
    )
    for question in variants:
        assert without_empty_questions(question) == ""
        assert without_empty_questions(f"Картой — 91 628 ₽. {question}") == "Картой — 91 628 ₽."
        assert without_empty_questions(f"{question}\nКартой — 91 628 ₽.") == "Картой — 91 628 ₽."
    for specific in (
        "Сколько памяти у iPhone, который сдаёте?",
        "Можете, пожалуйста, уточнить, какая нужна версия — с дисководом или без?",
        "Не совсем понимаю, какой из двух планшетов вы хотите забронировать.",
        "Подскажите, пожалуйста, адрес ПВЗ в Казани.",
    ):
        assert without_empty_questions(specific) == specific
