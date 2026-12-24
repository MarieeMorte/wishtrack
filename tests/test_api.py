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
