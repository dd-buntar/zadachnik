"""Запись и сверка иллюстраций в закрытом локальном хранилище банка."""

import logging
import re
from pathlib import Path

from django.core.files.storage import default_storage
from django.db import DatabaseError, connection, transaction

from .images import build_storage_key, validate_image
from .models import Asset

logger = logging.getLogger(__name__)
_FILE_NAME = re.compile(r"[0-9a-f]{32}\.(?:png|jpg)")


def open_asset(asset):
    """Open the file of an already authorized Asset."""
    return default_storage.open(asset.storage_key, "rb")


def _try_lock(key):
    # Одна транзакционная блокировка на ключ у записи и у обоих путей очистки.
    # Коллизия хеша приводит лишь к пропуску занятого ключа.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext('bank/assets'), hashtext(%s))",
            [key],
        )
        return cursor.fetchone()[0]


def _store_images(images, stored_keys):
    if not connection.in_atomic_block:
        raise RuntimeError("Иллюстрации записываются только в транзакции карточки.")
    validated = {slot: validate_image(images[slot]) for slot in sorted(images)}
    created = {}
    for slot, info in validated.items():
        file = images[slot]
        file.seek(0)
        key = build_storage_key(info.extension)
        if (
            not _try_lock(key)
            or default_storage.exists(key)
            or Asset.objects.filter(storage_key=key).exists()
        ):
            raise OSError("Ключ иллюстрации уже занят.")
        # Учитываем и частичный файл, даже если save() не вернёт имя.
        stored_keys.append(key)
        saved = default_storage.save(key, file)
        if saved != key:
            # Хранилище выбрало другое имя: исходный файл принадлежит не нам.
            stored_keys[-1] = saved
            raise OSError("Хранилище изменило ключ иллюстрации.")
        asset = Asset(storage_key=key, media_type=info.media_type)
        asset._insert()
        created[slot] = asset.pk
    return created


def _unregistered_file(key, *, delete):
    with transaction.atomic():
        if not _try_lock(key) or not default_storage.exists(key):
            return False
        if Asset.objects.filter(storage_key=key).exists():
            return False
        if delete:
            default_storage.delete(key)
        return True


def _remove_failed_uploads(stored_keys):
    for key in reversed(stored_keys):
        try:
            # Исключение могло возникнуть и в обработчике уже состоявшегося commit.
            _unregistered_file(key, delete=True)
        except (DatabaseError, OSError):
            logger.warning("Не удалось проверить или удалить файл; повторите сверку банка.")


def _regular_directory(path):
    return path.is_dir() and not path.is_symlink() and not path.is_junction()


def _bank_keys():
    root = Path(default_storage.path(""))
    bank = root / "bank"
    assets = bank / "assets"
    if not _regular_directory(bank) or not _regular_directory(assets):
        return
    for year in assets.iterdir():
        if not re.fullmatch(r"[0-9]{4}", year.name) or not _regular_directory(year):
            continue
        for month in year.iterdir():
            if not re.fullmatch(r"0[1-9]|1[0-2]", month.name) or not _regular_directory(month):
                continue
            for path in month.iterdir():
                if _FILE_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file():
                    yield path.relative_to(root).as_posix()


def reconcile_files(*, delete=False):
    if not transaction.get_autocommit():
        raise RuntimeError("Запускайте сверку отдельно от транзакции записи.")
    for key in _bank_keys():
        if not Asset.objects.filter(storage_key=key).exists():
            # Повторная проверка уже под блокировкой, непосредственно перед удалением.
            if _unregistered_file(key, delete=delete):
                yield key
