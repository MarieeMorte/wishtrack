"""Локальное обслуживание желаний без владельца."""
from argparse import ArgumentParser
from getpass import getpass

from pydantic import ValidationError
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .database import Base, make_engine
from .history import seed_known_prices
from .migrations import migrate_schema
from .models import User, Product, ProductOwner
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


def discard_legacy(session, confirmed_ids):
    """Удаляет только подтверждённые записи, у которых по-прежнему нет владельца."""
    ids = list(confirmed_ids)
    if not ids:
        return 0
    result = session.execute(delete(Product).where(
        Product.id.in_(ids),
        ~select(ProductOwner.product_id).where(ProductOwner.product_id == Product.id).exists()
    ))
    if result.rowcount != len(ids):
        session.rollback()
        raise RuntimeError("Список желаний изменился. Удаление отменено.")
    session.commit()
    return result.rowcount


def main():
    parser = ArgumentParser(description="Локальное обслуживание желаний без владельца.")
    parser.add_argument("--discard-legacy", action="store_true",
                        help="Удалить желания без владельца после явного подтверждения.")
    args = parser.parse_args()
    engine = make_engine()
    try:
        Base.metadata.create_all(engine)
        migrate_schema(engine)
        if not args.discard_legacy:
            seed_known_prices(engine)
        with Session(engine) as session:
            ids = legacy_ids(session)
            count = len(ids)
            if not count:
                print("Нет желаний без владельца. Зарегистрируйтесь на сайте.")
                return
            if args.discard_legacy:
                print(f"База: {engine.url.database}")
                print(f"Найдено желаний без владельца: {count}.")
                print("Будут безвозвратно удалены только эти желания, их предложения, фото и история.")
                print("Аккаунты и принадлежащие им желания останутся без изменений.")
                if input("Для подтверждения введи DELETE: ").strip() != "DELETE":
                    print("Удаление отменено.")
                    return
                removed = discard_legacy(session, ids)
                print(f"Готово. Удалено желаний: {removed}. Можно зарегистрироваться на сайте.")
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
