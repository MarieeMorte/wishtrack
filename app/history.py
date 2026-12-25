"""Фиксация известных цен. Старые изменения не восстанавливаются задним числом."""
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .models import Offer, PricePoint


def price_point(offer: Offer, kind: str) -> PricePoint:
    return PricePoint(
        product_id=offer.product_id, offer_id=offer.id, marketplace=offer.marketplace,
        url=offer.url, price=offer.price, recorded_at=offer.updated_at, kind=kind,
    )


def seed_known_prices(engine) -> None:
    """При первом запуске сохраняем только последнюю известную цену каждого старого предложения."""
    with Session(engine) as session:
        rows = session.execute(
            select(Offer.id, Offer.product_id, Offer.marketplace, Offer.url, Offer.price, Offer.updated_at)
            .where(Offer.price.is_not(None), ~select(PricePoint.id).where(
                PricePoint.product_id == Offer.product_id,
                PricePoint.offer_id == Offer.id,
            ).exists())
        ).all()
        if not rows:
            return
        values = [
            {"offer_id": row.id, "product_id": row.product_id, "marketplace": row.marketplace,
             "url": row.url, "price": row.price, "recorded_at": row.updated_at, "kind": "baseline"}
            for row in rows
        ]
        # PostgreSQL/SQLite: повторный или параллельный запуск не дублирует снимок.
        insert = pg_insert if engine.dialect.name == "postgresql" else sqlite_insert
        session.execute(insert(PricePoint).on_conflict_do_nothing(
            index_elements=["product_id", "offer_id", "recorded_at", "kind"]
        ), values)
        session.commit()
