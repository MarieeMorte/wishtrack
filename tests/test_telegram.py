from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.main import create_app
from app.models import TelegramChallenge, TelegramIdentity, User, utc_now
from app.telegram_auth import bind_telegram_sender, confirm_telegram_sender, NO_PASSWORD, BROWSER_COOKIE, WrongTelegramAccount, WRONG_ACCOUNT_MESSAGE
from app.telegram_bot import handle_update, BotAPI

HEADERS={"X-WishTrack-Request":"1"}
ACCOUNT={"username":"dasha","display_name":"Дарья","password":"testing-password-123"}
SENDER={"id":123456789012,"first_name":"Дарья","username":"dasha","is_bot":False}
OTHER={"id":123456789013,"first_name":"Друг","username":"friend","is_bot":False}


@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN","123:FAKE_TEST_TOKEN")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME","wishtrack_test_bot")
    monkeypatch.setenv("COOKIE_SECURE","0")
    app=create_app(f"sqlite:///{tmp_path/'telegram.sqlite3'}")
    with TestClient(app,headers=HEADERS) as test_client:
        yield test_client


def start(client,mode="login"):
    response=client.post("/api/auth/telegram/start",json={"mode":mode})
    assert response.status_code==200,response.text
    data=response.json()
    assert data["bot_url"].endswith("?start=wt_"+data["id"])
    assert len(data["code"])==6 and data["expires_in"]==300
    assert "HttpOnly" in response.headers["set-cookie"]
    assert client.cookies.get(BROWSER_COOKIE)
    return data


def complete_bot(client,data,sender=SENDER):
    with Session(client.app.state.engine) as session:
        result=bind_telegram_sender(session,data["id"],sender)
        assert result["code"]==data["code"]
        assert confirm_telegram_sender(session,data["id"],sender,True)


def finish(client,data):
    return client.post("/api/auth/telegram/finish",json={"id":data["id"]})


def test_optional_configuration(client,monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    assert client.get("/api/auth/me").json()["telegram_enabled"] is False
    assert client.post("/api/auth/telegram/start",json={"mode":"login"}).status_code==503
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==201
    assert client.get("/api/auth/me").json()["has_password"] is True


def test_new_account_single_use_browser_bound_and_stable_id(client):
    data=start(client)
    with TestClient(client.app,headers=HEADERS) as foreign:
        assert foreign.post("/api/auth/telegram/status",json={"id":data["id"]}).status_code==404
        assert foreign.post("/api/auth/telegram/finish",json={"id":data["id"]}).status_code==404
    assert finish(client,data).status_code==409
    with Session(client.app.state.engine) as session:
        assert not confirm_telegram_sender(session,data["id"],SENDER,True)
        assert bind_telegram_sender(session,data["id"],SENDER)
        assert not bind_telegram_sender(session,data["id"],OTHER)
        assert not confirm_telegram_sender(session,data["id"],OTHER,True)
        assert confirm_telegram_sender(session,data["id"],SENDER,True)
        assert not confirm_telegram_sender(session,data["id"],SENDER,True)
    state=client.post("/api/auth/telegram/status",json={"id":data["id"]}).json()
    assert state["status"]=="confirmed" and state["name"]=="Дарья"
    assert client.get("/api/auth/me").json()["user"] is None
    response=finish(client,data)
    assert response.status_code==200,response.text
    username=response.json()["user"]["username"]
    me=client.get("/api/auth/me").json()
    assert me["telegram_linked"] and not me["has_password"]
    assert me["user"]["require_login_for_offers"] is True
    assert finish(client,data).status_code==404
    assert client.post("/api/products",json={"name":"Моя книга"}).status_code==201
    assert client.post("/api/auth/logout").status_code==204
    assert client.post("/api/auth/login",json={"username":username,"password":NO_PASSWORD}).status_code==401
    changed_sender={**SENDER,"username":"changed_username","first_name":"Изменённое имя"}
    next_request=start(client);complete_bot(client,next_request,changed_sender)
    assert finish(client,next_request).json()["user"]["username"]==username
    assert client.get("/api/products").json()[0]["name"]=="Моя книга"
    # Установка первого пароля тоже требует отдельного подтверждения в Telegram.
    assert client.post("/api/auth/password",json={"password":"a-new-password-123"}).status_code==409
    password_request=start(client,"password")
    complete_bot(client,password_request)
    assert client.post("/api/auth/telegram/finish",json={"id":password_request["id"],"password":"a-new-password-123"}).status_code==200
    assert client.post("/api/auth/password",json={"password":"a-second-password"}).status_code==409
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login",json={"username":username,"password":"a-new-password-123"}).status_code==200


def test_link_preserves_account_and_rejects_merging(client):
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==201
    product=client.post("/api/products",json={"name":"Уже существует"}).json()
    assert client.post("/api/auth/telegram/start",json={"mode":"login"}).status_code==409
    data=start(client,"link")
    complete_bot(client,data)
    assert finish(client,data).json()["user"]["username"]==ACCOUNT["username"]
    assert client.get("/api/auth/me").json()["telegram_linked"]
    assert client.get("/api/auth/me").json()["has_password"]
    assert client.post("/api/auth/telegram/start",json={"mode":"link"}).status_code==409
    client.post("/api/auth/logout")
    data=start(client);complete_bot(client,data)
    assert finish(client,data).json()["user"]["username"]==ACCOUNT["username"]
    assert client.get("/api/products").json()[0]["id"]==product["id"]
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==200
    with TestClient(client.app,headers=HEADERS) as other:
        assert other.post("/api/auth/register",json={**ACCOUNT,"username":"other"}).status_code==201
        data=start(other,"link");complete_bot(other,data)
        assert finish(other,data).status_code==409
        assert other.get("/api/auth/me").json()["user"]["username"]=="other"
        assert not other.get("/api/auth/me").json()["telegram_linked"]


def test_does_not_link_existing_username_implicitly(client):
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==201
    item=client.post("/api/products",json={"name":"Не передавать другому аккаунту"}).json()
    client.post("/api/auth/logout")
    data=start(client);complete_bot(client,data)
    state=client.post("/api/auth/telegram/status",json={"id":data["id"]}).json()
    assert state["new_account"] and state["username_conflict"]
    assert state["suggested_username"].startswith("dasha_")
    url="/api/auth/telegram/finish"
    response=client.post(url,json={"id":data["id"],"username":"DASHA"})
    assert response.status_code==409 and "занят" in response.json()["detail"]
    assert client.post("/api/auth/telegram/status",json={"id":data["id"]}).json()["status"]=="confirmed"
    result=client.post(url,json={"id":data["id"],"username":"new_dasha"})
    assert result.status_code==200,result.text
    assert result.json()["user"]["username"]=="new_dasha"
    assert client.get("/api/products").json()==[]
    with Session(client.app.state.engine) as session:
        old=session.scalar(select(User).where(User.username==ACCOUNT["username"]))
        identity=session.get(TelegramIdentity,SENDER["id"])
        assert identity.user_id!=old.id
    client.post("/api/auth/logout")
    data=start(client);complete_bot(client,data)
    state=client.post("/api/auth/telegram/status",json={"id":data["id"]}).json()
    assert not state["new_account"] and state["account_username"]=="new_dasha"
    assert client.post(url,json={"id":data["id"],"username":"someone_else"}).status_code==409
    assert finish(client,data).json()["user"]["username"]=="new_dasha"
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==200
    assert client.get("/api/products").json()[0]["id"]==item["id"]


def test_expired_cancelled_and_session_changes(client):
    old=start(client)
    fresh=start(client)
    assert client.post("/api/auth/telegram/status",json={"id":old["id"]}).status_code==404
    with Session(client.app.state.engine) as session:
        challenge=session.get(TelegramChallenge,fresh["id"])
        challenge.expires_at=utc_now()-timedelta(seconds=1);session.commit()
        assert bind_telegram_sender(session,fresh["id"],SENDER) is None
    assert finish(client,fresh).status_code==404
    data=start(client)
    with Session(client.app.state.engine) as session:
        assert bind_telegram_sender(session,data["id"],SENDER)
        assert confirm_telegram_sender(session,data["id"],SENDER,False)
    assert client.post("/api/auth/telegram/status",json={"id":data["id"]}).json()["status"]=="cancelled"
    assert finish(client,data).status_code==409
    assert client.post("/api/auth/telegram/cancel",json={"id":data["id"]}).status_code==204
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==201
    data=start(client,"link");complete_bot(client,data)
    assert client.post("/api/auth/logout").status_code==204
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==200
    assert finish(client,data).status_code==403


class FakeBot:
    def __init__(self):
        self.sent=[];self.answers=[]
    def send(self,chat_id,text,keyboard=None):
        self.sent.append((chat_id,text,keyboard))
    def answer(self,query_id,text):
        self.answers.append((query_id,text))
    def call(self,*args,**kwargs):
        return True


def test_worker_private_message_and_callback(client):
    bot=FakeBot();data=start(client)
    chat={"id":SENDER["id"],"type":"private"}
    message={"message":{"from":SENDER,"chat":chat,"text":"/start wt_"+data["id"]}}
    # Групповое сообщение не обрабатывается.
    handle_update(client.app.state.engine,bot,{"message":{**message["message"],"chat":{"type":"group","id":-100}}})
    assert not bot.sent
    handle_update(client.app.state.engine,bot,message)
    assert data["code"] in bot.sent[0][1]
    callback=bot.sent[0][2][0][0]["callback_data"]
    assert len(callback)<64
    handle_update(client.app.state.engine,bot,{"callback_query":{"id":"foreign","from":OTHER,
        "message":{"chat":chat,"message_id":1},"data":callback}})
    assert client.post("/api/auth/telegram/status",json={"id":data["id"]}).json()["status"]=="pending"
    handle_update(client.app.state.engine,bot,{"callback_query":{"id":"own","from":SENDER,
        "message":{"chat":chat,"message_id":1},"data":callback}})
    assert finish(client,data).status_code==200
    assert bot.answers[-1]==("own","Подтверждено")



def test_delete_telegram_account_and_register_again(client):
    req=start(client);complete_bot(client,req)
    username=finish(client,req).json()["user"]["username"]
    assert client.get("/api/auth/me").json()["user"]["require_login_for_offers"]
    assert client.post("/api/products",json={"name":"Тестовый товар"}).status_code==201
    # Подтверждённый старый запрос в другом браузере тоже должен быть отозван.
    foreign=TestClient(client.app,headers=HEADERS)
    outstanding=start(foreign);complete_bot(foreign,outstanding)
    assert client.request("DELETE","/api/auth/account",json={"username":username}).status_code==204
    assert client.get("/api/auth/me").json()["user"] is None
    assert finish(foreign,outstanding).status_code==404
    with Session(client.app.state.engine) as session:
        assert session.get(TelegramIdentity,SENDER["id"]) is None
        assert session.get(TelegramChallenge,outstanding["id"]) is None
        assert session.scalar(select(User).where(User.username==username)) is None
    req=start(client);complete_bot(client,req)
    result=finish(client,req)
    assert result.status_code==200,result.text
    assert result.json()["user"]["username"]==username
    assert client.get("/api/auth/me").json()["telegram_linked"]
    assert client.get("/api/products").json()==[]


def test_telegram_account_can_change_profile_without_losing_identity(client):
    req=start(client);complete_bot(client,req)
    assert finish(client,req).status_code==200
    assert client.put("/api/auth/profile",json={"username":"new_alias","display_name":"Новое имя"}).status_code==200
    assert client.get("/api/auth/me").json()["telegram_linked"]
    assert client.post("/api/auth/logout").status_code==204
    req=start(client);complete_bot(client,req)
    result=finish(client,req)
    assert result.status_code==200
    assert result.json()["user"]["username"]=="new_alias"
    assert result.json()["user"]["display_name"]=="Новое имя"



def test_change_password_requires_link_confirmation_same_session_and_revokes_old_sessions(client):
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==201
    assert client.post("/api/auth/telegram/start",json={"mode":"password"}).status_code==409
    req=start(client,"link");complete_bot(client,req);assert finish(client,req).status_code==200
    item=client.post("/api/products",json={"name":"Сохраняем данные"}).json()
    other_session=TestClient(client.app,headers=HEADERS)
    assert other_session.post("/api/auth/login",json=ACCOUNT).status_code==200
    req=start(client,"password")
    payload={"id":req["id"],"password":"my-new-password-456"}
    url="/api/auth/telegram/finish"
    assert client.post(url,json=payload).status_code==409
    with Session(client.app.state.engine) as db:
        with pytest.raises(WrongTelegramAccount):
            bind_telegram_sender(db,req["id"],OTHER)
        assert bind_telegram_sender(db,req["id"],SENDER) is None
    status=client.post("/api/auth/telegram/status",json={"id":req["id"]}).json()
    assert status["status"]=="wrong_user" and status["message"]==WRONG_ACCOUNT_MESSAGE
    assert client.post(url,json=payload).status_code==403
    assert other_session.get("/api/auth/me").json()["user"] is not None
    req=start(client,"password")
    with Session(client.app.state.engine) as db:
        assert bind_telegram_sender(db,req["id"],SENDER)["mode"]=="password"
        with pytest.raises(WrongTelegramAccount):
            confirm_telegram_sender(db,req["id"],OTHER,True)
        assert not confirm_telegram_sender(db,req["id"],SENDER,True)
    assert client.post("/api/auth/telegram/status",json={"id":req["id"]}).json()["status"]=="wrong_user"
    assert client.post(url,json={**payload,"id":req["id"]}).status_code==403
    req=start(client,"password")
    payload["id"]=req["id"]
    complete_bot(client,req)
    with TestClient(client.app,headers=HEADERS) as foreign:
        assert foreign.post(url,json=payload).status_code==404
    assert finish(client,req).status_code==400
    assert client.post(url,json={**payload,"password":"short"}).status_code==422
    old_cookie=client.cookies.get("wishtrack_session")
    response=client.post(url,json=payload)
    assert response.status_code==200,response.text
    assert response.json()["has_password"]
    assert client.cookies.get("wishtrack_session")!=old_cookie
    assert client.get("/api/products").json()[0]["id"]==item["id"]
    assert other_session.get("/api/auth/me").json()["user"] is None
    assert client.post(url,json=payload).status_code==404
    assert client.get("/api/auth/me").json()["telegram_linked"]
    assert client.post("/api/auth/logout").status_code==204
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==401
    assert client.post("/api/auth/login",json={**ACCOUNT,"password":payload["password"]}).status_code==200


def test_password_request_cannot_be_reused_after_session_change_or_cancellation(client):
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==201
    req=start(client,"link");complete_bot(client,req);assert finish(client,req).status_code==200
    req=start(client,"password");complete_bot(client,req)
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==200
    assert client.post("/api/auth/telegram/finish",json={"id":req["id"],"password":"not-applied-123"}).status_code==403
    req=start(client,"password")
    with Session(client.app.state.engine) as db:
        assert bind_telegram_sender(db,req["id"],SENDER)
        assert confirm_telegram_sender(db,req["id"],SENDER,False)
    assert client.post("/api/auth/telegram/finish",json={"id":req["id"],"password":"not-applied-123"}).status_code==409
    assert client.post("/api/auth/telegram/cancel",json={"id":req["id"]}).status_code==204
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==200


def test_password_request_bot_explicit_action(client):
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==201
    req=start(client,"link");complete_bot(client,req);assert finish(client,req).status_code==200
    req=start(client,"password")
    bot=FakeBot();chat={"id":SENDER["id"],"type":"private"}
    handle_update(client.app.state.engine,bot,{"message":{"from":SENDER,"chat":chat,"text":"/start wt_"+req["id"]}})
    assert "изменить пароль" in bot.sent[0][1]
    callback=bot.sent[0][2][0][0]["callback_data"]
    handle_update(client.app.state.engine,bot,{"callback_query":{"id":"password","from":SENDER,
        "message":{"chat":chat,"message_id":1},"data":callback}})
    assert bot.answers[-1]==("password","Подтверждено")
    assert client.post("/api/auth/telegram/finish",json={"id":req["id"],"password":"new-bot-password-123"}).status_code==200


def test_wrong_password_telegram_account_has_visible_bot_and_browser_error(client):
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==201
    req=start(client,"link");complete_bot(client,req);assert finish(client,req).status_code==200
    bot=FakeBot()
    req=start(client,"password")
    # Даже если чужой Telegram имеет тот же username, он не подходит.
    wrong={**OTHER,"username":SENDER["username"]}
    chat={"id":wrong["id"],"type":"private"}
    handle_update(client.app.state.engine,bot,{"message":{"from":wrong,"chat":chat,"text":"/start wt_"+req["id"]}})
    assert bot.sent[-1]==(wrong["id"],WRONG_ACCOUNT_MESSAGE,None)
    state=client.post("/api/auth/telegram/status",json={"id":req["id"]}).json()
    assert state["status"]=="wrong_user" and state["message"]==WRONG_ACCOUNT_MESSAGE
    assert "name" not in state and "handle" not in state
    assert client.post("/api/auth/telegram/finish",json={"id":req["id"],"password":"not-applied-123"}).status_code==403
    req=start(client,"password")
    with Session(client.app.state.engine) as db:
        assert bind_telegram_sender(db,req["id"],SENDER)
    handle_update(client.app.state.engine,bot,{"callback_query":{"id":"foreign","from":wrong,
        "message":{"chat":chat,"message_id":1},"data":"wt_ok:"+req["id"]}})
    assert bot.answers[-1]==("foreign","Нужен привязанный Telegram-аккаунт")
    assert bot.sent[-1]==(wrong["id"],WRONG_ACCOUNT_MESSAGE,None)
    assert client.post("/api/auth/telegram/status",json={"id":req["id"]}).json()["status"]=="wrong_user"
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==200


def test_new_telegram_login_without_username_can_choose_login(client):
    sender={**SENDER,"username":None}
    req=start(client);complete_bot(client,req,sender)
    state=client.post("/api/auth/telegram/status",json={"id":req["id"]}).json()
    assert state["new_account"] and not state["username_conflict"]
    assert state["suggested_username"].startswith("wish_")
    response=client.post("/api/auth/telegram/finish",json={"id":req["id"],"username":"my_wishlist"})
    assert response.status_code==200,response.text
    assert response.json()["user"]["username"]=="my_wishlist"
