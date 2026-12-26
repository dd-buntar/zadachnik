from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from accounts import AccessAction, AccessDenied, require_access_for_update
from accounts.admin import admin_site

from .models import Topic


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
