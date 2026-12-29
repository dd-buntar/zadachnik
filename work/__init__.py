
"""Публичный интерфейс приложения work."""


def issue(*, actor, template_id, student_ids, attempt_limit, pages_required, due_on, request_id):
    from .services import issue as issue_template

    return issue_template(
        actor=actor, template_id=template_id, student_ids=student_ids,
        attempt_limit=attempt_limit, pages_required=pages_required, due_on=due_on, request_id=request_id,
    )


__all__ = ["issue"]
