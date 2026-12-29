from django.conf import settings
from django.db import models

from bank.models import Task
from bank.validators import ID_PATTERN


class Operation(models.Model):
    class Kind(models.TextChoices):
        ISSUE = "issue", "Выдача"
        CHECK_ANSWER = "check_answer", "Проверка ответа"
        SAVE_DRAFT = "save_draft", "Сохранение черновика"
        CHANGE_DEADLINE = "change_deadline", "Изменение срока"

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.TextField(choices=Kind.choices)
    request_id = models.UUIDField()
    payload_hash = models.TextField()
    result = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["actor", "kind", "request_id"], name="work_operation_unique_request",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=["issue", "check_answer", "save_draft", "change_deadline"]),
                name="work_operation_kind_valid",
            ),
        ]


class Assignment(models.Model):
    class Status(models.TextChoices):
        ISSUED = "issued", "Выдано"
        IN_PROGRESS = "in_progress", "В процессе"
        SUBMITTED = "submitted", "Сдано"
        RESUBMITTED = "resubmitted", "Сдано повторно"
        UNDER_REVIEW = "under_review", "На проверке у учителя"
        RETURNED = "returned", "На доработке"
        REVIEWED = "reviewed", "Проверено"

    student = models.ForeignKey("accounts.Student", on_delete=models.PROTECT)
    template = models.ForeignKey("bank.Template", on_delete=models.SET_NULL, null=True, blank=True)
    issue = models.ForeignKey(Operation, on_delete=models.PROTECT)
    header = models.JSONField()
    issued_at = models.DateTimeField()
    status = models.TextField(choices=Status.choices, default=Status.ISSUED)
    attempt_limit = models.IntegerField(null=True, blank=True)
    pages_required = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["issue", "student"], name="work_assignment_unique_recipient",
            ),
            models.CheckConstraint(
                condition=models.Q(attempt_limit__isnull=True) | models.Q(attempt_limit__in=[1, 2, 3]),
                name="work_assignment_attempt_limit_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=[
                    "issued", "in_progress", "submitted", "resubmitted",
                    "under_review", "returned", "reviewed",
                ]),
                name="work_assignment_status_valid",
            ),
        ]


class Item(models.Model):
    assignment = models.ForeignKey(Assignment, on_delete=models.PROTECT)
    task = models.ForeignKey("bank.Task", on_delete=models.SET_NULL, null=True, blank=True)
    position = models.IntegerField()
    topic = models.ForeignKey("bank.Topic", on_delete=models.PROTECT)
    kind = models.TextField(choices=Task.Kind.choices)
    max_points = models.IntegerField()
    snapshot = models.JSONField()
    key = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "position"], name="work_item_unique_position",
            ),
            models.CheckConstraint(
                condition=models.Q(position__gte=1), name="work_item_position_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(max_points__gte=1), name="work_item_max_points_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=Task.Kind.values), name="work_item_kind_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(kind=Task.Kind.EXTENDED) | models.Q(key__isnull=False),
                name="work_item_key_required",
            ),
        ]


class ItemAsset(models.Model):
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    asset = models.ForeignKey("bank.Asset", on_delete=models.PROTECT)
    slot = models.TextField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["item", "slot"], name="work_itemasset_unique_slot"),
            models.CheckConstraint(
                condition=models.Q(slot__regex=ID_PATTERN.pattern), name="work_itemasset_slot_valid",
            ),
        ]


class Stage(models.Model):
    assignment = models.ForeignKey(Assignment, on_delete=models.PROTECT)
    number = models.IntegerField()
    pages_version = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "number"], name="work_stage_unique_number",
            ),
            models.CheckConstraint(
                condition=models.Q(number__gte=1), name="work_stage_number_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(pages_version__gte=0), name="work_stage_pages_version_nonnegative",
            ),
        ]


class Deadline(models.Model):
    stage = models.ForeignKey(Stage, on_delete=models.PROTECT)
    revision = models.IntegerField()
    due_on = models.DateField(null=True, blank=True)
    changed_at = models.DateTimeField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["stage", "revision"], name="work_deadline_unique_revision",
            ),
            models.CheckConstraint(
                condition=models.Q(revision__gte=1), name="work_deadline_revision_positive",
            ),
        ]


class Answer(models.Model):
    class State(models.TextChoices):
        OPEN = "open", "Открыт"
        CORRECT = "correct", "Верен"
        EXHAUSTED = "exhausted", "Попытки исчерпаны"
        SKIPPED = "skipped", "Пропущен"
        COMPLETED = "completed", "Решение закончено"

    stage = models.ForeignKey(Stage, on_delete=models.PROTECT)
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    value = models.JSONField(null=True, blank=True)
    state = models.TextField(choices=State.choices, default=State.OPEN)
    version = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["stage", "item"], name="work_answer_unique_item"),
            models.CheckConstraint(
                condition=models.Q(state__in=["open", "correct", "exhausted", "skipped", "completed"]),
                name="work_answer_state_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=0), name="work_answer_version_nonnegative",
            ),
        ]


class Attempt(models.Model):
    answer = models.ForeignKey(Answer, on_delete=models.PROTECT)
    ordinal = models.IntegerField()
    operation = models.ForeignKey(Operation, on_delete=models.PROTECT)
    correct = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["answer", "ordinal"], name="work_attempt_unique_ordinal"),
            models.UniqueConstraint(fields=["answer", "operation"], name="work_attempt_unique_operation"),
            models.CheckConstraint(condition=models.Q(ordinal__gte=1), name="work_attempt_ordinal_positive"),
        ]
