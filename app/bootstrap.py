"""Однократная локальная установка владельца уже существующих желаний."""
from getpass import getpass

from pydantic import ValidationError
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import Base, make_engine
from .history import seed_known_prices
from .models import User, ProductOwner
from .auth import create_user, legacy_ids
from .schemas import RegisterInput


def claim_legacy(session, data):
    ids = legacy_ids(session)
    if not ids:
        raise RuntimeError("Нет желаний без владельца. Зарегистрируйтесь на сайте.")
    if session.scalar(select(User.id).limit(1)) is not None:
        raise RuntimeError("В базе уже есть аккаунты. Автоматический перенос остановлен.")
    user = create_user(session, data)
    session.add_all(ProductOwner(product_id=pid, user_id=user.id) for pid in ids)
    session.commit()
    return len(ids)


def main():
    engine = make_engine()
    try:
        Base.metadata.create_all(engine)
        seed_known_prices(engine)
        with Session(engine) as session:
            count = len(legacy_ids(session))
            if not count:
                print("Нет желаний без владельца. Зарегистрируйтесь на сайте.")
                return
            print(f"Найдено желаний без владельца: {count}. Создание первого аккаунта.")
            username = input("Логин (латиница, цифры, _): ").strip()
            display = input("Имя: ").strip()
            password = getpass("Пароль (от 10 символов): ")
            if password != getpass("Повторите пароль: "):
                raise RuntimeError("Пароли не совпадают.")
            data = RegisterInput(username=username, display_name=display, password=password)
            count = claim_legacy(session, data)
            print(f"Готово. Перенесено желаний: {count}. Теперь войдите на сайте.")
    except (ValidationError, HTTPException, RuntimeError) as exc:
        # Не выводим ValidationError целиком: он может содержать введённый пароль.
        if isinstance(exc, ValidationError):
            print("Некорректные данные. Проверьте логин, имя и длину пароля.")
        else:
            print(getattr(exc, "detail", str(exc)))
        raise SystemExit(1) from None
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
