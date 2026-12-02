from __future__ import annotations

from decimal import Decimal
from typing import Any, Sequence
from uuid import UUID

from sqlalchemy import select, and_, cast, func, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.app.database.models.product import Product
from src.app.database.repositories.base import BaseRepository


class ProductRepository(BaseRepository[Product]):

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(Product, session)

    async def get_for_update(self, product_id: UUID) -> Product | None:
        return await self.session.scalar(
            select(Product).where(Product.id == product_id).with_for_update(key_share=True)
        )

    async def catalog_page(
        self, *, offset: int, limit: int, only_active: bool, category_id: UUID | None, brand: str | None,
        search: str | None, min_price: Decimal | None, max_price: Decimal | None, condition: str | None,
        preorder: bool | None, attrs: dict[str, Any] | None,
    ) -> tuple[Sequence[Product], int]:
        filters = []
        if only_active:
            filters.append(Product.is_active.is_(True))
        if category_id is not None:
            filters.append(Product.category_id == category_id)
        if brand:
            filters.append(Product.brand.ilike(brand))
        if search:
            filters.append(Product.name.ilike(f"%{search}%"))
        if min_price is not None:
            filters.append(Product.price >= min_price)
        if max_price is not None:
            filters.append(Product.price <= max_price)
        if condition:
            filters.append(Product.condition == condition)
        if preorder is not None:
            filters.append(Product.is_preorder.is_(preorder))
        if attrs:
            filters.append(Product.attributes.cast(JSONB).contains(attrs))
        rows = await self.session.scalars(select(Product).where(*filters)
            .order_by(Product.created_at.desc(), Product.id.desc()).offset(offset).limit(limit))
        total = await self.session.scalar(select(func.count(Product.id)).where(*filters))
        return rows.all(), int(total or 0)

    async def get_by_slug(self, slug: str) -> Product | None:
        """Найти товар по slug."""
        result = await self.session.execute(
            select(Product).where(Product.slug == slug)
        )
        return result.scalar_one_or_none()

    async def get_by_sku(self, sku: str) -> Product | None:
        """Найти товар по артикулу (SKU)."""
        result = await self.session.execute(
            select(Product).where(Product.sku == sku)
        )
        return result.scalar_one_or_none()

    async def get_with_category(self, product_id: UUID) -> Product | None:
        """Получить товар вместе с категорией."""
        result = await self.session.execute(
            select(Product)
            .where(Product.id == product_id)
            .options(selectinload(Product.category))
        )
        return result.scalar_one_or_none()

    async def get_by_category(
        self,
        category_id: UUID,
        *,
        offset: int = 0,
        limit: int = 100,
        only_active: bool = True,
    ) -> Sequence[Product]:
        """Получить товары по категории."""
        conditions = [Product.category_id == category_id]
        if only_active:
            conditions.append(Product.is_active.is_(True))

        result = await self.session.execute(
            select(Product)
            .where(and_(*conditions))
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all()

    async def get_active(
        self,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Product]:
        """Получить только активные товары."""
        result = await self.session.execute(
            select(Product)
            .where(Product.is_active.is_(True))
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all()

    async def list_for_feed(self) -> Sequence[Product]:
        """Все активные НОВЫЕ товары с подгруженной категорией — для товарного
        фида (YML для Яндекс.Директа). Только condition='new': б/у живут на
        отдельном маршруте /used/{slug}, их ссылки /product/{slug} были бы битые."""
        result = await self.session.execute(
            select(Product)
            .where(Product.is_active.is_(True), Product.condition == "new")
            .options(selectinload(Product.category))
            .order_by(Product.created_at.desc())
        )
        return result.scalars().all()

    async def get_preorder(self, *, offset: int = 0, limit: int = 100) -> Sequence[Product]:
        """Активные товары по предзаказу. Сначала те, у кого известна дата поступления
        (ближайшие первыми), затем без даты — новые сверху."""
        result = await self.session.execute(
            select(Product)
            .where(Product.is_preorder.is_(True), Product.is_active.is_(True))
            .order_by(
                Product.preorder_expected_at.asc().nulls_last(),
                Product.created_at.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all()

    async def count_preorder(self) -> int:
        result = await self.session.execute(
            select(func.count(Product.id)).where(
                Product.is_preorder.is_(True), Product.is_active.is_(True)
            )
        )
        return int(result.scalar() or 0)

    async def get_featured(self, *, limit: int = 20) -> Sequence[Product]:
        """Получить товары на витрине (is_featured=True)."""
        result = await self.session.execute(
            select(Product)
            .where(Product.is_featured.is_(True), Product.is_active.is_(True))
            .limit(limit)
        )
        return result.scalars().all()

    async def search_by_name(
        self,
        query: str,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Product]:
        """Полнотекстовый поиск по названию товара (case-insensitive)."""
        result = await self.session.execute(
            select(Product)
            .where(
                Product.name.ilike(f"%{query}%"),
                Product.is_active.is_(True),
            )
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all()

    async def filter_by_price(
        self,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Product]:
        """Фильтрация товаров по диапазону цен."""
        conditions: list[Any] = [Product.is_active.is_(True)]
        if min_price is not None:
            conditions.append(Product.price >= min_price)
        if max_price is not None:
            conditions.append(Product.price <= max_price)

        result = await self.session.execute(
            select(Product)
            .where(and_(*conditions))
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all()

    async def get_by_brand(
        self,
        brand: str,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Product]:
        """Получить товары по бренду."""
        result = await self.session.execute(
            select(Product)
            .where(
                Product.brand.ilike(brand),
                Product.is_active.is_(True),
            )
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all()

    async def count_by_brand_name(self, brand_name: str) -> int:
        """Количество товаров бренда (сравнение по lower, т.к. бренд — голая строка)."""
        result = await self.session.execute(
            select(func.count(Product.id)).where(
                func.lower(Product.brand) == brand_name.lower()
            )
        )
        return int(result.scalar_one())

    async def rename_brand(self, old_name: str, new_name: str) -> int:
        """Массово переписать products.brand при переименовании бренда.

        Обновляет все товары, где lower(brand) = lower(старого имени),
        на новое написание. Возвращает число обновлённых товаров (без commit —
        вызывающий код коммитит в рамках своей транзакции).
        """
        result = await self.session.execute(
            update(Product)
            .where(func.lower(Product.brand) == old_name.lower())
            .values(brand=new_name)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount or 0)

    async def slug_exists(self, slug: str, exclude_id: UUID | None = None) -> bool:
        """Проверить уникальность slug."""
        query = select(Product.id).where(Product.slug == slug)
        if exclude_id:
            query = query.where(Product.id != exclude_id)
        result = await self.session.execute(query)
        return result.scalar_one_or_none() is not None

    async def decrement_stock(self, product_id: UUID, quantity: int) -> Product | None:
        """Уменьшить остаток на складе (используется при создании заказа)."""
        product = await self.get_by_id(product_id)
        if product is None:
            return None
        new_qty = max(0, product.stock_quantity - quantity)
        return await self.update(product_id, stock_quantity=new_qty)

    async def filter_by_attributes(
        self,
        attrs: dict[str, Any],
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Product]:
        """
        Фильтрация товаров по произвольным атрибутам из JSONB-поля.

        Пример:
            attrs = {"ram_gb": 12, "5g": True}
            → WHERE attributes @> '{"ram_gb": 12, "5g": true}'

        Использует GIN-индекс ix_products_attributes_gin для быстрого поиска.
        """
        result = await self.session.execute(
            select(Product)
            .where(
                Product.is_active.is_(True),
                Product.attributes.cast(JSONB).contains(attrs),
            )
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all()

    async def get_by_ids(self, ids: Sequence[UUID]) -> Sequence[Product]:
        """Получить товары пачкой по списку ID (для массового обновления цен)."""
        if not ids:
            return []
        result = await self.session.execute(
            select(Product).where(Product.id.in_(ids))
        )
        return result.scalars().all()

    async def get_with_specs(self, product_id: UUID) -> Product | None:
        """Получить товар вместе с категорией, изображениями и спецификациями."""
        result = await self.session.execute(
            select(Product)
            .where(Product.id == product_id)
            .options(
                selectinload(Product.category),
                selectinload(Product.images),
                selectinload(Product.specs),
                selectinload(Product.variants),
            )
        )
        return result.scalar_one_or_none()

    async def get_by_slug_with_specs(self, slug: str) -> Product | None:
        """Получить товар по slug вместе со всеми связанными данными."""
        result = await self.session.execute(
            select(Product)
            .where(Product.slug == slug)
            .options(
                selectinload(Product.category),
                selectinload(Product.images),
                selectinload(Product.specs),
                selectinload(Product.variants),
            )
        )
        return result.scalar_one_or_none()

