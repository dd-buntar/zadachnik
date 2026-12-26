import os
import uuid
import warnings
from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import ValidationError
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_WIDTH = 4096
MAX_IMAGE_HEIGHT = 4096
MAX_IMAGE_PIXELS = 12_000_000
PNG_IEND_CRC = bytes.fromhex("ae426082")

ALLOWED_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
}


@dataclass(frozen=True, slots=True)
class ImageInfo:
    image_format: str
    media_type: str
    extension: str
    width: int
    height: int
    size: int


def _file_size(file):
    original = file.tell()
    try:
        file.seek(0, os.SEEK_END)
        size = file.tell()
    finally:
        file.seek(original)
    return size


def _check_png_chunks(file, size):
    # verify() не всегда проверяет CRC последнего блока и ожидает наличие IDAT.
    # Идём по границам блоков: строки IDAT/IEND могут встретиться внутри данных.
    has_data = False
    while file.tell() + 12 <= size:
        length = int.from_bytes(file.read(4), "big")
        kind = file.read(4)
        if kind == b"IEND":
            if has_data and length == 0 and file.read(4) == PNG_IEND_CRC and file.tell() == size:
                return
            break
        if file.tell() + length + 4 > size:
            break
        if kind == b"IDAT" and length:
            has_data = True
        file.seek(length + 4, os.SEEK_CUR)
    raise ValidationError("Повреждены данные или завершающий блок PNG.")


def validate_image(file):
    """Validate the actual format, dimensions, frame count and decodability."""
    try:
        size = _file_size(file)
    except (AttributeError, OSError, ValueError):
        raise ValidationError("Не удалось прочитать загруженный файл.") from None

    if size <= 0:
        raise ValidationError("Файл изображения пуст.")
    if size > MAX_IMAGE_BYTES:
        raise ValidationError("Размер изображения не должен превышать 5 МиБ.")

    try:
        file.seek(0)
        if file.read(8) == b"\x89PNG\r\n\x1a\n":
            _check_png_chunks(file, size)
        file.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(file, formats=["JPEG", "PNG"]) as image:
                image_format = image.format
                if image_format not in ALLOWED_FORMATS:
                    raise ValidationError("Допустимы только изображения JPEG и PNG.")
                width, height = image.size
                if width <= 0 or height <= 0:
                    raise ValidationError("Некорректные размеры изображения.")
                if (getattr(image, "is_animated", False)
                        or getattr(image, "n_frames", 1) != 1):
                    raise ValidationError("Анимированные изображения не допускаются.")
                if width > MAX_IMAGE_WIDTH:
                    raise ValidationError(
                        f"Ширина изображения не должна превышать {MAX_IMAGE_WIDTH} px."
                    )
                if height > MAX_IMAGE_HEIGHT:
                    raise ValidationError(
                        f"Высота изображения не должна превышать {MAX_IMAGE_HEIGHT} px."
                    )
                if width * height > MAX_IMAGE_PIXELS:
                    raise ValidationError(
                        "Число пикселей изображения не должно превышать "
                        f"{MAX_IMAGE_PIXELS}."
                    )
                image.verify()

            file.seek(0)
            with Image.open(file, formats=["JPEG", "PNG"]) as image:
                if (getattr(image, "is_animated", False)
                        or getattr(image, "n_frames", 1) != 1):
                    raise ValidationError("Анимированные изображения не допускаются.")
                image.load()
    except ValidationError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        ValueError,
    ):
        raise ValidationError(
            "Файл не является корректным изображением JPEG или PNG."
        ) from None
    finally:
        file.seek(0)

    media_type, extension = ALLOWED_FORMATS[image_format]
    return ImageInfo(
        image_format=image_format,
        media_type=media_type,
        extension=extension,
        width=width,
        height=height,
        size=size,
    )


def build_storage_key(extension, *, moment=None):
    moment = moment or timezone.now()
    if not isinstance(moment, datetime) or extension not in (".jpg", ".png"):
        raise ValueError("Недопустимый ключ изображения.")
    return f"bank/assets/{moment:%Y/%m}/{uuid.uuid4().hex}{extension}"
