from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from accounts import AccessAction, AccessDenied, AccessReason
from accounts.services import list_teacher_students
from accounts.views import require_http_access

from . import issue, list_teacher_assignments, preview_issue
from .forms import IssueForm


DIRECTIONS = {"oge": "ОГЭ", "ege": "ЕГЭ"}
WORK_KINDS = {
    "thematic": "Тематическая работа",
    "revision": "Повторение",
    "exam": "Экзаменационный вариант",
    "mixed": "Смешанная работа",
}


@never_cache
@require_http_methods(["GET", "HEAD"])
def teacher_assignment_list(request):
    access, denied = require_http_access(request, AccessAction.MANAGE_STUDENTS)
    if denied is not None:
        return denied
    try:
        assignments = list_teacher_assignments(actor=access.user)
    except AccessDenied:
        raise PermissionDenied("Доступ запрещён.") from None
    return render(request, "work/teacher_assignment_list.html", {"assignments": assignments})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def issue_template(request, template_id):
    access, denied = require_http_access(request, AccessAction.MANAGE_STUDENTS)
    if denied is not None:
        return denied
    try:
        return _issue_form(request, access.user, template_id)
    except AccessDenied as exc:
        if exc.reason is AccessReason.OBJECT_NOT_FOUND:
            raise Http404("Шаблон не найден.") from None
        raise PermissionDenied("Доступ запрещён.") from None


def _issue_form(request, teacher, template_id):
    students = list(list_teacher_students(teacher))
    names = {student.pk: f"{student.user.first_name} {student.initial}." for student in students}
    confirming = request.method == "POST"
    form = IssueForm(
        request.POST if confirming else None,
        students=names,
        initial=None if confirming else {"request_id": uuid4()},
    )
    status = 200
    version_conflict = False
    request_conflict = False
    if confirming and form.is_valid():
        data = form.cleaned_data
        try:
            result = issue(
                actor=teacher, template_id=template_id, student_ids=data["student_ids"],
                attempt_limit=data["attempt_limit"], pages_required=data["pages_required"],
                due_on=data["due_on"], request_id=data["request_id"], expected_version=data["expected_version"],
            )
        except ValidationError as exc:
            code = getattr(exc, "code", None)
            version_conflict = code == "issue_version_conflict"
            request_conflict = code == "request_conflict"
            if version_conflict:
                status = 409
                students = list(list_teacher_students(teacher))
            elif request_conflict:
                status = 409
                form.add_error(None, "Этот запрос уже обработан с другими настройками.")
            else:
                _add_issue_errors(form, exc)
        except AccessDenied as exc:
            if exc.reason is not AccessReason.OBJECT_NOT_FOUND:
                raise
            students = list(list_teacher_students(teacher))
            status = 404
            form.add_error(None, "Не удалось подтвердить выдачу. Проверьте список получателей.")
        else:
            # The service guarantees one result per recipient, ordered by recipient ID.
            student_ids = sorted(set(data["student_ids"]))
            recipients = [names[pk] for _, pk in zip(result["assignment_ids"], student_ids, strict=True)]
            messages.success(request, f"Работа выдана: {', '.join(recipients)}")
            return redirect("bank:template_list")

    # On a valid POST this is reached only after the issue transaction has failed.
    preview = None
    try:
        preview = preview_issue(actor=teacher, template_id=template_id)
    except ValidationError:
        status = 409
    except AccessDenied as exc:
        if not request_conflict or exc.reason is not AccessReason.OBJECT_NOT_FOUND:
            raise

    direction = DIRECTIONS[preview["template"]["direction"]] if preview else ""
    selected_ids = set(form["student_ids"].value() or ())
    recipients = [
        {
            "id": student.pk,
            "name": f"{student.user.first_name} {student.initial}.",
            "direction": student.direction,
            "mismatch": bool(direction and direction != student.direction),
            "selected": str(student.pk) in selected_ids,
        }
        for student in students
    ]
    submitted_version = form["expected_version"].value()
    preview_changed = preview and submitted_version and submitted_version != preview["version"]
    if not request_conflict and (version_conflict or preview_changed):
        status = 409
        version_conflict = True
    return render(request, "work/issue_template.html", {
        "template_id": template_id,
        "preview": preview,
        "direction": direction,
        "kind": WORK_KINDS.get(preview["template"]["kind"], "") if preview else "",
        "form": form,
        "recipients": recipients,
        "selected_count": sum(recipient["selected"] for recipient in recipients),
        "version_conflict": version_conflict,
        "request_conflict": request_conflict,
    }, status=status)


def _add_issue_errors(form, exc):
    if hasattr(exc, "error_dict"):
        for field, errors in exc.error_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, exc)
