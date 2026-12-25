"""Версионированный JSON-экспорт своего вишлиста."""
from base64 import b64encode
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from .models import Product, ProductOwner, PricePoint
from .schemas import ProductCreateInput, OfferInput, aware, best_offer_price, completed_value

MAX_BACKUP = 50 * 1024 * 1024


class BackupOffer(OfferInput):
    id: int
    updated_at: datetime


class BackupPoint(OfferInput):
    offer_id: int
    recorded_at: datetime
    kind: Literal["baseline", "created", "changed", "relinked"]


class BackupProduct(ProductCreateInput):
    completed_price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    created_at: datetime
    archived_at: datetime | None = None
    archive_kind: Literal["completed", "deferred"] | None = None
    offers: list[BackupOffer] = Field(default_factory=list, max_length=1000)
    history: list[BackupPoint] = Field(default_factory=list, max_length=10000)


class BackupFile(BaseModel):
    format: Literal["wishtrack"]
    version: Literal[1]
    products: list[BackupProduct] = Field(max_length=1000)


def owned_products(session, user):
    return session.scalars(select(Product).join(ProductOwner, ProductOwner.product_id == Product.id)
                           .where(ProductOwner.user_id == user.id).order_by(Product.id.desc())).all()


def manual_key(product):
    order = product.manual_order
    return (order is None, order.position if order else 0, product.id)


def export_list(session, user):
    products = []
    for p in sorted(owned_products(session, user), key=manual_key):
        pref = p.preferences
        points = session.scalars(select(PricePoint).where(PricePoint.product_id == p.id)
                                 .order_by(PricePoint.recorded_at, PricePoint.id))
        products.append(BackupProduct(
            name=p.name, description=p.description, created_at=aware(p.created_at),
            priority=pref.priority if pref else "normal",
            archived_at=aware(pref.archived_at) if pref and pref.archived_at else None,
            archive_kind=(pref.archive_kind or "completed") if pref and pref.archived_at else None,
            completed_price=completed_value(pref, best_offer_price(p.offers)),
            image_data="data:image/webp;base64,"+b64encode(p.image.data).decode("ascii") if p.image else None,
            offers=[BackupOffer(id=o.id,url=o.url,price=o.price,updated_at=aware(o.updated_at)) for o in p.offers],
            history=[BackupPoint(offer_id=h.offer_id,url=h.url,price=h.price,recorded_at=aware(h.recorded_at),kind=h.kind) for h in points],
        ))
    return BackupFile(format="wishtrack",version=1,products=products)

