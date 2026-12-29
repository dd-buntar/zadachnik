from collections.abc import Mapping

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Count, Q

from .edit_state import (
    issue_version, require_task_edit_token, require_template_edit_token, template_edit_token,
)

from accounts import AccessDenied, AccessReason, require_access_for_update

from .asset_files import _remove_failed_uploads, _store_images, open_asset
from .models import Asset, Task, TaskAsset, Template, TemplateItem, Topic
from .validators import (
    ID_PATTERN,
    validate_task_definition,
    validate_task_metadata,
)

PRIVATE_TASK_ACTION = "bank.tasks.private.manage"
SHARED_TASK_ACTION = "bank.tasks.shared.manage"


def _lock_actor(actor, *, admin_permission=None):
    if admin_permission is not None:
        context = require_access_for_update(actor, SHARED_TASK_ACTION)
        if not context.user.has_perm(admin_permission):
            raise PermissionDenied
        return context
    role = getattr(actor, "role", None)
    action = SHARED_TASK_ACTION if role == "admin" else PRIVATE_TASK_ACTION
    return require_access_for_update(actor, action)


def _lock_task(context, task_id):
    if type(task_id) is not int or task_id <= 0:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    owner_id = context.user.pk if context.role == "teacher" else None
    task = Task.objects.select_for_update().filter(pk=task_id, owner_id=owner_id).first()
    if task is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    return task


def _validate_topic(topic):
    if not isinstance(topic, Topic) or topic.pk is None:
        raise ValidationError({"topic": "Выберите сохранённую тему."})


def _prepare_attachments(card, *, assets, images):
    assets = {} if assets is None else assets
    images = {} if images is None else images
    if not isinstance(assets, Mapping) or not isinstance(images, Mapping):
        raise ValidationError({"assets": "Иллюстрации должны быть переданы по меткам."})

    errors = []
    for slot in assets:
        if not isinstance(slot, str) or ID_PATTERN.fullmatch(slot) is None:
            errors.append(f"assets: недопустимая метка {slot!r}.")
        asset = assets[slot]
        if not isinstance(asset, Asset) or type(asset.pk) is not int or asset.pk <= 0:
            errors.append(f"assets.{slot}: требуется сохранённая иллюстрация.")
    for slot in images:
        if not isinstance(slot, str) or ID_PATTERN.fullmatch(slot) is None:
            errors.append(f"images: недопустимая метка {slot!r}.")
    overlap = sorted(set(assets) & set(images), key=_slot_sort_key)
    for slot in overlap:
        errors.append(f"{slot}: иллюстрация указана одновременно как готовая и новая.")

    provided = set(assets) | set(images)
    missing = sorted(card.image_slots - provided, key=_slot_sort_key)
    for slot in missing:
        errors.append(f"{slot}: для метки изображения не передан файл или иллюстрация.")
    extra = sorted(provided - card.image_slots, key=_slot_sort_key)
    for slot in extra:
        errors.append(f"{slot}: метка отсутствует в содержимом карточки.")
    if errors:
        raise ValidationError({"assets": errors})
    return {slot: asset.pk for slot, asset in assets.items()}, dict(images)


def _slot_sort_key(value):
    return (isinstance(value, str), str(value))


def _ensure_assets_accessible(assets, *, actor_id):
    if not assets:
        return
    asset_ids = set(assets.values())
    visible_ids = set(
        TaskAsset.objects.select_for_update(of=("self",))
        .filter(Q(task__owner__isnull=True) | Q(task__owner_id=actor_id), asset_id__in=asset_ids)
        .order_by("pk").values_list("asset_id", flat=True)
    )
    if visible_ids != asset_ids:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)


def _save_card(task, card, existing_assets, image_files, stored_keys):
    expected = existing_assets | _store_images(image_files, stored_keys)
    task._save_card()
    links = TaskAsset.objects.filter(task=task)
    retained = set()
    for link in links.select_for_update().order_by("pk"):
        if expected.get(link.slot) == link.asset_id:
            retained.add(link.slot)
        else:
            link._unlink()
    for slot in sorted(expected.keys() - retained):
        TaskAsset(task=task, asset_id=expected[slot], slot=slot)._insert()
    actual = dict(links.values_list("slot", "asset_id"))
    if actual.keys() != card.image_slots or actual != expected:
        raise ValidationError({"assets": "Иллюстрации не соответствуют содержимому карточки."})
    return task


def create_task(
    *,
    actor,
    topic,
    grade,
    kind,
    source,
    difficulty,
    max_points,
    content,
    key,
    assets=None,
    images=None,
    admin_only=False,
):
    """Create a personal teacher card or a shared card of an administrator."""
    metadata = validate_task_metadata(
        kind=kind,
        grade=grade,
        source=source,
        difficulty=difficulty,
        max_points=max_points,
    )
    card = validate_task_definition(kind=kind, content=content, key=key)
    _validate_topic(topic)
    existing_assets, image_files = _prepare_attachments(
        card, assets=assets, images=images
    )

    stored_keys = []
    try:
        with transaction.atomic(durable=admin_only):
            context = _lock_actor(
                actor, admin_permission="bank.add_task" if admin_only else None
            )
            owner_id = context.user.pk if context.role == "teacher" else None
            _ensure_assets_accessible(existing_assets, actor_id=context.user.pk)
            task = Task(
                owner_id=owner_id,
                topic=topic,
                grade=grade,
                kind=kind,
                source=metadata.source,
                difficulty=difficulty,
                max_points=max_points,
                content=card.content,
                key=card.key,
            )
            return _save_card(task, card, existing_assets, image_files, stored_keys)
    except Exception:
        _remove_failed_uploads(stored_keys)
        raise


def update_task(
    *,
    actor,
    task_id,
    topic,
    grade,
    kind,
    source,
    difficulty,
    max_points,
    content,
    key,
    assets=None,
    images=None,
    admin_only=False,
    edit_token=None,
):
    """Replace the editable card content and exact asset links atomically."""
    metadata = validate_task_metadata(
        kind=kind,
        grade=grade,
        source=source,
        difficulty=difficulty,
        max_points=max_points,
    )
    card = validate_task_definition(kind=kind, content=content, key=key)
    _validate_topic(topic)
    existing_assets, image_files = _prepare_attachments(
        card, assets=assets, images=images
    )

    stored_keys = []
    try:
        with transaction.atomic(durable=admin_only):
            context = _lock_actor(
                actor, admin_permission="bank.change_task" if admin_only else None
            )
            task = _lock_task(context, task_id)
            if admin_only:
                require_task_edit_token(task, edit_token)
            _ensure_assets_accessible(existing_assets, actor_id=context.user.pk)

            task.topic = topic
            task.grade = grade
            task.kind = kind
            task.source = metadata.source
            task.difficulty = difficulty
            task.max_points = max_points
            task.content = card.content
            task.key = card.key
            return _save_card(task, card, existing_assets, image_files, stored_keys)
    except Exception:
        _remove_failed_uploads(stored_keys)
        raise


def delete_task(*, actor, task_id):
    """Удалить доступную для изменения карточку вместе с её связями."""
    with transaction.atomic():
        task = _lock_task(_lock_actor(actor), task_id)
        return task._delete_card()


def _is_object_id(value):
    return type(value) is int and 0 < value <= 2**63 - 1


@transaction.atomic
def create_template(*, actor, title, description, direction, kind, task_ids):
    """Создать личный шаблон и вернуть его ID; task_ids задаёт порядок."""
    context = require_access_for_update(actor, PRIVATE_TASK_ACTION)
    _validate_template(title, description, direction, kind, task_ids)
    _lock_template_tasks(context.user, task_ids)
    template = Template(
        owner=context.user, title=title.strip(), description=description,
        direction=direction, kind=kind,
    )
    template._insert()
    _insert_template_items(template, task_ids)
    return template.pk


def _validate_template(title, description, direction, kind, task_ids):
    errors = {}
    if not isinstance(title, str) or not title.strip():
        errors["title"] = "Укажите название работы."
    if not isinstance(description, str):
        errors["description"] = "Описание должно быть строкой."
    if direction not in Task.Exam.values:
        errors["direction"] = "Укажите допустимое направление."
    if kind not in Template.Kind.values:
        errors["kind"] = "Укажите допустимый вид работы."
    if not isinstance(task_ids, (list, tuple)) or not task_ids:
        errors["task_ids"] = "Добавьте хотя бы одно задание."
    elif not all(_is_object_id(task_id) for task_id in task_ids):
        errors["task_ids"] = "Укажите допустимые идентификаторы заданий."
    elif len(set(task_ids)) != len(task_ids):
        errors["task_ids"] = "Задание нельзя добавить в шаблон дважды."
    if errors:
        raise ValidationError(errors)


def _template_tasks_for_update(teacher, task_ids):
    return Task.objects.select_for_update().filter(
        Q(owner__isnull=True) | Q(owner_id=teacher.pk), pk__in=task_ids,
    ).order_by("pk")


def _lock_template_tasks(teacher, task_ids):
    locked_ids = list(_template_tasks_for_update(teacher, task_ids).values_list("pk", flat=True))
    if len(locked_ids) != len(task_ids):
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)


def _insert_template_items(template, task_ids):
    for position, task_id in enumerate(task_ids, start=1):
        TemplateItem(template=template, task_id=task_id, position=position)._insert()


_TEMPLATE_FIELDS = ("id", "title", "description", "direction", "kind")


def _owned_template(teacher, template_id):
    if not _is_object_id(template_id):
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    return Template.objects.filter(pk=template_id, owner_id=teacher.pk)


@transaction.atomic
def list_templates(*, actor):
    """Вернуть только личные шаблоны учителя с количеством заданий."""
    context = require_access_for_update(actor, PRIVATE_TASK_ACTION)
    return list(
        Template.objects.filter(owner_id=context.user.pk)
        .annotate(task_count=Count("items")).order_by("title", "pk")
    )


@transaction.atomic
def get_template(*, actor, template_id, include_edit_token=False):
    """Вернуть реквизиты и упорядоченные ссылки на задания личного шаблона."""
    context = require_access_for_update(actor, PRIVATE_TASK_ACTION)
    template = _owned_template(context.user, template_id).values(*_TEMPLATE_FIELDS).first()
    if template is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)

    items = list(TemplateItem.objects.filter(template_id=template_id).order_by("position").values(
        "position", "task_id", "task__owner_id", "task__topic_id", "task__topic__name",
    ))
    topics = {}
    for item in items:
        if item.pop("task__owner_id") not in (None, context.user.pk):
            raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
        topic_id = item.pop("task__topic_id")
        topic_name = item.pop("task__topic__name")
        topics[topic_id] = {"id": topic_id, "name": topic_name}
    result = {**template, "items": items, "topics": list(topics.values())}
    if include_edit_token:
        result["edit_token"] = template_edit_token(template, items)
    return result


@transaction.atomic
def get_issue_preview(*, actor, template_id):
    """Project a consistent bank state onto the fields needed for the preview."""
    snapshot = _locked_issue_snapshot(actor, template_id)
    header = snapshot["header"]
    items = snapshot["items"]
    return {
        "template": {
            "id": snapshot["template_id"],
            "title": header["title"],
            "description": header["description"],
            "direction": header["direction"],
            "kind": header["kind"],
            "task_count": len(items),
        },
        "version": issue_version(actor.pk, snapshot),
        "items": [
            {
                "max_points": item["max_points"],
                "proof_without_final_answer": (
                    item["kind"] == Task.Kind.EXTENDED
                    and item["snapshot"]["content"]["has_final_answer"] is False
                ),
            }
            for item in items
        ],
    }


def get_issue_snapshot(*, actor, template_id):
    """Prepare a server-only snapshot; persist it before the caller's transaction ends."""
    if not connection.in_atomic_block:
        raise RuntimeError("Для снимка выдачи требуется внешняя транзакция.")
    return _locked_issue_snapshot(actor, template_id)


def _locked_issue_snapshot(actor, template_id):
    context = require_access_for_update(actor, PRIVATE_TASK_ACTION)
    template = _owned_template(context.user, template_id).select_for_update().first()
    if template is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)

    items = list(template.items.select_for_update().order_by("position"))
    task_ids = [item.task_id for item in items]
    _validate_template(template.title, template.description, template.direction, template.kind, task_ids)
    tasks = {task.pk: task for task in _template_tasks_for_update(context.user, task_ids)}
    if len(tasks) != len(task_ids):
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)

    # Keep names and files stable without blocking other inserts that only reference them.
    topic_ids = {task.topic_id for task in tasks.values()}
    topics = dict(
        Topic.objects.select_for_update(no_key=True).filter(pk__in=topic_ids)
        .order_by("pk").values_list("pk", "name")
    )
    attachments = {task_id: {} for task_id in task_ids}
    links = TaskAsset.objects.select_for_update().filter(task_id__in=task_ids).order_by("pk")
    asset_ids = set()
    for link in links:
        attachments[link.task_id][link.slot] = link.asset_id
        asset_ids.add(link.asset_id)
    assets = Asset.objects.select_for_update(no_key=True).filter(pk__in=asset_ids).order_by("pk")
    for asset in assets:
        _check_issue_file(asset)

    header = {
        "version": 1,
        "title": template.title,
        "description": template.description,
        "direction": template.direction,
        "kind": template.kind,
    }
    used_topics = {}
    numbers = []
    for item in items:
        task = tasks[item.task_id]
        topic_name = topics[task.topic_id]
        used_topics[task.topic_id] = {"id": task.topic_id, "name": topic_name}
        numbers.append(_issue_item(item.position, task, topic_name, attachments[task.pk]))
    header["topics"] = list(used_topics.values())
    return {"template_id": template.pk, "header": header, "items": numbers}


def _check_issue_file(asset):
    try:
        with open_asset(asset) as file:
            if file.read(1):
                return
    except OSError:
        pass
    raise ValidationError({"assets": "Файл иллюстрации недоступен."})


def _issue_item(position, task, topic_name, attachments):
    try:
        metadata = validate_task_metadata(
            kind=task.kind, grade=task.grade, source=task.source,
            difficulty=task.difficulty, max_points=task.max_points,
        )
        card = validate_task_definition(kind=task.kind, content=task.content, key=task.key)
    except ValidationError:
        raise ValidationError({"task_ids": "Карточка не прошла проверку перед выдачей."}) from None
    if attachments.keys() != card.image_slots:
        raise ValidationError({"assets": "Иллюстрации не соответствуют содержимому карточки."})
    return {
        "position": position,
        "task_id": task.pk,
        "topic_id": task.topic_id,
        "kind": task.kind,
        "max_points": task.max_points,
        "snapshot": {
            "content": card.content,
            "grade": task.grade,
            "exam": task.exam.value,
            "source": metadata.source,
            "difficulty": task.difficulty,
            "topic_name": topic_name,
        },
        "key": card.key,
        "assets": attachments,
    }


@transaction.atomic
def update_template(*, actor, template_id, title, description, direction, kind, task_ids, edit_token):
    """Атомарно заменить реквизиты и состав, сохранив владельца и ID."""
    context = require_access_for_update(actor, PRIVATE_TASK_ACTION)
    template = _owned_template(context.user, template_id).select_for_update().first()
    if template is None:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    items = list(template.items.select_for_update().order_by("position"))
    fields = {field: getattr(template, field) for field in _TEMPLATE_FIELDS}
    require_template_edit_token(
        fields, [{"position": item.position, "task_id": item.task_id} for item in items], edit_token,
    )
    _validate_template(title, description, direction, kind, task_ids)
    _lock_template_tasks(context.user, task_ids)

    template.title = title.strip()
    template.description = description
    template.direction = direction
    template.kind = kind
    template._save_details()
    if [item.task_id for item in items] != list(task_ids):
        for item in items:
            item._unlink()
        _insert_template_items(template, task_ids)
    return template.pk
