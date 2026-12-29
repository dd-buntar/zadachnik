from datetime import date, datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse

from accounts import AccessDenied
from accounts.models import Student, User
from bank import create_task
from bank.models import Topic
from bank.services import create_template, get_template, update_template
from bank.tests.card_examples import NUMBER_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from work import issue, list_teacher_assignments
from work.models import Assignment, Deadline, Operation, Stage


class TeacherAssignmentListTests(TemporaryStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.other = User.objects.create_user("other", "other@example.org", role=User.Role.TEACHER)
        self.first = self.create_student(self.teacher, "first", "Анна", 9)
        self.second = self.create_student(self.teacher, "second", "Борис", 11)
        self.foreign = self.create_student(self.other, "foreign", "Чужой ученик", 9)
        self.url = reverse("work:teacher_assignment_list")
        self.client.force_login(self.teacher)

    def create_student(self, teacher, username, name, grade):
        user = User.objects.create_user(username, first_name=name, role=User.Role.STUDENT)
        return Student.objects.create(user=user, teacher=teacher, initial="А", grade=grade)

    def create_template(self, teacher, title):
        task = create_task(
            actor=teacher, topic=Topic.objects.create(name=title), grade=9, source="Источник",
            difficulty=2, max_points=1, **card_copy(NUMBER_CARD),
        )
        return create_template(
            actor=teacher, title=title, description="Закрытое для списка описание",
            direction="oge", kind="mixed", task_ids=[task.pk],
        )

    def issue(self, teacher, template_id, *students, due_on=None):
        with patch("work.services.timezone.now", return_value=datetime(2034, 1, 21, 21, tzinfo=timezone.utc)):
            return issue(
                actor=teacher, template_id=template_id, student_ids=[student.pk for student in students],
                attempt_limit=None, pages_required=False, due_on=due_on, request_id=uuid4(),
            )["assignment_ids"]

    def test_empty_list_and_navigation(self):
        self.assertContains(self.client.get(self.url), "Вы пока не выдали ни одной работы.")
        for route in ("accounts:student_list", "bank:template_list"):
            self.assertContains(self.client.get(reverse(route)), self.url)

    def test_list_shows_independent_assignments_with_saved_titles_and_no_private_data(self):
        template_id = self.create_template(self.teacher, "Исходное название")
        first_id, _ = self.issue(self.teacher, template_id, self.first, self.second, due_on=date(2034, 2, 1))
        self.issue(self.teacher, template_id, self.first)
        foreign_template = self.create_template(self.other, "Чужая работа")
        self.issue(self.other, foreign_template, self.foreign)
        template = get_template(actor=self.teacher, template_id=template_id, include_edit_token=True)
        update_template(
            actor=self.teacher, template_id=template_id, title="Новое название",
            description=template["description"], direction=template["direction"], kind=template["kind"],
            task_ids=[item["task_id"] for item in template["items"]], edit_token=template["edit_token"],
        )
        Assignment.objects.filter(pk=first_id).update(status=Assignment.Status.RETURNED)
        stage = Stage.objects.create(assignment_id=first_id, number=2)
        for revision, due_on in ((1, date(2034, 2, 2)), (2, date(2034, 2, 3))):
            Deadline.objects.create(
                stage=stage, revision=revision, due_on=due_on,
                changed_at=datetime(2034, 1, 22, tzinfo=timezone.utc), actor=self.teacher,
            )
        models = (Assignment, Operation, Stage, Deadline)
        before = [list(model.objects.order_by("pk").values()) for model in models]

        with self.assertNumQueries(4):
            rows = list_teacher_assignments(actor=self.teacher)
        response = self.client.get(self.url)
        self.assertEqual(response.context["assignments"], rows)
        self.assertEqual(
            [(row["first_name"], row["grade"], row["due_on"], row["status"]) for row in rows],
            [
                ("Анна", 9, None, "Выдано"),
                ("Борис", 11, date(2034, 2, 1), "Выдано"),
                ("Анна", 9, date(2034, 2, 3), "На доработке"),
            ],
        )
        self.assertEqual(set(rows[0]), {"title", "first_name", "initial", "grade", "issued_on", "due_on", "status"})
        self.assertContains(response, "Исходное название", count=3)
        self.assertContains(response, "22.01.2034", count=3)
        for text in ("Анна А.", "Борис А.", "Без срока", "01.02.2034", "03.02.2034", "На доработке"):
            self.assertContains(response, text)
        for text in ("Новое название", "Чужая работа", "Чужой ученик", "Закрытое для списка описание",
                     "02.02.2034", NUMBER_CARD["key"], "assignment_ids"):
            self.assertNotContains(response, text)
        self.assertEqual(self.client.post(self.url).status_code, 405)
        self.assertEqual([list(model.objects.order_by("pk").values()) for model in models], before)

    def test_student_and_teacher_without_current_access_are_denied(self):
        self.client.force_login(self.first.user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        with self.assertRaises(AccessDenied):
            list_teacher_assignments(actor=self.first.user)
        for field in ("must_change", "is_active"):
            with self.subTest(field=field):
                User.objects.filter(pk=self.teacher.pk).update(**{field: field == "must_change"})
                with self.assertRaises(AccessDenied):
                    list_teacher_assignments(actor=self.teacher)
                User.objects.filter(pk=self.teacher.pk).update(must_change=False, is_active=True)
