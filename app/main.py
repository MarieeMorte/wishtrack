from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import Base, make_engine
from .history import price_point, seed_known_prices
from .images import decode_image
from .models import Offer, PricePoint, Product, ProductImage, ProductPreferences, utc_now
from .schemas import (
    ArchiveInput, OfferInput, OfferOutput, PricePointOutput, Priority, ProductInput,
    ProductCreateInput, ProductOutput, SummaryOutput, aware, marketplace_for, offer_output,
    product_output,
)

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


def new_offer(data: OfferInput):
    url = str(data.url)
    return Offer(url=url, marketplace=marketplace_for(url), price=data.price)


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


def all_products(session):
    return [product_output(p) for p in session.scalars(
        select(Product).order_by(Product.id.desc())
    )]


def create_app(database_url=None):
    @asynccontextmanager
    async def lifespan(app):
        engine = make_engine(database_url)
        app.state.engine = engine
        try:
            Base.metadata.create_all(engine)
            seed_known_prices(engine)
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="WishTrack API", version="1.2.0", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    @app.get("/wish/{product_id}", include_in_schema=False)
    def index(product_id: int | None = None):
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health(session: Session = Depends(get_session)):
        try:
            session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            raise HTTPException(503, "База данных недоступна")
        return {"status": "ok", "database": "ok"}

    @app.get("/api/summary", response_model=SummaryOutput)
    def summary(session: Session = Depends(get_session)):
        all_items = all_products(session)
        active = [p for p in all_items if p.archived_at is None]
        priced = [p for p in active if p.min_price is not None]
        offers = [o for p in active for o in p.offers]
        return SummaryOutput(
            active_count=len(active), archived_count=len(all_items) - len(active),
            priced_count=len(priced), offer_count=len(offers),
            stale_count=sum(o.is_stale for o in offers),
            total_price=sum((p.min_price for p in priced), Decimal("0.00")),
        )

    @app.get("/api/products", response_model=list[ProductOutput])
    def products(
        sort: str = "price_asc",
        status: Literal["active", "archived", "all"] = "active",
        q: str = Query(default="", max_length=150),
        priority: Priority | None = None,
        marketplace: Literal["Ozon", "Wildberries", "Яндекс Маркет", "Другой магазин"] | None = None,
        min_price: Decimal | None = Query(default=None, ge=0, max_digits=12, decimal_places=2),
        max_price: Decimal | None = Query(default=None, ge=0, max_digits=12, decimal_places=2),
        stale_only: bool = False,
        session: Session = Depends(get_session),
    ):
        if sort not in ("price_asc", "price_desc", "newest", "priority", "archived_newest"):
            raise HTTPException(400, "Неизвестный тип сортировки")
        if min_price is not None and max_price is not None and min_price > max_price:
            raise HTTPException(400, "Минимальная цена не может быть выше максимальной")
        query = q.strip().casefold()
        result = []
        for p in all_products(session):
            if status == "active" and p.archived_at is not None:
                continue
            if status == "archived" and p.archived_at is None:
                continue
            if query and query not in (p.name + " " + p.description).casefold():
                continue
            if priority and p.priority != priority:
                continue
            if marketplace and not any(o.marketplace == marketplace for o in p.offers):
                continue
            if stale_only and not any(o.is_stale for o in p.offers):
                continue
            if min_price is not None and (p.min_price is None or p.min_price < min_price):
                continue
            if max_price is not None and (p.min_price is None or p.min_price > max_price):
                continue
            result.append(p)
        if sort == "newest":
            return result
        if sort == "archived_newest":
            return sorted(result, key=lambda p: p.archived_at or p.created_at, reverse=True)
        if sort == "priority":
            return sorted(result, key=lambda p: (
                PRIORITY_ORDER[p.priority], p.min_price is None, p.min_price or Decimal(0)
            ))
        priced = [p for p in result if p.min_price is not None]
        unpriced = [p for p in result if p.min_price is None]
        priced.sort(key=lambda p: p.min_price, reverse=sort == "price_desc")
        return priced + unpriced

    @app.post("/api/products", response_model=ProductOutput, status_code=201)
    def create_product(data: ProductCreateInput, session: Session = Depends(get_session)):
        product = Product(name=data.name, description=data.description,
                          preferences=ProductPreferences(priority=data.priority))
        product.offers = [new_offer(offer) for offer in data.offers]
        if data.image_data is not None:
            set_product_image(product, data.image_data)
        session.add(product)
        session.flush()
        session.add_all(price_point(offer, "created") for offer in product.offers)
        session.commit()
        session.refresh(product)
        return product_output(product)

    @app.get("/api/products/{product_id}", response_model=ProductOutput)
    def get_product(product_id: int, session: Session = Depends(get_session)):
        return product_output(find_or_404(session, Product, product_id))

    @app.put("/api/products/{product_id}", response_model=ProductOutput)
    def update_product(product_id: int, data: ProductInput, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        product.name = data.name
        product.description = data.description
        if data.priority is not None:
            preferences_for(product).priority = data.priority
        if "image_data" in data.model_fields_set:
            set_product_image(product, data.image_data)
        session.commit()
        session.refresh(product)
        return product_output(product)

    @app.post("/api/products/{product_id}/archive", response_model=ProductOutput)
    def archive_product(product_id: int, data: ArchiveInput, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        preferences = preferences_for(product)
        if preferences.archived_at is None:
            preferences.archived_at = utc_now()
            preferences.completed_price = data.completed_price
        session.commit()
        session.refresh(product)
        return product_output(product)

    @app.post("/api/products/{product_id}/restore", response_model=ProductOutput)
    def restore_product(product_id: int, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        preferences = preferences_for(product)
        preferences.archived_at = None
        preferences.completed_price = None
        session.commit()
        session.refresh(product)
        return product_output(product)

    @app.get("/api/products/{product_id}/history", response_model=list[PricePointOutput])
    def history(product_id: int, session: Session = Depends(get_session)):
        product = find_or_404(session, Product, product_id)
        active_ids = {offer.id for offer in product.offers}
        records = session.scalars(select(PricePoint).where(
            PricePoint.product_id == product_id
        ).order_by(PricePoint.recorded_at, PricePoint.id))
        return [
            PricePointOutput(id=p.id, offer_id=p.offer_id, marketplace=p.marketplace, url=p.url,
                             price=p.price, recorded_at=aware(p.recorded_at), kind=p.kind,
                             current_offer=p.offer_id in active_ids)
            for p in records
        ]

    @app.get("/api/products/{product_id}/image", responses={200: {"content": {"image/webp": {}}}}, response_class=Response)
    def get_product_image(product_id: int, session: Session = Depends(get_session)):
        image = find_or_404(session, ProductImage, product_id)
        return Response(image.data, media_type="image/webp", headers={
            "Cache-Control": "private, no-cache",
            "X-Content-Type-Options": "nosniff",
        })

    @app.delete("/api/products/{product_id}", status_code=204)
    def delete_product(product_id: int, session: Session = Depends(get_session)):
        session.delete(find_or_404(session, Product, product_id))
        session.commit()
        return Response(status_code=204)

    @app.post("/api/products/{product_id}/offers", response_model=OfferOutput, status_code=201)
    def create_offer(product_id: int, data: OfferInput, session: Session = Depends(get_session)):
        find_or_404(session, Product, product_id)
        offer = new_offer(data)
        offer.product_id = product_id
        session.add(offer)
        session.flush()
        session.add(price_point(offer, "created"))
        session.commit()
        session.refresh(offer)
        return offer_output(offer)

    @app.put("/api/offers/{offer_id}", response_model=OfferOutput)
    def update_offer(offer_id: int, data: OfferInput, session: Session = Depends(get_session)):
        offer = find_or_404(session, Offer, offer_id)
        url = str(data.url)
        price_changed = offer.price != data.price
        url_changed = offer.url != url
        if price_changed or url_changed:
            offer.updated_at = utc_now()
        offer.price = data.price
        offer.url = url
        offer.marketplace = marketplace_for(url)
        if price_changed or url_changed:
            session.add(price_point(offer, "relinked" if url_changed else "changed"))
        session.commit()
        session.refresh(offer)
        return offer_output(offer)

    @app.post("/api/offers/{offer_id}/confirm", response_model=OfferOutput)
    def confirm_offer(offer_id: int, session: Session = Depends(get_session)):
        offer = find_or_404(session, Offer, offer_id)
        offer.updated_at = utc_now()
        session.commit()
        session.refresh(offer)
        return offer_output(offer)

    @app.delete("/api/offers/{offer_id}", status_code=204)
    def delete_offer(offer_id: int, session: Session = Depends(get_session)):
        session.delete(find_or_404(session, Offer, offer_id))
        session.commit()
        return Response(status_code=204)

    return app


app = create_app()
