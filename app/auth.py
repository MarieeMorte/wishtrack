"""Локальные аккаунты и серверные сессии. Пароли и токены не хранятся открытым текстом."""
import hashlib
import hmac
import os
import secrets
from datetime import timedelta
from time import monotonic
from threading import Lock

from fastapi import HTTPException, Request, Response
from sqlalchemy import select, delete, func
from sqlalchemy.exc import IntegrityError

from .models import User, LoginSession, Product, ProductOwner, Activity, Reservation, ProductComment, ProductCopy, utc_now
from .schemas import RegisterInput, aware, UserOutput

COOKIE = "wishtrack_session"
SESSION_DAYS = 14
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64*1024*1024)
    return "scrypt$" + salt.hex() + "$" + digest.hex()


def verify_password(password, encoded):
    try:
        algorithm, salt, digest = encoded.split("$")
        if algorithm != "scrypt":
            return False
        computed = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=32768, r=8, p=3, maxmem=64*1024*1024)
        return hmac.compare_digest(computed, bytes.fromhex(digest))
    except (ValueError, TypeError):
        return False


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def avatar_url(user):
    details = user.profile_details
    return (f"/api/profile/{user.username}/avatar?v={details.avatar_revision}"
            if details and details.avatar_revision else None)


def user_output(user, *, own=True):
    details = user.profile_details
    birthday = details.birthday if details else None
    visible_birthday = bool(details and details.show_birthday and birthday)
    return UserOutput(
        username=user.username, display_name=user.display_name,
        require_login_for_offers=user.require_login_for_offers, visibility=wishlist_visibility(user),
        bio=details.bio if details else "", avatar_url=avatar_url(user),
        birthday=birthday if own else None,
        show_birthday=bool(details and details.show_birthday) if own else False,
        birthday_public=birthday.strftime("%m-%d") if visible_birthday else None,
    )


def current_user(request, session):
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 128:
        return None
    record = session.get(LoginSession, token_hash(token))
    if not record or aware(record.expires_at) <= utc_now():
        return None
    return session.get(User, record.user_id)


def require_user(request, session):
    user = current_user(request, session)
    if user is None:
        raise HTTPException(401, "Войдите в аккаунт")
    return user


def start_session(request, response, session, user):
    old_token = request.cookies.get(COOKIE, "")
    if old_token and len(old_token) <= 128:
        old = session.get(LoginSession, token_hash(old_token))
        if old:
            session.delete(old)
    session.execute(delete(LoginSession).where(LoginSession.expires_at <= utc_now()))
    token = secrets.token_urlsafe(32)
    session.add(LoginSession(token_hash=token_hash(token), user_id=user.id,
                             expires_at=utc_now() + timedelta(days=SESSION_DAYS)))
    session.commit()
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS*86400, httponly=True,
                        secure=os.getenv("COOKIE_SECURE", "0") == "1", samesite="lax", path="/")


def end_session(request, response, session):
    token = request.cookies.get(COOKIE, "")
    if token and len(token) <= 128:
        session.execute(delete(LoginSession).where(LoginSession.token_hash == token_hash(token)))
        session.commit()
    clear_session_cookie(response)


def clear_session_cookie(response):
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax",
                           secure=os.getenv("COOKIE_SECURE", "0") == "1")


def legacy_ids(session):
    return list(session.scalars(select(Product.id).where(
        ~select(ProductOwner.product_id).where(ProductOwner.product_id == Product.id).exists()
    )))


def create_user(session, data: RegisterInput):
    user = User(username=data.username, display_name=data.display_name, password_hash=hash_password(data.password))
    session.add(user)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Этот логин уже занят") from None
    return user


def wishlist_visibility(owner):
    return owner.list_settings.visibility if owner.list_settings else "public"


def can_view_wishlist(owner, viewer):
    visibility = wishlist_visibility(owner)
    return is_owner(owner, viewer) or visibility == "public" or (
        visibility == "authenticated" and viewer is not None)


def check_wishlist_access(owner, viewer):
    if not can_view_wishlist(owner, viewer):
        if wishlist_visibility(owner) == "authenticated":
            raise HTTPException(401, "Этот вишлист доступен только авторизованным посетителям")
        raise HTTPException(404, "Вишлист не найден или закрыт владельцем")


def resolve_owner(session, viewer, username=None):
    if username is None:
        if viewer is None:
            raise HTTPException(401, "Войдите в аккаунт или откройте ссылку на вишлист")
        return viewer
    owner = session.scalar(select(User).where(User.username == username.lower()))
    if owner is None:
        raise HTTPException(404, "Вишлист не найден")
    check_wishlist_access(owner, viewer)
    return owner


def product_owner(session, product):
    link = session.get(ProductOwner, product.id)
    if not link:
        raise HTTPException(404, "Желание недоступно")
    owner = session.get(User, link.user_id)
    if not owner:
        raise HTTPException(404, "Желание недоступно")
    return owner


def is_owner(owner, viewer):
    return viewer is not None and owner.id == viewer.id


def is_archived(product):
    return bool(product.preferences and product.preferences.archived_at is not None)


def can_edit_offers(product, owner, viewer):
    return not is_archived(product) and (is_owner(owner, viewer) or
        not owner.require_login_for_offers or viewer is not None)


def access_product(session, product, viewer, mode="read"):
    owner = product_owner(session, product)
    check_wishlist_access(owner, viewer)
    if is_archived(product) and not is_owner(owner, viewer):
        raise HTTPException(404, "Желание не найдено")
    if mode == "owner" and not is_owner(owner, viewer):
        raise HTTPException(403, "Только владелец может изменять желание")
    if mode == "offers" and not can_edit_offers(product, owner, viewer):
        raise HTTPException(403, "Войдите в аккаунт для изменения предложений" if not is_archived(product)
                            else "Предложения архивного желания недоступны для изменений")
    return owner


def record_activity(session, owner, viewer, action, subject, detail=""):
    session.add(Activity(owner_id=owner.id, actor="@"+viewer.username if viewer else "Гость",
                         action=action, subject=subject, detail=detail))


def output_product(session, product, owner, viewer):
    from .schemas import product_output
    result = product_output(product)
    result.owner_username = owner.username
    result.can_manage = is_owner(owner, viewer)
    result.can_share = wishlist_visibility(owner) != "private" and not is_archived(product)
    result.can_copy = bool(viewer and not result.can_manage and not is_archived(product))
    if result.can_copy:
        copy = session.get(ProductCopy, (product.id, viewer.id))
        if copy:
            result.copied_product_id = copy.copied_product_id
    result.can_comment = bool(viewer and not is_archived(product))
    result.comment_count = session.scalar(select(func.count(ProductComment.id)).where(
        ProductComment.product_id == product.id))
    result.can_edit_offers = can_edit_offers(product, owner, viewer)
    # Не передаём ни флаг, ни имя резервирующего владельцу или гостю.
    if viewer and not result.can_manage and not is_archived(product):
        reservation = session.get(Reservation, product.id)
        result.reservation_status = "free" if not reservation else "mine" if reservation.user_id == viewer.id else "reserved"
    return result


class AuthLimiter:
    """Небольшой локальный лимит попыток. Для нескольких реплик нужен общий limiter."""
    def __init__(self):
        self.attempts = {}
        self.lock = Lock()

    def check(self, request: Request):
        key = request.client.host if request.client else "unknown"
        now = monotonic()
        with self.lock:
            self.attempts = {k:v for k,v in self.attempts.items() if now - v[0] < 600}
            start, count = self.attempts.get(key, (now, 0))
            if count >= 30:
                raise HTTPException(429, "Слишком много попыток. Попробуйте позже.")
            self.attempts[key] = (start, count + 1)
