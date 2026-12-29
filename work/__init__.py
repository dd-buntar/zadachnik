
"""Публичный интерфейс приложения work."""


_VERSION_NOT_PROVIDED = object()


def preview_issue(*, actor, template_id):
    from .services import preview_issue as preview

    return preview(actor=actor, template_id=template_id)


def issue(
    *, actor, template_id, student_ids, attempt_limit, pages_required, due_on, request_id,
    expected_version=_VERSION_NOT_PROVIDED,
):
    """Issue a template; only trusted legacy callers may omit expected_version."""
    from .services import issue as issue_template

    return issue_template(
        actor=actor, template_id=template_id, student_ids=student_ids,
        attempt_limit=attempt_limit, pages_required=pages_required, due_on=due_on, request_id=request_id,
        expected_version=expected_version,
    )


def list_teacher_assignments(*, actor):
    from .services import list_teacher_assignments as list_assignments

    return list_assignments(actor=actor)


__all__ = ["issue", "list_teacher_assignments", "preview_issue"]
