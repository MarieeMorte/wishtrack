"""Одноразовый вход через Telegram Bot API без открытого webhook.

Бот может подтвердить только личность Telegram; сессию создаёт сайт
после проверки секретной cookie исходного браузера.
"""
import hmac
import os
import re
import secrets
from datetime import timedelta
from typing import Literal

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import COOKIE, hash_password, current_user, legacy_ids, require_user, start_session, token_hash, user_output
from .models import LoginSession, TelegramChallenge, TelegramIdentity, User, utc_now
from .schemas import aware

BROWSER_COOKIE = "wishtrack_telegram"
TTL_SECONDS = 300
NO_PASSWORD = "telegram-only"
HANDLE_RE = re.compile(r"[A-Za-z0-9_]{3,32}\Z")
REQUEST_RE = re.compile(r"[A-Za-z0-9_-]{32}\Z")
WRONG_ACCOUNT_MESSAGE = ("Этот Telegram-аккаунт не привязан к вашему аккаунту WishTrack. "
                         "Переключитесь на привязанный Telegram и создайте новый запрос.")


class WrongTelegramAccount(Exception):
    """Терминальный отказ при попытке подтвердить смену пароля чужим ID."""


class TelegramStartInput(BaseModel):
    mode: Literal["login", "link", "password"] = "login"


class TelegramRequestInput(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$")


class SetPasswordInput(BaseModel):
    password: str = Field(min_length=10, max_length=128)


class TelegramFinishInput(TelegramRequestInput):
    password: str | None = Field(default=None, min_length=10, max_length=128)
    username: str | None = Field(default=None, min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")


def bot_username():
    username = os.getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+",token) and HANDLE_RE.fullmatch(username):
        return username
    return None


def account_telegram(session, user):
    if not user:
        return None
    return session.scalar(select(TelegramIdentity).where(TelegramIdentity.user_id == user.id))


def active_challenge(session, request_id, lock=False):
    if not REQUEST_RE.fullmatch(request_id):
        return None
    query = select(TelegramChallenge).where(TelegramChallenge.id == request_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    challenge = session.scalar(query)
    if not challenge or aware(challenge.expires_at) <= utc_now():
        return None
    return challenge


def secure_cookie():
    return os.getenv("COOKIE_SECURE", "0") == "1"


def clear_browser_cookie(response):
    response.delete_cookie(BROWSER_COOKIE, path="/api/auth/telegram",
                           httponly=True, samesite="strict", secure=secure_cookie())


def begin_challenge(session: Session, request: Request, response: Response, mode: str):
    username = bot_username()
    if not username:
        raise HTTPException(503, "Вход через Telegram ещё не настроен")
    viewer = current_user(request, session)
    link_hash = None
    if mode in ("link", "password"):
        viewer = require_user(request, session)
        identity = account_telegram(session, viewer)
        if mode == "link" and identity:
            raise HTTPException(409, "Telegram уже привязан к этому аккаунту")
        if mode == "password" and not identity:
            raise HTTPException(409, "Сначала привяжите Telegram в настройках аккаунта")
        link_hash = token_hash(request.cookies[COOKIE])
    elif viewer:
        raise HTTPException(409, "Сначала выйдите из аккаунта или используйте привязку в настройках")
    # История цен и вишлисты не затрагиваются.
    session.execute(delete(TelegramChallenge).where(TelegramChallenge.expires_at <= utc_now()))
    # Один активный запрос на браузер. Старый запрос отменяется, если это тот же браузер.
    old_browser = request.cookies.get(BROWSER_COOKIE, "")
    if 0 < len(old_browser) <= 128:
        session.execute(delete(TelegramChallenge).where(TelegramChallenge.browser_hash == token_hash(old_browser)))
    browser_secret = secrets.token_urlsafe(32)
    challenge = TelegramChallenge(
        id=secrets.token_urlsafe(24), browser_hash=token_hash(browser_secret),
        verification_code=f"{secrets.randbelow(1_000_000):06d}", mode=mode,
        link_user_id=viewer.id if mode in ("link", "password") else None,
        link_session_hash=link_hash, expires_at=utc_now()+timedelta(seconds=TTL_SECONDS),
    )
    session.add(challenge)
    session.commit()
    response.set_cookie(BROWSER_COOKIE, browser_secret, max_age=TTL_SECONDS, httponly=True,
                        secure=secure_cookie(), samesite="strict", path="/api/auth/telegram")
    return {"id":challenge.id, "code":challenge.verification_code, "expires_in":TTL_SECONDS,
            "bot_url":f"https://t.me/{username}?start=wt_{challenge.id}"}


def browser_challenge(session, request, request_id, lock=False):
    challenge = active_challenge(session, request_id, lock)
    secret = request.cookies.get(BROWSER_COOKIE, "")
    if not challenge or not secret or len(secret)>128 or not hmac.compare_digest(challenge.browser_hash,token_hash(secret)):
        raise HTTPException(404, "Запрос недействителен или истёк. Создайте новый запрос.")
    viewer = current_user(request, session)
    if challenge.mode in ("link", "password"):
        cookie = request.cookies.get(COOKIE,"")
        if not viewer or viewer.id != challenge.link_user_id or not hmac.compare_digest(
            challenge.link_session_hash or "", token_hash(cookie)
        ):
            raise HTTPException(403,"Используйте тот же аккаунт и сеанс")
    elif viewer:
        raise HTTPException(409,"В этом браузере уже выполнен вход")
    return challenge


def username_taken(session, username):
    return session.scalar(select(User.id).where(User.username == username)) is not None


def suggested_username(session, handle):
    base = handle.lower() if handle and HANDLE_RE.fullmatch(handle) else None
    if base and not username_taken(session, base):
        return base
    # Узнаваемый логин с независимым случайным суффиксом, не раскрывающим Telegram ID.
    prefix = (base or "wish")[:25]
    for _ in range(20):
        candidate = prefix + "_" + secrets.token_hex(3)
        if not username_taken(session, candidate):
            return candidate
    raise HTTPException(503, "Не удалось подобрать свободный логин. Попробуйте ещё раз.")


def challenge_status(session, request, request_id):
    challenge = browser_challenge(session,request,request_id)
    result = {"status":challenge.status,
              "expires_in":max(0,int((aware(challenge.expires_at)-utc_now()).total_seconds()))}
    if challenge.status == "wrong_user":
        result["message"] = WRONG_ACCOUNT_MESSAGE
    if challenge.status=="confirmed":
        result.update(name=challenge.telegram_name,handle=challenge.telegram_handle)
        if challenge.mode == "login":
            identity = session.get(TelegramIdentity, challenge.telegram_id)
            result["new_account"] = identity is None
            if identity is None:
                base = challenge.telegram_handle.lower() if challenge.telegram_handle else None
                result["username_conflict"] = bool(base and username_taken(session, base))
                result["suggested_username"] = suggested_username(session, challenge.telegram_handle)
            else:
                user = session.get(User, identity.user_id)
                if user:
                    result["account_username"] = user.username
    return result


def cancel_challenge(session, request, response, request_id):
    challenge = browser_challenge(session,request,request_id,lock=True)
    session.delete(challenge)
    session.commit()
    clear_browser_cookie(response)


def new_telegram_user(session, challenge, username=None):
    # Никогда не связываем аккаунты по имени пользователя.
    # Явно выбранный логин не подменяем молча, если его заняли до регистрации.
    alias = username.lower() if username is not None else suggested_username(session, challenge.telegram_handle)
    if not HANDLE_RE.fullmatch(alias):
        raise HTTPException(422, "Логин: от 3 до 32 латинских букв, цифр или подчёркиваний.")
    if username_taken(session, alias):
        raise HTTPException(409, "Этот логин уже занят. Выберите другой.")
    user = User(username=alias,display_name=challenge.telegram_name or "Пользователь Telegram",
                password_hash=NO_PASSWORD)
    session.add(user)
    session.flush()
    return user


def finish_challenge(session, request, response, request_id, password=None, username=None):
    challenge = browser_challenge(session,request,request_id)
    if challenge.mode == "password":
        # Сначала блокируем пользователя, затем запрос: тот же порядок, что
        # при удалении аккаунта. Повторно проверяем сеанс после ожидания блокировки.
        user = session.scalar(select(User).where(User.id == challenge.link_user_id)
                              .with_for_update().execution_options(populate_existing=True))
        if not user:
            raise HTTPException(401, "Войдите в аккаунт")
        cookie = request.cookies.get(COOKIE, "")
        valid_session = session.scalar(select(LoginSession.token_hash).where(
            LoginSession.token_hash == token_hash(cookie),
            LoginSession.user_id == user.id, LoginSession.expires_at > utc_now()))
        if not valid_session:
            raise HTTPException(403, "Сеанс изменился. Создайте новый запрос.")
    challenge = browser_challenge(session,request,request_id,lock=True)
    if challenge.status == "wrong_user":
        raise HTTPException(403, WRONG_ACCOUNT_MESSAGE)
    if challenge.status != "confirmed" or challenge.telegram_id is None:
        raise HTTPException(409,"Сначала подтвердите запрос в Telegram")
    identity = session.get(TelegramIdentity,challenge.telegram_id)
    mode = challenge.mode
    if username is not None and (mode != "login" or identity is not None):
        raise HTTPException(409, "Логин существующего аккаунта меняется только в настройках профиля.")
    if mode == "password":
        if not identity or identity.user_id != user.id:
            raise HTTPException(403, WRONG_ACCOUNT_MESSAGE)
        if password is None:
            raise HTTPException(400, "Введите новый пароль")
        user.password_hash = hash_password(password)
        # Отзываем все старые сеансы, выдаём новый текущему браузеру.
        # Запрос и смена пароля записываются атомарно вместе с новой сессией.
        session.delete(challenge)
        session.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
        start_session(request,response,session,user)
        clear_browser_cookie(response)
        return {"user":user_output(user),"linked":True,"has_password":True}
    if password is not None:
        raise HTTPException(400,"Для смены пароля создайте отдельный запрос")
    try:
        if mode=="link":
            user = require_user(request,session)
            if identity or account_telegram(session,user):
                raise HTTPException(409,"Этот Telegram или аккаунт WishTrack уже связан. Автоматическое объединение недоступно.")
            session.add(TelegramIdentity(telegram_id=challenge.telegram_id,user_id=user.id))
        elif identity:
            user = session.get(User,identity.user_id)
            if not user:
                raise HTTPException(409,"Связанный аккаунт недоступен")
        else:
            if legacy_ids(session):
                raise HTTPException(409,"Регистрация временно недоступна")
            user = new_telegram_user(session,challenge,username)
            session.add(TelegramIdentity(telegram_id=challenge.telegram_id,user_id=user.id))
        # Списание одноразового запроса и запись новой сессии происходят в одной транзакции.
        session.delete(challenge)
        if mode=="login":
            start_session(request,response,session,user)
        else:
            session.commit()
    except IntegrityError:
        session.rollback()
        if username is not None and username_taken(session, username.lower()):
            raise HTTPException(409, "Этот логин уже занят. Выберите другой.") from None
        raise HTTPException(409,"Аккаунт уже связан или логин занят. Попробуйте новый запрос.") from None
    clear_browser_cookie(response)
    return {"user":user_output(user),"linked":True}


def telegram_sender(sender):
    """Проверяем числовой ID и ограничиваем длину данных из Bot API."""
    if not isinstance(sender,dict) or sender.get("is_bot") or type(sender.get("id")) is not int:
        return None
    telegram_id = sender["id"]
    if not 0 < telegram_id < 2**53:
        return None
    name = " ".join(str(sender.get(key) or "").strip() for key in ("first_name","last_name")).strip()
    handle = str(sender.get("username") or "")
    return telegram_id,(name or "Пользователь Telegram")[:80],handle if HANDLE_RE.fullmatch(handle) else None


def check_password_sender(session, challenge, telegram_id):
    if challenge.mode != "password":
        return
    identity = session.get(TelegramIdentity, telegram_id)
    if not identity or identity.user_id != challenge.link_user_id:
        # Не сохраняем данные чужого аккаунта и не позволяем продолжить этот запрос.
        challenge.status = "wrong_user"
        session.commit()
        raise WrongTelegramAccount(WRONG_ACCOUNT_MESSAGE)


def bind_telegram_sender(session,request_id,sender):
    """Вызывается только локальным воркером после сообщения из личного чата."""
    parsed = telegram_sender(sender)
    challenge = active_challenge(session,request_id,lock=True)
    if not parsed or not challenge or challenge.status!="pending":
        return None
    telegram_id,name,handle = parsed
    check_password_sender(session,challenge,telegram_id)
    if challenge.telegram_id is not None and challenge.telegram_id != telegram_id:
        return None
    challenge.telegram_id=telegram_id
    challenge.telegram_name=name
    challenge.telegram_handle=handle
    code=challenge.verification_code
    mode=challenge.mode
    session.commit()
    return {"code":code,"mode":mode}


def confirm_telegram_sender(session,request_id,sender,approved):
    """Кнопка в Telegram должна быть нажата именно аккаунтом, открывшим запрос."""
    parsed = telegram_sender(sender)
    challenge = active_challenge(session,request_id,lock=True)
    if not parsed or not challenge or challenge.status != "pending":
        return False
    check_password_sender(session,challenge,parsed[0])
    if challenge.telegram_id != parsed[0]:
        return False
    challenge.status = "confirmed" if approved else "cancelled"
    session.commit()
    return True
