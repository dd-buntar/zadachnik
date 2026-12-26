import ast
import pathlib

from django.core.exceptions import ValidationError
from django.db import IntegrityError, NotSupportedError, connection, transaction
from django.db.models import ProtectedError
from django.test import SimpleTestCase, TestCase

import accounts
import bank
from accounts.models import User
from bank.models import Task, Topic
from bank.tests.test_models import create_task, create_teacher, task_data


class OwnershipGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = create_teacher("teacher-owner")
        cls.other_teacher = create_teacher("teacher-other")
        cls.student = User.objects.create_user("s00000001", role=User.Role.STUDENT)
        cls.admin = User.objects.create_user(
            "admin", "admin@example.org", role=User.Role.ADMIN, is_staff=True,
        )
        cls.topic = Topic.objects.create(name="Алгебра")
        cls.personal = create_task(cls.topic, cls.teacher)
        cls.shared = create_task(cls.topic, cls.admin)

    def test_personal_task_requires_teacher_owner(self):
        for owner in (self.student, self.admin):
            with self.subTest(owner=owner.username):
                with self.assertRaises(NotSupportedError):
                    Task.objects.create(topic=self.topic, owner=owner, **task_data())
                with self.assertRaises(TypeError):
                    bank.create_task(actor=self.teacher, topic=self.topic, owner=owner, **task_data())
        self.assertEqual(Task.objects.filter(owner=self.teacher).count(), 1)
        self.assertEqual(Task.objects.filter(owner__isnull=True).count(), 1)

    def test_task_owner_cannot_be_changed_or_cleared(self):
        for new_owner in (self.other_teacher, None):
            with self.subTest(new_owner=new_owner):
                task = Task.objects.get(pk=self.personal.pk)
                task.owner = new_owner
                with self.assertRaises(NotSupportedError):
                    task.save(update_fields=["owner"])
        self.personal.refresh_from_db()
        self.assertEqual(self.personal.owner, self.teacher)

        with self.assertRaises(NotSupportedError):
            Task.objects.filter(pk=self.personal.pk).update(owner=self.other_teacher)
        self.personal.owner = self.other_teacher
        with self.assertRaises(NotSupportedError):
            Task.objects.bulk_update([self.personal], ["owner_id"])
        self.personal.refresh_from_db()
        self.assertEqual(self.personal.owner, self.teacher)

    def test_owner_and_topic_deletions_are_protected(self):
        with self.assertRaises(ProtectedError):
            self.teacher.delete()
        self.assertTrue(User.objects.filter(pk=self.teacher.pk).exists())
        self.personal.refresh_from_db()
        self.assertEqual(self.personal.owner, self.teacher)

        with self.assertRaises(ProtectedError):
            self.topic.delete()
        self.assertTrue(Topic.objects.filter(pk=self.topic.pk).exists())

    def test_owner_role_change_is_rejected_with_clear_validation_error(self):
        teacher = User.objects.get(pk=self.teacher.pk)
        teacher.role = User.Role.STUDENT
        with self.assertRaises(ValidationError) as caught:
            teacher.save(update_fields=["role"])
        self.assertIn("role", caught.exception.message_dict)
        error_text = " ".join(caught.exception.message_dict["role"])
        self.assertNotIn("trigger", error_text.lower())
        self.assertNotIn("bank_task", error_text)
        self.assertEqual(teacher.role, User.Role.STUDENT)

        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.role, User.Role.TEACHER)
        self.personal.refresh_from_db()
        self.assertEqual(self.personal.owner, self.teacher)

    def test_direct_sql_role_change_is_blocked_by_postgresql_trigger(self):
        with self.assertRaises(IntegrityError) as caught:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE accounts_user SET role = %s WHERE id = %s",
                        [User.Role.STUDENT, self.teacher.pk],
                    )
        cause = caught.exception.__cause__
        self.assertEqual(
            cause.diag.constraint_name, "bank_task_owner_role_guard"
        )
        self.assertEqual(cause.sqlstate, "23514")
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.role, User.Role.TEACHER)

    def test_trigger_does_not_block_other_updates_or_same_role_write(self):
        teacher = User.objects.get(pk=self.teacher.pk)
        teacher.first_name = "Имя"
        teacher.save(update_fields=["first_name"])
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE accounts_user SET role = role WHERE id = %s",
                    [self.teacher.pk],
                )
        teacher.refresh_from_db()
        self.assertEqual(teacher.role, User.Role.TEACHER)
        self.assertEqual(teacher.first_name, "Имя")

    def test_teacher_without_tasks_can_change_role(self):
        free_teacher = create_teacher("teacher-free")
        free_teacher.role = User.Role.STUDENT
        free_teacher.save(update_fields=["role"])
        free_teacher.refresh_from_db()
        self.assertEqual(free_teacher.role, User.Role.STUDENT)

    def test_owner_role_guard_does_not_affect_shared_only_bank(self):
        bank.delete_task(actor=self.teacher, task_id=self.personal.pk)
        teacher = User.objects.get(pk=self.teacher.pk)
        teacher.role = User.Role.STUDENT
        teacher.save(update_fields=["role"])
        teacher.refresh_from_db()
        self.assertEqual(teacher.role, User.Role.STUDENT)
        self.assertTrue(Task.objects.filter(pk=self.shared.pk).exists())

    def test_only_authorized_actor_can_delete_card(self):
        for actor, task in (
            (self.teacher, self.shared), (self.admin, self.personal),
            (self.other_teacher, self.personal), (self.student, self.shared),
        ):
            with self.subTest(actor=actor.username), self.assertRaises(accounts.AccessDenied):
                bank.delete_task(actor=actor, task_id=task.pk)
            self.assertEqual(Task.objects.count(), 2)
        bank.delete_task(actor=self.admin, task_id=self.shared.pk)
        self.assertEqual(Task.objects.get().pk, self.personal.pk)


class ModuleBoundaryTests(SimpleTestCase):
    def test_accounts_application_modules_do_not_import_bank(self):
        package = pathlib.Path(accounts.__file__).parent
        for path in sorted(package.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                for name in names:
                    with self.subTest(file=path.name, imported=name):
                        self.assertFalse(
                            name == "bank" or name.startswith("bank."),
                            "accounts не должен импортировать bank.",
                        )

    def test_bank_public_interface_exports_basic_write_operations(self):
        import bank

        self.assertTrue(callable(bank.create_task))
        self.assertTrue(callable(bank.update_task))
        self.assertEqual(
            set(bank.__all__),
            {"create_task", "update_task", "delete_task"},
        )
