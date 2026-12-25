from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlsplit
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator


Priority = Literal["high", "normal", "low"]
Visibility = Literal["public", "authenticated", "private"]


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
    price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)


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


def marketplace_label(url: str) -> str:
    category = marketplace_for(url)
    if category != "Другой магазин":
        return category
    return (urlsplit(url).hostname or "").lower().removeprefix("www.") or category


def link_key(url: str) -> str:
    # Не угадываем идентификаторы товарных страниц разных магазинов.
    # Убираем лишь фрагмент (#...), который не меняет HTTP-ресурс,
    # и нормализуем стандартные URL через HttpUrl.
    normalized = str(HttpUrl(url))
    return normalized.split("#", 1)[0]


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def stale(value: datetime) -> bool:
    return datetime.now(timezone.utc) - aware(value) > timedelta(days=30)


class OfferOutput(BaseModel):
    id: int
    product_id: int
    marketplace: str
    url: str
    price: Decimal | None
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
    archive_kind: Literal["completed", "deferred"] | None = None
    completed_price: Decimal | None
    owner_username: str | None = None
    can_manage: bool = False
    can_share: bool = True
    can_copy: bool = False
    copied_product_id: int | None = None
    comment_count: int = 0
    can_comment: bool = False
    manual_position: int | None = None
    can_edit_offers: bool = False
    reservation_status: Literal["free", "mine", "reserved"] | None = None


class ArchiveInput(BaseModel):
    kind: Literal["completed", "deferred"] = "completed"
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
    deferred_count: int = 0
    marketplaces: list[str] = Field(default_factory=list)
    priced_count: int
    offer_count: int
    stale_count: int
    total_price: Decimal


def offer_output(offer):
    return OfferOutput(
        id=offer.id, product_id=offer.product_id, marketplace=marketplace_label(offer.url),
        url=offer.url, price=offer.price, updated_at=aware(offer.updated_at),
        is_stale=offer.price is not None and stale(offer.updated_at),
    )


def best_offer_price(offers):
    return min((offer.price for offer in offers if offer.price is not None), default=None)


def completed_value(preferences, best_price):
    """Цена исполненного желания: явная стоимость или оценка по лучшему предложению."""
    if not preferences or not preferences.archived_at or preferences.archive_kind == "deferred":
        return None
    if preferences.completed_price is not None:
        return preferences.completed_price
    # Для уже исполненных желаний без сохранённой цены используем предложения,
    # не переписывая существующие записи базы.
    return best_price


def product_output(product):
    offers = [offer_output(o) for o in product.offers]
    preferences = product.preferences
    best_price = best_offer_price(offers)
    return ProductOutput(
        id=product.id, name=product.name, description=product.description,
        created_at=aware(product.created_at), offers=offers,
        min_price=best_price,
        image_url=f"/api/products/{product.id}/image?v={product.image.revision}" if product.image else None,
        priority=preferences.priority if preferences else "normal",
        manual_position=product.manual_order.position if product.manual_order else None,
        archived_at=aware(preferences.archived_at) if preferences and preferences.archived_at else None,
        archive_kind=(preferences.archive_kind or "completed") if preferences and preferences.archived_at else None,
        completed_price=completed_value(preferences, best_price),
    )


class ProfileInput(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    display_name: str = Field(min_length=1, max_length=80)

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


class ProfileEditInput(ProfileInput):
    bio: str | None = Field(default=None, max_length=500)
    birthday: date | None = None
    show_birthday: bool | None = None
    avatar_data: str | None = Field(default=None, max_length=7_000_000)

    @field_validator("birthday")
    @classmethod
    def validate_birthday(cls, value):
        if value is not None and (value > date.today() or value.year < 1900):
            raise ValueError("Укажи корректную дату рождения (с 1900 года, не в будущем)")
        return value


class RegisterInput(ProfileInput):
    password: str = Field(min_length=10, max_length=128)


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class DeleteAccountInput(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")


class SettingsInput(BaseModel):
    require_login_for_offers: bool
    visibility: Visibility | None = None


class UserOutput(BaseModel):
    username: str
    display_name: str
    require_login_for_offers: bool
    visibility: Visibility = "public"
    bio: str = ""
    avatar_url: str | None = None
    birthday: date | None = None  # Полная дата только для владельца.
    show_birthday: bool = False
    birthday_public: str | None = None  # MM-DD, без года.


class UserSearchOutput(BaseModel):
    username: str
    display_name: str
    avatar_url: str | None = None
    visibility: Visibility


class ProfileOutput(UserOutput):
    # Только состояние подписки текущего посетителя, не данные прочих подписчиков.
    subscription_id: int | None = None


class SubscriptionOutput(BaseModel):
    id: int
    available: bool
    username: str | None = None
    display_name: str | None = None
    created_at: datetime


class CommentInput(BaseModel):
    body: str = Field(min_length=1, max_length=1000)

    @field_validator("body")
    @classmethod
    def clean_body(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Комментарий не может быть пустым")
        return value


class CommentOutput(BaseModel):
    id: int
    body: str
    author_username: str
    author_name: str
    created_at: datetime
    edited_at: datetime | None
    can_edit: bool
    can_delete: bool


class OrderInput(BaseModel):
    product_ids: list[int] = Field(max_length=10000)


class OrderFreezeInput(BaseModel):
    sort: Literal["price_asc", "price_desc", "newest", "priority", "manual"] = "price_asc"
    visible_ids: list[int] = Field(default_factory=list, max_length=10000)
    only_if_unordered: bool = False



class ActivityOutput(BaseModel):
    id: int
    actor: str
    action: str
    subject: str
    detail: str
    created_at: datetime
