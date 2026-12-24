from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlsplit
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator


Priority = Literal["high", "normal", "low"]


class ProductInput(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str = Field(default="", max_length=2000)
    image_data: str | None = Field(default=None, max_length=7_000_000)
    priority: Priority | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Название не может быть пустым")
        return value


class OfferInput(BaseModel):
    url: HttpUrl
    price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class ProductCreateInput(ProductInput):
    priority: Priority = "normal"
    offers: list[OfferInput] = Field(default_factory=list, max_length=30)


def marketplace_for(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    for domain, title in (
        ("ozon.ru", "Ozon"),
        ("wildberries.ru", "Wildberries"),
        ("market.yandex.ru", "Яндекс Маркет"),
    ):
        if host == domain or host.endswith("." + domain):
            return title
    return "Другой магазин"


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def stale(value: datetime) -> bool:
    return datetime.now(timezone.utc) - aware(value) > timedelta(days=30)


class OfferOutput(BaseModel):
    id: int
    product_id: int
    marketplace: str
    url: str
    price: Decimal
    updated_at: datetime
    is_stale: bool


class ProductOutput(BaseModel):
    id: int
    name: str
    description: str
    created_at: datetime
    offers: list[OfferOutput]
    min_price: Decimal | None
    image_url: str | None
    priority: Priority
    archived_at: datetime | None
    completed_price: Decimal | None
    owner_username: str | None = None
    can_manage: bool = False
    can_edit_offers: bool = False
    reservation_status: Literal["free", "mine", "reserved"] | None = None


class ArchiveInput(BaseModel):
    completed_price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)


class PricePointOutput(BaseModel):
    id: int
    offer_id: int
    marketplace: str
    url: str
    price: Decimal
    recorded_at: datetime
    kind: str
    current_offer: bool


class SummaryOutput(BaseModel):
    active_count: int
    archived_count: int
    priced_count: int
    offer_count: int
    stale_count: int
    total_price: Decimal


def offer_output(offer):
    return OfferOutput(
        id=offer.id, product_id=offer.product_id, marketplace=offer.marketplace,
        url=offer.url, price=offer.price, updated_at=aware(offer.updated_at),
        is_stale=stale(offer.updated_at),
    )


def product_output(product):
    offers = [offer_output(o) for o in product.offers]
    preferences = product.preferences
    return ProductOutput(
        id=product.id, name=product.name, description=product.description,
        created_at=aware(product.created_at), offers=offers,
        min_price=min((o.price for o in offers), default=None),
        image_url=f"/api/products/{product.id}/image?v={product.image.revision}" if product.image else None,
        priority=preferences.priority if preferences else "normal",
        archived_at=aware(preferences.archived_at) if preferences and preferences.archived_at else None,
        completed_price=preferences.completed_price if preferences else None,
    )


class RegisterInput(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value):
        return value.lower()

    @field_validator("display_name")
    @classmethod
    def clean_display_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Укажите имя")
        return value


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class DeleteAccountInput(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")


class SettingsInput(BaseModel):
    require_login_for_offers: bool


class UserOutput(BaseModel):
    username: str
    display_name: str
    require_login_for_offers: bool


class ActivityOutput(BaseModel):
    id: int
    actor: str
    action: str
    subject: str
    detail: str
    created_at: datetime
