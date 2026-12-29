import json
from datetime import date
from hashlib import sha256
from uuid import UUID
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone

from accounts.access import (
    AccessAction,
    AccessDenied,
    AccessReason,
    require_access_for_update,
    require_locked_access,
)
from bank import get_issue_preview, get_issue_snapshot, require_issue_version
from reviews.services import maximum_points

from . import _VERSION_NOT_PROVIDED
from .models import Answer, Assignment, Deadline, Item, ItemAsset, Operation, Stage

MOSCOW = ZoneInfo("Europe/Moscow")


def moscow_today():
    return timezone.now().astimezone(MOSCOW).date()


def is_overdue(due_on, *, submitted_at=None, today=None):
    """Compare Moscow calendar dates; the entire due date is on time."""
    if due_on is None:
        return False
    if submitted_at is not None:
        return submitted_at.astimezone(MOSCOW).date() > due_on
    return (today if today is not None else moscow_today()) > due_on


@transaction.atomic
def list_teacher_assignments(*, actor):
    """Return only the fields displayed in the teacher's assignment list."""
    teacher = require_access_for_update(actor, AccessAction.MANAGE_STUDENTS).user
    today = moscow_today()
    latest_deadline = Deadline.objects.filter(stage_id=OuterRef("pk")).order_by("-revision")
    current_stage = (
        Stage.objects.filter(assignment_id=OuterRef("pk")).order_by("-number")
        .annotate(
            due_on=Subquery(latest_deadline.values("due_on")[:1]),
            revision=Subquery(latest_deadline.values("revision")[:1]),
        )
    )
    rows = (
        Assignment.objects.filter(student__teacher_id=teacher.pk)
        .annotate(
            due_on=Subquery(current_stage.values("due_on")[:1]),
            stage_number=Subquery(current_stage.values("number")[:1]),
            revision=Subquery(current_stage.values("revision")[:1]),
        )
        .order_by("-issued_at", "-pk")
        .values_list("pk", "header__title", "student__user__first_name", "student__initial",
                     "student__grade", "issued_at", "due_on", "status", "stage_number", "revision")
    )
    return [
        {
            "id": assignment_id,
            "title": title,
            "first_name": first_name,
            "initial": initial,
            "grade": grade,
            "issued_on": issued_at.astimezone(MOSCOW).date(),
            "due_on": due_on,
            "overdue": is_overdue(due_on, today=today),
            "status": Assignment.Status(status).label,
            "stage_number": stage_number,
            "revision": revision or 0,
        }
        for assignment_id, title, first_name, initial, grade, issued_at, due_on, status, stage_number, revision in rows
    ]


@transaction.atomic
def change_deadline(*, actor, assignment_id, stage_number, expected_revision, due_on, request_id):
    action = AccessAction.MANAGE_STUDENTS
    teacher = require_access_for_update(actor, action).user
    if type(assignment_id) is not int or not 0 < assignment_id <= 2**63 - 1:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    if (
        type(stage_number) is not int or not 1 <= stage_number <= 2**31 - 1
        or type(expected_revision) is not int or not 0 <= expected_revision <= 2**31 - 1
        or not isinstance(request_id, UUID)
    ):
        raise ValidationError("Недействительные данные формы. Откройте её заново.")
    if due_on is not None and type(due_on) is not date:
        raise ValidationError({"due_on": "Укажите дату или снимите срок."})

    assignments = Assignment.objects.filter(pk=assignment_id, student__teacher_id=teacher.pk)
    student_id = assignments.values_list("student_id", flat=True).first()
    if student_id is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    require_locked_access(teacher, action, student=student_id)

    payload = [assignment_id, stage_number, expected_revision, due_on.isoformat() if due_on else None]
    payload_hash = sha256(json.dumps(payload).encode("utf-8")).hexdigest()
    operation, created = Operation.objects.select_for_update().get_or_create(
        actor=teacher, kind=Operation.Kind.CHANGE_DEADLINE, request_id=request_id,
        defaults={"payload_hash": payload_hash},
    )
    if operation.payload_hash != payload_hash:
        raise ValidationError("Этот запрос уже обработан с другими данными.", code="request_conflict")
    if not created:
        return operation.result

    assignment = Assignment.objects.select_for_update().filter(pk=assignment_id, student_id=student_id).first()
    if assignment is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    stage = Stage.objects.select_for_update().filter(assignment=assignment).order_by("-number").first()
    if stage is None or stage.number != stage_number:
        raise ValidationError("Текущий этап работы изменился.", code="deadline_conflict")
    latest = stage.deadline_set.order_by("-revision").first()
    revision = latest.revision if latest else 0
    if expected_revision != revision:
        raise ValidationError("Срок уже изменён. Проверьте актуальную дату.", code="deadline_conflict")

    changed_at = timezone.now()
    if due_on is not None and due_on < changed_at.astimezone(MOSCOW).date():
        raise ValidationError({"due_on": "Срок не может быть раньше сегодняшней даты по Москве."})
    changed = due_on != (latest.due_on if latest else None)
    if changed:
        revision += 1
        Deadline.objects.create(
            stage=stage, revision=revision, due_on=due_on, changed_at=changed_at, actor=teacher,
        )
    operation.result = {"stage_id": stage.pk, "revision": revision, "changed": changed}
    operation.save(update_fields=["result"])
    return operation.result


def preview_issue(*, actor, template_id):
    """Return only the public template summary, version and both photo modes."""
    preview = get_issue_preview(actor=actor, template_id=template_id)
    items = preview["items"]
    required_max = maximum_points(items, pages_required=True)
    optional_max = maximum_points(items, pages_required=False)
    return {
        "template": preview["template"],
        "version": preview["version"],
        "modes": {
            "required": {
                "with_photos": "teacher_review",
                "without_photos": "photos_required",
                "max_points": required_max,
                "show_percentage": True,
            },
            "optional": {
                "with_photos": "teacher_confirmation",
                "without_photos": "answer_keys",
                "max_points": optional_max,
                "show_percentage": optional_max > 0,
                "label": None if optional_max else "Тренировка",
            },
        },
    }


@transaction.atomic
def issue(
    *, actor, template_id, student_ids, attempt_limit, pages_required, due_on, request_id,
    expected_version=_VERSION_NOT_PROVIDED,
):
    """Issue a personal template; return only assignment IDs in recipient-ID order."""
    action = AccessAction.MANAGE_STUDENTS
    teacher = require_access_for_update(actor, action).user
    student_ids = _validate_issue_request(
        template_id, student_ids, attempt_limit, pages_required, due_on, request_id,
    )
    payload = {
        "template_id": template_id,
        "student_ids": student_ids,
        "attempt_limit": attempt_limit,
        "pages_required": pages_required,
        "due_on": due_on.isoformat() if due_on is not None else None,
    }
    payload_hash = sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    # Requests through this service serialize on the teacher; the unique key also guards insertion.
    operation, created = Operation.objects.select_for_update().get_or_create(
        actor=teacher, kind=Operation.Kind.ISSUE, request_id=request_id,
        defaults={"payload_hash": payload_hash},
    )
    if operation.payload_hash != payload_hash:
        raise ValidationError("Идентификатор уже использован для другой выдачи.", code="request_conflict")

    for student_id in student_ids:
        require_locked_access(teacher, action, student=student_id)
    if not created:
        return _issue_result(operation, student_ids)

    # The version is a precondition for a new issue, not part of replay identity.
    snapshot = get_issue_snapshot(actor=teacher, template_id=template_id)
    if expected_version is not _VERSION_NOT_PROVIDED:
        require_issue_version(actor_id=teacher.pk, snapshot=snapshot, expected_version=expected_version)
    issued_at = timezone.now()
    if due_on is not None and due_on < issued_at.astimezone(MOSCOW).date():
        raise ValidationError({"due_on": "Срок не может быть раньше сегодняшней даты по Москве."})

    assignment_ids = []
    for student_id in student_ids:
        assignment = Assignment.objects.create(
            student_id=student_id, template_id=snapshot["template_id"], issue=operation,
            header=snapshot["header"], issued_at=issued_at, attempt_limit=attempt_limit,
            pages_required=pages_required,
        )
        _create_initial_stage(assignment, snapshot["items"], teacher, due_on)
        assignment_ids.append(assignment.pk)

    operation.result = {"assignment_ids": assignment_ids}
    operation.save(update_fields=["result"])
    return operation.result


def _validate_issue_request(template_id, student_ids, attempt_limit, pages_required, due_on, request_id):
    if type(template_id) is not int or not 0 < template_id <= 2**63 - 1:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    if not isinstance(student_ids, (list, tuple, set, frozenset)) or not student_ids:
        raise ValidationError({"student_ids": "Выберите хотя бы одного ученика."})
    if any(type(pk) is not int or not 0 < pk <= 2**63 - 1 for pk in student_ids):
        raise ValidationError({"student_ids": "Недопустимый идентификатор ученика."})
    if attempt_limit is not None and (type(attempt_limit) is not int or attempt_limit not in (1, 2, 3)):
        raise ValidationError({"attempt_limit": "Допустимы 1, 2, 3 попытки или отсутствие лимита."})
    if type(pages_required) is not bool:
        raise ValidationError({"pages_required": "Укажите, обязательны ли фотографии."})
    if due_on is not None and type(due_on) is not date:
        raise ValidationError({"due_on": "Укажите дату или отсутствие срока."})
    if not isinstance(request_id, UUID):
        raise ValidationError({"request_id": "Требуется идентификатор запроса UUID."})
    return sorted(set(student_ids))


def _issue_result(operation, student_ids):
    assignments = list(
        Assignment.objects.select_for_update().filter(issue=operation)
        .order_by("student_id").values_list("student_id", "pk")
    )
    if [student_id for student_id, _ in assignments] != student_ids:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    result = {"assignment_ids": [pk for _, pk in assignments]}
    if result != operation.result:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    return result


def _create_initial_stage(assignment, materials, teacher, due_on):
    stage = Stage.objects.create(assignment=assignment, number=1)
    Deadline.objects.create(
        stage=stage, revision=1, due_on=due_on, changed_at=assignment.issued_at, actor=teacher,
    )
    items = Item.objects.bulk_create([
        Item(
            assignment=assignment, task_id=material["task_id"], position=material["position"],
            topic_id=material["topic_id"], kind=material["kind"], max_points=material["max_points"],
            snapshot=material["snapshot"], key=material["key"],
        )
        for material in materials
    ])
    assets = []
    answers = []
    for item, material in zip(items, materials, strict=True):
        if stage.assignment_id != item.assignment_id:
            raise ValidationError("Этап и номер должны принадлежать одному назначению.")
        assets.extend(
            ItemAsset(item=item, slot=slot, asset_id=asset_id)
            for slot, asset_id in material["assets"].items()
        )
        answers.append(Answer(stage=stage, item=item))
    ItemAsset.objects.bulk_create(assets)
    Answer.objects.bulk_create(answers)
