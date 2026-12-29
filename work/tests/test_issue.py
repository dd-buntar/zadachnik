from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from queue import Queue
from threading import Event
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase

from accounts import AccessDenied, AccessReason
from accounts.models import Student, User
from bank import create_task, get_issue_snapshot, update_task
from bank.asset_files import open_asset, reconcile_files
from bank.models import TaskAsset, Topic
from bank.services import create_template, get_template, update_template
from bank.tests.card_examples import NUMBER_CARD, PROOF_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.validators import validate_task_definition
from work import issue
from work.models import Answer, Assignment, Deadline, Item, ItemAsset, Operation, Stage


class IssueTests(TemporaryStorageMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = self.make_teacher("teacher")
        self.other_teacher = self.make_teacher("other-teacher")
        self.first = self.make_student("student-a", self.teacher)
        self.second = self.make_student("student-b", self.teacher, grade=11)
        self.foreign = self.make_student("student-c", self.other_teacher)
        self.topic = Topic.objects.create(name="Алгебра")
        self.figure = make_image()
        self.card = card_copy(NUMBER_CARD)
        self.card["content"]["statement"] = [{"type": "image", "slot": "figure", "alt": "График"}]
        self.task = self.make_task(self.card, images={"figure": uploaded(self.figure)})
        self.proof = self.make_task(PROOF_CARD, grade=11, max_points=2)
        self.template_id = self.make_template(self.proof, self.task)
        self.request_id = uuid4()

    def make_teacher(self, username):
        return User.objects.create_user(username, f"{username}@example.org", role=User.Role.TEACHER)

    def make_student(self, username, teacher, *, grade=9):
        user = User.objects.create_user(username, role=User.Role.STUDENT)
        return Student.objects.create(user=user, teacher=teacher, initial="А", grade=grade)

    def make_task(self, card, **overrides):
        slots = validate_task_definition(**card).image_slots
        fields = {
            "actor": self.teacher, "topic": self.topic, "grade": 9,
            "source": "Источник", "difficulty": 2, "max_points": 1,
            "images": {slot: uploaded(make_image()) for slot in slots},
            **card_copy(card),
        }
        return create_task(**(fields | overrides))

    def make_template(self, *tasks, actor=None):
        return create_template(
            actor=actor or self.teacher, title="Шаблон", description="Описание",
            direction="oge", kind="mixed", task_ids=[task.pk for task in tasks],
        )

    def issue(self, **overrides):
        fields = {
            "actor": self.teacher, "template_id": self.template_id,
            "student_ids": [self.first.pk, self.second.pk], "attempt_limit": None,
            "pages_required": False, "due_on": None, "request_id": self.request_id,
        }
        return issue(**(fields | overrides))

    def assert_no_issuance(self):
        for model in (Operation, Assignment, Item, ItemAsset, Stage, Deadline, Answer):
            self.assertFalse(model.objects.exists(), model.__name__)

    def test_multiple_independent_assignments_with_the_same_mixed_snapshot(self):
        due_on = date(2027, 1, 2)
        now = datetime(2026, 12, 31, 21, 0, tzinfo=timezone.utc)
        with patch("work.services.get_issue_snapshot", wraps=get_issue_snapshot) as snapshot:
            with patch("work.services.timezone.now", return_value=now):
                result = self.issue(pages_required=True, due_on=due_on, attempt_limit=3)
        snapshot.assert_called_once_with(actor=self.teacher, template_id=self.template_id)
        first, second = Assignment.objects.order_by("student_id")
        self.assertEqual(result, {"assignment_ids": [first.pk, second.pk]})
        self.assertEqual(Operation.objects.get().result, result)
        self.assertEqual((first.student_id, second.student_id), (self.first.pk, self.second.pk))
        self.assertEqual(first.header, second.header)
        self.assertEqual(first.header["direction"], "oge")
        first_items = list(Item.objects.filter(assignment=first).order_by("position"))
        second_items = list(Item.objects.filter(assignment=second).order_by("position"))
        for assignment, items in ((first, first_items), (second, second_items)):
            self.assertEqual(assignment.status, Assignment.Status.ISSUED)
            self.assertEqual(assignment.issued_at, now)
            self.assertTrue(assignment.pages_required)
            self.assertEqual(assignment.attempt_limit, 3)
            self.assertEqual([(item.position, item.task_id) for item in items], [
                (1, self.proof.pk), (2, self.task.pk),
            ])
            self.assertEqual((items[0].snapshot["exam"], items[1].snapshot["exam"]), ("ege", "oge"))
            self.assertEqual(items[0].max_points, 2)
            self.assertIsNone(items[0].key)
            self.assertEqual(items[1].key, self.card["key"])
            stage = Stage.objects.get(assignment=assignment)
            self.assertEqual((stage.number, stage.pages_version), (1, 0))
            deadline = Deadline.objects.get(stage=stage)
            self.assertEqual(
                (deadline.revision, deadline.due_on, deadline.actor_id, deadline.changed_at),
                (1, due_on, self.teacher.pk, now),
            )
            answers = Answer.objects.filter(stage=stage).order_by("item__position")
            self.assertEqual(list(answers.values_list("item_id", "state", "version", "value")), [
                (item.pk, Answer.State.OPEN, 0, None) for item in items
            ])
        for left, right in zip(first_items, second_items, strict=True):
            self.assertNotEqual(left.pk, right.pk)
            self.assertEqual(left.snapshot, right.snapshot)
            self.assertEqual(left.key, right.key)
            self.assertEqual(
                dict(left.itemasset_set.values_list("slot", "asset_id")),
                dict(right.itemasset_set.values_list("slot", "asset_id")),
            )
        self.assertEqual(ItemAsset.objects.count(), 6)

    def test_settings_validate_and_moscow_date_changes_at_midnight(self):
        moscow_last_day = date(2026, 12, 31)
        before_midnight = datetime(2026, 12, 31, 20, 59, 59, tzinfo=timezone.utc)
        midnight = datetime(2026, 12, 31, 21, tzinfo=timezone.utc)
        with patch("work.services.timezone.now", return_value=before_midnight):
            first = self.issue(attempt_limit=1, due_on=moscow_last_day)
        with patch("work.services.timezone.now", return_value=midnight):
            self.assertEqual(self.issue(attempt_limit=1, due_on=moscow_last_day), first)
            with self.assertRaises(ValidationError) as old_date:
                self.issue(attempt_limit=1, due_on=moscow_last_day, request_id=uuid4())
            self.assertIn("due_on", old_date.exception.error_dict)
            second = self.issue(attempt_limit=2, request_id=uuid4())
            third = self.issue(request_id=uuid4(), due_on=date(2027, 1, 1))

        for result, limit, due_on in ((second, 2, None), (third, None, date(2027, 1, 1))):
            assignment = Assignment.objects.get(pk=result["assignment_ids"][0])
            self.assertFalse(assignment.pages_required)
            self.assertEqual(assignment.attempt_limit, limit)
            deadline = Deadline.objects.get(stage__assignment=assignment)
            self.assertEqual((deadline.revision, deadline.due_on), (1, due_on))
        self.assertEqual(Operation.objects.count(), 3)

    def test_rejects_bad_inputs(self):
        for invalid in (
            {"student_ids": []}, {"student_ids": [True]}, {"attempt_limit": 0},
            {"attempt_limit": 4}, {"attempt_limit": True}, {"attempt_limit": 1.0},
            {"pages_required": 1}, {"due_on": datetime(2027, 1, 1, tzinfo=timezone.utc)},
            {"request_id": str(self.request_id)},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                self.issue(**invalid)
        self.assert_no_issuance()

    def test_rejects_foreign_or_missing_recipient_and_foreign_template(self):
        foreign_template = self.make_template(
            self.make_task(NUMBER_CARD, actor=self.other_teacher), actor=self.other_teacher,
        )
        for overrides in (
            {"student_ids": [self.first.pk, self.foreign.pk]},
            {"student_ids": [self.first.pk, self.foreign.pk + 100]},
            {"template_id": foreign_template},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(AccessDenied) as caught:
                    self.issue(**overrides)
                self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)
                self.assert_no_issuance()

    def test_rechecks_current_teacher_and_result_access_on_replay(self):
        result = self.issue()
        teacher = User.objects.filter(pk=self.teacher.pk)
        teacher.update(is_active=False)
        with self.assertRaises(AccessDenied) as inactive:
            self.issue()
        self.assertEqual(inactive.exception.reason, AccessReason.ACCOUNT_INACTIVE)
        teacher.update(is_active=True, must_change=True)
        with self.assertRaises(AccessDenied) as must_change:
            self.issue()
        self.assertEqual(must_change.exception.reason, AccessReason.PASSWORD_CHANGE_REQUIRED)
        teacher.update(must_change=False)
        self.assertEqual(self.issue(), result)
        Assignment.objects.filter(pk=result["assignment_ids"][0]).update(student_id=self.foreign.pk)
        with self.assertRaises(AccessDenied) as foreign:
            self.issue()
        self.assertEqual(foreign.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        self.assertEqual(Operation.objects.count(), 1)

    def test_denies_whole_replay_when_one_student_no_longer_belongs_to_teacher(self):
        result = self.issue()
        operation = Operation.objects.values().get()
        assignments = list(Assignment.objects.order_by("student_id").values())
        self.assertEqual(operation["result"], result)
        self.assertEqual([row["student_id"] for row in assignments], [self.first.pk, self.second.pk])

        # Prepare a revoked relationship in the fixture without disabling database constraints.
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE accounts_student SET teacher_id = %s WHERE user_id = %s",
                [self.other_teacher.pk, self.second.pk],
            )
            self.assertEqual(cursor.rowcount, 1)
        self.second.refresh_from_db()
        self.assertEqual(self.second.teacher_id, self.other_teacher.pk)

        with self.assertRaises(AccessDenied) as revoked:
            self.issue()
        self.assertEqual(revoked.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        self.assertEqual(Operation.objects.values().get(), operation)
        self.assertEqual(list(Assignment.objects.order_by("student_id").values()), assignments)

    def test_rolls_back_first_recipient_and_releases_request_on_second_write_failure(self):
        original = Answer.objects.bulk_create

        def fail_second(answers):
            if answers[0].stage.assignment.student_id == self.second.pk:
                self.assertEqual(Assignment.objects.count(), 2)
                self.assertEqual(Item.objects.count(), 4)
                self.assertEqual(Answer.objects.count(), 2)
                raise IntegrityError("Сбой записи ответов второго ученика.")
            return original(answers)

        with patch.object(Answer.objects, "bulk_create", side_effect=fail_second):
            with self.assertRaises(IntegrityError):
                self.issue()
        self.assert_no_issuance()
        self.assertEqual(len(self.issue()["assignment_ids"]), 2)

    def test_replay_normalizes_order_and_duplicates_but_conflicts_on_changed_payload(self):
        result = self.issue(student_ids=[self.second.pk, self.first.pk, self.first.pk])
        other_template_id = self.make_template(self.task)
        with patch("work.services.get_issue_snapshot") as snapshot:
            self.assertEqual(self.issue(student_ids={self.first.pk, self.second.pk}), result)
            for overrides in (
                {"template_id": other_template_id}, {"student_ids": [self.first.pk]},
                {"attempt_limit": 1}, {"pages_required": True}, {"due_on": date(2030, 1, 1)},
            ):
                with self.subTest(overrides=overrides):
                    with self.assertRaises(ValidationError) as conflict:
                        self.issue(**overrides)
                    self.assertEqual(conflict.exception.code, "request_conflict")
        snapshot.assert_not_called()
        self.assertEqual(Operation.objects.get().result, result)
        self.assertEqual(Assignment.objects.count(), 2)
        new = self.issue(request_id=uuid4())
        self.assertTrue(set(new["assignment_ids"]).isdisjoint(result["assignment_ids"]))
        self.assertEqual(Operation.objects.count(), 2)
        self.assertEqual(Assignment.objects.count(), 4)

    def run_concurrent_identical_requests(self, *, rollback_first):
        worker_pid = Queue()

        def second_request():
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '10s'")
                    cursor.execute("SET LOCAL statement_timeout = '15s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    worker_pid.put(cursor.fetchone()[0])
                    return self.issue()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic(), connection.cursor() as cursor:
                first = self.issue()
                future = executor.submit(second_request)
                pid = worker_pid.get(timeout=5)
                deadline = monotonic() + 5
                pause = Event()
                while True:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    if cursor.fetchone()[0]:
                        break
                    if future.done():
                        future.result()
                        self.fail("Повтор завершился до окончания первой транзакции.")
                    self.assertLess(monotonic(), deadline, "Не обнаружено ожидание блокировки.")
                    pause.wait(0.01)
                if rollback_first:
                    transaction.set_rollback(True)
            return first, future.result(timeout=16)

    def assert_saved_issue(self, *results):
        self.assertEqual(Operation.objects.count(), 1)
        operation = Operation.objects.get()
        self.assertEqual(operation.request_id, self.request_id)
        pairs = list(
            Assignment.objects.order_by("student_id").values_list("student_id", "pk"),
        )
        self.assertEqual(len(pairs), 2)
        for result in results:
            self.assertEqual(operation.result, result)
            self.assertEqual(pairs, list(zip(
                (self.first.pk, self.second.pk), result["assignment_ids"], strict=True,
            )))
        self.assertEqual(Stage.objects.count(), 2)
        self.assertEqual(Deadline.objects.count(), 2)
        self.assertEqual(Item.objects.count(), 4)
        self.assertEqual(ItemAsset.objects.count(), 6)
        self.assertEqual(Answer.objects.count(), 4)

    def test_concurrent_identical_requests_use_one_operation_and_one_batch(self):
        first, second = self.run_concurrent_identical_requests(rollback_first=False)
        self.assert_saved_issue(first, second)

    def test_concurrent_retry_creates_one_batch_after_first_request_rolls_back(self):
        first, second = self.run_concurrent_identical_requests(rollback_first=True)
        self.assert_saved_issue(second)
        self.assertFalse(Assignment.objects.filter(pk__in=first["assignment_ids"]).exists())

    def test_old_assignment_and_replay_survive_bank_and_template_edits(self):
        first = self.issue(student_ids=[self.first.pk])
        first_id = first["assignment_ids"][0]
        original_item = Item.objects.get(assignment_id=first_id, task=self.task)
        original_asset = original_item.itemasset_set.get(slot="figure").asset
        updated_card = card_copy(self.card)
        updated_card["key"] = "2"
        updated_card["content"]["statement"][0]["alt"] = "Новый график"
        updated_card["content"]["statement"].append({"type": "text", "value": "Новое условие."})
        updated_card["content"]["solution"] = [{"type": "text", "value": "Новый эталон."}]
        replacement = make_image(size=(30, 12))
        update_task(
            actor=self.teacher, task_id=self.task.pk, topic=self.topic, grade=9,
            source="Источник", difficulty=2, max_points=1, **updated_card,
            images={"figure": uploaded(replacement)},
        )
        token = get_template(actor=self.teacher, template_id=self.template_id, include_edit_token=True)
        update_template(
            actor=self.teacher, template_id=self.template_id, title="Новый заголовок",
            description="", direction="oge", kind="mixed",
            task_ids=[self.task.pk, self.proof.pk], edit_token=token["edit_token"],
        )
        self.assertFalse(TaskAsset.objects.filter(asset=original_asset).exists())
        self.assertEqual(list(reconcile_files(delete=True)), [])
        old = Assignment.objects.get(pk=first_id)
        self.assertEqual(old.header["title"], "Шаблон")
        self.assertEqual(list(Item.objects.filter(assignment=old).order_by("position").values_list(
            "task_id", flat=True,
        )), [self.proof.pk, self.task.pk])
        original_item.refresh_from_db()
        self.assertEqual(original_item.snapshot["content"], self.card["content"])
        self.assertEqual(original_item.key, self.card["key"])
        with open_asset(original_item.itemasset_set.get(slot="figure").asset) as file:
            self.assertEqual(file.read(), self.figure)
        with patch("work.services.get_issue_snapshot") as snapshot:
            self.assertEqual(self.issue(student_ids=[self.first.pk]), first)
        snapshot.assert_not_called()

        new = self.issue(student_ids=[self.first.pk], request_id=uuid4())
        assigned = Assignment.objects.get(pk=new["assignment_ids"][0])
        self.assertEqual(assigned.header["title"], "Новый заголовок")
        number, proof = Item.objects.filter(assignment=assigned).order_by("position")
        self.assertEqual((number.task_id, proof.task_id), (self.task.pk, self.proof.pk))
        self.assertEqual(number.snapshot["content"], updated_card["content"])
        self.assertEqual(number.key, updated_card["key"])
        with open_asset(number.itemasset_set.get(slot="figure").asset) as file:
            self.assertEqual(file.read(), replacement)
