import json
from hashlib import sha256
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q

from accounts import AccessAction, AccessDenied, AccessReason, require_access, require_access_for_update
from bank import normalize_numeric_key
from bank.models import Task

from .models import Answer, Assignment, Attempt, Item, Operation, Stage
from .services import is_overdue, moscow_today


def _invalid_answer():
    return ValidationError("Проверьте формат ответа.", code="answer_format")


def _number(content, value):
    try:
        return normalize_numeric_key(value)
    except ValueError:
        raise _invalid_answer() from None


def _choice(content, value):
    if not isinstance(value, str) or not any(option["id"] == value for option in content["options"]):
        raise _invalid_answer()
    return value


def _matching(content, value, *, partial=False):
    allowed = {element["id"]: element["allowed"] for element in content["elements"]}
    if type(value) is not dict or (not partial and len(value) != len(allowed)):
        raise _invalid_answer()
    if any(option not in allowed.get(element, ()) for element, option in value.items()):
        raise _invalid_answer()
    return value


NORMALIZE_ANSWER = {
    Task.Kind.NUMBER: _number,
    Task.Kind.CHOICE: _choice,
    Task.Kind.MATCHING: _matching,
}
UNSUPPORTED_MESSAGE = "В работе есть задания, которые пока нельзя решать в кабинете."
EDITABLE_STATUSES = (Assignment.Status.ISSUED, Assignment.Status.IN_PROGRESS)


def _validate_draft(item, value):
    if value is None:
        return
    content = item.snapshot["content"]
    if item.kind == Task.Kind.MATCHING:
        _matching(content, value, partial=True)
    elif item.kind == Task.Kind.CHOICE:
        _choice(content, value)
    elif not isinstance(value, str) or "\x00" in value or any(
        "\ud800" <= char <= "\udfff" for char in value
    ):
        # A numeric draft may be unfinished, but it still has to fit in JSON storage.
        raise _invalid_answer()


def _owned_assignments(actor, assignment_id):
    access = require_access_for_update(actor, AccessAction.STUDENT_CABINET)
    if type(assignment_id) is not int or not 0 < assignment_id <= 2**63 - 1:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    return Assignment.objects.filter(pk=assignment_id, student_id=access.student.pk)


def _locked_work(assignments):
    assignment = assignments.select_for_update().first()
    if assignment is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    if Item.objects.filter(assignment=assignment).exclude(kind__in=NORMALIZE_ANSWER).exists():
        raise ValidationError(
            UNSUPPORTED_MESSAGE,
            code="unsupported_assignment",
        )
    if assignment.status not in EDITABLE_STATUSES:
        raise ValidationError("Работа больше не доступна для решения.", code="assignment_closed")
    stage = Stage.objects.select_for_update().filter(assignment=assignment).order_by("-number").first()
    if stage is None:
        raise ValidationError("Этап работы недоступен.", code="stage_unavailable")
    return assignment, stage


def _locked_answer(assignments, stage_number, position, expected_version):
    assignment, stage = _locked_work(assignments)
    if assignment.status != Assignment.Status.IN_PROGRESS:
        raise ValidationError("Сначала откройте работу.", code="assignment_not_open")
    if type(stage_number) is not int or stage.number != stage_number:
        raise ValidationError("Этап работы изменился.", code="stage_conflict")
    if type(position) is not int or not 0 < position <= 2**31 - 1:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    answer = (
        Answer.objects.select_related("item").select_for_update(of=("self",))
        .filter(stage=stage, item__assignment=assignment, item__position=position).first()
    )
    if answer is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    if type(expected_version) is not int or answer.version != expected_version:
        raise ValidationError("Ответ уже изменился. Обновите данные номера.", code="answer_conflict")
    return assignment, stage, answer


def _require_answer_state(answer, state):
    if answer.state != state:
        raise ValidationError("Это действие недоступно для номера.", code="answer_closed")


def _update_answer(answer, *, state, value):
    answer.state = state
    answer.value = value
    answer.version += 1
    answer.save(update_fields=["state", "value", "version"])


def _progress(assignment, stage):
    counts = Answer.objects.filter(stage=stage, item__assignment=assignment).aggregate(
        completed=Count("pk", filter=Q(state__in=[
            Answer.State.CORRECT, Answer.State.EXHAUSTED, Answer.State.SKIPPED,
        ])),
        correct=Count("pk", filter=Q(state=Answer.State.CORRECT)),
    )
    return {"total": Item.objects.filter(assignment=assignment).count(), **counts}


def _answer_result(answer, attempt_limit, attempts_used):
    return {
        "state": answer.state,
        "version": answer.version,
        "attempts_used": attempts_used,
        "attempts_left": None if attempt_limit is None else attempt_limit - attempts_used,
    }


def _mutation_result(assignment, stage, answer, attempts_used):
    return {
        **_answer_result(answer, assignment.attempt_limit, attempts_used),
        "progress": _progress(assignment, stage),
    }


@transaction.atomic
def open_assignment(*, actor, assignment_id):
    """Open a supported work and return the learner's state without task material."""
    assignment, stage = _locked_work(_owned_assignments(actor, assignment_id))
    if assignment.status == Assignment.Status.ISSUED:
        assignment.status = Assignment.Status.IN_PROGRESS
        assignment.save(update_fields=["status"])
    return _assignment_state(assignment, stage)


def _assignment_state(assignment, stage):
    answers = (
        Answer.objects.filter(stage=stage, item__assignment=assignment).select_related("item")
        .only("state", "version", "value", "item__position")
        .annotate(attempts_used=Count("attempt")).order_by("item__position")
    )
    return {
        "assignment_id": assignment.pk,
        "status": assignment.status,
        "stage_number": stage.number,
        "attempt_limit": assignment.attempt_limit,
        "progress": _progress(assignment, stage),
        "answers": [
            {
                "position": answer.item.position,
                "value": answer.value,
                **_answer_result(answer, assignment.attempt_limit, answer.attempts_used),
            }
            for answer in answers
        ],
    }


def _student_works(actor):
    student = require_access(actor, AccessAction.STUDENT_CABINET).student
    return Assignment.objects.filter(student=student)


def _work_summary(assignment, stage, items, *, today=None):
    unsupported = items.exclude(kind__in=NORMALIZE_ANSWER).exists()
    due_on = None
    if stage is not None:
        deadline = stage.deadline_set.order_by("-revision").first()
        due_on = deadline.due_on if deadline else None
    return {
        "id": assignment.pk,
        "title": assignment.header["title"],
        "status": assignment.status,
        "status_label": assignment.get_status_display(),
        "due_on": due_on,
        "overdue": is_overdue(due_on, today=today),
        "progress": _progress(assignment, stage) if stage else None,
        "blocked": UNSUPPORTED_MESSAGE if unsupported else "",
        "can_solve": not unsupported and stage is not None and assignment.status in EDITABLE_STATUSES,
    }


def list_student_assignments(*, actor):
    today = moscow_today()
    return [
        _work_summary(
            assignment, assignment.stage_set.order_by("-number").first(), assignment.item_set.all(), today=today,
        )
        for assignment in _student_works(actor).order_by("-issued_at", "-pk")
    ]


def _student_assignment(actor, assignment_id):
    assignment = _student_works(actor).filter(pk=assignment_id).first()
    if assignment is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    return assignment


def _visible_content(item):
    content = item.snapshot["content"]
    return {
        "statement": content["statement"],
        "hint": content.get("hint", []),
        "options": [
            {"id": row["id"], "blocks": row["blocks"]} for row in content.get("options", [])
        ],
        "elements": [
            {"id": row["id"], "blocks": row["blocks"], "allowed": row["allowed"]}
            for row in content.get("elements", [])
        ],
    }


def _visible_slots(content):
    groups = [content["statement"], content["hint"]]
    groups.extend(row["blocks"] for row in content["options"] + content["elements"])
    return {block["slot"] for group in groups for block in group if block["type"] == "image"}


def get_student_assignment(*, actor, assignment_id):
    assignment = _student_assignment(actor, assignment_id)
    stage = assignment.stage_set.order_by("-number").first()
    items = assignment.item_set.all()
    summary = _work_summary(assignment, stage, items)
    if not summary["can_solve"] or assignment.status != Assignment.Status.IN_PROGRESS:
        return summary, None, []
    items = items.only("position", "kind", "snapshot").order_by("position")
    cards = []
    for item in items:
        content = _visible_content(item)
        cards.append({
            "position": item.position, "kind": item.kind, **content,
            "image_slots": sorted(_visible_slots(content)),
        })
    state = _assignment_state(assignment, stage)
    summary["progress"] = state["progress"]
    return summary, state, cards


def get_student_item_asset(*, actor, assignment_id, position, slot):
    assignment = _student_assignment(actor, assignment_id)
    items = assignment.item_set.all()
    if assignment.status != Assignment.Status.IN_PROGRESS or items.exclude(kind__in=NORMALIZE_ANSWER).exists():
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    item = items.only("snapshot").filter(position=position).first()
    if item is not None and slot in _visible_slots(_visible_content(item)):
        link = item.itemasset_set.select_related("asset").filter(slot=slot).first()
        if link is not None:
            return link.asset
    raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)


@transaction.atomic
def save_draft(*, actor, assignment_id, stage_number, position, expected_version, value, request_id=None):
    assignments = _owned_assignments(actor, assignment_id)
    if request_id is not None:
        operation, created = _reserve_answer_operation(
            assignments, actor, Operation.Kind.SAVE_DRAFT, request_id,
            [assignment_id, stage_number, position, expected_version, value],
        )
        if not created:
            return operation.result
    assignment, stage, answer = _locked_answer(
        assignments, stage_number, position, expected_version,
    )
    _require_answer_state(answer, Answer.State.OPEN)
    _validate_draft(answer.item, value)
    if answer.value != value:
        _update_answer(answer, state=Answer.State.OPEN, value=value)
    result = _mutation_result(assignment, stage, answer, answer.attempt_set.count())
    if request_id is not None:
        operation.result = result
        operation.save(update_fields=["result"])
    return result


def _reserve_answer_operation(assignments, actor, kind, request_id, fields):
    if not assignments.exists():
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    if not isinstance(request_id, UUID):
        raise ValidationError("Требуется идентификатор запроса UUID.", code="invalid_request_id")
    try:
        payload = json.dumps(fields, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise _invalid_answer() from None
    payload_hash = sha256(payload.encode("utf-8")).hexdigest()

    # Match the order of work.issue: User -> Operation -> work rows.
    operation, created = Operation.objects.select_for_update().get_or_create(
        actor_id=actor.pk, kind=kind, request_id=request_id,
        defaults={"payload_hash": payload_hash},
    )
    if operation.payload_hash != payload_hash:
        raise ValidationError(
            "Идентификатор уже использован для другого запроса.", code="request_conflict",
        )
    return operation, created


def current_student_answers(*, actor, assignment_id):
    """Read the current UI state inside the action transaction, separate from its historical result."""
    assignment = _student_assignment(actor, assignment_id)
    stage = assignment.stage_set.order_by("-number").first()
    if stage is None or assignment.status != Assignment.Status.IN_PROGRESS:
        return None
    return _assignment_state(assignment, stage)


@transaction.atomic
def check_answer(*, actor, assignment_id, stage_number, position, expected_version, value, request_id):
    assignments = _owned_assignments(actor, assignment_id)
    operation, created = _reserve_answer_operation(
        assignments, actor, Operation.Kind.CHECK_ANSWER, request_id,
        [assignment_id, stage_number, position, expected_version, value],
    )
    if not created:
        return operation.result

    assignment, stage, answer = _locked_answer(assignments, stage_number, position, expected_version)
    _require_answer_state(answer, Answer.State.OPEN)
    attempts_used = answer.attempt_set.count()
    limit = assignment.attempt_limit
    if limit is not None and attempts_used >= limit:
        raise ValidationError("Попытки исчерпаны.", code="answer_closed")

    item = answer.item
    normalized = NORMALIZE_ANSWER[item.kind](item.snapshot["content"], value)
    correct = normalized == item.key
    attempts_used += 1
    Attempt.objects.create(
        answer=answer, ordinal=attempts_used, operation=operation, correct=correct,
    )
    state = Answer.State.OPEN
    if correct:
        state = Answer.State.CORRECT
    elif attempts_used == limit:
        state = Answer.State.EXHAUSTED
    _update_answer(answer, state=state, value=value if correct else None)

    operation.result = {
        "correct": correct,
        **_mutation_result(assignment, stage, answer, attempts_used),
    }
    operation.save(update_fields=["result"])
    return operation.result


@transaction.atomic
def skip_answer(*, actor, assignment_id, stage_number, position, expected_version):
    assignment, stage, answer = _locked_answer(
        _owned_assignments(actor, assignment_id), stage_number, position, expected_version,
    )
    _require_answer_state(answer, Answer.State.OPEN)
    _update_answer(answer, state=Answer.State.SKIPPED, value=answer.value)
    return _mutation_result(assignment, stage, answer, answer.attempt_set.count())


@transaction.atomic
def unskip_answer(*, actor, assignment_id, stage_number, position, expected_version):
    assignment, stage, answer = _locked_answer(
        _owned_assignments(actor, assignment_id), stage_number, position, expected_version,
    )
    _require_answer_state(answer, Answer.State.SKIPPED)
    _update_answer(answer, state=Answer.State.OPEN, value=answer.value)
    return _mutation_result(assignment, stage, answer, answer.attempt_set.count())
