from contextlib import asynccontextmanager
from uuid import uuid4
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import Base, make_engine
from .models import Offer, Product, ProductImage, utc_now
from .images import decode_image
from .schemas import (
    OfferInput, OfferOutput, ProductInput, ProductCreateInput, ProductOutput,
    marketplace_for, offer_output, product_output,
)

STATIC = Path(__file__).parent / "static"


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


def create_app(database_url=None):
    @asynccontextmanager
    async def lifespan(app):
        engine = make_engine(database_url)
        app.state.engine = engine
        try:
            Base.metadata.create_all(engine)
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="WishTrack API", version="1.1.0", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health(session: Session = Depends(get_session)):
        try:
            session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            raise HTTPException(503, "База данных недоступна")
        return {"status": "ok", "database": "ok"}

    @app.get("/api/products", response_model=list[ProductOutput])
    def products(sort: str = "price_asc", session: Session = Depends(get_session)):
        if sort not in ("price_asc", "price_desc", "newest"):
            raise HTTPException(400, "Неизвестный тип сортировки")
        result = [product_output(p) for p in session.scalars(
            select(Product).order_by(Product.id.desc())
        )]
        if sort == "newest":
            return result
        priced = [p for p in result if p.min_price is not None]
        unpriced = [p for p in result if p.min_price is None]
        priced.sort(key=lambda p: p.min_price, reverse=sort == "price_desc")
        return priced + unpriced

    @app.post("/api/products", response_model=ProductOutput, status_code=201)
    def create_product(data: ProductCreateInput, session: Session = Depends(get_session)):
        product = Product(name=data.name, description=data.description)
        product.offers = [new_offer(offer) for offer in data.offers]
        if data.image_data is not None:
            set_product_image(product, data.image_data)
        session.add(product)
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
        if "image_data" in data.model_fields_set:
            set_product_image(product, data.image_data)
        session.commit()
        session.refresh(product)
        return product_output(product)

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
        url = str(data.url)
        offer = Offer(product_id=product_id, url=url, marketplace=marketplace_for(url), price=data.price)
        session.add(offer)
        session.commit()
        session.refresh(offer)
        return offer_output(offer)

    @app.put("/api/offers/{offer_id}", response_model=OfferOutput)
    def update_offer(offer_id: int, data: OfferInput, session: Session = Depends(get_session)):
        offer = find_or_404(session, Offer, offer_id)
        url = str(data.url)
        if offer.price != data.price or offer.url != url:
            offer.updated_at = utc_now()
        offer.price = data.price
        offer.url = url
        offer.marketplace = marketplace_for(url)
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
