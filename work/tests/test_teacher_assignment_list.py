from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from accounts import AccessDenied
from accounts.models import Student, User
from bank import create_task
from bank.models import Topic
from bank.services import create_template, get_template, update_template
from bank.tests.card_examples import NUMBER_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from work import check_answer, issue, list_teacher_assignments, open_assignment
from work.models import Answer, Assignment, Attempt, Deadline, Operation, Stage
from work.services import change_deadline, is_overdue


class AssignmentFixtures(TemporaryStorageMixin):
    def setUp(self):
        super().setUp()
        self.teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.other = User.objects.create_user("other", "other@example.org", role=User.Role.TEACHER)
        self.first = self.create_student(self.teacher, "first", "Анна", 9)
        self.second = self.create_student(self.teacher, "second", "Борис", 11)
        self.foreign = self.create_student(self.other, "foreign", "Чужой ученик", 9)
        self.url = reverse("work:teacher_assignment_list")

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


class TeacherAssignmentListTests(AssignmentFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.teacher)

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
        self.assertEqual(
            [{key: value for key, value in row.items() if key != "deadline_form"}
             for row in response.context["assignments"]],
            rows,
        )
        self.assertEqual(
            [(row["first_name"], row["grade"], row["due_on"], row["status"]) for row in rows],
            [
                ("Анна", 9, None, "Выдано"),
                ("Борис", 11, date(2034, 2, 1), "Выдано"),
                ("Анна", 9, date(2034, 2, 3), "На доработке"),
            ],
        )
        self.assertEqual(set(rows[0]), {
            "id", "title", "first_name", "initial", "grade", "issued_on", "due_on", "overdue",
            "status", "stage_number", "revision",
        })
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


class DeadlineTests(AssignmentFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.teacher)
        template = self.create_template(self.teacher, "Алгебра")
        self.assignment_id, self.second_id = self.issue(self.teacher, template, self.first, self.second)
        self.deadline_url = reverse("work:teacher_change_deadline", args=[self.assignment_id])
        self.stage = Stage.objects.get(assignment_id=self.assignment_id)

    def payload(self, due_on, revision=1, **fields):
        return {
            "due_on": due_on, "stage_number": 1, "expected_revision": revision,
            "request_id": uuid4(), **fields,
        }

    def at(self, moment):
        # Freeze the deadline clock without expiring the HTTP test sessions.
        return patch("work.services.timezone", **{"now.return_value": moment})

    def assert_list_crosses_midnight_consistently(self, client, url):
        last_second = datetime(2034, 1, 22, 20, 59, 59, tzinfo=timezone.utc)
        midnight = datetime(2034, 1, 22, 21, tzinfo=timezone.utc)
        with patch("work.services.timezone", **{"now.side_effect": [last_second, midnight, midnight]}) as clock:
            before = client.get(url)
            self.assertEqual(before.status_code, 200)
            self.assertEqual([row["overdue"] for row in before.context["assignments"]], [False, False])
            after = client.get(url)
            self.assertEqual(after.status_code, 200)
            self.assertEqual([row["overdue"] for row in after.context["assignments"]], [True, True])
            self.assertEqual(clock.now.call_count, 2)

    def test_teacher_list_uses_one_moscow_date_per_request(self):
        Deadline.objects.update(due_on=date(2034, 1, 22))
        self.assert_list_crosses_midnight_consistently(self.client, self.url)

    def test_student_list_uses_one_moscow_date_per_request(self):
        due_on = date(2034, 1, 22)
        Deadline.objects.filter(stage=self.stage).update(due_on=due_on)
        template = self.create_template(self.teacher, "Геометрия")
        self.issue(self.teacher, template, self.first, due_on=due_on)
        student = Client()
        student.force_login(self.first.user)
        self.assert_list_crosses_midnight_consistently(student, reverse("work:student_assignment_list"))

    def test_t03_individual_edits_preserve_history_status_answers_and_attempts(self):
        open_assignment(actor=self.first.user, assignment_id=self.assignment_id)
        check_answer(
            actor=self.first.user, assignment_id=self.assignment_id, stage_number=1, position=1,
            expected_version=0, value="7", request_id=uuid4(),
        )
        models = (Answer, Attempt, Assignment, Stage)
        before = [list(model.objects.order_by("pk").values()) for model in models]
        now = datetime(2034, 1, 21, 21, tzinfo=timezone.utc)
        with self.at(now):
            for revision, due_on in enumerate(("2034-01-22", "2034-01-24", "2034-01-23"), start=1):
                self.assertEqual(self.client.post(self.deadline_url, self.payload(due_on, revision)).status_code, 302)
            self.assertEqual(self.client.post(self.deadline_url, self.payload("2034-01-23", 4)).status_code, 302)
            self.assertEqual(
                self.client.post(self.deadline_url, self.payload("invalid", 4, remove="1")).status_code, 302,
            )
            self.assertEqual(self.client.post(self.deadline_url, self.payload("", 5, remove="1")).status_code, 302)
        self.assertEqual(
            list(self.stage.deadline_set.order_by("revision").values_list("revision", "due_on", "actor_id", "changed_at")),
            [(revision, due_on, self.teacher.pk, now) for revision, due_on in enumerate(
                [None, date(2034, 1, 22), date(2034, 1, 24), date(2034, 1, 23), None], start=1,
            )],
        )
        self.assertEqual(
            list(Deadline.objects.filter(stage__assignment_id=self.second_id).values_list("revision", "due_on")),
            [(1, None)],
        )
        self.assertEqual([list(model.objects.order_by("pk").values()) for model in models], before)

    def test_t19_moscow_boundary_and_recalculation_on_all_screens(self):
        student = Client()
        student.force_login(self.first.user)
        pages = [
            (self.client, self.url),
            (student, reverse("work:student_assignment_list")),
            (student, reverse("work:student_assignment", args=[self.assignment_id])),
        ]
        due_on = date(2034, 1, 22)
        last_second = datetime(2034, 1, 22, 20, 59, 59, tzinfo=timezone.utc)
        midnight = datetime(2034, 1, 22, 21, tzinfo=timezone.utc)
        self.assertFalse(is_overdue(due_on, submitted_at=last_second))
        self.assertTrue(is_overdue(due_on, submitted_at=midnight))
        self.assertFalse(is_overdue(date(2034, 1, 23), submitted_at=midnight))
        with self.at(last_second):
            self.assertEqual(self.client.post(self.deadline_url, self.payload(due_on.isoformat())).status_code, 302)
            for client, url in pages:
                self.assertNotContains(client.get(url), "Просрочено")
        with self.at(midnight):
            for client, url in pages:
                self.assertContains(client.get(url), "Просрочено")
            open_url = reverse("work:student_assignment_open", args=[self.assignment_id])
            self.assertRedirects(student.post(open_url), pages[-1][1])
            invalid = self.client.post(self.deadline_url, self.payload(due_on.isoformat(), 2))
            self.assertContains(invalid, "раньше сегодняшней даты", status_code=400)
            self.assertEqual(self.client.post(self.deadline_url, self.payload("2034-01-23", 2)).status_code, 302)
            for client, url in pages:
                response = client.get(url)
                self.assertContains(response, "23.01.2034")
                self.assertNotContains(response, "Просрочено")
        with self.at(datetime(2034, 1, 23, 21, tzinfo=timezone.utc)):
            self.assertContains(student.get(pages[-1][1]), "Просрочено")
            self.assertEqual(self.client.post(self.deadline_url, self.payload("", 3, remove="1")).status_code, 302)
            for client, url in pages:
                response = client.get(url)
                self.assertContains(response, "Без срока")
                self.assertNotContains(response, "Просрочено")

    def test_access_csrf_replay_and_stale_tabs(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.teacher)
        response = client.get(self.url)
        row = next(row for row in response.context["assignments"] if row["id"] == self.assignment_id)
        payload = row["deadline_form"].initial | {"due_on": "2034-01-22"}
        self.assertEqual(client.get(self.deadline_url).status_code, 405)
        self.assertEqual(client.post(self.deadline_url, payload).status_code, 403)
        payload["csrfmiddlewaretoken"] = client.cookies["csrftoken"].value
        with self.at(datetime(2034, 1, 21, 21, tzinfo=timezone.utc)):
            self.assertEqual(client.post(self.deadline_url, payload).status_code, 302)
            conflict = client.post(self.deadline_url, payload | {"request_id": uuid4()})
            self.assertContains(conflict, "Срок уже изменён", status_code=409)
            self.assertContains(conflict, "Получить актуальные данные", status_code=409)
            conflict = client.post(self.deadline_url, payload | {"due_on": "2034-01-23"})
            self.assertContains(conflict, "обработан с другими данными", status_code=409)
        second_stage = Stage.objects.create(assignment_id=self.assignment_id, number=2)
        second_stage.deadline_set.create(
            revision=1, due_on=None, actor=self.teacher, changed_at=datetime(2034, 1, 24, tzinfo=timezone.utc),
        )
        with self.at(datetime(2034, 1, 24, tzinfo=timezone.utc)):
            self.assertEqual(client.post(self.deadline_url, payload).status_code, 302)
            stale = client.post(self.deadline_url, payload | {"request_id": uuid4(), "expected_revision": 2})
            self.assertContains(stale, "Текущий этап работы изменился", status_code=409)
            current = self.payload("2034-01-25", stage_number=2)
            self.assertEqual(self.client.post(self.deadline_url, current).status_code, 302)
        self.assertEqual(self.stage.deadline_set.count(), 2)
        self.assertEqual(second_stage.deadline_set.count(), 2)
        self.assertEqual(Operation.objects.filter(kind=Operation.Kind.CHANGE_DEADLINE).count(), 2)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.deadline_url, payload).status_code, 404)
        self.client.force_login(self.first.user)
        self.assertEqual(self.client.post(self.deadline_url, payload).status_code, 403)
        User.objects.filter(pk=self.teacher.pk).update(is_active=False)
        with self.assertRaises(AccessDenied):
            change_deadline(
                actor=self.teacher, assignment_id=self.assignment_id, stage_number=1, expected_revision=1,
                due_on=date(2034, 1, 22), request_id=payload["request_id"],
            )


class DeadlineConcurrencyTests(AssignmentFixtures, TransactionTestCase):
    def test_parallel_requests_create_only_one_revision(self):
        for replay in (True, False):
            with self.subTest(replay=replay):
                template = self.create_template(self.teacher, f"Работа {replay}")
                assignment_id, = self.issue(self.teacher, template, self.first)
                payload = {
                    "actor": self.teacher, "assignment_id": assignment_id, "stage_number": 1,
                    "expected_revision": 1, "due_on": date(2100, 1, 22), "request_id": uuid4(),
                }
                other = payload if replay else payload | {"request_id": uuid4(), "due_on": date(2100, 1, 23)}
                start = Barrier(2, timeout=5)

                def edit(values):
                    try:
                        start.wait()
                        return change_deadline(**values)
                    except ValidationError as exc:
                        return exc.code
                    finally:
                        connection.close()

                with ThreadPoolExecutor(max_workers=2) as executor:
                    first = executor.submit(edit, payload)
                    second = executor.submit(edit, other)
                    results = [first.result(timeout=15), second.result(timeout=15)]
                if replay:
                    self.assertEqual(results[0], results[1])
                    self.assertEqual(results[0]["revision"], 2)
                else:
                    self.assertIn("deadline_conflict", results)
                    self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
                self.assertEqual(Deadline.objects.filter(stage__assignment_id=assignment_id).count(), 2)
