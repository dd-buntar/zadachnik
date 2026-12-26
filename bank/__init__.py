"""Публичный интерфейс приложения bank."""


def create_task(**kwargs):
    from .services import create_task as create

    return create(**kwargs)


def update_task(**kwargs):
    from .services import update_task as update

    return update(**kwargs)


def delete_task(**kwargs):
    from .services import delete_task as delete

    return delete(**kwargs)


__all__ = ["create_task", "update_task", "delete_task"]
