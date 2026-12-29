from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import NotSupportedError, models, router
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from .validators import ID_PATTERN, validate_task_definition, validate_task_metadata


class Topic(models.Model):
    name = models.TextField("название", unique=True)

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(name="") & ~models.Q(name__regex=r"^\s|\s$"),
                name="bank_topic_name_nonempty",
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *, force_insert=False, force_update=False, using=None, update_fields=None):
        if update_fields is not None and not update_fields:
            return
        using = using or router.db_for_write(type(self), instance=self)
        if update_fields is None or "name" in update_fields:
            if not isinstance(self.name, str):
                raise ValidationError({"name": "Название темы должно быть строкой."})
            self.name = self.name.strip()
            if not self.name:
                raise ValidationError({"name": "Укажите название темы."})
        return super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


def _deny_direct_write(*args, **kwargs):
    raise NotSupportedError("Изменяйте учебные материалы через сервисы банка.")


class _BankQuerySet(models.QuerySet):
    update = bulk_update = bulk_create = update_or_create = _deny_direct_write
    delete = _deny_direct_write


class Task(models.Model):
    class Kind(models.TextChoices):
        NUMBER = "number", "Числовой ответ"
        CHOICE = "choice", "Одиночный выбор"
        MATCHING = "matching", "Соответствие"
        EXTENDED = "extended", "Развёрнутая задача"

    class Exam(models.TextChoices):
        OGE = "oge", "ОГЭ"
        EGE = "ege", "ЕГЭ"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_tasks",
        null=True,
        blank=True,
        verbose_name="владелец",
    )
    topic = models.ForeignKey(
        Topic,
        on_delete=models.PROTECT,
        related_name="tasks",
        verbose_name="тема",
    )
    grade = models.IntegerField("класс")
    kind = models.CharField("тип задания", max_length=16, choices=Kind.choices)
    source = models.TextField("источник")
    difficulty = models.IntegerField("сложность")
    max_points = models.IntegerField("максимум баллов")
    content = models.JSONField("содержимое")
    key = models.JSONField("правильный ответ", null=True, blank=True)

    objects = _BankQuerySet.as_manager()
    save = delete = _deny_direct_write

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(grade__in=[9, 11]),
                name="bank_task_grade_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=["number", "choice", "matching", "extended"]),
                name="bank_task_kind_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(difficulty__gte=1, difficulty__lte=5),
                name="bank_task_difficulty_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(kind="extended", max_points__gt=0)
                    | (
                        models.Q(kind__in=["number", "choice", "matching"])
                        & models.Q(max_points=1)
                    )
                ),
                name="bank_task_points_valid",
            ),
            models.CheckConstraint(
                condition=~models.Q(source="") & ~models.Q(source__regex=r"^\s|\s$"),
                name="bank_task_source_nonempty",
            ),
            models.CheckConstraint(
                condition=models.Q(kind="extended") | models.Q(key__isnull=False),
                name="bank_task_key_required",
            ),
        ]
        indexes = [
            models.Index(
                fields=["topic", "grade", "kind"],
                name="bank_task_topic_grade_kind_idx",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} #{self.pk}"

    @property
    def exam(self):
        return self.Exam.OGE if self.grade == 9 else self.Exam.EGE

    def clean(self):
        metadata = validate_task_metadata(
            kind=self.kind,
            grade=self.grade,
            source=self.source,
            difficulty=self.difficulty,
            max_points=self.max_points,
        )
        card = validate_task_definition(
            kind=self.kind, content=self.content, key=self.key
        )
        self.source = metadata.source
        self.content = card.content
        self.key = card.key

    def _save_card(self):
        # Сервис передаёт новую или полностью прочитанную под блокировкой карточку.
        self.clean()
        super().save(force_insert=self._state.adding, force_update=not self._state.adding)

    def _delete_card(self):
        return super().delete()


class Asset(models.Model):
    class MediaType(models.TextChoices):
        JPEG = "image/jpeg", "JPEG"
        PNG = "image/png", "PNG"

    storage_key = models.TextField("ключ хранения", unique=True)
    media_type = models.CharField("тип содержимого", max_length=16, choices=MediaType.choices)

    objects = _BankQuerySet.as_manager()
    save = _deny_direct_write

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(media_type__in=["image/jpeg", "image/png"]),
                name="bank_asset_media_type_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(storage_key__regex=r"^bank/assets/[A-Za-z0-9][A-Za-z0-9._/-]*$")
                    & ~models.Q(storage_key__contains="..")
                ),
                name="bank_asset_storage_key_valid",
            ),
        ]

    def __str__(self):
        return self.storage_key

    def _insert(self):
        super().save(force_insert=True)


@receiver(pre_delete, sender=Asset)
def _protect_unlinked_asset(sender, **kwargs):
    # Для используемой иллюстрации сначала срабатывает штатный PROTECT.
    # Оставшиеся после смены карточки Asset также сохраняем.
    _deny_direct_write()


class TaskAsset(models.Model):
    task = models.ForeignKey(
        Task,
        on_delete=models.CASCADE,
        related_name="asset_links",
        verbose_name="задание",
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        related_name="task_links",
        verbose_name="иллюстрация",
    )
    slot = models.CharField("метка", max_length=64)

    objects = _BankQuerySet.as_manager()
    save = delete = _deny_direct_write

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.UniqueConstraint(
                fields=["task", "slot"],
                name="bank_taskasset_unique_slot",
            ),
            models.CheckConstraint(
                condition=models.Q(slot__regex=r"^[a-z][a-z0-9_]{0,63}$"),
                name="bank_taskasset_slot_valid",
            ),
        ]

    def clean(self):
        if not isinstance(self.slot, str) or ID_PATTERN.fullmatch(self.slot) is None:
            raise ValidationError(
                {"slot": "Недопустимая метка изображения."}
            )

    def _insert(self):
        self.clean()
        super().save(force_insert=True)

    def _unlink(self):
        super().delete()


class Template(models.Model):
    class Kind(models.TextChoices):
        THEMATIC = "thematic", "Тематическая работа"
        REVISION = "revision", "Повторение"
        EXAM_VARIANT = "exam_variant", "Экзаменационный вариант"
        MIXED = "mixed", "Смешанная работа"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_templates",
        null=True,
        blank=True,
        verbose_name="владелец",
    )
    title = models.TextField("название")
    description = models.TextField("описание", blank=True)
    direction = models.CharField("направление", max_length=3, choices=Task.Exam.choices)
    kind = models.CharField("вид работы", max_length=16, choices=Kind.choices)

    objects = _BankQuerySet.as_manager()
    save = _deny_direct_write

    class Meta:
        base_manager_name = "objects"

    def _insert(self):
        super().save(force_insert=True)

    def _save_details(self):
        super().save(update_fields=["title", "description", "direction", "kind"])


class TemplateItem(models.Model):
    template = models.ForeignKey(
        Template, on_delete=models.CASCADE, related_name="items", verbose_name="шаблон",
    )
    task = models.ForeignKey(
        Task, on_delete=models.PROTECT, related_name="template_items", verbose_name="задание",
    )
    position = models.IntegerField("позиция")

    objects = _BankQuerySet.as_manager()
    save = delete = _deny_direct_write

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.UniqueConstraint(fields=["template", "task"], name="bank_templateitem_unique_task"),
            models.UniqueConstraint(fields=["template", "position"], name="bank_templateitem_unique_position"),
            models.CheckConstraint(condition=models.Q(position__gte=1), name="bank_templateitem_position_positive"),
        ]

    def _insert(self):
        super().save(force_insert=True)

    def _unlink(self):
        super().delete()
