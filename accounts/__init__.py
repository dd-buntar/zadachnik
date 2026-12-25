"""Публичный интерфейс приложения accounts."""


def require_access(user, action, student=None):
    """Проверить роль и связь пользователя с учеником для указанного действия."""
    from .access import require_access as check_access

    return check_access(user, action, student=student)


__all__ = ["require_access"]
