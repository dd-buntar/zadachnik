from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from accounts import AccessAction, AccessDenied, AccessReason
from accounts.views import require_http_access

from .asset_files import open_asset
from .display import task_display_content
from .edit_state import TemplateEditConflict
from .forms import TaskFilterForm, TemplateForm
from .models import Task, TaskAsset
from .services import create_template, get_template, list_templates, update_template

PAGE_SIZE = 10


def _visible_tasks(teacher):
    return Task.objects.filter(Q(owner__isnull=True) | Q(owner_id=teacher.pk))


def _display_rows(tasks):
    return tasks.values(
        "pk", "owner_id", "grade", "kind", "difficulty", "max_points", "source",
        topic_name=F("topic__name"), statement=F("content__statement"),
        elements=F("content__elements"), options=F("content__options"),
        has_final_answer=F("content__has_final_answer"),
    )


def _display_slots(content):
    groups = [
        content["statement"],
        *(row["blocks"] for row in content.get("elements") or ()),
        *(row["blocks"] for row in content.get("options") or ()),
    ]
    return {
        block["slot"] for group in groups
        for block in group if block["type"] == "image"
    }


def _prepare_cards(rows):
    cards = {}
    slots_by_card = {}
    labels = dict(Task.Kind.choices)
    for row in rows:
        pk = row["pk"]
        slots_by_card[pk] = _display_slots(row)
        cards[pk] = {
            **row, "kind_label": labels[row["kind"]],
            **task_display_content(row), "images": {},
        }
    all_slots = set().union(*slots_by_card.values())
    if all_slots:
        links = TaskAsset.objects.filter(
            task_id__in=cards, slot__in=all_slots,
        ).values_list("task_id", "slot")
        for pk, slot in links:
            if slot in slots_by_card[pk]:
                cards[pk]["images"][slot] = reverse("bank:task_image", args=[pk, slot])
    return list(cards.values())


def _page_number(query):
    value = query.get("page", "")
    if len(value) <= 19 and value.isascii() and value.isdecimal():
        return max(1, int(value))
    return 1


def _number(value):
    if len(value) <= 19 and value.isascii() and value.isdecimal():
        number = int(value)
        if number <= 2**63 - 1:
            return number
    return 0


def _task_list_context(available, form, page_number):
    filters = form.selected_filters()
    page = None
    rows = []
    card_query = filters.copy()
    if form.is_valid():
        tasks = _display_rows(available.filter(**filters).order_by("pk"))
        page = Paginator(tasks, PAGE_SIZE).get_page(page_number)
        rows = _prepare_cards(page.object_list)
        if page.number > 1:
            card_query["page"] = page.number
    return {
        "rows": rows, "filters": form, "filter_query": urlencode(filters),
        "query": urlencode(card_query), "page": page,
        "bank_is_empty": not rows and not available.exists(),
    }


@require_safe
@never_cache
def task_list(request):
    access, denied = require_http_access(request, AccessAction.MANAGE_PRIVATE_TASKS)
    if denied is not None:
        return denied
    return render(request, "bank/teacher/task_list.html", _task_list_context(
        _visible_tasks(access.user), TaskFilterForm(request.GET), _page_number(request.GET),
    ))


@require_safe
@never_cache
def task_detail(request, pk):
    access, denied = require_http_access(request, AccessAction.MANAGE_PRIVATE_TASKS)
    if denied is not None:
        return denied
    row = get_object_or_404(_display_rows(_visible_tasks(access.user)), pk=pk)
    form = TaskFilterForm(request.GET)
    filters = form.selected_filters()
    page_number = _page_number(request.GET)
    if form.is_valid() and page_number > 1:
        filters["page"] = page_number
    return render(request, "bank/teacher/task_detail.html", {
        "card": _prepare_cards([row])[0], "query": urlencode(filters),
    })


@require_safe
@never_cache
def task_image(request, pk, slot):
    access, denied = require_http_access(request, AccessAction.MANAGE_PRIVATE_TASKS)
    if denied is not None:
        return denied
    # Read the content and file together: an edit can reuse a slot in a closed section.
    links = TaskAsset.objects.filter(task__in=_visible_tasks(access.user)).select_related(
        "task", "asset",
    ).only("slot", "task__content", "asset__storage_key", "asset__media_type")
    link = get_object_or_404(links, task_id=pk, slot=slot)
    if slot not in _display_slots(link.task.content):
        raise Http404
    asset = link.asset
    try:
        file = open_asset(asset)
    except FileNotFoundError:
        raise Http404 from None
    return FileResponse(file, filename="illustration", content_type=asset.media_type,
                        headers={"X-Content-Type-Options": "nosniff"})


@require_safe
@never_cache
def template_list(request):
    access, denied = require_http_access(request, AccessAction.MANAGE_PRIVATE_TASKS)
    if denied is not None:
        return denied
    return render(request, "bank/teacher/template_list.html", {
        "templates": list_templates(actor=access.user),
    })


def _read_template(actor, pk):
    try:
        return get_template(actor=actor, template_id=pk, include_edit_token=True)
    except AccessDenied as exc:
        if exc.reason is AccessReason.OBJECT_NOT_FOUND:
            raise Http404 from None
        raise PermissionDenied from None


def _save_template(actor, pk, form, task_ids, edit_token):
    fields = {"actor": actor, "task_ids": task_ids, **form.cleaned_data}
    if pk is None:
        return create_template(**fields)
    return update_template(template_id=pk, edit_token=edit_token, **fields)


def _arrange(task_ids, action, index):
    if not 0 <= index < len(task_ids):
        return
    if action == "remove":
        task_ids.pop(index)
    elif action == "up" and index > 0:
        task_ids[index - 1], task_ids[index] = task_ids[index], task_ids[index - 1]
    elif action == "down" and index + 1 < len(task_ids):
        task_ids[index], task_ids[index + 1] = task_ids[index + 1], task_ids[index]


@require_http_methods(["GET", "HEAD", "POST"])
@never_cache
def template_builder(request, pk=None):
    access, denied = require_http_access(request, AccessAction.MANAGE_PRIVATE_TASKS)
    if denied is not None:
        return denied
    actor = access.user
    template = _read_template(actor, pk) if pk is not None else None
    available = _visible_tasks(actor)
    data = request.POST if request.method == "POST" else None
    form = TemplateForm(data, initial=template)
    action, _, argument = request.POST.get("action", "compose").partition(":")
    index = _number(argument) if argument else None
    page_number = _page_number(request.POST)
    filters = TaskFilterForm(data if data is not None and action != "reset" else {}, prefix="bank")
    task_ids = [item["task_id"] for item in template["items"]] if template else []
    edit_token = template["edit_token"] if template else ""
    errors = []
    status = 200
    conflict_token = ""
    saving = action in {"save", "overwrite"}

    if data is not None:
        edit_token = data.get("edit_token", "")
        raw_ids = data.get("task_ids", "")
        task_ids = [_number(value) for value in raw_ids.split(",")] if raw_ids else []
        if 0 in task_ids:
            errors.append("Состав содержит недопустимый идентификатор задания.")
        elif saving and form.is_valid():
            token = data.get("conflict_token", "") if action == "overwrite" else edit_token
            try:
                saved_id = _save_template(actor, pk, form, task_ids, token)
            except ValidationError as exc:
                errors.extend(exc.messages)
            except TemplateEditConflict:
                conflict_token = _read_template(actor, pk)["edit_token"]
                errors.append("Шаблон изменился в другой вкладке. Ваши правки сохранены в этой форме.")
                status = 409
            except AccessDenied as exc:
                if exc.reason is not AccessReason.OBJECT_NOT_FOUND:
                    raise PermissionDenied from None
                if pk is not None:
                    _read_template(actor, pk)
                errors.append("Одно или несколько заданий недоступны.")
            else:
                return redirect("bank:template_edit", pk=saved_id)
        elif not saving:
            if action == "add":
                task = get_object_or_404(available.only("pk"), pk=index)
                if task.pk not in task_ids:
                    task_ids.append(task.pk)
            elif action in {"up", "down", "remove"} and index is not None:
                _arrange(task_ids, action, index - 1)

    picker = action in {"pick", "filter", "reset", "page", "add"}
    context = {}
    if picker:
        if action in {"filter", "reset"}:
            page_number = 1
        elif action == "page":
            page_number = max(1, index or 1)
        context.update(_task_list_context(available, filters, page_number))
        if context["page"] is not None:
            page_number = context["page"].number
    if action == "detail":
        row = get_object_or_404(_display_rows(available), pk=index)
        context["detail_card"] = _prepare_cards([row])[0]

    cards = {card["pk"]: card for card in _prepare_cards(_display_rows(available.filter(pk__in=task_ids)))}
    if action == "remove_unavailable":
        task_ids = [task_id for task_id in task_ids if task_id in cards]
    context.update({
        "form": form, "template_id": pk, "task_ids": task_ids, "edit_token": edit_token,
        "conflict_token": conflict_token, "errors": errors, "show_field_errors": saving,
        "picker": picker, "filters": filters, "page_number": page_number,
        "composition": [cards.get(task_id) for task_id in task_ids],
        "has_unavailable": any(task_id not in cards for task_id in task_ids),
        "topics": list(dict.fromkeys(cards[task_id]["topic_name"] for task_id in task_ids if task_id in cards)),
    })
    if status == 200 and (errors or (saving and not form.is_valid())):
        status = 400
    return render(request, "bank/teacher/template_builder.html", context, status=status)
