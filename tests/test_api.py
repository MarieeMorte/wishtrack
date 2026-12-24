from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_app
from app.models import Offer


@pytest.fixture
def client(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'test.sqlite3'}")
    with TestClient(app) as test_client:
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
    assert row["marketplace"] == "Другой магазин"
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
    with TestClient(create_app(url)) as new_client:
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
    summary=client.get("/api/summary").json()
    assert summary["active_count"]==3 and summary["priced_count"]==2
    assert summary["offer_count"]==3 and summary["stale_count"]==1
    assert float(summary["total_price"])==1950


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
    for _ in range(2):
        with TestClient(create_app(url)) as new_client:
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
