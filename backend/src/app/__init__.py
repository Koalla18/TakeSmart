from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from src.app.core.config import settings
from src.app.core.logger import setup_logging, get_logger
from src.app.core.middleware import LoggingMiddleware, log_path
from src.app.core.admin_password import sync_admin_password
from src.app.core.avito_bot_worker import start as start_avito_bot_worker, stop as stop_avito_bot_worker
from src.app.redis.client import get_redis_pool, close_redis_pool
from src.app.api.routers import (
    health_router,
    product_images_router,
    categories_router,
    products_router,
    product_groups_router,
    orders_router,
    weekly_slides_router,
    hero_banners_router,
    push_router,
    media_router,
    feed_router,
    brands_router,
    trade_in_router,
    site_settings_router,
    installs_router,
    install_orders_router,
    gta6_router,
    seo_router,
    avito_bot_router,
)
from src.app.api.routers.analytics import router as analytics_router
from src.app.api.admin.endpoints import router as admin_router
from src.app.api.admin.visits import router as visits_router

# Логирование инициализируется ДО создания app — чтобы поймать все события старта
setup_logging()
logger = get_logger(__name__)


def _build_cors_origins() -> list[str]:
    """Собирает белый список origin'ов для CORS.

    Источники: settings.ALLOWED_ORIGINS (CSV), settings.PUBLIC_SITE_URL
    (+ его www-вариант) и dev-дефолты для локальной разработки.
    В проде фронт ходит через same-origin nginx-прокси, поэтому явный
    список ничего не ломает — в отличие от wildcard с credentials.
    """
    origins: list[str] = []

    def add(origin: str) -> None:
        origin = origin.strip().rstrip("/")
        if origin and origin not in origins:
            origins.append(origin)

    # 1. Явный CSV-список из настроек
    for raw in settings.ALLOWED_ORIGINS.split(","):
        add(raw)

    # 2. Публичный сайт и его www-вариант
    site = settings.PUBLIC_SITE_URL.strip().rstrip("/")
    if site:
        add(site)
        scheme, sep, host = site.partition("://")
        if sep and not host.startswith("www."):
            add(f"{scheme}://www.{host}")

    # 3. Dev-дефолты (Vite / CRA)
    for dev_origin in (
        "http://localhost:5173",
        "http://localhost:5174",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
    ):
        add(dev_origin)

    return origins


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("app_starting", env="debug" if settings.APP_DEBUG else "production")

    logger.info("s3_storage_configured", bucket=settings.S3_BUCKET_NAME)
    await sync_admin_password()

    try:
        await get_redis_pool()
        logger.info("redis_pool_ready")
    except Exception as e:
        logger.warning("redis_connect_failed", error=str(e))

    bot_worker = start_avito_bot_worker() if settings.AVITO_BOT_WORKER else None

    logger.info("app_ready", title=settings.APP_TITLE, version=settings.APP_VERSION)
    yield

    logger.info("app_shutting_down")
    if bot_worker is not None:
        await stop_avito_bot_worker(bot_worker)
    try:
        await close_redis_pool()
    except Exception:
        pass
    logger.info("app_stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_TITLE,
        version=settings.APP_VERSION,
        debug=settings.APP_DEBUG,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # ------------------------------------------------------------------ #
    #  Глобальные обработчики ошибок                                      #
    # ------------------------------------------------------------------ #

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = []
        for error in exc.errors():
            error_type = error.get("type", "")

            # JSON decode error — тело запроса не является валидным JSON
            if error_type == "json_invalid":
                details.append(
                    {
                        "field": None,
                        "message": "Тело запроса должно быть валидным JSON. Убедитесь что Content-Type: application/json",
                    }
                )
                continue

            # Обычные ошибки валидации полей — фильтруем числовые позиции (не имена полей)
            field_parts = [
                str(loc) for loc in error["loc"] if loc != "body" and not isinstance(loc, int)
            ]
            field = " → ".join(field_parts) if field_parts else None
            details.append({"field": field, "message": error["msg"]})

        logger.warning(
            "validation_error",
            path=log_path(request),
            method=request.method,
            errors=details,
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "status_code": 422,
                "error": "Ошибка валидации данных",
                "details": details,
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        """Перехватывает все необработанные исключения."""
        logger.error(
            "unhandled_exception",
            path=log_path(request),
            method=request.method,
            error_type=type(exc).__name__,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "status_code": 500,
                "error": "Внутренняя ошибка сервера",
                "details": None,
            },
        )

    # ------------------------------------------------------------------ #
    #  Middleware                                                          #
    # ------------------------------------------------------------------ #
    app.add_middleware(LoggingMiddleware)
    # Сжатие ответов: список товаров для админки — 2 МБ JSON, без gzip на мобильной сети грузился 7–10 с
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    cors_origins = _build_cors_origins()
    logger.info("cors_configured", origins=cors_origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------ #
    #  Роутеры                                                             #
    # ------------------------------------------------------------------ #
    prefix = "/api/v1"
    app.include_router(health_router,         prefix=prefix)
    app.include_router(categories_router,     prefix=prefix)
    app.include_router(products_router,       prefix=prefix)
    app.include_router(product_groups_router,  prefix=prefix)
    app.include_router(product_images_router, prefix=prefix)
    app.include_router(orders_router,         prefix=prefix)
    app.include_router(weekly_slides_router,  prefix=prefix)
    app.include_router(hero_banners_router,   prefix=prefix)
    app.include_router(push_router,           prefix=prefix)
    app.include_router(media_router,          prefix=prefix)
    app.include_router(feed_router,           prefix=prefix)
    app.include_router(site_settings_router,  prefix=prefix)
    app.include_router(installs_router,       prefix=prefix)
    app.include_router(install_orders_router, prefix=prefix)
    app.include_router(gta6_router,           prefix=prefix)
    app.include_router(seo_router,            prefix=prefix)
    app.include_router(avito_bot_router,      prefix=prefix)
    app.include_router(brands_router,         prefix=prefix)
    app.include_router(trade_in_router,       prefix=prefix)
    app.include_router(analytics_router,      prefix=prefix)
    app.include_router(admin_router,          prefix=f"{prefix}/admin", tags=["admin"])
    app.include_router(visits_router,         prefix=f"{prefix}/admin")

    return app


app = create_app()
