from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from accounts import AccessAction
from accounts.views import require_http_access

from .asset_files import open_asset
from .display import task_display_content
from .forms import TaskFilterForm
from .models import Task, TaskAsset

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


@require_safe
@never_cache
def task_list(request):
    access, denied = require_http_access(request, AccessAction.MANAGE_PRIVATE_TASKS)
    if denied is not None:
        return denied
    available = _visible_tasks(access.user)
    form = TaskFilterForm(request.GET)
    filters = form.selected_filters()
    page = None
    rows = []
    card_query = filters.copy()
    if form.is_valid():
        tasks = _display_rows(available.filter(**filters).order_by("pk"))
        page = Paginator(tasks, PAGE_SIZE).get_page(_page_number(request.GET))
        rows = _prepare_cards(page.object_list)
        if page.number > 1:
            card_query["page"] = page.number
    return render(request, "bank/teacher/task_list.html", {
        "rows": rows, "filters": form, "filter_query": urlencode(filters),
        "query": urlencode(card_query), "page": page,
        "bank_is_empty": not rows and not available.exists(),
    })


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
