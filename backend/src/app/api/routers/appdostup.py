"""Owner-only partner calls. Mounted under the same guard as the preview."""
from os import getenv
import re
from time import time
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from src.app.database.unit_of_work import UnitOfWork

router = APIRouter(prefix="/partner")
BASE = "https://api.appdostup.ru/api/v1/"
WINDOW = "appdostup_window"
ORDER = re.compile(r"[A-Za-z0-9_-]{1,128}")
ERRORS = {
    401: "AppDostup отклонил ключ. Проверьте настройки сервера.",
    403: "У ключа нет прав на эту операцию.",
    402: "Не хватает аванса в AppDostup. Пополните баланс и повторите запрос.",
    404: "AppDostup не нашёл заказ или приложение.",
    409: "Этот запрос уже обрабатывается или его состав изменился. Проверьте заказ.",
    429: "Лимит запросов. Повторите через минуту.",
    400: "AppDostup отклонил запрос. Проверьте названия приложений.",
    422: "Проверьте имя клиента и названия приложений.",
}


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    client: str = Field(min_length=1, max_length=100)
    apps: list[str] = Field(min_length=1, max_length=20)
    request_id: UUID

    @model_validator(mode="after")
    def check_apps(self):
        if len(set(self.apps)) != len(self.apps) or any(not name or len(name) > 180 for name in self.apps):
            raise ValueError("Нужны разные приложения из каталога AppDostup")
        return self


async def reserve():
    # One rolling window for every worker and every endpoint, including retries.
    async with UnitOfWork() as uow:
        await uow.site_settings.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": WINDOW}
        )
        now = time()
        stamps = [t for t in (await uow.site_settings.get(WINDOW) or []) if t > now - 60]
        if len(stamps) >= 60:
            raise HTTPException(429, ERRORS[429], headers={"Retry-After": "60"})
        await uow.site_settings.set(WINDOW, stamps + [now])
        await uow.commit()


async def call(path: str, issue: Issue | None = None):
    key = getenv("APPDOSTUP_API_KEY", "").strip()
    if not key:
        raise HTTPException(503, "Добавьте APPDOSTUP_API_KEY на сервере TakeSmart.")
    await reserve()
    headers = {"Authorization": "Bearer " + key}
    try:
        async with httpx.AsyncClient(base_url=BASE, timeout=20, follow_redirects=False) as client:
            if issue is None:
                response = await client.get(path, headers=headers)
            else:
                headers["Idempotency-Key"] = str(issue.request_id)
                response = await client.post(path, headers=headers, json={"apps": issue.apps, "client": issue.client})
    except httpx.HTTPError:
        raise HTTPException(502, "Нет ответа от AppDostup. Проверьте статус перед повтором.") from None
    try:
        data = response.json()
    except ValueError:
        data = None
    error = data.get("error") if isinstance(data, dict) else None
    if not response.is_success or error:
        code = str(data.get("code", "")) if isinstance(data, dict) else ""
        status = int(code) if re.fullmatch(r"[45]\d\d", code) else response.status_code
        # A partner 401 must not end the owner's TakeSmart session.
        raise HTTPException(status if status in (400, 402, 404, 409, 422, 429) else 502,
                            ERRORS.get(status, "AppDostup не подтвердил операцию. Проверьте заказ."))
    if not isinstance(data, (dict, list)):
        raise HTTPException(502, "Не удалось прочитать ответ AppDostup.")
    return data.get("data", data) if isinstance(data, dict) else data


def field(obj, *names):
    return next((obj[n] for n in names if isinstance(obj, dict) and obj.get(n) is not None), None)


def amount(value):
    return str(value) if re.fullmatch(r"-?\d{1,12}([.,]\d{1,4})?", str(value)) else None


@router.get("/apps")
async def apps():
    data = await call("apps")
    rows = data if isinstance(data, list) else field(data, "apps", "items", "applications")
    if not isinstance(rows, list):
        raise HTTPException(502, "Уточните формат списка приложений AppDostup.")
    result = {}
    for row in rows:
        name = row if isinstance(row, str) else field(row, "name", "title", "app", "app_name")
        if isinstance(name, str) and 0 < len(name.strip()) <= 180 and field(row, "available", "active") is not False:
            result[name.strip()] = amount(field(row, "partner_price", "price", "cost"))
    if rows and not result:
        raise HTTPException(502, "Не удалось прочитать названия приложений AppDostup.")
    return {"apps": [{"name": k, "price": v} for k, v in result.items()],
            "price": amount(field(data, "partner_price", "price", "price_per_app"))}


@router.get("/balance")
async def balance():
    data = await call("balance")
    enabled = field(data, "can_issue", "can_issue_links", "canIssue", "canIssueLinks",
                    "can_create_links", "can_generate", "allowed", "can_order")
    value = field(data, "balance_rub", "balanceRub", "advance_rub", "balance", "advance", "amount")
    if isinstance(value, dict):
        value = field(value, "rub", "amount_rub", "amount")
    credit = amount(value)
    if credit is None or type(enabled) is not bool:
        # Owner-only diagnostics. Include field names and types, never upstream values.
        schema = ", ".join(
            f"{k} ({type(v).__name__})" for k, v in list(data.items())[:20]
            if re.fullmatch(r"[a-zA-Z_]{1,40}", k)
        ) if isinstance(data, dict) else type(data).__name__
        raise HTTPException(502, f"Не удалось проверить баланс и доступность выдачи AppDostup. Поля ответа — {schema}.")
    return {"balance": credit, "can_issue": enabled}


def order_info(data):
    order = field(data, "order") or data
    order_id = str(field(order, "order_id", "id") or "")
    status = field(order, "status", "state")
    links = []

    def extract(item):
        if isinstance(item, list):
            for element in item:
                extract(element)
        elif isinstance(item, dict):
            for key in ("links", "link", "url", "install_url", "install_link", "download_url", "items"):
                if key in item:
                    value = item[key]
                    extract(list(value.values()) if key == "links" and isinstance(value, dict) else value)
        elif isinstance(item, str):
            try:
                url = urlsplit(item)
                host = url.hostname or ""
                if (url.scheme == "https" and not url.username and not url.password and url.port in (None, 443)
                        and (host == "appdostup.ru" or host.endswith(".appdostup.ru"))
                        and item not in links):
                    links.append(item)
            except ValueError:
                pass

    extract(data)
    if order is not data:
        extract(order)
    return {"id": order_id if ORDER.fullmatch(order_id) else None,
            "status": status[:80] if isinstance(status, str) else None, "links": links[:20]}


@router.post("/links")
async def issue(body: Issue):
    return order_info(await call("links", body))


@router.get("/orders/{order_id}")
async def order_status(order_id: str):
    if not ORDER.fullmatch(order_id):
        raise HTTPException(422, "Проверьте номер заказа")
    return order_info(await call("orders/" + order_id))
