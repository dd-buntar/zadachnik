import json
from datetime import date
from hashlib import sha256
from uuid import UUID
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.access import (
    AccessAction,
    AccessDenied,
    AccessReason,
    require_access_for_update,
    require_locked_access,
)
from bank import get_issue_snapshot

from .models import Answer, Assignment, Deadline, Item, ItemAsset, Operation, Stage

MOSCOW = ZoneInfo("Europe/Moscow")


@transaction.atomic
def issue(*, actor, template_id, student_ids, attempt_limit, pages_required, due_on, request_id):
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

    snapshot = get_issue_snapshot(actor=teacher, template_id=template_id)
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
