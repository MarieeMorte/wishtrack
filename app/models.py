from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, LargeBinary, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = {"sqlite_autoincrement": True}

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
    preferences: Mapped["ProductPreferences | None"] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
        lazy="selectin",
        uselist=False,
    )
    manual_order: Mapped["ProductOrder | None"] = relationship(
        cascade="all, delete-orphan", lazy="selectin", uselist=False,
    )
    price_history: Mapped[list["PricePoint"]] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
    )
    offers: Mapped[list["Offer"]] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
        order_by="Offer.id",
        lazy="selectin",
    )


class Offer(Base):
    __tablename__ = "offers"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    marketplace: Mapped[str] = mapped_column(String(60))
    url: Mapped[str] = mapped_column(String(2083))
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    product: Mapped[Product] = relationship(back_populates="offers")


class ProductImage(Base):
    """Отдельная таблица: старые товары сохраняются без изменения схемы."""
    __tablename__ = "product_images"

    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    revision: Mapped[str] = mapped_column(String(32))
    product: Mapped[Product] = relationship(back_populates="image")


class ProductPreferences(Base):
    """Приоритет и архив: отдельная таблица сохраняет совместимость с прежней БД."""
    __tablename__ = "product_preferences"

    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    priority: Mapped[str] = mapped_column(String(12), default="normal")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_kind: Mapped[str | None] = mapped_column(String(12), nullable=True)
    completed_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    product: Mapped[Product] = relationship(back_populates="preferences")


class PricePoint(Base):
    """Снимок цены и ссылки. Удаление предложения не удаляет историю товара."""
    __tablename__ = "price_history"
    __table_args__ = (
        UniqueConstraint("product_id", "offer_id", "recorded_at", "kind", name="uq_price_history_event"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    offer_id: Mapped[int] = mapped_column(index=True)
    marketplace: Mapped[str] = mapped_column(String(60))
    url: Mapped[str] = mapped_column(String(2083))
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    product: Mapped[Product] = relationship(back_populates="price_history")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(80))
    password_hash: Mapped[str] = mapped_column(String(256))
    require_login_for_offers: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


    list_settings: Mapped["UserListSettings | None"] = relationship(
        cascade="all, delete-orphan", lazy="selectin", uselist=False,
    )


    profile_details: Mapped["UserProfileDetails | None"] = relationship(
        cascade="all, delete-orphan", lazy="selectin", uselist=False,
    )


class UserProfileDetails(Base):
    """Дополнительные данные профиля без изменения существующей таблицы users."""
    __tablename__ = "user_profile_details"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    bio: Mapped[str] = mapped_column(String(500), default="")
    birthday: Mapped[date | None] = mapped_column(Date, nullable=True)
    show_birthday: Mapped[bool] = mapped_column(default=False)
    avatar: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True, nullable=True)
    avatar_revision: Mapped[str | None] = mapped_column(String(32), nullable=True)


class UserListSettings(Base):
    """Настройки видимости в отдельной таблице; существующие пользователи публичны."""
    __tablename__ = "user_list_settings"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    visibility: Mapped[str] = mapped_column(String(16), default="public")


class WishlistSubscription(Base):
    """Личные подписки по ID аккаунтов, независимо от смены логина."""
    __tablename__ = "wishlist_subscriptions"
    __table_args__ = (
        UniqueConstraint("follower_id", "owner_id", name="uq_wishlist_subscription"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    follower_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ProductOrder(Base):
    __tablename__ = "product_order"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column()


class ProductComment(Base):
    __tablename__ = "product_comments"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ProductOwner(Base):
    """Связь в отдельной таблице, чтобы не изменять существующие products."""
    __tablename__ = "product_owners"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class ProductCopy(Base):
    """Отметка копирования: исходное желание и новая карточка независимы."""
    __tablename__ = "product_copies"
    source_product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    copied_product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), unique=True, index=True)


class Reservation(Base):
    __tablename__ = "gift_reservations"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Activity(Base):
    __tablename__ = "activity_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(40))
    subject: Mapped[str] = mapped_column(String(150))
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)

 
class TelegramIdentity(Base):
    """Связь аккаунтов по неизменяемому числовому Telegram ID."""
    __tablename__ = "telegram_identities"
    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class TelegramChallenge(Base):
    """Короткоживущий запрос: Telegram подтверждает личность, браузер завершает вход."""
    __tablename__ = "telegram_challenges"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    browser_hash: Mapped[str] = mapped_column(String(64))
    verification_code: Mapped[str] = mapped_column(String(6))
    mode: Mapped[str] = mapped_column(String(12))
    link_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    link_session_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    telegram_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    telegram_handle: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
