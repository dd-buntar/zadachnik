import json
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from accounts import AccessAction, AccessDenied, AccessReason
from accounts.views import require_http_access
from bank.asset_files import open_asset
from bank.display import task_display_content

from . import check_answer, open_assignment, save_draft, skip_answer, unskip_answer
from .student_services import (
    current_student_answers, get_student_assignment, get_student_item_asset, list_student_assignments,
)


ANSWER_STATES = {
    "open": "Открыт",
    "correct": "Верно",
    "exhausted": "Попытки исчерпаны",
    "skipped": "Пропущен",
}


def _deny(exc):
    if exc.reason is AccessReason.OBJECT_NOT_FOUND:
        raise Http404("Работа или рисунок не найдены.") from None
    raise PermissionDenied("Доступ запрещён.") from None


@never_cache
@require_safe
def student_assignment_list(request):
    access, denied = require_http_access(request, AccessAction.STUDENT_CABINET)
    if denied is not None:
        return denied
    assignments = list_student_assignments(actor=access.user)
    return render(request, "work/student_assignment_list.html", {"assignments": assignments})


def _render_assignment(request, actor, assignment_id, error=None):
    summary, state, cards = get_student_assignment(actor=actor, assignment_id=assignment_id)
    by_position = {answer["position"]: answer for answer in state["answers"]} if state else {}
    panels = [
        _panel(assignment_id, card, by_position[card["position"]])
        for card in cards if card["position"] in by_position
    ]
    return render(request, "work/student_assignment.html", {
        "assignment": summary, "state": state, "panels": panels, "error": error,
    }, status=409 if summary["blocked"] or error else 200)


def _panel(assignment_id, card, answer):
    display = task_display_content(card)
    display["images"] = {
        slot: reverse("work:student_item_image", args=[assignment_id, card["position"], slot])
        for slot in card["image_slots"]
    }
    value = answer["value"]
    options = [
        {"id": option["id"], "number": index, "selected": option["id"] == value}
        for index, option in enumerate(card["options"], start=1)
    ]
    selected_pairs = value if isinstance(value, dict) else {}
    pairs = [
        {
            "id": element["id"], "marker": shown["marker"],
            "options": [
                {**option, "selected": selected_pairs.get(element["id"]) == option["id"]}
                for option in options if option["id"] in element["allowed"]
            ],
        }
        for element, shown in zip(card["elements"], display["elements"], strict=True)
    ]
    return {
        **answer, "kind": card["kind"], "display": display, "hint": card["hint"],
        "options": options, "pairs": pairs, "state_label": ANSWER_STATES.get(answer["state"], ""),
    }


@never_cache
@require_safe
def student_assignment(request, assignment_id):
    access, denied = require_http_access(request, AccessAction.STUDENT_CABINET)
    if denied is not None:
        return denied
    try:
        return _render_assignment(request, access.user, assignment_id)
    except AccessDenied as exc:
        _deny(exc)


@never_cache
@require_POST
@csrf_protect
def student_assignment_open(request, assignment_id):
    access, denied = require_http_access(request, AccessAction.STUDENT_CABINET)
    if denied is not None:
        return denied
    try:
        open_assignment(actor=access.user, assignment_id=assignment_id)
    except AccessDenied as exc:
        _deny(exc)
    except ValidationError as exc:
        return _render_assignment(request, access.user, assignment_id, error=exc.message)
    return redirect("work:student_assignment", assignment_id=assignment_id)


@never_cache
@require_POST
@csrf_protect
def student_answer_action(request, assignment_id, position):
    access, denied = require_http_access(request, AccessAction.STUDENT_CABINET)
    if denied is not None:
        return denied
    try:
        body = json.loads(request.body)
        action = body["action"]
        target = {
            "actor": access.user, "assignment_id": assignment_id, "position": position,
            "stage_number": body["stage_number"], "expected_version": body["version"],
        }
        if action in ("draft", "check"):
            target["value"] = body["value"]
        if action == "check" or (action == "draft" and "request_id" in body):
            target["request_id"] = UUID(body["request_id"])
        service = {"draft": save_draft, "check": check_answer, "skip": skip_answer, "unskip": unskip_answer}[action]
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return JsonResponse({"message": "Не удалось прочитать запрос."}, status=400)
    try:
        with transaction.atomic():
            result = service(**target)
            current = current_student_answers(actor=access.user, assignment_id=assignment_id)
        return JsonResponse({**result, "current": current})
    except AccessDenied as exc:
        _deny(exc)
    except ValidationError as exc:
        status = 422 if exc.code == "answer_format" else 409
        return JsonResponse({"code": exc.code, "message": exc.message}, status=status)


@never_cache
@require_safe
def student_item_image(request, assignment_id, position, slot):
    access, denied = require_http_access(request, AccessAction.STUDENT_CABINET)
    if denied is not None:
        return denied
    try:
        asset = get_student_item_asset(actor=access.user, assignment_id=assignment_id, position=position, slot=slot)
        file = open_asset(asset)
    except AccessDenied as exc:
        _deny(exc)
    except FileNotFoundError:
        raise Http404("Рисунок не найден.") from None
    return FileResponse(file, filename="illustration", content_type=asset.media_type,
                        headers={"X-Content-Type-Options": "nosniff"})
