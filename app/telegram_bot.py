"""Локальный Telegram-воркер WishTrack. Запуск: python -m app.telegram_bot."""
import os
import time

import httpx
from sqlalchemy.orm import Session

from .database import Base, make_engine
from .telegram_auth import bot_username, bind_telegram_sender, confirm_telegram_sender, WrongTelegramAccount


class BotAPIError(Exception):
    def __init__(self,status,reason=""):
        self.status=status
        self.reason=reason
        super().__init__(f"Telegram Bot API: {status}")


class BotAPI:
    def __init__(self,client,token):
        self.client=client
        self.url=f"https://api.telegram.org/bot{token}/"

    def call(self,method,**payload):
        response=self.client.post(self.url+method,json=payload)
        try:
            body=response.json()
        except ValueError:
            raise BotAPIError(response.status_code) from None
        if not response.is_success or not body.get("ok"):
            # Не выводим URL/текст исключения httpx: они могут содержать токен бота.
            raise BotAPIError(body.get("error_code",response.status_code))
        return body.get("result")

    def send(self,chat_id,text,keyboard=None):
        data={"chat_id":chat_id,"text":text}
        if keyboard:
            data["reply_markup"]={"inline_keyboard":keyboard}
        self.call("sendMessage",**data)

    def answer(self,query_id,text):
        self.call("answerCallbackQuery",callback_query_id=query_id,text=text)


def private_sender(message,sender):
    chat=message.get("chat") or {}
    return chat.get("type")=="private" and chat.get("id")==sender.get("id") and not sender.get("is_bot")


def handle_update(engine,api,update):
    """Обрабатываем только сообщения Telegram из приватных чатов и кнопки бота."""
    message=update.get("message")
    if message:
        sender=message.get("from") or {}
        if not private_sender(message,sender):
            return
        chat_id=sender["id"]
        text=message.get("text") or ""
        parts=text.split(maxsplit=1)
        if not parts or parts[0].split("@")[0]!="/start" or len(parts)!=2 or not parts[1].startswith("wt_"):
            api.send(chat_id,"Для входа, привязки аккаунта или смены пароля начни действие на сайте WishTrack.")
            return
        request_id=parts[1][3:]
        try:
            with Session(engine) as session:
                result=bind_telegram_sender(session,request_id,sender)
        except WrongTelegramAccount as exc:
            api.send(chat_id,str(exc))
            return
        if not result:
            api.send(chat_id,"Запрос недействителен, уже использован или истёк. Создай новый запрос в WishTrack.")
            return
        action={"link":"Привязать Telegram к аккаунту WishTrack", "password":"Установить или изменить пароль WishTrack", "login":"Войти в WishTrack"}[result["mode"]]
        api.send(chat_id,
                 f"{action}\n\nКод проверки: {result['code']}\nСравни его с кодом на странице WishTrack. "
                 "Подтверждай запрос только если ты сама его создала. Не отправляй код и ссылку другим людям.",
                 [[{"text":"Подтвердить","callback_data":"wt_ok:"+request_id},
                   {"text":"Отмена","callback_data":"wt_no:"+request_id}]])
        return
    query=update.get("callback_query")
    if not query:
        return
    sender=query.get("from") or {}
    message=query.get("message") or {}
    data=query.get("data") or ""
    if not private_sender(message,sender) or not data.startswith(("wt_ok:","wt_no:")):
        api.answer(query["id"],"Недопустимый запрос")
        return
    approved=data.startswith("wt_ok:")
    try:
        with Session(engine) as session:
            ok=confirm_telegram_sender(session,data.split(":",1)[1],sender,approved)
    except WrongTelegramAccount as exc:
        api.answer(query["id"],"Нужен привязанный Telegram-аккаунт")
        api.send(sender["id"],str(exc))
        return
    if not ok:
        api.answer(query["id"],"Запрос истёк или уже обработан")
        return
    api.answer(query["id"],"Подтверждено" if approved else "Отменено")
    # Убираем активные кнопки, если сообщение ещё доступно.
    try:
        api.call("editMessageReplyMarkup",chat_id=sender["id"],message_id=message["message_id"],
                 reply_markup={"inline_keyboard":[]})
    except (BotAPIError,KeyError):
        pass
    api.send(sender["id"],"Готово! Вернись на страницу WishTrack и заверши действие." if approved else "Запрос отменён.")


def main():
    username=bot_username()
    token=os.getenv("TELEGRAM_BOT_TOKEN","").strip()
    if not username:
        print("Заполни TELEGRAM_BOT_TOKEN и TELEGRAM_BOT_USERNAME в .env.")
        raise SystemExit(1)
    proxy=os.getenv("TELEGRAM_PROXY","").strip() or None
    engine=make_engine()
    try:
        Base.metadata.create_all(engine)
        with httpx.Client(timeout=httpx.Timeout(45,connect=15),proxy=proxy) as client:
            api=BotAPI(client,token)
            try:
                me=api.call("getMe")
                if not me or me.get("username","").lower()!=username.lower():
                    print("Токен и имя бота не соответствуют друг другу. Проверь .env.")
                    raise SystemExit(1)
                webhook=api.call("getWebhookInfo")
                if webhook and webhook.get("url"):
                    print("У бота настроен webhook. Используй отдельного бота WishTrack без webhook.")
                    raise SystemExit(1)
            except BotAPIError as exc:
                print(f"Telegram отклонил запрос (код {exc.status}). Проверь токен и настройки бота.")
                raise SystemExit(1) from None
            except httpx.HTTPError:
                print("Нет подключения к Telegram Bot API. Проверь VPN или TELEGRAM_PROXY в .env.")
                raise SystemExit(1) from None
            print(f"Бот @{username} подключён. Для остановки нажми Ctrl+C.")
            offset=None
            while True:
                try:
                    options={"timeout":25,"allowed_updates":["message","callback_query"]}
                    if offset is not None:
                        options["offset"]=offset
                    for update in api.call("getUpdates",**options):
                        try:
                            handle_update(engine,api,update)
                        except BotAPIError as exc:
                            print(f"Не удалось отправить ответ Telegram (код {exc.status}).")
                        offset=update["update_id"]+1
                except BotAPIError as exc:
                    if exc.status in (401,409):
                        print(f"Telegram отклонил опрос (код {exc.status}). Проверь токен; должен работать один экземпляр бота.")
                        return
                    print(f"Временная ошибка Telegram (код {exc.status}). Повтор через 5 секунд.")
                    time.sleep(5)
                except httpx.HTTPError:
                    print("Telegram временно недоступен. Повтор через 5 секунд.")
                    time.sleep(5)
    except KeyboardInterrupt:
        print("\nБот остановлен.")
    finally:
        engine.dispose()


if __name__=="__main__":
    main()
