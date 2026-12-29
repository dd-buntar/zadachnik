from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test import TestCase

from accounts import AccessDenied, AccessReason
from accounts.models import User
from bank.models import Task, Template, TemplateItem, Topic
from bank.services import create_template, delete_task, get_template
from bank.tests.test_models import create_task, create_teacher


class TemplateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = create_teacher("template-owner")
        cls.other = create_teacher("template-other")
        cls.admin = User.objects.create_user("template-admin", role=User.Role.ADMIN, is_staff=True)
        cls.student = User.objects.create_user("template-student", role=User.Role.STUDENT)
        cls.algebra = Topic.objects.create(name="Алгебра")
        cls.geometry = Topic.objects.create(name="Геометрия")
        cls.common = create_task(cls.algebra, cls.admin)
        cls.personal = create_task(cls.geometry, cls.teacher, grade=11)
        cls.foreign = create_task(cls.algebra, cls.other)

    def create(self, **overrides):
        fields = {
            "actor": self.teacher,
            "title": "Смешанная работа",
            "description": "Для повторения",
            "direction": Task.Exam.OGE,
            "kind": Template.Kind.MIXED,
            "task_ids": [self.personal.pk, self.common.pk],
        }
        return create_template(**(fields | overrides))

    def test_create_and_read_mixed_template_in_input_order(self):
        template_id = self.create()
        self.assertEqual(Template.objects.get(pk=template_id).owner, self.teacher)
        self.assertEqual(get_template(actor=self.teacher, template_id=template_id), {
            "id": template_id,
            "title": "Смешанная работа",
            "description": "Для повторения",
            "direction": "oge",
            "kind": "mixed",
            "items": [
                {"task_id": self.personal.pk, "position": 1},
                {"task_id": self.common.pk, "position": 2},
            ],
            "topics": [
                {"id": self.geometry.pk, "name": self.geometry.name},
                {"id": self.algebra.pk, "name": self.algebra.name},
            ],
        })

    def test_task_can_appear_in_multiple_templates(self):
        first = self.create(task_ids=[self.common.pk])
        second = self.create(task_ids=[self.common.pk])
        self.assertNotEqual(first, second)
        self.assertEqual(TemplateItem.objects.filter(task=self.common).count(), 2)

    def test_bad_composition_leaves_no_rows(self):
        for task_ids in ([], [self.common.pk, self.common.pk], [True]):
            with self.subTest(task_ids=task_ids), self.assertRaises(ValidationError):
                self.create(task_ids=task_ids)
        for task_id in (self.foreign.pk, self.foreign.pk + 100):
            with self.subTest(task_id=task_id), self.assertRaises(AccessDenied) as caught:
                self.create(task_ids=[self.common.pk, task_id])
            self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        self.assertFalse(Template.objects.exists())
        self.assertFalse(TemplateItem.objects.exists())

    def test_other_teacher_cannot_read_template(self):
        template_id = self.create()
        with self.assertRaises(AccessDenied) as caught:
            get_template(actor=self.other, template_id=template_id)
        self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)

    def test_create_and_read_require_current_teacher_access(self):
        template_id = self.create()
        pending = create_teacher("template-pending")
        User.objects.filter(pk=pending.pk).update(must_change=True)
        inactive = create_teacher("template-inactive")
        User.objects.filter(pk=inactive.pk).update(is_active=False)
        for actor, reason in (
            (self.admin, AccessReason.ROLE_DENIED),
            (self.student, AccessReason.ROLE_DENIED),
            (pending, AccessReason.PASSWORD_CHANGE_REQUIRED),
            (inactive, AccessReason.ACCOUNT_INACTIVE),
        ):
            with self.subTest(actor=actor):
                with self.assertRaises(AccessDenied) as creation:
                    self.create(actor=actor)
                self.assertEqual(creation.exception.reason, reason)
                with self.assertRaises(AccessDenied) as reading:
                    get_template(actor=actor, template_id=template_id)
                self.assertEqual(reading.exception.reason, reason)
        self.assertEqual(Template.objects.count(), 1)

    def test_composition_constraints(self):
        template_id = self.create(task_ids=[self.common.pk])
        for task_id, position, constraint in (
            (self.common.pk, 2, "bank_templateitem_unique_task"),
            (self.personal.pk, 1, "bank_templateitem_unique_position"),
            (self.personal.pk, 0, "bank_templateitem_position_positive"),
        ):
            with self.subTest(constraint=constraint), self.assertRaises(IntegrityError) as caught:
                with transaction.atomic():
                    TemplateItem(template_id=template_id, task_id=task_id, position=position)._insert()
            self.assertEqual(caught.exception.__cause__.diag.constraint_name, constraint)
        self.assertEqual(TemplateItem.objects.count(), 1)

    def test_deletion_protects_owner_and_task_and_cascades_only_items(self):
        owner = create_teacher("template-only")
        template_id = self.create(actor=owner, task_ids=[self.common.pk])
        with self.assertRaises(ProtectedError):
            owner.delete()
        with self.assertRaises(ProtectedError):
            delete_task(actor=self.admin, task_id=self.common.pk)
        Template.objects.get(pk=template_id).delete()
        self.assertFalse(TemplateItem.objects.filter(template_id=template_id).exists())
        self.assertTrue(Task.objects.filter(pk=self.common.pk).exists())

    def test_template_alone_prevents_owner_role_change(self):
        owner = create_teacher("template-role-owner")
        self.create(actor=owner, task_ids=[self.common.pk])
        owner.role = User.Role.STUDENT
        with self.assertRaises(ValidationError) as validation:
            owner.save(update_fields=["role"])
        self.assertIn("role", validation.exception.message_dict)
        with self.assertRaises(IntegrityError) as caught, transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("UPDATE accounts_user SET role = %s WHERE id = %s", [User.Role.STUDENT, owner.pk])
        self.assertEqual(caught.exception.__cause__.diag.constraint_name, "bank_task_owner_role_guard")
        owner.refresh_from_db()
        self.assertEqual(owner.role, User.Role.TEACHER)

    def test_second_item_write_failure_rolls_back_first_item_and_template(self):
        insert = TemplateItem._insert

        def fail_on_second(item):
            if item.position == 2:
                raise IntegrityError("Ошибка записи второго задания")
            insert(item)

        with patch.object(TemplateItem, "_insert", autospec=True, side_effect=fail_on_second):
            with self.assertRaises(IntegrityError):
                self.create()
        self.assertFalse(Template.objects.exists())
        self.assertFalse(TemplateItem.objects.exists())
