from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, LargeBinary, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    image: Mapped["ProductImage | None"] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
        lazy="selectin",
        uselist=False,
    )
    offers: Mapped[list["Offer"]] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
        order_by="Offer.id",
        lazy="selectin",
    )


class Offer(Base):
    __tablename__ = "offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    marketplace: Mapped[str] = mapped_column(String(60))
    url: Mapped[str] = mapped_column(String(2083))
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    product: Mapped[Product] = relationship(back_populates="offers")


class ProductImage(Base):
    """Отдельная таблица: старые товары сохраняются без изменения схемы."""
    __tablename__ = "product_images"

    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    revision: Mapped[str] = mapped_column(String(32))
    product: Mapped[Product] = relationship(back_populates="image")
