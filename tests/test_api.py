from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_app
from app.models import Offer
from app.bootstrap import claim_legacy
from app.schemas import RegisterInput

HEADERS = {"X-WishTrack-Request":"1"}
ACCOUNT = {"username":"dasha","display_name":"Дарья","password":"testing-password-123"}

def register(client, data=ACCOUNT):
    response = client.post("/api/auth/register",json=data)
    assert response.status_code == 201, response.text
    return response

def migrate_and_login(client):
    with Session(client.app.state.engine) as session:
        claim_legacy(session,RegisterInput(**ACCOUNT))
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==200


@pytest.fixture
def client(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'test.sqlite3'}")
    with TestClient(app,headers=HEADERS) as test_client:
        register(test_client)
        yield test_client


def product(client, name):
    response = client.post("/api/products", json={"name": name, "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


def offer(client, product_id, url, price):
    response = client.post(f"/api/products/{product_id}/offers", json={"url": url, "price": str(price)})
    assert response.status_code == 201
    return response.json()


def test_health_and_frontend(client):
    assert client.get("/api/health").json() == {"status": "ok", "database": "ok"}
    assert "WishTrack" in client.get("/").text


def test_product_crud(client):
    item_id = product(client, "Наушники")
    assert client.get(f"/api/products/{item_id}").json()["name"] == "Наушники"
    assert client.put(f"/api/products/{item_id}", json={"name": "Книга"}).json()["name"] == "Книга"
    assert client.delete(f"/api/products/{item_id}").status_code == 204
    assert client.get(f"/api/products/{item_id}").status_code == 404


def test_marketplace_and_sort(client):
    a = product(client, "Книга")
    b = product(client, "Часы")
    c = product(client, "Без цены")
    assert offer(client,a,"https://www.ozon.ru/item/1",900)["marketplace"] == "Ozon"
    assert offer(client,a,"https://market.yandex.ru/item/2",700)["marketplace"] == "Яндекс Маркет"
    assert offer(client,b,"https://www.wildberries.ru/item/3",1500)["marketplace"] == "Wildberries"
    result = client.get("/api/products?sort=price_asc").json()
    assert [p["id"] for p in result] == [a,b,c]
    assert float(result[0]["min_price"]) == 700
    assert [p["id"] for p in client.get("/api/products?sort=price_desc").json()] == [b,a,c]


def test_stale_price_update_and_confirmation(client):
    item = product(client, "Книга")
    old = offer(client, item, "https://ozon.ru/item", 500)
    offer_id = old["id"]
    with Session(client.app.state.engine) as session:
        record = session.get(Offer, offer_id)
        record.updated_at = datetime.now(timezone.utc) - timedelta(days=31)
        session.commit()
    assert client.get(f"/api/products/{item}").json()["offers"][0]["is_stale"]
    same = client.put(f"/api/offers/{offer_id}", json={"url":"https://ozon.ru/item","price":"500"}).json()
    assert same["is_stale"]
    new = client.post(f"/api/offers/{offer_id}/confirm").json()
    assert not new["is_stale"]
    assert client.put(f"/api/offers/{offer_id}",json={"url":"https://wildberries.ru/item","price":"450"}).json()["marketplace"] == "Wildberries"
    assert client.delete(f"/api/offers/{offer_id}").status_code == 204
    assert client.get(f"/api/products/{item}").json()["offers"] == []


def test_invalid_input_and_delete_cascade(client):
    assert client.post("/api/products",json={"name":"  "}).status_code == 422
    item = product(client,"Книга")
    assert client.post(f"/api/products/{item}/offers",json={"url":"javascript:alert(1)","price":"100"}).status_code == 422
    assert client.post(f"/api/products/{item}/offers",json={"url":"https://ozon.ru/","price":"-1"}).status_code == 422
    row = offer(client,item,"https://ozon.ru.evil.example/item",100)
    assert row["marketplace"] == "ozon.ru.evil.example"
    client.delete(f"/api/products/{item}")
    assert client.delete(f"/api/offers/{row['id']}").status_code == 404


def make_image_data(color=(130, 10, 70)):
    from base64 import b64encode
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (80, 60), color).save(buffer, "PNG")
    return "data:image/png;base64," + b64encode(buffer.getvalue()).decode("ascii")


def test_create_product_with_multiple_offers_and_image(client):
    response = client.post("/api/products", json={
        "name": "Подарок",
        "description": "С тремя предложениями",
        "image_data": make_image_data(),
        "offers": [
            {"url": "https://www.ozon.ru/item/1", "price": "1200.00"},
            {"url": "https://www.wildberries.ru/item/2", "price": "950"},
            {"url": "https://market.yandex.ru/item/3", "price": "1000"},
        ],
    })
    assert response.status_code == 201
    item = response.json()
    assert len(item["offers"]) == 3
    assert {o["marketplace"] for o in item["offers"]} == {"Ozon", "Wildberries", "Яндекс Маркет"}
    assert float(item["min_price"]) == 950
    photo = client.get(item["image_url"])
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/webp"
    assert photo.content.startswith(b"RIFF")
    saved = client.get(f"/api/products/{item['id']}").json()
    assert saved["image_url"] == item["image_url"]


def test_product_image_update_preserve_remove_and_cascade(client):
    item_id = product(client, "Фото")
    path = f"/api/products/{item_id}"
    assert client.get(path + "/image").status_code == 404
    first = client.put(path, json={"name":"Фото", "image_data":make_image_data()}).json()
    first_url = first["image_url"]
    assert client.get(first_url).status_code == 200
    kept = client.put(path, json={"name":"Новое название"}).json()
    assert kept["image_url"] == first_url
    second = client.put(path, json={"name":"Фото", "image_data":make_image_data((20,90,100))}).json()
    assert second["image_url"] != first_url
    assert client.get(second["image_url"]).content != b""
    removed = client.put(path, json={"name":"Фото", "image_data":None}).json()
    assert removed["image_url"] is None
    assert client.get(path + "/image").status_code == 404
    assert client.put(path, json={"name":"Фото", "image_data":make_image_data()}).status_code == 200
    assert client.delete(path).status_code == 204
    assert client.get(path + "/image").status_code == 404


def test_product_create_is_atomic_on_invalid_offer_or_image(client):
    assert client.post("/api/products", json={
        "name":"Некорректный товар",
        "offers":[{"url":"https://ozon.ru","price":"500"}, {"url":"https://wildberries.ru","price":"0"}],
    }).status_code == 422
    assert client.post("/api/products", json={
        "name":"Неверная картинка",
        "image_data":"data:image/png;base64,YWJjZA==",
        "offers":[{"url":"https://ozon.ru","price":"500"}],
    }).status_code == 422
    assert client.get("/api/products").json() == []


def test_existing_database_gains_image_table_without_losing_products(tmp_path):
    from sqlalchemy import create_engine, inspect
    from app.database import Base
    from app.models import Product, Offer

    url = f"sqlite:///{tmp_path / 'old.sqlite3'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine, tables=[Product.__table__, Offer.__table__])
    with engine.begin() as conn:
        conn.execute(Product.__table__.insert().values(name="Старый товар", description="", id=37))
        conn.execute(Offer.__table__.insert().values(product_id=37, marketplace="Ozon",
                                                     url="https://ozon.ru/item", price=750))
    assert "product_images" not in inspect(engine).get_table_names()
    engine.dispose()
    with TestClient(create_app(url),headers=HEADERS) as new_client:
        assert new_client.get("/api/products/37").status_code==404
        assert new_client.post("/api/auth/register",json=ACCOUNT).status_code==409
        migrate_and_login(new_client)
        record = new_client.get("/api/products/37").json()
        assert record["name"] == "Старый товар"
        assert record["image_url"] is None
        assert float(record["min_price"]) == 750
        assert "product_images" in inspect(new_client.app.state.engine).get_table_names()


def test_priorities_filter_search_and_total(client):
    one = client.post("/api/products", json={
        "name":"Книга", "description":"Твёрдый переплёт", "priority":"high",
        "offers":[{"url":"https://ozon.ru/item/1","price":"850"},
                  {"url":"https://wildberries.ru/item/1","price":"750"}],
    }).json()
    two = client.post("/api/products", json={
        "name":"Чашка", "priority":"low",
        "offers":[{"url":"https://market.yandex.ru/item/1","price":"1200"}],
    }).json()
    no_price = client.post("/api/products", json={"name":"Наушники"}).json()
    assert one["priority"] == "high" and no_price["priority"] == "normal"
    assert client.get("/api/products?sort=priority").json()[0]["id"] == one["id"]
    result = client.get("/api/products",params={"q":"ПЕРЕПЛЁТ","priority":"high","marketplace":"Wildberries","min_price":"700","max_price":"800"}).json()
    assert [p["id"] for p in result] == [one["id"]]
    assert [p["id"] for p in client.get("/api/products",params={"min_price":1000}).json()] == [two["id"]]
    assert client.get("/api/products?min_price=1000&max_price=500").status_code == 400
    assert client.put(f"/api/products/{two['id']}",json={"name":"Чашка","priority":"high"}).json()["priority"] == "high"
    assert client.post("/api/products",json={"name":"Test","priority":"unknown"}).status_code == 422
    with Session(client.app.state.engine) as session:
        record=session.get(Offer,one["offers"][0]["id"])
        record.updated_at=datetime.now(timezone.utc)-timedelta(days=31)
        session.commit()
    assert [p["id"] for p in client.get("/api/products?stale_only=true").json()] == [one["id"]]
    assert [p["id"] for p in client.get("/api/products?freshness=stale").json()] == [one["id"]]
    assert [p["id"] for p in client.get("/api/products?freshness=fresh").json()] == [two["id"], no_price["id"]]
    assert [p["id"] for p in client.get("/api/products?freshness=fresh&min_price=1000").json()] == [two["id"]]
    assert [p["id"] for p in client.get("/api/products?q=ё").json()] == [one["id"]]
    summary=client.get("/api/summary").json()
    assert summary["active_count"]==3 and summary["priced_count"]==2
    assert summary["offer_count"]==3 and summary["stale_count"]==1
    assert float(summary["total_price"])==1950


def test_price_validation_messages_are_russian(client):
    item=client.post("/api/products",json={"name":"Тест цены",
        "offers":[{"url":"https://ozon.ru/item/1","price":"100"}]}).json()
    pid=item["id"];oid=item["offers"][0]["id"]
    for response in (
        client.get("/api/products?min_price=-1"),
        client.get("/api/products?max_price=-1"),
        client.post(f"/api/products/{pid}/archive",json={"completed_price":-1}),
    ):
        assert response.status_code==422
        assert response.json()["detail"][0]["msg"]=="Цена не может быть отрицательной."
    for response in (
        client.post(f"/api/products/{pid}/offers",json={"url":"https://ozon.ru/item/2","price":"-1"}),
        client.put(f"/api/offers/{oid}",json={"url":"https://ozon.ru/item/1","price":"0"}),
        client.post("/api/products",json={"name":"Некорректный","offers":[{"url":"https://ozon.ru/item/3","price":"-1"}]}),
    ):
        assert response.status_code==422
        assert response.json()["detail"][0]["msg"]=="Цена должна быть больше нуля."
    response=client.get("/api/products?min_price=0.123")
    assert response.status_code==422
    assert response.json()["detail"][0]["msg"]=="Укажите не более двух знаков после запятой."
    assert client.get("/api/products?min_price=0").status_code==200
    current=client.get(f"/api/products/{pid}").json()
    assert current["archived_at"] is None and len(current["offers"])==1
    assert float(current["offers"][0]["price"])==100


def test_archive_restore_and_shared_page(client):
    item = client.post("/api/products",json={"name":"Покупка","priority":"high",
        "offers":[{"url":"https://ozon.ru/item","price":"600"}]}).json()
    pid=item["id"]
    archived=client.post(f"/api/products/{pid}/archive",json={"completed_price":"570.25"}).json()
    assert archived["archived_at"] is not None
    assert float(archived["completed_price"])==570.25
    assert client.get("/api/products").json()==[]
    assert [p["id"] for p in client.get("/api/products?status=archived").json()]==[pid]
    summary=client.get("/api/summary").json()
    assert summary["active_count"]==0 and summary["archived_count"]==1 and float(summary["total_price"])==0
    assert client.get(f"/wish/{pid}").status_code==200
    assert client.get(f"/api/products/{pid}").json()["name"]=="Покупка"
    restored=client.post(f"/api/products/{pid}/restore").json()
    assert restored["archived_at"] is None and restored["completed_price"] is None
    assert restored["priority"]=="high" and len(restored["offers"])==1
    assert float(client.get("/api/summary").json()["total_price"])==600
    assert client.post(f"/api/products/{pid}/archive",json={}).status_code==200
    assert client.delete(f"/api/products/{pid}").status_code==204
    assert client.get(f"/api/products/{pid}").status_code==404


def test_price_history_change_confirmation_relink_and_delete(client):
    pid=product(client,"История")
    original=offer(client,pid,"https://ozon.ru/item",500)
    offer_id=original["id"]
    history_url=f"/api/products/{pid}/history"
    assert [p["kind"] for p in client.get(history_url).json()]==["created"]
    assert client.post(f"/api/offers/{offer_id}/confirm").status_code==200
    assert client.put(f"/api/offers/{offer_id}",json={"url":"https://ozon.ru/item","price":"500.00"}).status_code==200
    assert len(client.get(history_url).json())==1
    client.put(f"/api/offers/{offer_id}",json={"url":"https://ozon.ru/item","price":"450"}).raise_for_status()
    client.put(f"/api/offers/{offer_id}",json={"url":"https://wildberries.ru/item","price":"470"}).raise_for_status()
    records=client.get(history_url).json()
    assert [p["kind"] for p in records]==["created","changed","relinked"]
    assert [float(p["price"]) for p in records]==[500,450,470]
    assert records[-1]["marketplace"]=="Wildberries"
    assert client.delete(f"/api/offers/{offer_id}").status_code==204
    records=client.get(history_url).json()
    assert len(records)==3 and all(not p["current_offer"] for p in records)
    assert client.delete(f"/api/products/{pid}").status_code==204
    from app.models import PricePoint
    from sqlalchemy import select
    with Session(client.app.state.engine) as session:
        assert session.scalars(select(PricePoint).where(PricePoint.product_id==pid)).all()==[]


def test_history_baseline_migration_is_idempotent(tmp_path):
    from app.database import Base
    from app.models import Product, Offer, ProductImage
    from sqlalchemy import create_engine, inspect
    url=f"sqlite:///{tmp_path/'baseline.sqlite3'}"
    engine=create_engine(url)
    Base.metadata.create_all(engine,tables=[Product.__table__,Offer.__table__,ProductImage.__table__])
    old_time=datetime.now(timezone.utc)-timedelta(days=12)
    with engine.begin() as conn:
        conn.execute(Product.__table__.insert().values(id=71,name="Существующий",description=""))
        conn.execute(Offer.__table__.insert().values(id=72,product_id=71,marketplace="Ozon",url="https://ozon.ru/item",price=500,updated_at=old_time))
        conn.execute(ProductImage.__table__.insert().values(product_id=71,data=b"test",revision="existing"))
    engine.dispose()
    for index in range(2):
        with TestClient(create_app(url),headers=HEADERS) as new_client:
            if index==0: migrate_and_login(new_client)
            else: assert new_client.post("/api/auth/login",json=ACCOUNT).status_code==200
            item=new_client.get("/api/products/71").json()
            assert item["priority"]=="normal" and item["image_url"] and item["archived_at"] is None
            records=new_client.get("/api/products/71/history").json()
            assert len(records)==1 and records[0]["kind"]=="baseline"
            assert float(records[0]["price"])==500


def test_deleted_offer_history_not_assigned_to_new_offer(client):
    pid = product(client, "История")
    original = offer(client, pid, "https://ozon.ru/item/1", 500)
    assert client.delete(f"/api/offers/{original['id']}").status_code == 204
    replacement = offer(client, pid, "https://ozon.ru/item/2", 400)
    assert replacement["id"] != original["id"]
    history = client.get(f"/api/products/{pid}/history").json()
    assert len(history) == 2
    assert history[0]["current_offer"] is False
    assert history[1]["current_offer"] is True


def visitor(client, username):
    other = TestClient(client.app, headers=HEADERS)
    register(other, {"username":username,"display_name":username,"password":"visitor-password-123"})
    return other


def test_auth_session_and_csrf(client):
    from app.models import User, LoginSession
    from sqlalchemy import select
    with Session(client.app.state.engine) as session:
        user=session.scalar(select(User))
        assert user.password_hash.startswith("scrypt$")
        token=session.scalar(select(LoginSession))
        assert token.token_hash != client.cookies.get("wishtrack_session")
    assert client.post("/api/products",json={"name":"Test"},headers={"X-WishTrack-Request":"wrong"}).status_code==403
    assert client.post("/api/products",json={"name":"Test"},headers={"Sec-Fetch-Site":"cross-site"}).status_code==403
    old_cookie=client.cookies.get("wishtrack_session")
    assert client.post("/api/auth/logout").status_code==204
    assert client.get("/api/auth/me").json()["user"] is None
    assert client.get("/api/products").status_code==401
    assert client.get("/api/auth/me",cookies={"wishtrack_session":old_cookie}).json()["user"] is None
    assert client.post("/api/auth/login",json={"username":"dasha","password":"wrong"}).status_code==401
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==200
    assert client.post("/api/auth/register",json=ACCOUNT).status_code==409


def test_owner_visitor_isolation_and_offer_permissions(client):
    item=client.post("/api/products",json={"name":"Мой товар","image_data":make_image_data()}).json()
    pid=item["id"]
    guest=TestClient(client.app,headers=HEADERS)
    other=visitor(client,"visitor")
    assert guest.get("/api/products").status_code==401
    assert other.get("/api/products").json()==[]
    assert guest.get("/api/products?username=dasha").json()[0]["id"]==pid
    assert client.get("/api/auth/me").json()["user"]["require_login_for_offers"] is True
    assert not guest.get(f"/api/products/{pid}").json()["can_edit_offers"]
    assert guest.post(f"/api/products/{pid}/offers",json={"url":"https://ozon.ru/item","price":500}).status_code==403
    assert other.get(f"/api/products/{pid}").json()["can_edit_offers"]
    assert client.put("/api/settings",json={"require_login_for_offers":False}).status_code==200
    assert guest.get(f"/api/products/{pid}").json()["can_edit_offers"]
    assert other.put(f"/api/products/{pid}",json={"name":"Взлом"}).status_code==403
    assert other.delete(f"/api/products/{pid}").status_code==403
    assert other.post(f"/api/products/{pid}/archive",json={}).status_code==403
    assert guest.post("/api/products",json={"name":"Аноним"}).status_code==401
    assert guest.get(f"/api/products/{pid}/image").status_code==200
    row=offer(guest,pid,"https://ozon.ru/item",500)
    oid=row["id"]
    assert guest.put(f"/api/offers/{oid}",json={"url":"https://ozon.ru/item","price":"450"}).status_code==200
    assert client.put("/api/settings",json={"require_login_for_offers":True}).status_code==200
    assert not guest.get(f"/api/products/{pid}").json()["can_edit_offers"]
    assert guest.post(f"/api/products/{pid}/offers",json={"url":"https://ozon.ru/","price":100}).status_code==403
    assert guest.put(f"/api/offers/{oid}",json={"url":"https://ozon.ru/item","price":"400"}).status_code==403
    assert guest.post(f"/api/offers/{oid}/confirm").status_code==403
    assert guest.delete(f"/api/offers/{oid}").status_code==403
    assert other.delete(f"/api/offers/{oid}").status_code==204
    logs=client.get("/api/activity").json()
    assert any(a["actor"]=="Гость" and a["action"]=="offer_updated" for a in logs)
    assert any(a["actor"]=="@visitor" and a["action"]=="offer_deleted" for a in logs)
    assert not other.get("/api/activity").json()
    assert guest.get("/api/activity").status_code==401
    assert client.post(f"/api/products/{pid}/archive",json={}).status_code==200
    for endpoint in [f"/api/products/{pid}",f"/api/products/{pid}/image",f"/api/products/{pid}/history"]:
        assert guest.get(endpoint).status_code==404
        assert other.get(endpoint).status_code==404
    assert guest.get("/api/products?username=dasha&status=all").json()==[]
    assert guest.get("/api/summary?username=dasha").json()["archived_count"]==0


def test_gift_reservations_hidden_and_exclusive(client):
    pid=product(client,"Подарок")
    first=visitor(client,"first")
    second=visitor(client,"second")
    guest=TestClient(client.app,headers=HEADERS)
    endpoint=f"/api/products/{pid}"
    assert client.post(endpoint+"/reserve").status_code==403
    assert guest.post(endpoint+"/reserve").status_code==401
    assert first.get(endpoint).json()["reservation_status"]=="free"
    assert first.post(endpoint+"/reserve").status_code==200
    assert first.get(endpoint).json()["reservation_status"]=="mine"
    assert first.get("/api/reservations").json()[0]["product_id"]==pid
    assert client.get("/api/reservations").json()==[]
    assert second.get("/api/reservations").json()==[]
    assert second.get(endpoint).json()["reservation_status"]=="reserved"
    assert second.post(endpoint+"/reserve").status_code==409
    assert second.delete(endpoint+"/reserve").status_code==404
    assert client.get(endpoint).json()["reservation_status"] is None
    assert guest.get(endpoint).json()["reservation_status"] is None
    assert client.delete(endpoint+"/reserve").status_code==403
    assert "reserve" not in str(client.get("/api/activity").json())
    assert "reservation" not in str(client.get("/api/export").json())
    assert first.delete(endpoint+"/reserve").status_code==204
    assert second.post(endpoint+"/reserve").status_code==200
    assert client.post(endpoint+"/archive",json={}).status_code==200
    assert client.post(endpoint+"/restore").status_code==200
    assert second.get(endpoint).json()["reservation_status"]=="free"


def test_export_and_stats_integrity(client):
    item=client.post("/api/products",json={"name":"Фото","priority":"high","image_data":make_image_data(),
        "offers":[{"url":"https://ozon.ru/item","price":700},{"url":"https://wildberries.ru/item","price":800}]}).json()
    pid=item["id"];oid=item["offers"][0]["id"]
    client.put(f"/api/offers/{oid}",json={"url":"https://ozon.ru/item","price":"650"}).raise_for_status()
    client.delete(f"/api/offers/{oid}").raise_for_status()
    client.post(f"/api/products/{pid}/archive",json={"completed_price":600}).raise_for_status()
    product(client,"Новое желание")
    stats=client.get("/api/stats").json()
    assert stats["completed"]==1 and stats["active"]==1 and stats["spent"]=="600.00"
    response=client.get("/api/export")
    assert response.status_code==200
    assert response.headers["content-disposition"]=="attachment; filename=wishtrack-export.json"
    backup=response.json()
    assert len(backup["products"])==2 and backup["version"]==1
    assert "password" not in str(backup) and "owner_id" not in str(backup)
    exported=next(p for p in backup["products"] if p["name"]=="Фото")
    assert exported["priority"]=="high" and exported["archived_at"] is not None
    assert float(exported["completed_price"])==600
    assert exported["image_data"].startswith("data:image/webp;base64,")
    assert len(exported["offers"])==1 and float(exported["offers"][0]["price"])==800
    assert len(exported["history"])==3
    assert len([p for p in exported["history"] if p["offer_id"]==oid])==2
    guest=TestClient(client.app,headers=HEADERS)
    assert guest.get("/api/export").status_code==401
    other=visitor(client,"backupuser")
    assert other.get("/api/export").json()["products"]==[]
    # Импорт удалён на сервере, а не только скрыт в интерфейсе.
    assert "/api/import" not in client.get("/openapi.json").json()["paths"]
    assert other.post("/api/import",json=backup).status_code==404
    assert client.post("/api/import",json=backup).status_code==404
    assert other.get("/api/products?status=all").json()==[]
    assert len(client.get("/api/products?status=all").json())==2


def test_discard_legacy_preserves_owned_data(client):
    from app.auth import legacy_ids
    from app.bootstrap import discard_legacy
    from app.history import price_point
    from app.models import Product, ProductOwner, ProductImage, ProductPreferences, PricePoint, User, LoginSession
    from sqlalchemy import select, func
    kept = client.post("/api/products",json={"name":"Моё желание","image_data":make_image_data(),
        "offers":[{"url":"https://ozon.ru/item/keep","price":"199"}]}).json()
    with Session(client.app.state.engine) as session:
        legacy = Product(name="Тест без владельца",description="",image=ProductImage(data=b"test",revision="legacy"),
                         preferences=ProductPreferences(priority="high"),
                         offers=[Offer(marketplace="Ozon",url="https://ozon.ru/test",price=500)])
        session.add(legacy)
        session.flush()
        pid, oid = legacy.id, legacy.offers[0].id
        session.add(price_point(legacy.offers[0],"baseline"))
        session.commit()
        assert legacy_ids(session) == [pid]
        # Даже если в переданных ID оказался защищённый товар, транзакция отменяется целиком.
        with pytest.raises(RuntimeError):
            discard_legacy(session,[pid,kept["id"]])
        assert session.get(Product,pid) is not None
        assert session.get(Product,kept["id"]) is not None
        assert discard_legacy(session,legacy_ids(session))==1
        session.expire_all()
        assert session.get(Product,pid) is None
        assert session.get(Offer,oid) is None
        assert session.get(ProductImage,pid) is None
        assert session.get(ProductPreferences,pid) is None
        assert session.scalar(select(func.count()).select_from(PricePoint).where(PricePoint.product_id==pid))==0
        assert session.get(ProductOwner,kept["id"]) is not None
        assert session.scalar(select(func.count()).select_from(User))==1
        assert session.scalar(select(func.count()).select_from(LoginSession))==1
    assert client.get("/api/auth/me").json()["setup_required"] is False
    assert client.get(f"/api/products/{kept['id']}").json()["name"]=="Моё желание"
    assert client.get(kept["image_url"]).status_code==200


def test_discard_legacy_cli_allows_fresh_registration(tmp_path, monkeypatch, capsys):
    import app.bootstrap as bootstrap
    from app.database import Base, make_engine
    from app.models import Product, Offer
    url=f"sqlite:///{tmp_path/'discard.sqlite3'}"
    engine=make_engine(url)
    Base.metadata.create_all(engine,tables=[Product.__table__,Offer.__table__])
    with Session(engine) as session:
        old=Product(name="Старая тестовая запись",description="")
        # Запишем таблицы без обращения к отношениям, которые ещё не созданы.
        session.execute(Product.__table__.insert().values(name=old.name,description="",id=11))
        session.execute(Offer.__table__.insert().values(product_id=11,marketplace="Ozon",url="https://ozon.ru/test",price=100))
        session.commit()
    engine.dispose()
    monkeypatch.setattr(bootstrap,"make_engine",lambda: make_engine(url))
    monkeypatch.setattr("sys.argv",["bootstrap","--discard-legacy"])
    monkeypatch.setattr("builtins.input",lambda _: "NO")
    bootstrap.main()
    assert "Удаление отменено" in capsys.readouterr().out
    with TestClient(create_app(url),headers=HEADERS) as test_client:
        assert test_client.get("/api/auth/me").json()["setup_required"]
        assert test_client.post("/api/auth/register",json=ACCOUNT).status_code==409
        assert "app.bootstrap" not in test_client.get("/").text
        assert "Желания, которые ближе" not in test_client.get("/").text
        assert "Пространство твоих желаний" in test_client.get("/").text
    monkeypatch.setattr("builtins.input",lambda _: "DELETE")
    bootstrap.main()
    assert "Удалено желаний: 1" in capsys.readouterr().out
    with TestClient(create_app(url),headers=HEADERS) as test_client:
        assert not test_client.get("/api/auth/me").json()["setup_required"]
        register(test_client)
        assert test_client.get("/api/products").json()==[]
        assert product(test_client,"Новое желание")



def test_delete_account_cascades_and_preserves_other_users(client):
    from app.models import User, LoginSession, Product, ProductOwner, ProductImage, ProductPreferences, PricePoint, Reservation, Activity
    from app.auth import legacy_ids
    from sqlalchemy import select

    # Активное и архивное желание, изображение, предложение и история цены.
    active=client.post("/api/products",json={"name":"Удалить","image_data":make_image_data(),
        "offers":[{"url":"https://ozon.ru/item","price":"500"}]}).json()
    pid=active["id"]
    archived=product(client,"Архив")
    assert client.post(f"/api/products/{archived}/archive",json={}).status_code==200
    other=visitor(client,"visitor")
    other_pid=product(other,"Чужое желание")
    assert other.post(f"/api/products/{pid}/reserve").status_code==200
    assert client.post(f"/api/products/{other_pid}/reserve").status_code==200
    retained_offer=offer(client,other_pid,"https://ozon.ru/retained",123)
    second=TestClient(client.app,headers=HEADERS)
    assert second.post("/api/auth/login",json=ACCOUNT).status_code==200

    guest=TestClient(client.app,headers=HEADERS)
    endpoint="/api/auth/account"
    assert guest.request("DELETE",endpoint,json={"username":"dasha"}).status_code==401
    assert other.request("DELETE",endpoint,json={"username":"dasha"}).status_code==400
    assert client.request("DELETE",endpoint,json={"username":"visitor"}).status_code==400
    assert client.request("DELETE",endpoint,json={"username":"dasha"},headers={"Sec-Fetch-Site":"cross-site"}).status_code==403
    assert client.get(f"/api/products/{pid}").status_code==200

    with Session(client.app.state.engine) as session:
        uid=session.scalar(select(User.id).where(User.username=="dasha"))
        assert session.get(ProductImage,pid)
        assert session.scalar(select(PricePoint.id).where(PricePoint.product_id==pid))
        assert session.scalar(select(LoginSession.token_hash).where(LoginSession.user_id==uid).limit(1))

    response=client.request("DELETE",endpoint,json={"username":"dasha"})
    assert response.status_code==204,response.text
    assert client.cookies.get("wishtrack_session") is None
    assert client.get("/api/auth/me").json()["user"] is None
    assert second.get("/api/auth/me").json()["user"] is None
    assert second.get("/api/products").status_code==401
    assert guest.get("/api/profile/dasha").status_code==404
    for item in (pid,archived):
        for suffix in ("","/image","/history"):
            assert guest.get(f"/api/products/{item}{suffix}").status_code==404
    assert other.get("/api/products").json()[0]["id"]==other_pid
    assert other.get(f"/api/products/{other_pid}").json()["offers"][0]["id"]==retained_offer["id"]
    assert other.get("/api/reservations").json()==[]
    assert any(a["actor"]=="Удалённый пользователь" and a["action"]=="offer_created"
               for a in other.get("/api/activity").json())
    with Session(client.app.state.engine) as session:
        assert session.get(User,uid) is None
        for item in (pid,archived):
            for model in (Product,ProductOwner,ProductPreferences,ProductImage,Reservation):
                assert session.get(model,item) is None
            assert session.scalar(select(PricePoint.id).where(PricePoint.product_id==item)) is None
            assert session.scalar(select(Offer.id).where(Offer.product_id==item)) is None
        assert session.get(Reservation,other_pid) is None
        assert session.scalar(select(Activity.id).where(Activity.owner_id==uid)) is None
        assert session.scalar(select(LoginSession.token_hash).where(LoginSession.user_id==uid)) is None
        assert not legacy_ids(session)
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==401
    register(client)
    assert client.get("/api/products").json()==[]
    assert client.get("/api/auth/me").json()["user"]["require_login_for_offers"] is True


def test_visibility_enforced_on_all_public_data_and_actions(client):
    item=client.post("/api/products",json={"name":"Закрываемое желание","image_data":make_image_data(),
        "offers":[{"url":"https://ozon.ru/item","price":500}]}).json()
    pid=item["id"];oid=item["offers"][0]["id"]
    guest=TestClient(client.app,headers=HEADERS)
    other=visitor(client,"reader")
    assert client.get("/api/auth/me").json()["user"]["visibility"]=="public"
    assert guest.get("/api/profile/dasha").status_code==200
    assert other.post(f"/api/products/{pid}/reserve").status_code==200
    assert other.post(f"/api/products/{pid}/comments",json={"body":"Совет"}).status_code==201
    paths=["/api/profile/dasha","/api/products?username=dasha","/api/summary?username=dasha",
           f"/api/products/{pid}",f"/api/products/{pid}/image",f"/api/products/{pid}/history",
           f"/api/products/{pid}/comments"]
    assert client.put("/api/settings",json={"require_login_for_offers":False,"visibility":"authenticated"}).status_code==200
    for path in paths:
        assert guest.get(path).status_code==401,path
        assert other.get(path).status_code==200,path
    assert guest.put(f"/api/offers/{oid}",json={"url":"https://ozon.ru/item","price":10}).status_code==401
    assert client.put("/api/settings",json={"require_login_for_offers":False,"visibility":"private"}).json()["visibility"]=="private"
    for path in paths:
        assert guest.get(path).status_code==404,path
        assert other.get(path).status_code==404,path
        assert client.get(path).status_code==200,path
    assert not client.get(f"/api/products/{pid}").json()["can_share"]
    hidden=other.get("/api/reservations").json()
    assert len(hidden)==1 and hidden[0]["available"] is False
    assert hidden[0]["name"] is None and hidden[0]["owner_username"] is None
    assert other.post(f"/api/products/{pid}/offers",json={"url":"https://ozon.ru/item","price":10}).status_code==404
    assert other.put(f"/api/offers/{oid}",json={"url":"https://ozon.ru/item","price":10}).status_code==404
    assert guest.post(f"/api/offers/{oid}/confirm").status_code==404
    assert other.delete(f"/api/offers/{oid}").status_code==404
    assert other.post(f"/api/products/{pid}/comments",json={"body":"Нет доступа"}).status_code==404
    assert other.post(f"/api/products/{pid}/reserve").status_code==404
    assert client.put("/api/settings",json={"require_login_for_offers":True}).json()["visibility"]=="private"
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"public"}).status_code==200
    for path in paths:assert guest.get(path).status_code==200,path
    assert other.get("/api/reservations").json()[0]["product_id"]==pid


def test_comments_permissions_archive_and_delete(client):
    pid=product(client,"Желание");another_pid=product(client,"Другое желание")
    guest=TestClient(client.app,headers=HEADERS)
    author=visitor(client,"writer")
    stranger=visitor(client,"stranger")
    path=f"/api/products/{pid}/comments"
    assert guest.get(path).json()==[]
    assert guest.post(path,json={"body":"Гость"}).status_code==401
    assert author.post(path,json={"body":"  "}).status_code==422
    assert author.post(path,json={"body":"a"*1001}).status_code==422
    result=author.post(path,json={"body":"  <script>текст</script>  "})
    assert result.status_code==201,result.text
    comment=result.json();cid=comment["id"];endpoint=f"{path}/{cid}"
    assert comment["body"]=="<script>текст</script>" and comment["can_edit"] and comment["can_delete"]
    assert guest.get(path).json()[0]["can_delete"] is False
    assert client.get(path).json()[0]["can_delete"] and not client.get(path).json()[0]["can_edit"]
    assert guest.get(f"/api/products/{pid}").json()["comment_count"]==1
    assert not guest.get(f"/api/products/{pid}").json()["can_comment"]
    assert stranger.delete(endpoint).status_code==403
    assert stranger.put(endpoint,json={"body":"Замена"}).status_code==403
    assert client.put(endpoint,json={"body":"Замена"}).status_code==403
    assert author.put(f"/api/products/{another_pid}/comments/{cid}",json={"body":"Не тот товар"}).status_code==404
    edited=author.put(endpoint,json={"body":"Исправленный текст"})
    assert edited.json()["edited_at"] is not None
    own_reply=client.post(path,json={"body":"Спасибо!"})
    assert own_reply.status_code==201
    assert client.delete(endpoint).status_code==204
    assert len(guest.get(path).json())==1
    assert client.post(f"/api/products/{pid}/archive",json={}).status_code==200
    assert author.get(path).status_code==404
    assert client.post(path,json={"body":"Нет новых"}).status_code==403
    assert not client.get(f"/api/products/{pid}").json()["can_comment"]
    assert client.get(path).json()[0]["body"]=="Спасибо!"
    assert client.delete(f"/api/products/{pid}").status_code==204
    from app.models import ProductComment
    from sqlalchemy import select
    with Session(client.app.state.engine) as session:
        assert not session.scalars(select(ProductComment).where(ProductComment.product_id==pid)).all()
    # Удаление автора удаляет его комментарии в чужих вишлистах.
    assert author.post(f"/api/products/{another_pid}/comments",json={"body":"В гостях"}).status_code==201
    assert author.request("DELETE","/api/auth/account",json={"username":"writer"}).status_code==204
    assert client.get(f"/api/products/{another_pid}/comments").json()==[]


def test_manual_order_ownership_and_export(client):
    ids=[product(client,name) for name in ("Альфа","Бета","Гамма")]
    guest=TestClient(client.app,headers=HEADERS)
    other=visitor(client,"order_reader")
    other_id=product(other,"Чужое")
    order=[ids[2],ids[0],ids[1]]
    endpoint="/api/products/order"
    assert guest.put(endpoint,json={"product_ids":order}).status_code==401
    assert other.put(endpoint,json={"product_ids":order}).status_code==409
    assert client.put(endpoint,json={"product_ids":[ids[0],ids[0],ids[1]]}).status_code==409
    assert client.put(endpoint,json={"product_ids":[ids[0],ids[1],other_id]}).status_code==409
    assert client.put(endpoint,json={"product_ids":order}).status_code==204
    def list_ids(c,query=""):
        return [p["id"] for p in c.get("/api/products?sort=manual"+query).json()]
    assert list_ids(client)==order
    assert list_ids(guest,"&username=dasha")==order
    assert list_ids(client,"&q=Бета")==[ids[1]]
    assert list_ids(other)==[other_id]
    later=product(client,"Дельта")
    assert list_ids(client)==order+[later]
    assert client.post(f"/api/products/{ids[0]}/archive",json={}).status_code==200
    assert list_ids(client)==[ids[2],ids[1],later]
    assert client.post(f"/api/products/{ids[0]}/restore").status_code==200
    # Восстановленный товар первый; относительный порядок остальных сохранён.
    assert list_ids(client)==[ids[0],ids[2],ids[1],later]
    assert client.put(endpoint,json={"product_ids":[later,ids[0],ids[1],ids[2]]}).status_code==204
    backup=client.get("/api/export").json()
    assert [p["name"] for p in backup["products"]]==["Дельта","Альфа","Бета","Гамма"]
    assert other.post("/api/import",json=backup).status_code==404
    assert [p["name"] for p in other.get("/api/products?sort=manual").json()]==["Чужое"]


def test_profile_rename_keeps_data_sessions_and_comments(client):
    pid=product(client,"Желание")
    other=visitor(client,"taken")
    other_pid=product(other,"Другой товар")
    assert client.post(f"/api/products/{other_pid}/comments",json={"body":"Совет"}).status_code==201
    second=TestClient(client.app,headers=HEADERS)
    assert second.post("/api/auth/login",json=ACCOUNT).status_code==200
    guest=TestClient(client.app,headers=HEADERS)
    endpoint="/api/auth/profile"
    assert guest.put(endpoint,json={"username":"hacker","display_name":"Гость"}).status_code==401
    assert client.put(endpoint,json={"username":"taken","display_name":"Не менять"}).status_code==409
    assert client.put(endpoint,json={"username":"a b","display_name":"Имя"}).status_code==422
    assert client.put(endpoint,json={"username":"New_Name","display_name":"  Новое имя  "}).json()["username"]=="new_name"
    assert client.get("/api/auth/me").json()["user"]["display_name"]=="Новое имя"
    assert second.get("/api/auth/me").json()["user"]["username"]=="new_name"
    assert guest.get("/api/profile/dasha").status_code==404
    assert guest.get("/api/profile/new_name").status_code==200
    assert guest.get(f"/api/products/{pid}").json()["owner_username"]=="new_name"
    assert other.get(f"/api/products/{other_pid}/comments").json()[0]["author_username"]=="new_name"
    assert any(a["actor"]=="@new_name" for a in other.get("/api/activity").json())
    assert client.post("/api/auth/logout").status_code==204
    assert client.post("/api/auth/login",json=ACCOUNT).status_code==401
    assert client.post("/api/auth/login",json={**ACCOUNT,"username":"new_name"}).status_code==200
    assert client.get("/api/products").json()[0]["id"]==pid


def test_existing_database_without_new_tables_starts_without_data_loss(tmp_path):
    from app.database import make_engine, Base
    database=f"sqlite:///{tmp_path/'upgrade.sqlite3'}"
    with TestClient(create_app(database),headers=HEADERS) as old:
        register(old)
        pid=product(old,"Старое желание")
        offer(old,pid,"https://ozon.ru/old",123)
    engine=make_engine(database)
    for name in ("user_profile_details","wishlist_subscriptions","product_copies","product_comments","product_order","user_list_settings"):
        Base.metadata.tables[name].drop(engine)
    engine.dispose()
    with TestClient(create_app(database),headers=HEADERS) as updated:
        assert updated.post("/api/auth/login",json=ACCOUNT).status_code==200
        assert updated.get("/api/auth/me").json()["user"]["visibility"]=="public"
        assert updated.get(f"/api/products/{pid}").json()["offers"][0]["price"]=="123.00"
        assert updated.put("/api/settings",json={"require_login_for_offers":True,"visibility":"private"}).status_code==200
        assert updated.post(f"/api/products/{pid}/comments",json={"body":"Новый комментарий"}).status_code==201


def test_copy_access_deduplication_and_independent_data(client):
    from app.models import ProductCopy
    from sqlalchemy import select
    source=client.post("/api/products",json={
        "name":"Чужие наушники","description":"Описание источника","priority":"high","image_data":make_image_data(),
        "offers":[{"url":"https://ozon.ru/item","price":"500"},{"url":"https://wildberries.ru/item","price":"700"}]
    }).json()
    sid=source["id"]
    offer_id=source["offers"][0]["id"]
    assert client.put(f"/api/offers/{offer_id}",json={"url":"https://ozon.ru/item","price":"450"}).status_code==200
    with Session(client.app.state.engine) as session:
        session.get(Offer,offer_id).updated_at=datetime.now(timezone.utc)-timedelta(days=40)
        session.commit()
    assert client.post(f"/api/products/{sid}/comments",json={"body":"Комментарий источника"}).status_code==201
    guest=TestClient(client.app,headers=HEADERS)
    other=visitor(client,"copyreader")
    reserver=visitor(client,"reserver")
    assert reserver.post(f"/api/products/{sid}/reserve").status_code==200
    path=f"/api/products/{sid}/copy"
    assert guest.post(path).status_code==401
    assert client.post(path).status_code==409
    assert client.get(f"/api/products/{sid}").json()["can_copy"] is False
    assert guest.get(f"/api/products/{sid}").json()["copied_product_id"] is None
    assert other.get(f"/api/products/{sid}").json()["can_copy"] is True
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"private"}).status_code==200
    assert other.post(path).status_code==404
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"authenticated"}).status_code==200

    src=other.get(f"/api/products/{sid}").json()
    assert src["reservation_status"]=="reserved" and src["offers"][0]["is_stale"]
    made=other.post(path)
    assert made.status_code==201,made.text
    clone=made.json();cid=clone["id"]
    assert cid!=sid and clone["owner_username"]=="copyreader" and clone["can_manage"]
    assert clone["name"]==src["name"] and clone["description"]==src["description"]
    assert clone["priority"]=="normal" and clone["archived_at"] is None and clone["manual_position"] is None
    assert clone["comment_count"]==0 and clone["reservation_status"] is None
    assert clone["image_url"]!=src["image_url"]
    assert other.get(clone["image_url"]).content==other.get(src["image_url"]).content
    assert clone["offers"][0]["id"]!=src["offers"][0]["id"]
    assert clone["offers"][0]["price"]==src["offers"][0]["price"]
    assert clone["offers"][0]["updated_at"]==src["offers"][0]["updated_at"]
    assert clone["offers"][0]["is_stale"] is True
    assert [(o["url"],o["price"]) for o in clone["offers"]]==[(o["url"],o["price"]) for o in src["offers"]]
    history=other.get(f"/api/products/{cid}/history").json()
    assert len(history)==2 and all(point["kind"]=="baseline" for point in history)
    assert other.get(f"/api/products/{cid}/comments").json()==[]
    assert any(a["action"]=="product_copied" for a in other.get("/api/activity").json())
    assert not any(a["action"]=="product_copied" for a in client.get("/api/activity").json())
    assert other.get(f"/api/products/{sid}").json()["copied_product_id"]==cid
    assert reserver.get(f"/api/products/{sid}").json()["copied_product_id"] is None
    assert other.post(path).status_code==200
    assert other.post(path).json()["id"]==cid
    assert len(other.get("/api/products").json())==1

    # Оригинал и копия изменяются независимо, даже после закрытия или удаления оригинала.
    assert other.put(f"/api/products/{cid}",json={"name":"Моя карточка","description":"Своя"}).status_code==200
    assert other.put(f"/api/offers/{clone['offers'][0]['id']}",json={"url":"https://ozon.ru/item","price":"390"}).status_code==200
    assert client.get(f"/api/products/{sid}").json()["name"]==src["name"]
    assert client.get(f"/api/products/{sid}").json()["offers"][0]["price"]==src["offers"][0]["price"]
    assert other.delete(f"/api/products/{cid}").status_code==204
    assert other.get(f"/api/products/{sid}").json()["copied_product_id"] is None
    again=other.post(path)
    assert again.status_code==201 and again.json()["id"]!=cid
    new_id=again.json()["id"]
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"private"}).status_code==200
    assert other.post(path).status_code==404
    assert other.get(f"/api/products/{new_id}").status_code==200
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"public"}).status_code==200
    assert client.post(f"/api/products/{sid}/archive",json={}).status_code==200
    assert other.post(path).status_code==404
    assert client.delete(f"/api/products/{sid}").status_code==204
    assert other.get(f"/api/products/{new_id}").status_code==200
    with Session(client.app.state.engine) as session:
        assert not session.scalars(select(ProductCopy)).all()


def test_copy_without_offers_and_source_account_deletion(client):
    sid=product(client,"Простое желание")
    other=visitor(client,"independent")
    copied=other.post(f"/api/products/{sid}/copy")
    assert copied.status_code==201,copied.text
    result=copied.json()
    assert not result["offers"] and result["min_price"] is None and result["image_url"] is None
    assert client.request("DELETE","/api/auth/account",json={"username":"dasha"}).status_code==204
    assert other.get(f"/api/products/{result['id']}").status_code==200
    assert other.get("/api/auth/me").json()["setup_required"] is False
    assert len(other.get("/api/products").json())==1


def test_subscription_creation_privacy_and_removal(client):
    pid=product(client,"Желание")
    follower=visitor(client,"follower")
    third=visitor(client,"third")
    guest=TestClient(client.app,headers=HEADERS)
    path="/api/profile/dasha/subscribe"
    assert guest.get("/api/subscriptions").status_code==401
    assert guest.post(path).status_code==401
    assert client.post(path).status_code==409
    assert follower.get("/api/subscriptions").json()==[]
    assert follower.get("/api/profile/dasha").json()["subscription_id"] is None
    response=follower.post(path)
    assert response.status_code==201,response.text
    sub=response.json();sid=sub["id"]
    assert sub["available"] and sub["username"]=="dasha" and sub["display_name"]=="Дарья"
    assert follower.post(path).status_code==200
    assert follower.post(path).json()["id"]==sid
    assert follower.get("/api/subscriptions").json()==[sub]
    assert follower.get("/api/profile/dasha").json()["subscription_id"]==sid
    assert client.get("/api/profile/dasha").json()["subscription_id"] is None
    assert guest.get("/api/profile/dasha").json()["subscription_id"] is None
    assert third.get("/api/profile/dasha").json()["subscription_id"] is None
    assert client.get("/api/subscriptions").json()==[]
    assert third.get("/api/subscriptions").json()==[]
    assert guest.delete(f"/api/subscriptions/{sid}").status_code==401
    assert third.delete(f"/api/subscriptions/{sid}").status_code==404
    assert client.delete(f"/api/subscriptions/{sid}").status_code==404

    # Подписка не предоставляет дополнительных прав просмотра.
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"private"}).status_code==200
    assert follower.get(f"/api/products/{pid}").status_code==404
    assert follower.get("/api/profile/dasha").status_code==404
    assert follower.post(path).status_code==404
    assert third.post(path).status_code==404
    hidden=follower.get("/api/subscriptions").json()
    assert len(hidden)==1 and hidden[0]["id"]==sid and not hidden[0]["available"]
    assert hidden[0]["username"] is None and hidden[0]["display_name"] is None
    # Новый логин не раскрывается подписчику закрытого списка.
    assert client.put("/api/auth/profile",json={"username":"new_dasha","display_name":"Новое имя"}).status_code==200
    assert follower.get("/api/subscriptions").json()==hidden
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"authenticated"}).status_code==200
    assert guest.get("/api/profile/new_dasha").status_code==401
    visible=follower.get("/api/subscriptions").json()[0]
    assert visible["id"]==sid and visible["available"]
    assert visible["username"]=="new_dasha" and visible["display_name"]=="Новое имя"
    assert follower.get("/api/profile/new_dasha").json()["subscription_id"]==sid
    assert follower.get(f"/api/products/{pid}").status_code==200
    # Можно отписаться даже тогда, когда ссылка уже не открывается.
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"private"}).status_code==200
    assert follower.delete(f"/api/subscriptions/{sid}").status_code==204
    assert follower.delete(f"/api/subscriptions/{sid}").status_code==404
    assert follower.get("/api/subscriptions").json()==[]
    assert client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"public"}).status_code==200
    assert follower.get("/api/profile/new_dasha").json()["subscription_id"] is None
    new=follower.post("/api/profile/new_dasha/subscribe")
    assert new.status_code==201 and new.json()["id"]!=sid


def test_subscription_cascade_account_deletion(client):
    follower=visitor(client,"follower")
    other=visitor(client,"other")
    assert follower.post("/api/profile/dasha/subscribe").status_code==201
    assert client.post("/api/profile/other/subscribe").status_code==201
    assert follower.post("/api/profile/other/subscribe").status_code==201
    assert len(follower.get("/api/subscriptions").json())==2
    assert client.request("DELETE","/api/auth/account",json={"username":"dasha"}).status_code==204
    remaining=follower.get("/api/subscriptions").json()
    assert len(remaining)==1 and remaining[0]["username"]=="other"
    assert follower.request("DELETE","/api/auth/account",json={"username":"follower"}).status_code==204
    from app.models import WishlistSubscription
    from sqlalchemy import select
    with Session(other.app.state.engine) as session:
        assert not session.scalars(select(WishlistSubscription)).all()
    assert other.get("/api/subscriptions").json()==[]


def test_profile_details_avatar_and_birthday_privacy(client):
    from app.models import User, UserProfileDetails
    from sqlalchemy import select
    guest=TestClient(client.app,headers=HEADERS)
    other=visitor(client,"profile_reader")
    endpoint="/api/auth/profile"
    body={"username":"dasha","display_name":"Дарья","bio":"  Люблю книги и котиков.  ",
          "birthday":"2000-02-29","show_birthday":False,"avatar_data":make_image_data()}
    assert guest.put(endpoint,json=body).status_code==401
    assert client.put(endpoint,json={**body,"birthday":"2099-01-01"}).status_code==422
    assert client.put(endpoint,json={**body,"bio":"x"*501}).status_code==422
    assert client.put(endpoint,json={**body,"avatar_data":"not-an-image"}).status_code==422
    assert client.get("/api/auth/me").json()["user"]["bio"]==""
    r=client.put(endpoint,json=body)
    assert r.status_code==200,r.text
    own=r.json()
    assert own["bio"]=="Люблю книги и котиков." and own["birthday"]=="2000-02-29"
    avatar=own["avatar_url"]
    assert avatar.startswith("/api/profile/dasha/avatar?v=")
    for reader in (guest,other):
        public=reader.get("/api/profile/dasha").json()
        assert public["birthday"] is None and public["birthday_public"] is None
        assert public["bio"]==own["bio"] and public["avatar_url"]==avatar
        image=reader.get(avatar)
        assert image.status_code==200 and image.headers["content-type"]=="image/webp"
        assert image.headers["cache-control"]=="no-store" and image.content.startswith(b"RIFF")
    # Legacy clients changing only name/login must not clear additional profile data.
    assert client.put(endpoint,json={"username":"dasha","display_name":"Дарья","show_birthday":True}).status_code==200
    assert guest.get("/api/profile/dasha").json()["birthday_public"]=="02-29"
    assert guest.get("/api/profile/dasha").json()["birthday"] is None
    own=client.put(endpoint,json={"username":"renamed_dasha","display_name":"Даша"}).json()
    assert own["birthday"]=="2000-02-29" and own["bio"]=="Люблю книги и котиков."
    assert own["avatar_url"].startswith("/api/profile/renamed_dasha/avatar?")
    assert guest.get(avatar).status_code==404
    avatar=own["avatar_url"]
    for visibility,guest_code,other_code in [("authenticated",401,200),("private",404,404),("public",200,200)]:
        client.put("/api/settings",json={"require_login_for_offers":True,"visibility":visibility}).raise_for_status()
        assert guest.get(avatar).status_code==guest_code
        assert other.get(avatar).status_code==other_code
        assert client.get(avatar).status_code==200
    r=client.put(endpoint,json={"username":"renamed_dasha","display_name":"Даша","avatar_data":None,"birthday":None,"bio":""})
    assert r.json()["avatar_url"] is None and r.json()["birthday_public"] is None
    assert r.json()["birthday"] is None and not r.json()["show_birthday"]
    assert guest.get(avatar).status_code==404
    with Session(client.app.state.engine) as session:
        uid=session.scalar(select(User.id).where(User.username=="renamed_dasha"))
        assert session.get(UserProfileDetails,uid) is not None
    assert client.request("DELETE","/api/auth/account",json={"username":"renamed_dasha"}).status_code==204
    with Session(client.app.state.engine) as session:
        assert session.get(UserProfileDetails,uid) is None


def test_user_search_visibility_case_and_literal_wildcards(client):
    guest=TestClient(client.app,headers=HEADERS)
    reader=visitor(client,"reader_search")
    friends=[]
    for username,visibility in [("search_alpha","public"),("search_beta","authenticated"),("search_hidden","private")]:
        account=visitor(client,username)
        account.put("/api/auth/profile",json={"username":username,"display_name":"Светлана " + username}).raise_for_status()
        account.put("/api/settings",json={"require_login_for_offers":True,"visibility":visibility}).raise_for_status()
        friends.append(account)
    path="/api/users/search"
    def results(c,q,**params):
        r=c.get(path,params={"q":q,**params})
        assert r.status_code==200,r.text
        return [row["username"] for row in r.json()]
    assert results(guest,"СВЕТЛАНА")==["search_alpha"]
    assert results(reader,"светлана")==["search_alpha","search_beta"]
    assert results(client,"@DASHA")==[]
    assert results(guest," @DASHA ")==["dasha"]
    assert results(reader,"search_",limit=1)==["search_alpha"]
    assert results(reader,"search_",limit=1,offset=1)==["search_beta"]
    assert results(reader,"search%",limit=50)==[]
    assert results(guest,"_a")==["search_alpha"]  # underscore literal
    assert results(guest,"a")==["dasha","reader_search","search_alpha"]
    assert results(guest,"С")==["search_alpha"]
    assert results(reader,"@a")==["dasha","search_alpha","search_beta"]
    assert results(guest,"")==[] and results(guest,"@")==[]
    assert "birthday" not in str(guest.get(path,params={"q":"dasha"}).json())
    friends[0].put("/api/auth/profile",json={"username":"new_search","display_name":"Новый профиль"}).raise_for_status()
    assert results(guest,"search_alpha")==[] and results(guest,"новый")==["new_search"]
    friends[0].put("/api/settings",json={"require_login_for_offers":True,"visibility":"private"}).raise_for_status()
    assert results(guest,"новый")==[] and results(reader,"новый")==[]


def test_secret_reservation_owner_views_identical_and_closed_cancellation(client):
    pid=product(client,"Сюрприз")
    first=visitor(client,"gift_first")
    second=visitor(client,"gift_second")
    guest=TestClient(client.app,headers=HEADERS)
    endpoint=f"/api/products/{pid}"
    paths=[endpoint,"/api/products","/api/summary","/api/stats","/api/activity","/api/export","/api/reservations"]
    before={p:client.get(p).json() for p in paths}
    assert first.post(endpoint+"/reserve").status_code==200
    assert {p:client.get(p).json() for p in paths}==before
    assert second.get(endpoint).json()["reservation_status"]=="reserved"
    assert guest.get(endpoint).json()["reservation_status"] is None
    assert client.delete(f"/api/reservations/{pid}").status_code==404
    assert second.delete(f"/api/reservations/{pid}").status_code==404
    client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"private"}).raise_for_status()
    hidden=first.get("/api/reservations").json()
    assert len(hidden)==1 and hidden[0]["available"] is False
    assert hidden[0]["name"] is None and hidden[0]["owner_username"] is None
    assert first.get(endpoint).status_code==404
    assert second.delete(f"/api/reservations/{pid}").status_code==404
    assert guest.delete(f"/api/reservations/{pid}").status_code==401
    assert first.delete(f"/api/reservations/{pid}").status_code==204
    assert first.get("/api/reservations").json()==[]
    assert first.delete(f"/api/reservations/{pid}").status_code==404
    client.put("/api/settings",json={"require_login_for_offers":True,"visibility":"public"}).raise_for_status()
    assert second.get(endpoint).json()["reservation_status"]=="free"
    assert second.post(endpoint+"/reserve").status_code==200


def test_frontend_cache_and_dom_contract(client):
    """HTML и JS поставляются вместе, CSS версионируется; нет устаревшей разметки."""
    from hashlib import sha256
    from html.parser import HTMLParser
    import json
    import re

    class IdParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.ids = []
            self.elements = {}
        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if "id" in values:
                self.ids.append(values["id"])
                self.elements[values["id"]] = (tag, values)

    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    for path in ("/u/dasha", "/wish/123"):
        page = client.get(path)
        assert page.text == response.text
        assert page.headers["cache-control"] == "no-store"

    parser = IdParser()
    parser.feed(response.text)
    assert len(parser.ids) == len(set(parser.ids))
    tag, attrs = parser.elements["find-users-form"]
    assert tag == "form" and attrs["role"] == "search" and attrs["autocomplete"] == "off"
    tag, attrs = parser.elements["find-users-query"]
    assert tag == "input" and attrs["type"] == "search" and attrs["autocomplete"] == "off"
    assert attrs["maxlength"] == "80"
    assert attrs["role"] == "combobox" and attrs["aria-controls"] == "find-users-options"
    assert parser.elements["find-users-options"][1]["role"] == "listbox"
    assert "nav-button" in parser.elements["my-list-link"][1]["class"].split()
    tag, attrs = parser.elements["find-users-btn"]
    assert tag == "button" and attrs["type"] == "submit" and attrs["aria-label"]
    for filename in ("script.js", "style.css"):
        asset = client.get("/static/" + filename)
        assert asset.status_code == 200
        assert "no-cache" in asset.headers["cache-control"]
        assert "must-revalidate" in asset.headers["cache-control"]
        revision = sha256(asset.content).hexdigest()[:16]
        if filename == "style.css":
            assert f'"/static/{filename}?v={revision}"' in response.text
            font_path = "/static/fonts/OpenSans-ExtraBold.ttf"
            font = client.get(font_path)
            assert font.status_code == 200 and font.content.startswith(b"\x00\x01\x00\x00")
            font_revision = sha256(font.content).hexdigest()[:16]
            assert f'{font_path}?v={font_revision}' in asset.text
            assert client.get("/static/fonts/OpenSans-LICENSE.txt").status_code == 200
        if filename == "script.js":
            assert '<script src="/static/script.js' not in response.text
            assert "<script>\n" + asset.text.replace("</script", "<\\/script") + "\n</script>" in response.text
            assert response.text.index("id=\"products\"") < response.text.index("const REQUIRED_IDS")
            assert f'<meta name="wishtrack-ui" content="{response.headers["x-wishtrack-ui-revision"]}">' in response.text
            required = json.loads(re.search(r"const REQUIRED_IDS\s*=\s*(\[.*?\]);", asset.text).group(1))
            assert set(required) <= set(parser.ids)
            literal_ids = set(re.findall(r'\$\("([^"]+)"\)', asset.text))
            assert literal_ids <= set(required)
    old_url = client.get("/static/index.html", follow_redirects=False)
    assert old_url.status_code == 307 and old_url.headers["location"] == "/"
    assert old_url.headers["cache-control"] == "no-store"
    assert client.get("/api/auth/me").headers["cache-control"] == "no-store"


def test_optional_prices_domains_and_stable_default_sort(client):
    one = client.post("/api/products", json={"name":"Первое", "offers":[
        {"url":"https://www.example.org/item", "price":"500.25"},
        {"url":"https://ozon.ru/collection"}
    ]}).json()
    two = client.post("/api/products", json={"name":"Второе", "offers":[
        {"url":"https://wildberries.ru/item", "price":1000}
    ]}).json()
    three = client.post("/api/products", json={"name":"Подборка", "offers":[
        {"url":"https://example.net/list","price":None}
    ]}).json()
    assert one["min_price"]=="500.25" and one["offers"][1]["price"] is None
    assert three["min_price"] is None and not three["offers"][0]["is_stale"]
    assert client.get(f"/api/products/{three['id']}/history").json()==[]
    ids=lambda path: [p["id"] for p in client.get(path).json()]
    assert ids("/api/products")==[two["id"],one["id"],three["id"]]
    oid=one["offers"][0]["id"]
    client.put(f"/api/offers/{oid}",json={"url":"https://www.example.org/item","price":"10.25"}).raise_for_status()
    assert ids("/api/products")==[two["id"],one["id"],three["id"]]
    assert ids("/api/products?sort=price_asc")==[one["id"],two["id"],three["id"]]
    assert ids("/api/products?sort=price_desc")==[two["id"],one["id"],three["id"]]
    assert ids("/api/products?marketplace=example.org")==[one["id"]]
    assert set(ids("/api/products?marketplace=Другой магазин"))=={one["id"],three["id"]}
    assert client.get("/api/stats").json()["shops"]["example.org"]==1
    assert client.get("/api/summary").json()["priced_count"]==2
    assert float(client.get("/api/summary").json()["total_price"])==1010.25
    client.put(f"/api/offers/{oid}",json={"url":"https://www.example.org/item","price":None}).raise_for_status()
    assert client.get(f"/api/products/{one['id']}").json()["min_price"] is None
    assert [float(p["price"]) for p in client.get(f"/api/products/{one['id']}/history").json()]==[500.25,10.25]
    assert client.get("/api/export").status_code==200


def test_duplicate_links_scoped_to_owner_and_archives(client):
    first=client.post("/api/products",json={"name":"Первое","offers":[{"url":"https://ozon.ru/item#first","price":100}]}).json()
    second=product(client,"Второе")
    duplicate={"url":"https://OZON.ru/item#second","price":None}
    path=f"/api/products/{second}/offers"
    assert client.post(path,json=duplicate).status_code==409
    assert client.post("/api/products",json={"name":"Дубль","offers":[duplicate]}).status_code==409
    assert client.post("/api/products",json={"name":"Дубль в форме","offers":[
        {"url":"https://example.com/a"},{"url":"https://example.com/a#other"}]}).status_code==409
    other_offer=client.post(path,json={"url":"https://example.com/b"}).json()
    assert client.put(f"/api/offers/{other_offer['id']}",json=duplicate).status_code==409
    client.post(f"/api/products/{first['id']}/archive",json={"kind":"deferred"}).raise_for_status()
    assert client.post(path,json=duplicate).status_code==409
    other=visitor(client,"same_link_other")
    assert other.post("/api/products",json={"name":"Мой собственный","offers":[duplicate]}).status_code==201
    assert len(client.get("/api/products?status=all").json())==2
    assert client.get(f"/api/products/{first['id']}").json()["offers"][0]["price"]=="100.00"
    # После удаления самой ссылки она снова доступна в этом вишлисте.
    client.delete(f"/api/products/{first['id']}").raise_for_status()
    assert client.post(path,json=duplicate).status_code==201


def test_deferred_separate_from_completed_and_restore(client):
    item=client.post("/api/products",json={"name":"Нет в наличии","image_data":make_image_data(),
        "offers":[{"url":"https://example.org/item"}]}).json()
    pid=item["id"]
    deferred=client.post(f"/api/products/{pid}/archive",json={"kind":"deferred"}).json()
    assert deferred["archive_kind"]=="deferred" and deferred["completed_price"] is None
    assert client.get("/api/products").json()==[]
    assert client.get("/api/products?status=archived").json()==[]
    assert client.get("/api/products?status=deferred").json()[0]["id"]==pid
    summary=client.get("/api/summary").json()
    assert summary["deferred_count"]==1 and summary["archived_count"]==0
    assert client.get("/api/stats").json()["completed"]==0
    guest=TestClient(client.app,headers=HEADERS)
    assert guest.get(f"/api/products/{pid}").status_code==404
    assert guest.get("/api/products?username=dasha&status=deferred").json()==[]
    assert client.get("/api/export").json()["products"][0]["archive_kind"]=="deferred"
    restored=client.post(f"/api/products/{pid}/restore").json()
    assert restored["archive_kind"] is None and restored["archived_at"] is None
    assert restored["offers"]==item["offers"] and restored["image_url"]==item["image_url"]
    complete=client.post(f"/api/products/{pid}/archive",json={"completed_price":123}).json()
    assert complete["archive_kind"]=="completed"
    assert client.get("/api/stats").json()["completed"]==1


def test_legacy_schema_upgrade_preserves_account_offers_images_history(tmp_path):
    """Моделируем структуру предыдущей версии с реально заполненной БД."""
    from sqlalchemy import inspect
    from app.database import make_engine
    url=f"sqlite:///{tmp_path/'migration.sqlite3'}"
    with TestClient(create_app(url),headers=HEADERS) as old:
        register(old)
        record=old.post("/api/products",json={"name":"Сохранить","description":"Данные",
            "image_data":make_image_data(),"offers":[{"url":"https://example.org/existing","price":"123.45"}]}).json()
        pid=record["id"];oid=record["offers"][0]["id"]
        deleted=offer(old,pid,"https://ozon.ru/old",42)
        old.delete(f"/api/offers/{deleted['id']}").raise_for_status()
        done=old.post("/api/products",json={"name":"Куплено"}).json()
        old.post(f"/api/products/{done['id']}/archive",json={"completed_price":"12.34"}).raise_for_status()
        before_image=old.get(record["image_url"]).content
        before_history=old.get(f"/api/products/{pid}/history").json()
        cookie=old.cookies.get("wishtrack_session")
    # Только тестовая БД: возвращаем старые определения колонок.
    engine=make_engine(url)
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE product_preferences DROP COLUMN archive_kind")
        conn.exec_driver_sql("""CREATE TABLE offers_old_test(id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            marketplace VARCHAR(60) NOT NULL,url VARCHAR(2083) NOT NULL,price NUMERIC(12,2) NOT NULL,
            updated_at DATETIME NOT NULL)""")
        conn.exec_driver_sql("INSERT INTO offers_old_test SELECT * FROM offers")
        conn.exec_driver_sql("DROP TABLE offers")
        conn.exec_driver_sql("ALTER TABLE offers_old_test RENAME TO offers")
        conn.exec_driver_sql("CREATE INDEX ix_offers_product_id ON offers(product_id)")
        conn.exec_driver_sql("UPDATE sqlite_sequence SET seq=? WHERE name='offers'",(deleted["id"],))
    engine.dispose()
    for attempt in range(2):
        with TestClient(create_app(url),headers=HEADERS) as updated:
            # Вход в старый аккаунт и доступ к ранее загруженным файлам.
            updated.post("/api/auth/login",json=ACCOUNT).raise_for_status()
            actual=updated.get(f"/api/products/{pid}").json()
            assert actual["name"]==record["name"] and actual["description"]=="Данные"
            assert actual["offers"][0]["id"]==oid and actual["offers"][0]["price"]=="123.45"
            assert updated.get(actual["image_url"]).content==before_image
            assert updated.get(f"/api/products/{done['id']}").json()["archive_kind"]=="completed"
            history=updated.get(f"/api/products/{pid}/history").json()
            assert history==before_history
            assert next(c for c in inspect(updated.app.state.engine).get_columns("offers") if c["name"]=="price")["nullable"]
            if attempt==1:
                fresh=updated.post(f"/api/products/{pid}/offers",json={"url":"https://example.org/new"}).json()
                assert fresh["id"]>deleted["id"] and fresh["price"] is None


def test_freeze_initial_price_then_restore_saved_order(client):
    expensive = product(client, "Дорогое")
    cheap = product(client, "Дешёвое")
    no_price = product(client, "Без цены")
    a = offer(client, expensive, "https://ozon.ru/item/expensive", "300.15")
    offer(client, cheap, "https://example.org/item/cheap", "100.25")
    freeze = "/api/products/order/freeze"
    first = {"sort":"price_asc", "only_if_unordered":True}
    ids = lambda: [p["id"] for p in client.get("/api/products?sort=manual").json()]
    assert client.post(freeze, json=first).status_code == 204
    assert ids() == [cheap, expensive, no_price]
    assert client.put(f"/api/offers/{a['id']}", json={"url":a["url"], "price":"1.15"}).status_code == 200
    assert ids() == [cheap, expensive, no_price]
    assert client.post(freeze, json=first).status_code == 204
    assert ids() == [cheap, expensive, no_price]
    assert client.put("/api/products/order", json={"product_ids":[no_price, expensive, cheap]}).status_code == 204
    assert client.post(freeze, json=first).status_code == 204
    assert ids() == [no_price, expensive, cheap]
    later = product(client, "Новое")
    assert client.post(freeze, json=first).status_code == 204
    assert ids() == [no_price, expensive, cheap, later]
    guest = TestClient(client.app, headers=HEADERS)
    assert guest.post(freeze, json=first).status_code == 401
    assert [p["id"] for p in guest.get("/api/products?sort=manual&username=dasha").json()] == ids()


def test_freeze_keeps_visible_filtered_order(client):
    a, b, c = [product(client, name) for name in ("Тест А", "Скрытый", "Тест В")]
    offer(client, a, "https://ozon.ru/a", 10)
    offer(client, b, "https://ozon.ru/b", 20)
    offer(client, c, "https://ozon.ru/c", 30)
    path = "/api/products/order/freeze"
    assert client.post(path, json={"sort":"price_asc","visible_ids":[c,a]}).status_code == 204
    ids = lambda query="": [p["id"] for p in client.get("/api/products?sort=manual"+query).json()]
    assert ids() == [c,b,a]
    assert ids("&q=Тест") == [c,a]
    other = visitor(client, "freeze_other")
    unrelated = product(other, "Чужой")
    assert other.post(path, json={"sort":"price_desc","visible_ids":[c,a]}).status_code == 204
    assert [p["id"] for p in other.get("/api/products?sort=manual").json()] == [unrelated]
    assert ids() == [c,b,a]

    

def test_restore_from_both_archives_prepends_and_preserves_manual_order(client):
    a,b,c,d = [product(client, name) for name in ("А","Б","В","Г")]
    offer(client,a,"https://ozon.ru/item/a",300)
    offer(client,b,"https://ozon.ru/item/b",100)
    offer(client,c,"https://ozon.ru/item/c",200)
    order_path="/api/products/order"
    assert client.put(order_path,json={"product_ids":[b,d,a,c]}).status_code==204
    assert client.post(f"/api/products/{d}/archive",json={"kind":"deferred"}).status_code==200
    assert client.post(f"/api/products/{a}/archive",json={"kind":"completed"}).status_code==200
    later=product(client,"Новое, без ранга")
    def ids(sort="manual"):
        return [p["id"] for p in client.get("/api/products",params={"sort":sort}).json()]
    assert ids()==[b,c,later]
    result=client.post(f"/api/products/{d}/restore")
    assert result.status_code==200 and result.json()["manual_position"]==0
    assert ids()==[d,b,c,later]
    result=client.post(f"/api/products/{a}/restore")
    assert result.status_code==200 and result.json()["manual_position"]==0
    assert ids()==[a,d,b,c,later]
    # Повторный запрос на уже активное желание ничего не переставляет.
    assert client.post(f"/api/products/{b}/restore").status_code==200
    assert ids()==[a,d,b,c,later]
    assert client.post(order_path+"/freeze",json={"sort":"price_asc","only_if_unordered":True}).status_code==204
    assert ids()==[a,d,b,c,later]
    assert ids("price_asc")[:3]==[b,c,a]
    assert client.get("/api/products?status=archived").json()==[]
    assert client.get("/api/products?status=deferred").json()==[]


def test_completed_value_uses_best_price_only_if_not_given(client):
    from app.models import ProductPreferences
    estimated, explicit, free, unknown, deferred, legacy = [
        product(client,name) for name in ("Оценка","Точная цена","Бесплатно","Без цен","Отложено","Старое исполненное")]
    offer(client, estimated, "https://ozon.ru/estimated_one", "399.90")
    best=offer(client, estimated, "https://ozon.ru/estimated_two", "284.15")
    client.post(f"/api/products/{estimated}/offers",json={"url":"https://ozon.ru/estimated_unknown"}).raise_for_status()
    offer(client, explicit, "https://ozon.ru/explicit", "800")
    offer(client, free, "https://ozon.ru/free", "250")
    offer(client, deferred, "https://ozon.ru/deferred", "99")
    offer(client, legacy, "https://ozon.ru/legacy", "15.40")
    client.post(f"/api/products/{unknown}/offers",json={"url":"https://ozon.ru/unknown"}).raise_for_status()
    def complete(pid,body):
        response=client.post(f"/api/products/{pid}/archive",json=body)
        assert response.status_code==200,response.text
        return response.json()["completed_price"]
    assert complete(estimated,{"completed_price":None})=="284.15"
    assert complete(explicit,{"completed_price":"700.45"})=="700.45"
    assert complete(free,{"completed_price":0})=="0.00"
    assert complete(unknown,{}) is None
    assert complete(deferred,{"kind":"deferred"}) is None
    assert complete(legacy,{})=="15.40"
    # Запись старой версии: стоимость покупки не была указана.
    with Session(client.app.state.engine) as session:
        estimated_preferences=session.get(ProductPreferences,estimated)
        assert str(estimated_preferences.completed_price)=="284.15"
        session.get(ProductPreferences,legacy).completed_price=None
        session.commit()
    assert client.get(f"/api/products/{legacy}").json()["completed_price"]=="15.40"
    stats=client.get("/api/stats").json()
    assert stats["completed"]==5 and stats["known_purchases"]==4
    assert stats["deferred"]==1 and stats["spent"]=="1000.00"
    exported={p["name"]:p for p in client.get("/api/export").json()["products"]}
    assert exported["Старое исполненное"]["completed_price"]=="15.40"
    assert exported["Отложено"]["completed_price"] is None
    with Session(client.app.state.engine) as session:
        assert session.get(ProductPreferences,legacy).completed_price is None
    assert client.post(f"/api/products/{estimated}/restore").json()["completed_price"] is None
    assert client.get("/api/stats").json()["spent"]=="715.85"
    client.put(f"/api/offers/{best['id']}",json={"url":best["url"],"price":"280.25"}).raise_for_status()
    assert complete(estimated,{})=="280.25"
    assert complete(estimated,{"completed_price":"100"})=="280.25"
    assert client.get("/api/stats").json()["spent"]=="996.10"
