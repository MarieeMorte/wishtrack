"""Проверка и нормализация пользовательских изображений."""
import base64
import binascii
from io import BytesIO

from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError


MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 25_000_000


def decode_image(data: str) -> bytes:
    try:
        header, encoded = data.split(",", 1)
        if header.lower() not in {
            "data:image/jpeg;base64", "data:image/png;base64", "data:image/webp;base64",
        }:
            raise ValueError("format")
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw) > MAX_BYTES:
            raise HTTPException(422, "Размер картинки не должен превышать 5 МБ")
        with Image.open(BytesIO(raw)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("format")
            if source.width * source.height > MAX_PIXELS:
                raise HTTPException(422, "Слишком большое разрешение картинки")
            image = ImageOps.exif_transpose(source)
            image.thumbnail((960, 960))
            image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
            out = BytesIO()
            image.save(out, "WEBP", quality=86, method=4)
            return out.getvalue()
    except (ValueError, binascii.Error, OSError, UnidentifiedImageError, Image.DecompressionBombError):
        raise HTTPException(422, "Загрузите корректное изображение JPG, PNG или WebP") from None
