from datetime import date
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TransactionTestCase
from django.utils import timezone

from accounts.models import Student, User
from bank import create_task, delete_task, get_issue_snapshot, update_task
from bank.asset_files import open_asset, reconcile_files
from bank.models import Task, TaskAsset, Template, Topic
from bank.services import create_template
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from work.models import Answer, Assignment, Deadline, Item, ItemAsset, Operation, Stage


class WorkSchemaTests(TemporaryStorageMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = User.objects.create_user(
            "teacher", "teacher@example.org", role=User.Role.TEACHER,
        )
        self.student = self.make_student("student-a")
        self.topic = Topic.objects.create(name="Алгебра")
        self.issue = self.make_operation()
        self.assignment = self.make_assignment()

    def make_student(self, username):
        user = User.objects.create_user(username, role=User.Role.STUDENT)
        return Student.objects.create(user=user, teacher=self.teacher, initial="А", grade=9)

    def make_operation(self, **overrides):
        fields = {
            "actor_id": self.teacher.pk, "kind": Operation.Kind.ISSUE,
            "request_id": uuid4(), "payload_hash": "test-fingerprint",
        }
        return Operation.objects.create(**(fields | overrides))

    def make_assignment(self, **overrides):
        fields = {
            "student": self.student, "issue": self.issue, "header": {"version": 1},
            "issued_at": timezone.now(), "pages_required": False,
        }
        return Assignment.objects.create(**(fields | overrides))

    def make_item(self, **overrides):
        fields = {
            "assignment": self.assignment, "topic": self.topic, "position": 1,
            "kind": Task.Kind.EXTENDED, "max_points": 2,
            "snapshot": {"content": {"version": 1, "has_final_answer": False}},
        }
        return Item.objects.create(**(fields | overrides))

    def make_deadline(self, stage, **overrides):
        fields = {"actor": self.teacher, "stage": stage, "revision": 1, "changed_at": timezone.now()}
        return Deadline.objects.create(**(fields | overrides))

    def test_issue_request_and_recipient_uniqueness(self):
        self.assertEqual(self.issue.result, {})
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_operation(request_id=self.issue.request_id)

        other = self.make_student("student-b")
        self.make_assignment(student=other)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_assignment()

        new_issue = self.make_operation()
        self.make_assignment(issue=new_issue)
        self.assertEqual(Assignment.objects.filter(issue=self.issue).count(), 2)
        self.assertEqual(Assignment.objects.filter(student=self.student).count(), 2)

    def test_operation_kind_and_foreign_key_are_checked_by_postgresql(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_operation(kind="unknown")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_operation(actor_id=-1)

    def test_assignment_attempt_limits_and_statuses(self):
        self.assertIsNone(self.assignment.attempt_limit)
        self.assertEqual(self.assignment.status, Assignment.Status.ISSUED)
        row = Assignment.objects.filter(pk=self.assignment.pk)
        for limit in (1, 2, 3, None):
            with self.subTest(limit=limit):
                row.update(attempt_limit=limit)
                self.assertEqual(row.get().attempt_limit, limit)
        for limit in (-1, 0, 4):
            with self.subTest(limit=limit), self.assertRaises(IntegrityError), transaction.atomic():
                row.update(attempt_limit=limit)
        for status in Assignment.Status.values:
            row.update(status=status)
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.update(status="unknown")

    def test_item_position_kind_points_and_nullable_proof_key(self):
        item = self.make_item()
        item.refresh_from_db()
        self.assertIsNone(item.key)
        self.assertEqual(item.max_points, 2)
        self.assertFalse(self.assignment.pages_required)
        for overrides in ({}, {"position": 0}, {"position": 2, "max_points": 0}):
            with self.subTest(overrides=overrides), self.assertRaises(IntegrityError), transaction.atomic():
                self.make_item(**overrides)
        number_fields = {
            "position": 2,
            "max_points": 1,
            "snapshot": {
                "content": {
                    "version": 1, "statement": [{"type": "text", "value": "Вычислите 2 − 1."}],
                },
                "grade": 9, "exam": "oge", "source": "Источник",
                "difficulty": 1, "topic_name": self.topic.name,
            },
        }
        with self.assertRaises(IntegrityError) as invalid_kind, transaction.atomic():
            self.make_item(**number_fields, kind="unknown", key="1")
        self.assertEqual(invalid_kind.exception.__cause__.diag.constraint_name, "work_item_kind_valid")
        with self.assertRaises(IntegrityError) as missing_key, transaction.atomic():
            self.make_item(**number_fields, kind=Task.Kind.NUMBER)
        self.assertEqual(missing_key.exception.__cause__.diag.constraint_name, "work_item_key_required")

        other_assignment = self.make_assignment(issue=self.make_operation())
        self.make_item(
            **(number_fields | {"position": 1}),
            assignment=other_assignment, kind=Task.Kind.NUMBER, key="1",
        )

    def test_stage_deadline_and_answer_defaults_and_constraints(self):
        stage = Stage.objects.create(assignment=self.assignment, number=1)
        first_deadline = self.make_deadline(stage, due_on=date(2027, 1, 15))
        self.make_deadline(stage, revision=2)
        item = self.make_item()
        answer = Answer.objects.create(stage=stage, item=item)
        self.assertEqual(stage.pages_version, 0)
        self.assertEqual(answer.state, Answer.State.OPEN)
        self.assertEqual(answer.version, 0)
        self.assertIsNone(answer.value)
        self.assertEqual(Deadline.objects.get(pk=first_deadline.pk).due_on, date(2027, 1, 15))
        self.assertIsNone(Deadline.objects.filter(stage=stage).latest("revision").due_on)

        for overrides in ({"number": 1}, {"number": 0}, {"number": 2, "pages_version": -1}):
            with self.subTest(overrides=overrides), self.assertRaises(IntegrityError), transaction.atomic():
                Stage.objects.create(assignment=self.assignment, **overrides)
        for revision in (1, 0):
            with self.subTest(revision=revision), self.assertRaises(IntegrityError), transaction.atomic():
                self.make_deadline(stage, revision=revision)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Answer.objects.create(stage=stage, item=item)
        row = Answer.objects.filter(pk=answer.pk)
        for state in Answer.State.values:
            row.update(state=state)
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.update(state="unknown")
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.update(version=-1)

    def make_bank_card(self, image):
        fields = {
            "actor": self.teacher, "topic": self.topic, "grade": 9, "kind": Task.Kind.NUMBER,
            "source": "Источник", "difficulty": 1, "max_points": 1, "key": "1",
            "content": {
                "version": 1,
                "statement": [{"type": "image", "slot": "figure", "alt": "График"}],
            },
            "images": {"figure": uploaded(image)},
        }
        return create_task(**fields), fields

    def test_deleting_bank_sources_keeps_the_header_snapshot_and_key(self):
        task, _ = self.make_bank_card(make_image())
        template_id = create_template(
            actor=self.teacher, title="Шаблон", description="", direction="oge",
            kind="revision", task_ids=[task.pk],
        )
        with transaction.atomic():
            snapshot = get_issue_snapshot(actor=self.teacher, template_id=template_id)
            assignment = self.make_assignment(
                issue=self.make_operation(), template_id=template_id, header=snapshot["header"],
            )
            item_data = snapshot["items"][0].copy()
            assets = item_data.pop("assets")
            item = Item.objects.create(assignment=assignment, **item_data)
            ItemAsset.objects.create(item=item, slot="figure", asset_id=assets["figure"])

        with self.assertRaises(ProtectedError):
            delete_task(actor=self.teacher, task_id=task.pk)
        Template.objects.get(pk=template_id).delete()
        assignment.refresh_from_db()
        item.refresh_from_db()
        self.assertIsNone(assignment.template_id)
        self.assertEqual(item.task_id, task.pk)

        delete_task(actor=self.teacher, task_id=task.pk)
        item.refresh_from_db()
        self.assertIsNone(item.task_id)
        self.assertEqual(assignment.header, snapshot["header"])
        self.assertEqual(item.snapshot, item_data["snapshot"])
        self.assertEqual(item.key, item_data["key"])

    def test_itemasset_retains_replaced_file_and_protects_the_old_asset(self):
        original_image = make_image()
        task, fields = self.make_bank_card(original_image)
        original_asset = task.asset_links.get(slot="figure").asset
        item = self.make_item(task=task, kind=task.kind, key=task.key, max_points=task.max_points)
        link = ItemAsset.objects.create(item=item, asset=original_asset, slot="figure")
        second_item = self.make_item(assignment=self.make_assignment(issue=self.make_operation()))
        ItemAsset.objects.create(item=second_item, asset=original_asset, slot="figure")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ItemAsset.objects.create(item=item, asset=original_asset, slot="bad slot")

        replacement = make_image(size=(30, 12))
        update_task(task_id=task.pk, **(fields | {"images": {"figure": uploaded(replacement)}}))
        self.assertFalse(TaskAsset.objects.filter(asset=original_asset).exists())
        replacement_id = task.asset_links.get(slot="figure").asset_id
        self.assertNotEqual(replacement_id, original_asset.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ItemAsset.objects.create(item=item, asset_id=replacement_id, slot="figure")
        self.assertEqual(list(reconcile_files(delete=True)), [])
        stored_link = ItemAsset.objects.select_related("asset").get(pk=link.pk)
        with open_asset(stored_link.asset) as file:
            self.assertEqual(file.read(), original_image)
        with self.assertRaises(ProtectedError) as caught:
            original_asset.delete()
        self.assertIn(stored_link, caught.exception.protected_objects)
