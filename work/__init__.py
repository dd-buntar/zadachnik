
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


def open_assignment(*, actor, assignment_id):
    from .student_services import open_assignment as open_work

    return open_work(actor=actor, assignment_id=assignment_id)


def save_draft(*, actor, assignment_id, stage_number, position, expected_version, value, request_id=None):
    from .student_services import save_draft as save

    return save(
        actor=actor, assignment_id=assignment_id, stage_number=stage_number,
        position=position, expected_version=expected_version, value=value, request_id=request_id,
    )


def check_answer(*, actor, assignment_id, stage_number, position, expected_version, value, request_id):
    from .student_services import check_answer as check

    return check(
        actor=actor, assignment_id=assignment_id, stage_number=stage_number,
        position=position, expected_version=expected_version, value=value, request_id=request_id,
    )


def skip_answer(*, actor, assignment_id, stage_number, position, expected_version):
    from .student_services import skip_answer as skip

    return skip(
        actor=actor, assignment_id=assignment_id, stage_number=stage_number,
        position=position, expected_version=expected_version,
    )


def unskip_answer(*, actor, assignment_id, stage_number, position, expected_version):
    from .student_services import unskip_answer as unskip

    return unskip(
        actor=actor, assignment_id=assignment_id, stage_number=stage_number,
        position=position, expected_version=expected_version,
    )


__all__ = [
    "check_answer", "issue", "list_teacher_assignments", "open_assignment", "preview_issue",
    "save_draft", "skip_answer", "unskip_answer",
]
