import logging

from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse

import bank
from accounts import AccessAction, AccessDenied, AccessReason, require_access_for_update
from accounts.admin import admin_site

from .asset_files import open_asset
from .edit_state import TaskEditConflict, require_task_edit_token, task_edit_token
from .editor import TaskEditor
from .editor_form import decode_replacement_slots, decode_task_files, decode_task_form
from .models import Task, TaskAsset, Topic


logger = logging.getLogger(__name__)
EDIT_CONFLICT = (
    "Задание было изменено после открытия страницы или исходное состояние формы не подтверждено. "
    "Ваши изменения не сохранены. Откройте актуальную версию в другой вкладке и перенесите правки."
)


@admin.register(Topic, site=admin_site)
class TopicAdmin(admin.ModelAdmin):
    fields = ("name",)
    list_display = ("name",)
    ordering = ("name",)
    actions = None

    def lookup_allowed(self, lookup, value, request):
        # Обратная связь tasks не должна служить фильтром по личным заданиям.
        return lookup in {"id", "name"}

    def _lock_for_write(self, request, permission, topic=None):
        # POST формы и удаления ModelAdmin уже выполняются в транзакции.
        try:
            actor = require_access_for_update(request.user, AccessAction.MANAGE_SHARED_TASKS)
        except AccessDenied as exc:
            raise PermissionDenied from exc
        if not actor.user.has_perm(permission):
            raise PermissionDenied
        if topic is not None:
            get_object_or_404(Topic.objects.select_for_update(), pk=topic.pk)

    def save_model(self, request, obj, form, change):
        if change:
            self._lock_for_write(request, "bank.change_topic", obj)
        else:
            self._lock_for_write(request, "bank.add_topic")
        super().save_model(request, obj, form, change)

    def get_deleted_objects(self, objs, request):
        # Массовые действия отключены. Не передаём связанные задания
        # в контекст подтверждения, даже для служебного суперпользователя.
        (topic,) = objs
        if request.method == "POST":
            if request.POST.get("post") != "yes":
                raise PermissionDenied
            self._lock_for_write(request, "bank.delete_topic", topic)
        if topic.tasks.exists():
            return [], {}, set(), ["Тема используется в заданиях и не может быть удалена."]
        return [str(topic)], {"Темы": 1}, set(), []


@admin.register(Task, site=admin_site)
class TaskAdmin(admin.ModelAdmin):
    list_display = ("__str__", "topic", "grade", "source")
    actions = None
    view_on_site = False

    def get_queryset(self, request):
        return super().get_queryset(request).filter(owner_id__isnull=True)

    def lookup_allowed(self, lookup, value, request):
        return lookup in {"id", "grade", "kind"}

    def changelist_view(self, request, extra_context=None):
        if request.method not in {"GET", "HEAD"}:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        return super().changelist_view(request, extra_context)

    def has_delete_permission(self, request, obj=None):
        return False

    def delete_view(self, request, object_id, extra_context=None):
        raise Http404

    history_view = delete_view

    def get_urls(self):
        return [
            path(
                "<int:object_id>/image/<slug:slot>/",
                self.admin_site.admin_view(self.image_view),
                name="bank_task_image",
            ),
            *super().get_urls(),
        ]

    def image_view(self, request, object_id, slot):
        if request.method not in {"GET", "HEAD"}:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        if not self.has_view_permission(request):
            raise PermissionDenied
        link = TaskAsset.objects.select_related("asset").filter(
            task__in=self.get_queryset(request),
            task_id=object_id,
            slot=slot,
        ).first()
        if link is None:
            raise Http404
        try:
            file = open_asset(link.asset)
        except FileNotFoundError:
            raise Http404 from None
        return FileResponse(
            file,
            filename="illustration",
            content_type=link.asset.media_type,
            headers={"X-Content-Type-Options": "nosniff"},
        )

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        # Штатные add/change URL вызывают этот обработчик через admin_view.
        # Здесь нет ModelForm, save_related и внешнего atomic() Django Admin.
        if request.method not in {"GET", "HEAD", "POST"}:
            return HttpResponseNotAllowed(["GET", "HEAD", "POST"])

        task = None
        edit_token = ""
        asset_links = None
        if object_id is None:
            if not self.has_add_permission(request):
                raise PermissionDenied
            can_edit = True
        else:
            can_edit = self.has_change_permission(request)
            if not (can_edit if request.method == "POST" else self.has_view_permission(request)):
                raise PermissionDenied
            try:
                pk = self.model._meta.pk.to_python(unquote(object_id))
            except ValidationError:
                raise Http404 from None
            with transaction.atomic():
                task = get_object_or_404(self.get_queryset(request).select_for_update(), pk=pk)
                if request.method == "POST":
                    try:
                        require_task_edit_token(task, request.POST.get("edit_token"))
                    except TaskEditConflict:
                        return self._edit_conflict(request, task)
                    asset_links = list(task.asset_links.select_related("asset"))
                elif can_edit:
                    edit_token = task_edit_token(task)

        if request.method != "POST":
            return self._render_editor(
                request, TaskEditor(task=task, actor=request.user), can_edit=can_edit,
                edit_token=edit_token,
            )

        try:
            unsupported_fields = {
                "owner", "owner_id", "id", "pk", "task", "task_id", "object_id",
                "asset", "asset_id", "assets", "storage_key", "_saveasnew",
            }
            if unsupported_fields.intersection(request.POST) or any(
                param in request.GET or param in request.POST for param in ("_popup", "_to_field")
            ):
                raise ValueError("Форма содержит недопустимые параметры карточки.")
            data = decode_task_form(request.POST)
            files = decode_task_files(request.FILES)
            replacements = decode_replacement_slots(request.POST)
        except ValueError as exc:
            editor = TaskEditor(task=task, actor=request.user)
            return self._render_editor(request, editor, error=str(exc), status=422)

        editor = TaskEditor(
            data, files=files, task=task, actor=request.user, expected_replacements=replacements,
            asset_links=asset_links,
        )
        if not editor.is_valid():
            return self._render_editor(request, editor, status=422)

        try:
            if task is None:
                saved = bank.create_task(actor=request.user, admin_only=True, **editor.payload)
            else:
                saved = bank.update_task(
                    actor=request.user, task_id=task.pk, admin_only=True, **editor.payload,
                    edit_token=request.POST.get("edit_token"),
                )
        except TaskEditConflict:
            return self._edit_conflict(request, task)
        except AccessDenied as exc:
            if exc.reason == AccessReason.OBJECT_NOT_FOUND:
                raise Http404 from None
            raise PermissionDenied from None
        except ValidationError:
            return self._render_editor(
                request, editor, error="Не удалось сохранить задание. Проверьте тему и рисунки.",
                status=422,
            )
        except (DatabaseError, OSError):
            logger.exception("Ошибка записи карточки в Django Admin.")
            return self._render_editor(
                request, editor,
                error="Не удалось подтвердить сохранение. Проверьте список заданий перед повтором.",
                status=500,
            )

        target = (
            self._url("bank_task_change", args=[saved.pk])
            if self.has_view_permission(request) else self._url("index")
        )
        if request.headers.get("Accept") == "application/json":
            return JsonResponse({"saved": True, "location": target})
        return HttpResponse(status=303, headers={"Location": target})

    def _edit_conflict(self, request, task):
        return self._render_editor(
            request, TaskEditor(task=task, actor=request.user), error=EDIT_CONFLICT, status=409,
        )

    def _url(self, name, args=None):
        return reverse(f"admin:{name}", args=args, current_app=self.admin_site.name)

    def _render_editor(self, request, editor, *, can_edit=True, error="", status=200, edit_token=""):
        task = editor.task
        request.current_app = self.admin_site.name
        context = {
            **self.admin_site.each_context(request),
            "title": str(task) if task is not None else "Добавление общего задания",
            "task": task,
            "editor": editor,
            "can_edit": can_edit,
            "transport_error": error,
            "edit_token": request.POST.get("edit_token", "") if request.method == "POST" else edit_token,
            "csrf_cookie": (
                settings.CSRF_COOKIE_NAME
                if not settings.CSRF_COOKIE_HTTPONLY and not settings.CSRF_USE_SESSIONS else ""
            ),
            "task_list_url": (
                self._url("bank_task_changelist") if self.has_view_permission(request) else ""
            ),
            "image_sources": {
                slot: self._url("bank_task_image", args=[task.pk, slot])
                for slot in task.asset_links.values_list("slot", flat=True)
            } if task is not None else {},
        }
        return TemplateResponse(request, "admin/bank/task/editor.html", context, status=status)
