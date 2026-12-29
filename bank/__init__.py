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


def get_issue_snapshot(*, actor, template_id):
    from .services import get_issue_snapshot as snapshot

    return snapshot(actor=actor, template_id=template_id)


def get_issue_preview(*, actor, template_id):
    from .services import get_issue_preview as preview

    return preview(actor=actor, template_id=template_id)


def require_issue_version(*, actor_id, snapshot, expected_version):
    from .edit_state import require_issue_version as require_version

    return require_version(actor_id=actor_id, snapshot=snapshot, expected_version=expected_version)


def normalize_numeric_key(value):
    from .validators import normalize_numeric_key as normalize

    return normalize(value)


# Preserve the existing wildcard exports for write operations.
__all__ = ["create_task", "update_task", "delete_task"]
