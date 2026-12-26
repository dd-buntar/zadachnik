"""Публичный интерфейс приложения accounts."""


def require_access(user, action, student=None):
    """Проверить роль и связь пользователя с учеником для указанного действия."""
    from .access import require_access as check_access

    return check_access(user, action, student=student)


def require_access_for_update(user, action, student=None):
    """Заблокировать пользователя и проверить актуальный допуск в транзакции."""
    from .access import require_access_for_update as check_access_locked

    return check_access_locked(user, action, student=student)


def __getattr__(name):
    if name in {"AccessAction", "AccessDenied", "AccessReason"}:
        from . import access

        return getattr(access, name)
    raise AttributeError(name)


__all__ = [
    "AccessAction",
    "AccessDenied",
    "AccessReason",
    "require_access",
    "require_access_for_update",
]
