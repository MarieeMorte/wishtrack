import os
from contextlib import asynccontextmanager
from hashlib import sha256
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete, select, text, update, func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import Base, make_engine
from .history import price_point, seed_known_prices
from .migrations import migrate_schema
from .images import decode_image
from .models import Offer, PricePoint, Product, ProductImage, ProductPreferences, ProductOwner, User, Reservation, \
    Activity, TelegramChallenge, UserListSettings, ProductOrder, ProductComment, ProductCopy, WishlistSubscription, \
    UserProfileDetails, utc_now
from .schemas import (
    ArchiveInput, OfferInput, OfferOutput, PricePointOutput, Priority, ProductInput,
    ProductCreateInput, ProductOutput, SummaryOutput, aware, marketplace_for, marketplace_label, link_key, offer_output,
    product_output, best_offer_price, RegisterInput, LoginInput, SettingsInput, UserOutput, ActivityOutput,
    DeleteAccountInput, ProfileInput, CommentInput, CommentOutput, OrderInput, OrderFreezeInput, ProfileOutput,
    SubscriptionOutput, ProfileEditInput, UserSearchOutput,
)

from .auth import (AuthLimiter, current_user, require_user, start_session, end_session,
                   create_user, legacy_ids, resolve_owner, product_owner, access_product,
                   output_product, is_owner, is_archived, record_activity, user_output,
                   hash_password, verify_password, SAFE_METHODS, clear_session_cookie, can_view_wishlist,
                   wishlist_visibility, avatar_url)
from .backup import owned_products, export_list, MAX_BACKUP
from .telegram_auth import (TelegramStartInput, TelegramRequestInput, TelegramFinishInput, SetPasswordInput,
                            bot_username, account_telegram, NO_PASSWORD, begin_challenge,
                            challenge_status, cancel_challenge, finish_challenge, clear_browser_cookie)

STATIC = Path(__file__).parent / "static"
PRIORITY_ORDER = {"high": 0, "normal": 1, "low": 2}


def get_session(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


def find_or_404(session, model, item_id):
    item = session.get(model, item_id)
    if item is None:
        raise HTTPException(404, "Запись не найдена")
    return item


def locked_product(session, product_id):
    product = session.scalar(select(Product).where(Product.id == product_id).with_for_update())
    if product is None:
        raise HTTPException(404, "Запись не найдена")
    return product


def new_offer(data: OfferInput):
    url = str(data.url)
    return Offer(url=url, marketplace=marketplace_for(url), price=data.price)


def ensure_unique_links(session, owner_id, urls, exclude_offer_id=None):
    """Один URL на вишлист, включая оба архива. Старые дубли не удаляем."""
    keys = [link_key(str(url)) for url in urls]
    if not keys:
        return
    if len(set(keys)) != len(keys):
        raise HTTPException(409, "Одна и та же ссылка указана несколько раз.")
    # Сериализуем добавление/копирование/изменение ссылки у одного владельца.
    # PostgreSQL блокирует строку до завершения транзакции.
    session.scalar(select(User.id).where(User.id == owner_id).with_for_update())
    query = select(Offer.id, Offer.url).join(ProductOwner, ProductOwner.product_id == Offer.product_id).where(
        ProductOwner.user_id == owner_id
    )
    if exclude_offer_id is not None:
        query = query.where(Offer.id != exclude_offer_id)
    wanted = set(keys)
    for _, url in session.execute(query):
        if link_key(url) in wanted:
            # Не раскрываем гостям названия закрытых/архивных желаний.
            raise HTTPException(409, "Эта ссылка уже добавлена в этот вишлист.")


def add_known_prices(session, offers, kind):
    session.add_all(price_point(offer, kind) for offer in offers if offer.price is not None)


def preferences_for(product: Product) -> ProductPreferences:
    if product.preferences is None:
        product.preferences = ProductPreferences(priority="normal")
    return product.preferences


def set_product_image(product: Product, data: str | None):
    if data is None:
        product.image = None
        return
    binary = decode_image(data)
    if product.image is None:
        product.image = ProductImage(data=binary, revision=uuid4().hex)
    else:
        product.image.data = binary
        product.image.revision = uuid4().hex


def all_products(session, owner, viewer):
    return [output_product(session, p, owner, viewer) for p in owned_products(session, owner)
            if is_owner(owner, viewer) or not is_archived(p)]


def sorted_products(result, sort):
    if sort == "manual":
        return sorted(result, key=lambda p: (p.manual_position is None, p.manual_position or 0, p.id))
    if sort == "newest":
        return sorted(result, key=lambda p: (p.min_price is None, -p.id))
    if sort == "archived_newest":
        return sorted(result, key=lambda p: (p.min_price is not None, p.archived_at or p.created_at), reverse=True)
    if sort == "priority":
        return sorted(result, key=lambda p: (p.min_price is None, PRIORITY_ORDER[p.priority], -p.id))
    priced = [p for p in result if p.min_price is not None]
    unpriced = [p for p in result if p.min_price is None]
    priced.sort(key=lambda p: p.min_price, reverse=sort == "price_desc")
    return priced + unpriced


def persist_order(products, ids):
    for position, product_id in enumerate(ids):
        p = products[product_id]
        if p.manual_order:
            p.manual_order.position = position
        else:
            p.manual_order = ProductOrder(position=position)


def create_app(database_url=None):
    @asynccontextmanager
    async def lifespan(app):
        engine = make_engine(database_url)
        app.state.engine = engine
        try:
            Base.metadata.create_all(engine)
            migrate_schema(engine)
            seed_known_prices(engine)
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="WishTrack API", version="2.8.0", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    limiter = AuthLimiter()
    telegram_limiter = AuthLimiter()
    comment_limiter = AuthLimiter()
    # Неверный логин и неверный пароль используют одинаковый дорогостоящий хеш.
    dummy_hash = hash_password("wishtrack-dummy-not-a-user")

    @app.middleware("http")
    async def api_security(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            if request.method not in SAFE_METHODS:
                # Нестандартный заголовок требует CORS-preflight у чужого origin.
                # CORS не разрешён; обычные HTML-формы также не проходят проверку.
                if request.headers.get("X-WishTrack-Request") != "1" or request.headers.get(
                        "Sec-Fetch-Site") == "cross-site":
                    return JSONResponse({"detail": "Недопустимый запрос"}, status_code=403)
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Backend-ID"] = os.getenv("BACKEND_ID", "local")
            return response
        # Даже старые закладки на файл HTML должны открыть свежий документ.
        if request.url.path == "/static/index.html":
            return RedirectResponse("/", status_code=307, headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        # HTML и его скрипт/стили должны принадлежать одной версии интерфейса.
        if request.url.path in {"/static/index.html", "/static/script.js", "/static/style.css"}:
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def safe_validation(request, exc):
        # Не отправляем служебные англоязычные сообщения Pydantic на экран.
        def message(error):
            kind = error["type"]
            field = error["loc"][-1] if error["loc"] else None
            if field in {"price", "min_price", "max_price", "completed_price"}:
                if kind == "greater_than":
                    return "Цена должна быть больше нуля."
                if kind == "greater_than_equal":
                    return "Цена не может быть отрицательной."
                if kind == "decimal_max_places":
                    return "Укажите не более двух знаков после запятой."
                if kind in {"decimal_max_digits", "decimal_whole_digits", "less_than_equal", "less_than"}:
                    return "Цена слишком большая."
                return "Введите корректную цену."
            if kind == "value_error":
                custom = str(error.get("ctx", {}).get("error", ""))
                if custom and any("А" <= char <= "я" or char in "Ёё" for char in custom):
                    return custom
            messages = {
                "missing": "Заполните обязательные поля.",
                "string_too_short": "Введённое значение слишком короткое.",
                "string_too_long": "Введённое значение слишком длинное.",
                "string_pattern_mismatch": "Проверьте формат введённого значения.",
                "url_parsing": "Укажите корректную ссылку.",
                "url_scheme": "Ссылка должна начинаться с http:// или https://.",
                "url_too_long": "Ссылка слишком длинная.",
                "literal_error": "Выберите допустимый вариант.",
                "json_invalid": "Некорректный формат данных.",
                "greater_than_equal": "Введённое число меньше допустимого.",
                "greater_than": "Введённое число слишком маленькое.",
                "less_than_equal": "Введённое число больше допустимого.",
                "less_than": "Введённое число слишком большое.",
            }
            return messages.get(kind, "Проверьте введённые данные.")

        return JSONResponse({"detail": [{"loc": e["loc"], "msg": message(e), "type": e["type"]} for e in exc.errors()]},
                            status_code=422)

    @app.get("/api/auth/me")
    def me(request: Request, session: Session = Depends(get_session)):
        user = current_user(request, session)
        return {"user": user_output(user) if user else None, "setup_required": bool(legacy_ids(session)),
                "telegram_enabled": bool(bot_username()), "telegram_linked": bool(account_telegram(session, user)),
                "has_password": bool(user and user.password_hash != NO_PASSWORD)}

    @app.post("/api/auth/register", status_code=201)
    def register(data: RegisterInput, request: Request, response: Response, session: Session = Depends(get_session)):
        limiter.check(request)
        if legacy_ids(session):
            raise HTTPException(409, "Регистрация временно недоступна. Обратитесь к администратору сервиса.")
        user = create_user(session, data)
        start_session(request, response, session, user)
        return user_output(user)

    @app.post("/api/auth/login")
    def login(data: LoginInput, request: Request, response: Response, session: Session = Depends(get_session)):
        limiter.check(request)
        user = session.scalar(select(User).where(User.username == data.username.strip().lower()).with_for_update())
        has_password = user and user.password_hash != NO_PASSWORD
        valid = verify_password(data.password, user.password_hash if has_password else dummy_hash)
        if not has_password or not valid:
            raise HTTPException(401, "Неверный логин или пароль")
        start_session(request, response, session, user)
        return user_output(user)

    @app.post("/api/auth/logout", status_code=204)
    def logout(request: Request, response: Response, session: Session = Depends(get_session)):
        end_session(request, response, session)

    @app.post("/api/auth/telegram/start")
    def telegram_start(data: TelegramStartInput, request: Request, response: Response,
                       session: Session = Depends(get_session)):
        telegram_limiter.check(request)
        return begin_challenge(session, request, response, data.mode)

    @app.post("/api/auth/telegram/status")
    def telegram_status(data: TelegramRequestInput, request: Request, session: Session = Depends(get_session)):
        return challenge_status(session, request, data.id)

    @app.post("/api/auth/telegram/finish")
    def telegram_finish(data: TelegramFinishInput, request: Request, response: Response,
                        session: Session = Depends(get_session)):
        return finish_challenge(session, request, response, data.id, data.password, data.username)

    @app.post("/api/auth/telegram/cancel", status_code=204)
    def telegram_cancel(data: TelegramRequestInput, request: Request, response: Response,
                        session: Session = Depends(get_session)):
        cancel_challenge(session, request, response, data.id)

    @app.post("/api/auth/password", status_code=204, include_in_schema=False)
    def set_first_password(data: SetPasswordInput, request: Request, session: Session = Depends(get_session)):
        require_user(request, session)
        raise HTTPException(409, "Установите или измените пароль в настройках с подтверждением через Telegram")

    @app.delete("/api/auth/account", status_code=204)
    def delete_account(data: DeleteAccountInput, request: Request, response: Response,
                       session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        user = session.scalar(select(User).where(User.id == viewer.id).with_for_update())
        if user is None:
            raise HTTPException(401, "Войдите в аккаунт")
        if data.username != user.username:
            raise HTTPException(400, "Для подтверждения введи свой логин без @")

        # Удаляем желания ДО владельца: каскад от users удалил бы лишь product_owners,
        # оставив бесхозные products. Дочерние данные товаров удаляются по FK CASCADE.
        identity = account_telegram(session, user)
        if identity:
            session.execute(delete(TelegramChallenge).where(
                TelegramChallenge.telegram_id == identity.telegram_id))
        session.execute(delete(Product).where(Product.id.in_(
            select(ProductOwner.product_id).where(ProductOwner.user_id == user.id))))
        # Действия в чужих вишлистах остаются в их истории, но без логина удалённого аккаунта.
        session.execute(update(Activity).where(Activity.actor == "@" + user.username)
                        .where(Activity.owner_id != user.id).values(actor="Удалённый пользователь"))
        # Удаление пользователя каскадно отзывает все сессии, резервы, Telegram-связь
        # и запросы привязки, удаляет его настройки и личный журнал.
        session.delete(user)
        session.flush()
        session.commit()
        clear_session_cookie(response)
        clear_browser_cookie(response)

    @app.put("/api/auth/profile", response_model=UserOutput)
    def edit_profile(data: ProfileEditInput, request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        user = session.scalar(select(User).where(User.id == viewer.id).with_for_update())
        if not user:
            raise HTTPException(401, "Войдите в аккаунт")
        old_username = user.username
        if data.username != old_username:
            if session.scalar(select(User.id).where(User.username == data.username)) is not None:
                raise HTTPException(409, "Этот логин уже занят")
            # Логин в журнале связан с аккаунтом и не должен стать именем другого пользователя.
            session.execute(update(Activity).where(Activity.actor == "@" + old_username)
                            .values(actor="@" + data.username))
        changed = user.username != data.username or user.display_name != data.display_name
        user.username, user.display_name = data.username, data.display_name
        extra = data.model_fields_set & {"bio", "birthday", "show_birthday", "avatar_data"}
        if extra:
            details = user.profile_details
            if details is None:
                details = user.profile_details = UserProfileDetails(bio="", show_birthday=False)
            if "bio" in extra:
                bio = (data.bio or "").strip()
                changed |= details.bio != bio
                details.bio = bio
            if "birthday" in extra:
                changed |= details.birthday != data.birthday
                details.birthday = data.birthday
            if "show_birthday" in extra and data.show_birthday is not None:
                changed |= details.show_birthday != data.show_birthday
                details.show_birthday = data.show_birthday
            if not details.birthday:
                details.show_birthday = False
            if "avatar_data" in extra:
                binary = decode_image(data.avatar_data) if data.avatar_data is not None else None
                changed |= bool(binary or details.avatar_revision)
                details.avatar = binary
                details.avatar_revision = uuid4().hex if binary else None
        if changed:
            record_activity(session, user, user, "profile_updated", "Профиль")
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(409, "Этот логин уже занят") from None
        return user_output(user)

    def find_subscription(session, follower_id, owner_id):
        return session.scalar(select(WishlistSubscription).where(
            WishlistSubscription.follower_id == follower_id, WishlistSubscription.owner_id == owner_id))

    def subscription_output(subscription, owner, viewer):
        available = can_view_wishlist(owner, viewer)
        # Не раскрываем даже изменённый логин/имя закрывшего вишлист пользователя.
        # Оставляем собственную отметку подписки, чтобы её можно было удалить.
        return SubscriptionOutput(id=subscription.id, available=available,
                                  username=owner.username if available else None,
                                  display_name=owner.display_name if available else None,
                                  created_at=aware(subscription.created_at))

    @app.get("/api/profile/{username}", response_model=ProfileOutput)
    def profile(username: str, request: Request, session: Session = Depends(get_session)):
        viewer = current_user(request, session)
        owner = resolve_owner(session, viewer, username)
        subscription = find_subscription(session, viewer.id, owner.id) if viewer and not is_owner(owner,
                                                                                                  viewer) else None
        return ProfileOutput(**user_output(owner, own=is_owner(owner, viewer)).model_dump(),
                             subscription_id=subscription.id if subscription else None)

    @app.get("/api/profile/{username}/avatar", response_class=Response)
    def profile_avatar(username: str, request: Request, session: Session = Depends(get_session)):
        owner = resolve_owner(session, current_user(request, session), username)
        details = owner.profile_details
        if not details or not details.avatar_revision:
            raise HTTPException(404, "Аватар не найден")
        return Response(details.avatar, media_type="image/webp")

    @app.get("/api/users/search", response_model=list[UserSearchOutput])
    def search_users(request: Request, q: str = Query("", max_length=80),
                     limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0, le=10000),
                     session: Session = Depends(get_session)):
        viewer = current_user(request, session)
        query = q.strip().removeprefix("@").strip().lower()
        if not query:
            return []
        allowed = ["public", "authenticated"] if viewer else ["public"]
        statement = (select(User).outerjoin(UserListSettings, UserListSettings.user_id == User.id)
                     .where(or_(UserListSettings.user_id.is_(None), UserListSettings.visibility.in_(allowed)))
                     .where(or_(func.lower(User.username).contains(query, autoescape=True),
                                func.lower(User.display_name).contains(query, autoescape=True))))
        if viewer:
            statement = statement.where(User.id != viewer.id)
        rows = session.scalars(statement.order_by(User.username).offset(offset).limit(limit))
        return [UserSearchOutput(username=u.username, display_name=u.display_name,
                                 avatar_url=avatar_url(u), visibility=wishlist_visibility(u)) for u in rows]

    @app.get("/api/subscriptions", response_model=list[SubscriptionOutput])
    def subscriptions(request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        rows = session.execute(select(WishlistSubscription, User).join(User, User.id == WishlistSubscription.owner_id)
                               .where(WishlistSubscription.follower_id == viewer.id)
                               .order_by(WishlistSubscription.created_at.desc(), WishlistSubscription.id.desc()))
        return [subscription_output(subscription, owner, viewer) for subscription, owner in rows]

    @app.post("/api/profile/{username}/subscribe", response_model=SubscriptionOutput, status_code=201)
    def subscribe(username: str, request: Request, response: Response, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        owner = resolve_owner(session, viewer, username)
        if is_owner(owner, viewer):
            raise HTTPException(409, "Нельзя добавить собственный вишлист в сохранённые")
        follower_id, owner_id = viewer.id, owner.id
        existing = find_subscription(session, follower_id, owner_id)
        if existing:
            response.status_code = 200
            return subscription_output(existing, owner, viewer)
        subscription = WishlistSubscription(follower_id=follower_id, owner_id=owner_id)
        session.add(subscription)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            # Уникальный ключ защищает от дубликатов, в том числе при двух одновременных запросах.
            existing = find_subscription(session, follower_id, owner_id)
            if existing:
                owner = session.get(User, owner_id)
                viewer = session.get(User, follower_id)
                if owner and viewer and can_view_wishlist(owner, viewer):
                    response.status_code = 200
                    return subscription_output(existing, owner, viewer)
            raise HTTPException(409, "Не удалось сохранить вишлист. Обнови страницу и попробуй снова.") from None
        return subscription_output(subscription, owner, viewer)

    @app.delete("/api/subscriptions/{subscription_id}", status_code=204)
    def unsubscribe(subscription_id: int, request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        result = session.execute(delete(WishlistSubscription).where(
            WishlistSubscription.id == subscription_id, WishlistSubscription.follower_id == viewer.id))
        if not result.rowcount:
            raise HTTPException(404, "Сохранённый вишлист не найден")
        session.commit()

    @app.put("/api/settings", response_model=UserOutput)
    def settings(data: SettingsInput, request: Request, session: Session = Depends(get_session)):
        user = require_user(request, session)
        user = session.scalar(select(User).where(User.id == user.id).with_for_update())
        user.require_login_for_offers = data.require_login_for_offers
        if data.visibility is not None:
            if user.list_settings:
                user.list_settings.visibility = data.visibility
            else:
                user.list_settings = UserListSettings(visibility=data.visibility)
        record_activity(session, user, user, "settings", "Настройки", "Изменены права посетителей")
        session.commit()
        return user_output(user)

    @app.get("/api/activity", response_model=list[ActivityOutput])
    def activity(request: Request, limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0),
                 session: Session = Depends(get_session)):
        user = require_user(request, session)
        rows = session.scalars(select(Activity).where(Activity.owner_id == user.id)
                               .order_by(Activity.created_at.desc(), Activity.id.desc()).offset(offset).limit(limit))
        return [ActivityOutput(id=a.id, actor=a.actor, action=a.action, subject=a.subject, detail=a.detail,
                               created_at=aware(a.created_at)) for a in rows]

    @app.get("/api/stats")
    def stats(request: Request, session: Session = Depends(get_session)):
        user = require_user(request, session)
        items = [product_output(p) for p in owned_products(session, user)]
        active = [p for p in items if not p.archived_at]
        done = [p for p in items if p.archive_kind == "completed"]
        deferred = [p for p in items if p.archive_kind == "deferred"]
        shop_names = sorted(
            {"Ozon", "Wildberries", "Яндекс Маркет"} | {o.marketplace for p in active for o in p.offers})
        purchases = [p.completed_price for p in done if p.completed_price is not None]
        return {"active": len(active), "completed": len(done), "deferred": len(deferred),
                "completion_percent": round(100 * len(done) / (len(active) + len(done)), 1) if active or done else 0,
                "total_price": str(sum((p.min_price for p in active if p.min_price is not None), Decimal("0"))),
                "spent": str(sum(purchases, Decimal("0"))), "known_purchases": len(purchases),
                "priority": {key: sum(p.priority == key for p in active) for key in PRIORITY_ORDER},
                "shops": {shop: sum(o.marketplace == shop for p in active for o in p.offers) for shop in shop_names}}

    @app.get("/api/export")
    def export(request: Request, session: Session = Depends(get_session)):
        user = require_user(request, session)
        try:
            body = export_list(session, user).model_dump_json()
        except ValidationError:
            raise HTTPException(413, "Вишлист превышает лимит формата экспорта") from None
        if len(body.encode("utf-8")) > MAX_BACKUP:
            raise HTTPException(413, "Размер экспорта превышает 50 МБ")
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": "attachment; filename=wishtrack-export.json"})

    @app.get("/api/reservations")
    def my_reservations(request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        reservations = session.scalars(select(Reservation).where(Reservation.user_id == viewer.id)
                                       .order_by(Reservation.created_at.desc()))
        result = []
        for reservation in reservations:
            product = session.get(Product, reservation.product_id)
            if product and not is_archived(product):
                owner = product_owner(session, product)
                if not is_owner(owner, viewer):
                    available = can_view_wishlist(owner, viewer)
                    result.append({"product_id": product.id, "available": available,
                                   "name": product.name if available else None,
                                   "owner_username": owner.username if available else None,
                                   "created_at": aware(reservation.created_at)})
        return result

    @app.delete("/api/reservations/{product_id}", status_code=204)
    def cancel_my_reservation(product_id: int, request: Request, session: Session = Depends(get_session)):
        # Можно снять лишь свою отметку, даже если доступ к вишлисту закрыт.
        # Ответ не зависит от приватности или чужих резервов.
        viewer = require_user(request, session)
        result = session.execute(delete(Reservation).where(
            Reservation.product_id == product_id, Reservation.user_id == viewer.id))
        if not result.rowcount:
            raise HTTPException(404, "Ваш резерв не найден")
        session.commit()

    @app.post("/api/products/{product_id}/reserve")
    def reserve(product_id: int, request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        product = locked_product(session, product_id)
        owner = access_product(session, product, viewer)
        if is_owner(owner, viewer): raise HTTPException(403, "Нельзя резервировать собственное желание")
        existing = session.get(Reservation, product_id)
        if existing:
            if existing.user_id == viewer.id: return {"status": "mine"}
            raise HTTPException(409, "Желание уже зарезервировано")
        session.add(Reservation(product_id=product_id, user_id=viewer.id))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(409, "Желание уже зарезервировано") from None
        return {"status": "mine"}

    @app.delete("/api/products/{product_id}/reserve", status_code=204)
    def unreserve(product_id: int, request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        product = locked_product(session, product_id)
        owner = access_product(session, product, viewer)
        if is_owner(owner, viewer): raise HTTPException(403, "Нельзя управлять чужим резервом")
        reservation = session.get(Reservation, product_id)
        if not reservation or reservation.user_id != viewer.id:
            raise HTTPException(404, "Ваш резерв не найден")
        session.delete(reservation)
        session.commit()
        return Response(status_code=204)

    @app.get("/", include_in_schema=False)
    @app.get("/u/{username}", include_in_schema=False)
    @app.get("/wish/{product_id}", include_in_schema=False)
    def index(product_id: int | None = None, username: str | None = None):
        # Разметка и JS передаются одним ответом: браузер не может
        # подставить скрипт другой версии из независимого HTTP-кеша.
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        script = (STATIC / "script.js").read_text(encoding="utf-8")
        css_revision = sha256((STATIC / "style.css").read_bytes()).hexdigest()[:16]
        revision = sha256((html + script + css_revision).encode("utf-8")).hexdigest()[:16]
        html = html.replace('<script src="/static/script.js" defer></script>', '')
        html = html.replace('</head>', f'<meta name="wishtrack-ui" content="{revision}">\n</head>')
        html = html.replace('"/static/style.css"', f'"/static/style.css?v={css_revision}"')
        # Скрипт выполняется после создания всех элементов документа.
        # Исходник хранится отдельно в проекте; в ответ добавляется только
        # доверенный JS из локального файла, никаких данных пользователей.
        html = html.replace('</body>', '<script>\n' + script.replace('</script', '<\\/script') + '\n</script>\n</body>')
        return HTMLResponse(html, headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-WishTrack-UI-Revision": revision,
        })

    @app.get("/api/health")
    def health(session: Session = Depends(get_session)):
        try:
            session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            raise HTTPException(503, "База данных недоступна")
        return {"status": "ok", "database": "ok"}

    @app.get("/api/summary", response_model=SummaryOutput)
    def summary(request: Request, username: str | None = None, session: Session = Depends(get_session)):
        viewer = current_user(request, session)
        owner = resolve_owner(session, viewer, username)
        all_items = all_products(session, owner, viewer)
        active = [p for p in all_items if p.archived_at is None]
        priced = [p for p in active if p.min_price is not None]
        offers = [o for p in active for o in p.offers]
        return SummaryOutput(
            active_count=len(active), archived_count=sum(p.archive_kind == "completed" for p in all_items),
            deferred_count=sum(p.archive_kind == "deferred" for p in all_items),
            marketplaces=sorted({o.marketplace for p in all_items for o in p.offers}),
            priced_count=len(priced), offer_count=len(offers),
            stale_count=sum(o.is_stale for o in offers),
            total_price=sum((p.min_price for p in priced), Decimal("0.00")),
        )

    @app.get("/api/products", response_model=list[ProductOutput])
    def products(
            request: Request,
            username: str | None = None,
            sort: str = "newest",
            status: Literal["active", "archived", "deferred", "all"] = "active",
            q: str = Query(default="", max_length=150),
            priority: Priority | None = None,
            marketplace: str | None = Query(default=None, max_length=253),
            min_price: Decimal | None = Query(default=None, ge=0, max_digits=12, decimal_places=2),
            max_price: Decimal | None = Query(default=None, ge=0, max_digits=12, decimal_places=2),
            stale_only: bool = False,
            freshness: Literal["stale", "fresh"] | None = None,
            session: Session = Depends(get_session),
    ):
        if sort not in ("price_asc", "price_desc", "newest", "priority", "archived_newest", "manual"):
            raise HTTPException(400, "Неизвестный тип сортировки")
        if min_price is not None and max_price is not None and min_price > max_price:
            raise HTTPException(400, "Минимальная цена не может быть выше максимальной")
        query = q.strip().casefold()
        viewer = current_user(request, session)
        owner = resolve_owner(session, viewer, username)
        result = []
        for p in all_products(session, owner, viewer):
            if status == "active" and p.archived_at is not None:
                continue
            if status == "archived" and p.archive_kind != "completed":
                continue
            if status == "deferred" and p.archive_kind != "deferred":
                continue
            if query and query not in (p.name + " " + p.description).casefold():
                continue
            if priority and p.priority != priority:
                continue
            if marketplace and not any(o.marketplace == marketplace or
                                       (marketplace == "Другой магазин" and marketplace_for(o.url) == marketplace) for o
                                       in p.offers):
                continue
            # Старый параметр сохраняет прежнюю совместимость; новый
            # позволяет явно выбрать желания без устаревших предложений.
            has_stale = any(o.is_stale for o in p.offers)
            if (freshness == "stale" or (freshness is None and stale_only)) and not has_stale:
                continue
            if freshness == "fresh" and has_stale:
                continue
            if min_price is not None and (p.min_price is None or p.min_price < min_price):
                continue
            if max_price is not None and (p.min_price is None or p.min_price > max_price):
                continue
            result.append(p)
        return sorted_products(result, sort)

    @app.post("/api/products/order/freeze", status_code=204)
    def freeze_order(data: OrderFreezeInput, request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        session.scalar(select(User.id).where(User.id == viewer.id).with_for_update())
        products = {p.id: p for p in owned_products(session, viewer) if not is_archived(p)}
        outputs = [product_output(p) for p in products.values()]
        # Первое открытие: цена. Если ручной порядок уже есть, не сбрасываем его.
        sort = "manual" if data.only_if_unordered and any(p.manual_position is not None for p in outputs) else data.sort
        ids = [p.id for p in sorted_products(outputs, sort)]
        if not data.only_if_unordered:
            # При переходе в ручной режим сохраняем фактически показанный порядок.
            # При фильтрах заменяем только места видимых карточек, остальные не теряются.
            visible = list(dict.fromkeys(i for i in data.visible_ids if i in products))
            visible_set = set(visible)
            ordered = iter(visible)
            ids = [next(ordered) if i in visible_set else i for i in ids]
        persist_order(products, ids)
        session.commit()

    @app.put("/api/products/order", status_code=204)
    def reorder_products(data: OrderInput, request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        session.scalar(select(User.id).where(User.id == viewer.id).with_for_update())
        products = {p.id: p for p in owned_products(session, viewer) if not is_archived(p)}
        ids = data.product_ids
        if len(ids) != len(products) or len(ids) != len(set(ids)) or set(ids) != set(products):
            raise HTTPException(409, "Список изменился. Обновите страницу и повторите сортировку.")
        persist_order(products, ids)
        record_activity(session, viewer, viewer, "reordered", "Порядок желаний")
        session.commit()

    @app.post("/api/products", response_model=ProductOutput, status_code=201)
    def create_product(request: Request, data: ProductCreateInput, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        ensure_unique_links(session, viewer.id, [o.url for o in data.offers])
        product = Product(name=data.name, description=data.description,
                          preferences=ProductPreferences(priority=data.priority))
        product.offers = [new_offer(offer) for offer in data.offers]
        if data.image_data is not None:
            set_product_image(product, data.image_data)
        session.add(product)
        session.flush()
        add_known_prices(session, product.offers, "created")
        session.add(ProductOwner(product_id=product.id, user_id=viewer.id))
        record_activity(session, viewer, viewer, "product_created", product.name)
        for offer in product.offers:
            record_activity(session, viewer, viewer, "offer_created", product.name,
                            f"{offer.marketplace}: {offer.price} ₽")
        session.commit()
        session.refresh(product)
        return output_product(session, product, viewer, viewer)

    @app.post("/api/products/{product_id}/copy", response_model=ProductOutput, status_code=201)
    def copy_product(product_id: int, request: Request, response: Response,
                     session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        # Сначала проверяем доступ: закрытые и архивные товары не копируются.
        # Блокировка источника и уникальный ключ пары (источник, получатель)
        # предотвращают дубликаты от одновременных запросов.
        source = locked_product(session, product_id)
        owner = access_product(session, source, viewer)
        if is_owner(owner, viewer):
            raise HTTPException(409, "Это желание уже в твоём вишлисте")

        def existing_copy():
            link = session.get(ProductCopy, (product_id, viewer.id))
            if link:
                product = session.get(Product, link.copied_product_id)
                link_owner = session.get(ProductOwner, product.id) if product else None
                if link_owner and link_owner.user_id == viewer.id:
                    return product
            return None

        session.scalar(select(User.id).where(User.id == viewer.id).with_for_update())
        existing = existing_copy()
        if existing:
            response.status_code = 200
            return output_product(session, existing, viewer, viewer)

        # Копируются данные, а не ссылки на строки исходного владельца.
        # Возраст текущих цен сохраняется: копирование не является их подтверждением.
        ensure_unique_links(session, viewer.id, [o.url for o in source.offers])
        product = Product(name=source.name, description=source.description,
                          preferences=ProductPreferences(priority="normal"))
        if source.image:
            product.image = ProductImage(data=source.image.data, revision=uuid4().hex)
        product.offers = [
            Offer(marketplace=o.marketplace, url=o.url, price=o.price, updated_at=o.updated_at)
            for o in source.offers
        ]
        session.add(product)
        try:
            session.flush()
            session.add(ProductOwner(product_id=product.id, user_id=viewer.id))
            session.add(ProductCopy(source_product_id=source.id, user_id=viewer.id, copied_product_id=product.id))
            add_known_prices(session, product.offers, "baseline")
            record_activity(session, viewer, viewer, "product_copied", product.name)
            session.commit()
        except IntegrityError:
            session.rollback()
            # Конкурирующая копия могла быть создана в первой транзакции.
            existing = existing_copy()
            if existing:
                response.status_code = 200
                return output_product(session, existing, viewer, viewer)
            raise HTTPException(409, "Не удалось добавить желание. Обнови страницу и попробуй снова.") from None
        session.refresh(product)
        return output_product(session, product, viewer, viewer)

    @app.get("/api/products/{product_id}", response_model=ProductOutput)
    def get_product(request: Request, product_id: int, session: Session = Depends(get_session)):
        viewer = current_user(request, session)
        product = find_or_404(session, Product, product_id)
        owner = access_product(session, product, viewer)
        return output_product(session, product, owner, viewer)

    @app.put("/api/products/{product_id}", response_model=ProductOutput)
    def update_product(request: Request, product_id: int, data: ProductInput, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        viewer = require_user(request, session)
        owner = access_product(session, product, viewer, "owner")
        changes = []
        if product.name != data.name:
            changes.append(f"Название: {product.name} → {data.name}")
        if product.description != data.description:
            changes.append("Описание изменено")
        if data.priority is not None and data.priority != (
                product.preferences.priority if product.preferences else "normal"):
            labels = {"high": "Очень хочу", "normal": "Хочу", "low": "Когда-нибудь"}
            old_priority = product.preferences.priority if product.preferences else "normal"
            changes.append(f"Приоритет: {labels[old_priority]} → {labels[data.priority]}")
        if "image_data" in data.model_fields_set:
            if data.image_data is not None:
                changes.append("Фотография обновлена")
            elif product.image is not None:
                changes.append("Фотография удалена")
        product.name = data.name
        product.description = data.description
        if data.priority is not None:
            preferences_for(product).priority = data.priority
        if "image_data" in data.model_fields_set:
            set_product_image(product, data.image_data)
        if changes:
            record_activity(session, owner, viewer, "product_updated", product.name, "; ".join(changes))
        session.commit()
        session.refresh(product)
        return output_product(session, product, owner, viewer)

    @app.post("/api/products/{product_id}/archive", response_model=ProductOutput)
    def archive_product(request: Request, product_id: int, data: ArchiveInput, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        session.scalar(select(User.id).where(User.id == viewer.id).with_for_update(key_share=True))
        product = locked_product(session, product_id)
        owner = access_product(session, product, viewer, "owner")
        preferences = preferences_for(product)
        if preferences.archived_at is None:
            preferences.archived_at = utc_now()
            preferences.archive_kind = data.kind
            product.manual_order = None
            preferences.completed_price = None
            if data.kind == "completed":
                # Сохраняем цену на момент исполнения. Явная стоимость, в том числе
                # нулевая, имеет приоритет; иначе берём лучшую известную цену.
                preferences.completed_price = (data.completed_price if data.completed_price is not None
                                               else best_offer_price(product.offers))
            reservation = session.get(Reservation, product.id)
            if reservation: session.delete(reservation)
            record_activity(session, owner, viewer, "archived" if data.kind == "completed" else "deferred",
                            product.name,
                            f"Стоимость покупки: {preferences.completed_price} ₽" if preferences.completed_price is not None else "")
        session.commit()
        session.refresh(product)
        return output_product(session, product, owner, viewer)

    @app.post("/api/products/{product_id}/restore", response_model=ProductOutput)
    def restore_product(request: Request, product_id: int, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        # Та же блокировка владельца, что при сохранении ручного порядка.
        # Повторный запрос восстановления уже активного желания не переставляет его.
        session.scalar(select(User.id).where(User.id == viewer.id).with_for_update(key_share=True))
        product = locked_product(session, product_id)
        owner = access_product(session, product, viewer, "owner")
        if is_archived(product):
            others = {p.id: p for p in owned_products(session, owner)
                      if p.id != product.id and not is_archived(p)}
            ids = [p.id for p in sorted_products([product_output(p) for p in others.values()], "manual")]
            preferences = preferences_for(product)
            preferences.archived_at = None
            preferences.archive_kind = None
            preferences.completed_price = None
            # Весь остальной список сохраняет относительный порядок.
            persist_order({product.id: product, **others}, [product.id, *ids])
            record_activity(session, owner, viewer, "restored", product.name)
        session.commit()
        session.refresh(product)
        return output_product(session, product, owner, viewer)

    def comment_output(comment, author, owner, viewer, product):
        own_comment = bool(viewer and viewer.id == comment.author_id)
        return CommentOutput(id=comment.id, body=comment.body, author_username=author.username,
                             author_name=author.display_name, created_at=aware(comment.created_at),
                             edited_at=aware(comment.edited_at) if comment.edited_at else None,
                             can_edit=own_comment and not is_archived(product),
                             can_delete=own_comment or is_owner(owner, viewer))

    @app.get("/api/products/{product_id}/comments", response_model=list[CommentOutput])
    def comments(product_id: int, request: Request, limit: int = Query(30, ge=1, le=100),
                 offset: int = Query(0, ge=0), session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        viewer = current_user(request, session)
        owner = access_product(session, product, viewer)
        rows = session.execute(select(ProductComment, User).join(User, User.id == ProductComment.author_id)
                               .where(ProductComment.product_id == product_id)
                               .order_by(ProductComment.created_at.desc(), ProductComment.id.desc()).offset(
            offset).limit(limit))
        return [comment_output(c, author, owner, viewer, product) for c, author in rows]

    @app.post("/api/products/{product_id}/comments", response_model=CommentOutput, status_code=201)
    def add_comment(product_id: int, data: CommentInput, request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        product = locked_product(session, product_id)
        owner = access_product(session, product, viewer)
        if is_archived(product):
            raise HTTPException(403, "Архивное желание закрыто для новых комментариев")
        comment_limiter.check(request)
        comment = ProductComment(product_id=product.id, author_id=viewer.id, body=data.body)
        session.add(comment)
        record_activity(session, owner, viewer, "comment_created", product.name)
        session.commit()
        return comment_output(comment, viewer, owner, viewer, product)

    @app.put("/api/products/{product_id}/comments/{comment_id}", response_model=CommentOutput)
    def edit_comment(product_id: int, comment_id: int, data: CommentInput, request: Request,
                     session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        product = locked_product(session, product_id)
        owner = access_product(session, product, viewer)
        comment = session.get(ProductComment, comment_id)
        if not comment or comment.product_id != product_id:
            raise HTTPException(404, "Комментарий не найден")
        if comment.author_id != viewer.id or is_archived(product):
            raise HTTPException(403, "Редактировать может только автор активного комментария")
        if comment.body != data.body:
            comment.body, comment.edited_at = data.body, utc_now()
            record_activity(session, owner, viewer, "comment_updated", product.name)
        session.commit()
        return comment_output(comment, viewer, owner, viewer, product)

    @app.delete("/api/products/{product_id}/comments/{comment_id}", status_code=204)
    def remove_comment(product_id: int, comment_id: int, request: Request, session: Session = Depends(get_session)):
        viewer = require_user(request, session)
        product = locked_product(session, product_id)
        owner = access_product(session, product, viewer)
        comment = session.get(ProductComment, comment_id)
        if not comment or comment.product_id != product_id:
            raise HTTPException(404, "Комментарий не найден")
        if viewer.id != comment.author_id and not is_owner(owner, viewer):
            raise HTTPException(403, "Удалить комментарий может автор или владелец желания")
        session.delete(comment)
        record_activity(session, owner, viewer, "comment_deleted", product.name)
        session.commit()

    @app.get("/api/products/{product_id}/history", response_model=list[PricePointOutput])
    def history(request: Request, product_id: int, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        access_product(session, product, current_user(request, session))
        active_ids = {offer.id for offer in product.offers}
        records = session.scalars(select(PricePoint).where(
            PricePoint.product_id == product_id
        ).order_by(PricePoint.recorded_at, PricePoint.id))
        return [
            PricePointOutput(id=p.id, offer_id=p.offer_id, marketplace=marketplace_label(p.url), url=p.url,
                             price=p.price, recorded_at=aware(p.recorded_at), kind=p.kind,
                             current_offer=p.offer_id in active_ids)
            for p in records
        ]

    @app.get("/api/products/{product_id}/image", responses={200: {"content": {"image/webp": {}}}},
             response_class=Response)
    def get_product_image(request: Request, product_id: int, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        access_product(session, product, current_user(request, session))
        image = find_or_404(session, ProductImage, product_id)
        return Response(image.data, media_type="image/webp", headers={
            "Cache-Control": "private, no-cache",
            "X-Content-Type-Options": "nosniff",
        })

    @app.delete("/api/products/{product_id}", status_code=204)
    def delete_product(request: Request, product_id: int, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        viewer = require_user(request, session)
        owner = access_product(session, product, viewer, "owner")
        record_activity(session, owner, viewer, "product_deleted", product.name)
        session.delete(product)
        session.commit()
        return Response(status_code=204)

    @app.post("/api/products/{product_id}/offers", response_model=OfferOutput, status_code=201)
    def create_offer(request: Request, product_id: int, data: OfferInput, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        viewer = current_user(request, session)
        owner = access_product(session, product, viewer, "offers")
        ensure_unique_links(session, owner.id, [data.url])
        offer = new_offer(data)
        offer.product_id = product_id
        session.add(offer)
        session.flush()
        add_known_prices(session, [offer], "created")
        record_activity(session, owner, viewer, "offer_created", product.name, f"{offer.marketplace}: {offer.price} ₽")
        session.commit()
        session.refresh(offer)
        return offer_output(offer)

    @app.put("/api/offers/{offer_id}", response_model=OfferOutput)
    def update_offer(request: Request, offer_id: int, data: OfferInput, session: Session = Depends(get_session)):
        offer = find_or_404(session, Offer, offer_id)
        viewer = current_user(request, session)
        owner = access_product(session, offer.product, viewer, "offers")
        # Все изменения ссылок проходят через ту же блокировку владельца,
        # включая изменения цены уже существующих ссылок.
        session.scalar(select(User.id).where(User.id == owner.id).with_for_update())
        offer = session.scalar(
            select(Offer).where(Offer.id == offer_id).with_for_update().execution_options(populate_existing=True))
        if offer is None:
            raise HTTPException(404, "Запись не найдена")
        url = str(data.url)
        old_price = offer.price
        old_url = offer.url
        price_changed = offer.price != data.price
        url_changed = offer.url != url
        # Разрешаем менять цену старой дублирующейся ссылки; не создаём новых дублей.
        if link_key(offer.url) != link_key(url):
            ensure_unique_links(session, owner.id, [url], exclude_offer_id=offer.id)
        if price_changed or url_changed:
            offer.updated_at = utc_now()
        offer.price = data.price
        offer.url = url
        offer.marketplace = marketplace_for(url)
        if price_changed or url_changed:
            add_known_prices(session, [offer], "relinked" if url_changed else "changed")
            record_activity(session, owner, viewer, "offer_updated", offer.product.name,
                            f"{old_price} → {offer.price} ₽" + (f"; ссылка: {old_url} → {url}" if url_changed else ""))
        session.commit()
        session.refresh(offer)
        return offer_output(offer)

    @app.post("/api/offers/{offer_id}/confirm", response_model=OfferOutput)
    def confirm_offer(request: Request, offer_id: int, session: Session = Depends(get_session)):
        offer = find_or_404(session, Offer, offer_id)
        viewer = current_user(request, session)
        owner = access_product(session, offer.product, viewer, "offers")
        offer.updated_at = utc_now()
        record_activity(session, owner, viewer, "offer_confirmed", offer.product.name,
                        f"{offer.marketplace}: {offer.price} ₽")
        session.commit()
        session.refresh(offer)
        return offer_output(offer)

    @app.delete("/api/offers/{offer_id}", status_code=204)
    def delete_offer(request: Request, offer_id: int, session: Session = Depends(get_session)):
        offer = find_or_404(session, Offer, offer_id)
        viewer = current_user(request, session)
        owner = access_product(session, offer.product, viewer, "offers")
        record_activity(session, owner, viewer, "offer_deleted", offer.product.name,
                        f"{offer.marketplace}: {offer.price} ₽")
        session.delete(offer)
        session.commit()
        return Response(status_code=204)

    return app


app = create_app()
