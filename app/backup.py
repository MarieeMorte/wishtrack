"""Версионированный перенос своего вишлиста. Импорт добавляет товары, не стирая существующие."""
from base64 import b64encode
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy import select

from .models import Product, ProductOwner, ProductImage, ProductPreferences, Offer, PricePoint, ProductOrder
from .schemas import ProductCreateInput, OfferInput, ArchiveInput, aware, marketplace_for
from .images import decode_image

MAX_BACKUP = 50 * 1024 * 1024


class BackupOffer(OfferInput):
    id: int
    updated_at: datetime


class BackupPoint(OfferInput):
    offer_id: int
    recorded_at: datetime
    kind: Literal["baseline", "created", "changed", "relinked"]


class BackupProduct(ProductCreateInput, ArchiveInput):
    created_at: datetime
    archived_at: datetime | None = None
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
            completed_price=pref.completed_price if pref else None,
            image_data="data:image/webp;base64,"+b64encode(p.image.data).decode("ascii") if p.image else None,
            offers=[BackupOffer(id=o.id,url=o.url,price=o.price,updated_at=aware(o.updated_at)) for o in p.offers],
            history=[BackupPoint(offer_id=h.offer_id,url=h.url,price=h.price,recorded_at=aware(h.recorded_at),kind=h.kind) for h in points],
        ))
    return BackupFile(format="wishtrack",version=1,products=products)


def import_list(session, user, backup):
    from fastapi import HTTPException
    # Порядок массива в JSON соответствует ручному порядку. Новые желания идут после прежних.
    existing = sorted((p for p in owned_products(session, user)
                       if not (p.preferences and p.preferences.archived_at)), key=manual_key)
    for position, product in enumerate(existing):
        if product.manual_order:
            product.manual_order.position = position
        else:
            product.manual_order = ProductOrder(position=position)
    next_position = len(existing)
    for item in backup.products:
        if len({o.id for o in item.offers}) != len(item.offers):
            raise HTTPException(422, "Повторяющиеся идентификаторы предложений в файле")
        product = Product(name=item.name, description=item.description, created_at=aware(item.created_at),
                          preferences=ProductPreferences(priority=item.priority, archived_at=item.archived_at,
                            completed_price=item.completed_price if item.archived_at else None))
        if not item.archived_at:
            product.manual_order = ProductOrder(position=next_position)
            next_position += 1
        if item.image_data:
            product.image = ProductImage(data=decode_image(item.image_data), revision=uuid4().hex)
        product.offers = [Offer(url=str(o.url), marketplace=marketplace_for(str(o.url)), price=o.price,
                               updated_at=aware(o.updated_at)) for o in item.offers]
        session.add(product)
        session.flush()
        session.add(ProductOwner(product_id=product.id, user_id=user.id))
        mapping = {old.id: new.id for old,new in zip(item.offers, product.offers)}
        recorded = set()
        missing = {}
        for point in item.history:
            # Старые удалённые предложения получают уникальные отрицательные номера в пределах товара.
            old_id = point.offer_id
            if old_id in mapping:
                offer_id = mapping[old_id]
                recorded.add(offer_id)
            else:
                if old_id not in missing:
                    missing[old_id] = -(len(missing)+1)
                offer_id = missing[old_id]
            session.add(PricePoint(product_id=product.id, offer_id=offer_id, url=str(point.url),
                marketplace=marketplace_for(str(point.url)), price=point.price,
                recorded_at=aware(point.recorded_at),kind=point.kind))
        for o in product.offers:
            if o.id not in recorded:
                from .history import price_point
                session.add(price_point(o,"baseline"))
    return len(backup.products)
