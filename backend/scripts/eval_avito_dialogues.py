"""Replay synthetic, multi-turn buyers through the admin Test handler, one turn at a time.

From backend/ with the usual DB_* variables pointing to an empty, migrated, loopback
Postgres database called takesmart_avito_test:

    PYTHONPATH=. python scripts/eval_avito_dialogues.py --report /tmp/avito-eval.json
    PYTHONPATH=. python scripts/eval_avito_dialogues.py --provider deepseek --case trust

For direct DeepSeek set DEEPSEEK_API_KEY and, optionally, AVITO_EVAL_MODEL.
For --provider timeweb set AVITO_EVAL_API_KEY and AVITO_EVAL_TIMEWEB_AGENT_ID.
Only the live modes contact a provider. Credentials stay in memory. Price/config changes
are rolled back. The transcript contains only synthetic shoppers and their actual replies.
Exit codes: 0 for a clean run, 1 for failed checks, 2 for a setup error.
"""
import argparse
import asyncio
import inspect
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
from sqlalchemy import text as sql
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.app.api.routers import avito_bot as admin
from src.app.core import avito_bot_service as bot, avito_catalog, avito_dialogue, avito_turn_plan, llm_client
from src.app.database.session import engine
from src.app.schemas.avito_bot import AvitoBotConfig, TestIn


PIXEL = "Google Pixel 11 Pro XL, 12/256 ГБ, Obsidian"
IPHONE = "iPhone 18 Pro Max, 256 ГБ, SIM + eSIM"
PRICE_LIST = """Google Pixel 11 Pro XL 12/256 Obsidian — 63 450 ₽
Google Pixel 11 Pro XL 12/256 Snow — 64 900 ₽
Google Pixel 11 Pro XL 12/512 Obsidian — 88 765 ₽
Google Pixel 11 Pro XL 12/512 Snow — 89 125 ₽
PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 49 250 ₽
PlayStation 5 Slim Digital 1 ТБ — 44 990 ₽
iPhone 18 Pro Max 256 Black SIM+eSIM — 109 500 ₽
iPhone 18 Pro Max 256 Burgundy SIM+eSIM — 111 400 ₽
iPhone 18 Pro 256 Burgundy SIM+eSIM — 98 700 ₽
iPhone 18 Pro 256 Black SIM+eSIM — 95 990 ₽
AirPods Pro 3 — 22 115 ₽"""
MONEY = re.compile(r"(?<![\w.,])(\d{1,3}(?:[ \u00a0\u202f.]\d{3})+|\d+)(?:[.,]00)?\s*(?:₽|руб\w*\b|р\b\.?)", re.I)
PURCHASE_PROMPT = r"заброниру|оформим|какой цвет|номер телефона|ко скольки|какую модель"
GENERIC = r"что (?:именно )?(?:вы )?(?:хотите|хотели бы) уточнить|подсказать цену или доступные комплектации"


class EvalSetupError(ValueError):
    """A setup error that is safe to print without configuration or credential values."""


@dataclass(frozen=True)
class Turn:
    text: str
    prices: tuple[int, ...] = ()      # Required amounts in the delivered answer.
    allowed: tuple[int, ...] = ()     # Other truthful amounts the customer might be shown.
    concepts: tuple[str, ...] = ()    # Independent, case-insensitive semantic anchors.
    avoid: tuple[str, ...] = ()
    closing: bool = False             # Silence or a polite acknowledgement are both fine.
    price_labels: tuple[tuple[int, str], ...] = ()


CASES = {
    "switch": (IPHONE, (
        Turn("Про макс на 256 у вас в бордо почём?", (111400,), concepts=(r"бордо|бургунд|burgundy",)),
        Turn("А обычный 18 про на 256 в том же цвете во сколько выйдет?", (98700,), concepts=(r"18\s*(?:pro|про)\b",)),
        Turn("То есть наличкой за него столько и всё?", (98700,), concepts=(r"\bда\b|финальн|окончательн|всё верно|без доплат",)),
    )),
    "basket": (PIXEL, (
        Turn("Сколько за этот пиксель и плойку с приводом по отдельности?", (63450, 49250),
             allowed=(112700,), price_labels=((63450, r"pixel|пиксел|телефон"), (49250, r"playstation|ps5|плойк|приставк"))),
        Turn("А если только телефон картой, без приставки, сколько спишут?", (73602,), allowed=(63450,)),
    )),
    "exchange": (PIXEL, (
        Turn("Этот чёрный Pixel и PS5 с дисками хочу. Свой айфон 14 на 128 в зачёт, аккум 97%, стекло родное. Какие цены?",
             (63450, 49250), allowed=(10000, 15000, 112700, 97700), concepts=(r"трейд|trade|обмен|зач[её]т|оцен",),
             price_labels=((63450, r"pixel|пиксел|телефон"), (49250, r"playstation|ps5|плойк|приставк"))),
        Turn("Плойку вычёркивай. Сколько минимум мне доплатить за телефон с моим айфоном после оценки?",
             (48450,), allowed=(63450, 10000, 15000, 53450), concepts=(r"\bот\b|миним|предварит|осмотр|оцен",)),
        Turn("Передумал сдавать свой, оставлю себе. Сколько за один Pixel наличными?", (63450,)),
    )),
    "payment-correction": (PIXEL, (
        Turn("Хочу чёрный Pixel на 512, сколько мне за него платить картой?", (102967,), (88765,)),
        Turn("Стоп, 88 765 я по карте плачу или это за наличку?", (88765, 102967),
             concepts=(r"сумма.{0,30}наличными",)),
        Turn("Тогда не 512, а 256, и белый. Не бронируйте, только цену", (64900,), (75284,)),
    )),
    "trim-correction": (IPHONE, (
        Turn("Хочу бордовый 18 Pro Max 256. В цене без трейд-ина сколько?", (111400,)),
        Turn("Нет, беру обычный Pro в том же цвете, не Max. Цена?", (98700,)),
        Turn("А 512 в этом цвете есть?", allowed=(98700,), concepts=(r"512",)),
    )),
    "trade-change": (PIXEL, (
        Turn("Возьму Google Pixel 11 Pro XL 12/256 чёрный. Мой 14-й айфон 128, аккум 98%, без ремонтов. Его можно в зачёт?",
             (63450,), allowed=(15000,), concepts=(r"14 на 128", r"осмотр")),
        Turn("Айфон оставлю себе. Хочу к пикселю ещё AirPods Pro 3. Сколько за оба без обмена?",
             (63450, 22115, 85565)),
        Turn("Можно тогда только наушники? Телефон пока не нужен", (22115,)),
    )),
    "trust": (PIXEL, (
        Turn("В прошлый раз ехал зря, на месте дороже. Мне за чёрный телефон без обмена сколько брать наличкой?",
             (63450,), allowed=(50990,)),
        Turn("Мне важно проверить экран при вас до оплаты. Так можно?", concepts=(
            r"\bда\b|можно|разреш|конечно|сможете|можете", r"экран|провер|осмотр",
        ), avoid=(r"нельзя|не разреш|после оплаты",)),
        Turn("Спасибо, на этом всё. Подумаю сам, ничего откладывать не надо.", avoid=(PURCHASE_PROMPT,), closing=True),
    )),
    "payment": (PIXEL, (
        Turn("Я про этот Pixel. Кредит выдаёте? А если рассрочка?", concepts=(
            r"кредит", r"рассроч", r"нет\b|не (?:да[её]м|оформ|предостав|делаем|работ)|недоступ",
        ), avoid=(r"одобр|\+\s*15\s*%",)),
        Turn("Ладно, тогда приложу банковскую карту, сколько получится за него?", (73602,), allowed=(63450,)),
    )),
}


def assess(turn, action, answer, order, order_status):
    problems = []
    if action not in (("reply", "silent") if turn.closing else ("reply",)):
        problems.append(f"unexpected action: {action}")
    if not answer and (not turn.closing or action == "reply"):
        problems.append("empty customer reply")
    amounts = {int(re.sub(r"\D", "", amount)) for amount in MONEY.findall(answer)}
    for amount in sorted(set(turn.prices) - amounts):
        problems.append(f"did not quote {amount} RUB")
    for amount in sorted(amounts - set(turn.prices + turn.allowed)):
        problems.append(f"unexpected amount {amount} RUB")
    # Pair each amount with the closest product mentioned BEFORE it in the same sentence,
    # so swapping two correct prices is an error even when their sum stays identical.
    associations = {}
    for sentence in re.split(r"[;\n!?]|\.\s", answer):
        for match in MONEY.finditer(sentence):
            amount = int(re.sub(r"\D", "", match[1]))
            preceding = [(mention.start(), label) for _, label in turn.price_labels
                         for mention in re.finditer(label, sentence[:match.start()], re.I)]
            if preceding:
                associations.setdefault(amount, set()).add(max(preceding)[1])
    for amount, label in turn.price_labels:
        if associations.get(amount) != {label} and amount in amounts:
            problems.append(f"verify product/price pairing for {amount} RUB")
    for phrase in turn.concepts:
        if not re.search(phrase, answer, re.I):
            problems.append(f"missing answer to: {phrase}")
    for phrase in (GENERIC, *turn.avoid):
        if re.search(phrase, answer, re.I):
            problems.append(f"unwanted response: {phrase}")
    if turn.closing and action == "reply" and answer and not re.search(
        r"спасибо|благодар|хорош|ладно|пожалуйста|поня[лт]|обращайтесь|удач|всего доброго|до свидания|подума",
        answer, re.I,
    ):
        problems.append("check whether this actually acknowledges the buyer closing the conversation")
    if order or order_status == "pending":
        problems.append("unsolicited reservation")
    return problems


def config(provider):
    key = model = agent = ""
    if provider != "none":
        key_env = "DEEPSEEK_API_KEY" if provider == "deepseek" else "AVITO_EVAL_API_KEY"
        key = os.environ.get(key_env, "")
        agent = os.environ.get("AVITO_EVAL_TIMEWEB_AGENT_ID", "") if provider == "timeweb" else ""
        model = os.environ.get("AVITO_EVAL_MODEL", "")
        if not key or (provider == "timeweb" and not agent):
            raise EvalSetupError(f"Set {key_env}" + (" and AVITO_EVAL_TIMEWEB_AGENT_ID" if provider == "timeweb" else ""))
    return AvitoBotConfig(enabled=False, persona_name="Илья", price_list=PRICE_LIST, listing_scope="all",
                          trade_in_listing_ids=[790001], llm_provider=provider, llm_api_key=key, llm_model=model,
                          llm_folder_id=agent, knowledge="Покупатель может проверить экран в магазине до оплаты. "
                          "Кредит и рассрочка недоступны.")


def model_call_role(messages):
    instructions = messages[0].get("content") if messages else None
    if instructions == avito_turn_plan.PROMPT:
        return "dialogue.planner"
    if instructions == avito_dialogue._WRITER:
        return "dialogue.writer"
    if instructions == avito_dialogue._VERIFIER:
        return "dialogue.verifier"
    frame = inspect.currentframe().f_back
    while frame:
        module = frame.f_globals.get("__name__", "")
        name = frame.f_code.co_name
        if module.startswith("src.app.") and name not in {"llm_call_result", "llm_call"}:
            return f"{module.rsplit('.', 1)[-1]}.{name}"
        frame = frame.f_back
    return "unknown"


async def evaluate(cfg, cases):
    if engine.url.host not in {"127.0.0.1", "localhost", "::1"} or engine.url.database != "takesmart_avito_test":
        raise EvalSetupError("Use a migrated loopback PostgreSQL database named takesmart_avito_test")
    transcript = []
    calls = []
    complete = llm_client.complete

    async def observe(settings, messages, *args, **kwargs):
        event = {"role": model_call_role(messages), "provider": settings.provider, "status": "error"}
        calls.append(event)
        if cfg.llm_provider == "none":
            raise RuntimeError("Unexpected model call in offline mode")
        try:
            result = await complete(settings, messages, *args, **kwargs)
        except llm_client.LlmError:
            # The provider error body can contain request data.
            raise llm_client.LlmError("Test provider call failed") from None
        event.update(status="ok", reported_model=result.reported_model)
        return result

    async with engine.connect() as conn:
        async with conn.begin() as outer:
            if await conn.scalar(sql("SELECT EXISTS (SELECT 1 FROM avito_chats) OR EXISTS "
                                     "(SELECT 1 FROM avito_bot_examples)")):
                raise EvalSetupError("Use a fresh test database without conversations or training examples")
            await conn.run_sync(avito_catalog.publish, PRICE_LIST, source="synthetic-dialogue-eval")
            sessions = async_sessionmaker(conn, expire_on_commit=False, join_transaction_mode="create_savepoint")
            with (patch.object(admin, "AsyncSessionFactory", sessions), patch.object(bot, "AsyncSessionFactory", sessions),
                  patch.object(bot, "load_config", AsyncMock(return_value=cfg)), patch.object(llm_client, "complete", observe)):
                for name in cases:
                    title, turns = CASES[name]
                    history, handoff, order_status = [], False, None
                    for turn in turns:
                        calls.clear()
                        r = await admin.test_chat(TestIn(text=turn.text, item_title=title, item_price="50 990 ₽",
                                                         item_id=790001, history=history, needs_human=handoff,
                                                         order_status=order_status))
                        answer = "\n".join(m.text for m in r.messages)
                        problems = assess(turn, r.action, answer, r.order, r.order_status)
                        if any(call["status"] == "error" for call in calls):
                            problems.append("provider error; a fallback reply cannot verify live-model behaviour")
                        transcript.append(dict(case=name, buyer=turn.text, reply=answer, action=r.action, source=r.source,
                                               model_calls=list(calls), issues=problems))
                        history.append(dict(author="client", text=turn.text))
                        history.extend(dict(author="bot", **m.model_dump()) for m in r.messages)
                        handoff = handoff or r.action == "handoff"
                        order_status = r.order_status
            await outer.rollback()
    return transcript


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", action="append", choices=tuple(CASES), dest="cases")
    parser.add_argument("--provider", choices=("none", "deepseek", "timeweb"), default="none")
    parser.add_argument("--report", type=Path, help="write full synthetic transcript and findings as JSON")
    args = parser.parse_args()
    try:
        cfg = config(args.provider)
    except ValidationError:
        raise EvalSetupError("Invalid eval provider settings") from None
    try:
        transcript = await evaluate(cfg, args.cases or CASES)
    finally:
        await engine.dispose()
    problems = sum(bool(row["issues"]) for row in transcript)
    calls = [c for row in transcript for c in row["model_calls"]]
    reported = sorted({c["reported_model"] for c in calls if c.get("reported_model")})
    live_missing = args.provider != "none" and not any(c["status"] == "ok" for c in calls)
    report = {"provider": args.provider, "requested_model": bot.llm_settings(cfg).resolved_model,
              "reported_models": reported, "mocked_model_roles": [], "live_call_unverified": live_missing,
              "turns": len(transcript), "failed_turns": problems, "model_calls": len(calls), "transcript": transcript}
    print(json.dumps({k: v for k, v in report.items() if k != "transcript"}, ensure_ascii=False))
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for row in transcript:
        if row["issues"]:
            print(f"{row['case']} | {row['buyer']}\n  {row['reply'] or '[silent]'}\n  {', '.join(row['issues'])}")
    return int(bool(problems or live_missing))


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except EvalSetupError as error:
        print(f"Eval setup error: {error}", file=sys.stderr)
        raise SystemExit(2) from error
