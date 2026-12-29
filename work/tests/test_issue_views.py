from datetime import date, datetime, timezone
from unittest.mock import patch

from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import Student, User
from bank import create_task, update_task
from bank.models import Template, Topic
from bank.services import create_template
from bank.tests.card_examples import NUMBER_CARD, PROOF_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.validators import validate_task_definition
from work.models import Assignment, Deadline, Operation


class IssueViewTests(TemporaryStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.teacher = User.objects.create_user("issue-teacher", email="issue@example.org", role=User.Role.TEACHER)
        self.other = User.objects.create_user("other-teacher", email="other@example.org", role=User.Role.TEACHER)
        self.first = self.create_student("student-a", "Алёна", 9, self.teacher)
        self.second = self.create_student("student-b", "Борис", 11, self.teacher)
        self.foreign = self.create_student("student-c", "Чужой", 9, self.other)
        self.topic = Topic.objects.create(name="Алгебра")
        number = card_copy(NUMBER_CARD)
        number["key"] = "7654321"
        self.proof_card = card_copy(PROOF_CARD)
        self.proof_card["content"]["solution"].append({"type": "text", "value": "Закрытый эталон"})
        self.proof = self.create_task(self.proof_card, self.teacher, max_points=2)
        tests = [self.create_task(number, self.teacher) for _ in range(3)]
        self.template_id = self.create_template(self.teacher, *tests, self.proof)
        self.list_url = reverse("bank:template_list")
        self.url = reverse("work:issue_template", args=[self.template_id])
        self.client.force_login(self.teacher)

    def create_student(self, username, first_name, grade, teacher):
        user = User.objects.create_user(username, first_name=first_name, role=User.Role.STUDENT)
        return Student.objects.create(user=user, teacher=teacher, initial="А", grade=grade)

    def create_task(self, card, actor, *, max_points=1):
        slots = validate_task_definition(**card).image_slots
        return create_task(
            actor=actor, topic=self.topic, grade=9, source="Источник", difficulty=2,
            max_points=max_points, images={slot: uploaded(make_image()) for slot in slots},
            **card_copy(card),
        )

    def create_template(self, teacher, *tasks):
        return create_template(
            actor=teacher, title="Личная работа", description="Описание состава",
            direction="oge", kind="mixed", task_ids=[task.pk for task in tasks],
        )

    def change_solution(self):
        card = card_copy(self.proof_card)
        card["content"]["solution"].append({"type": "text", "value": "Обновлённый эталон"})
        update_task(
            actor=self.teacher, task_id=self.proof.pk, topic=self.topic, grade=9,
            source="Источник", difficulty=2, max_points=2,
            assets={link.slot: link.asset for link in self.proof.asset_links.all()}, **card,
        )

    def submission(self, response=None, **overrides):
        if response is None:
            response = self.client.get(self.url)
        return {
            "request_id": str(response.context["form"]["request_id"].value()),
            "expected_version": response.context["preview"]["version"],
            "student_ids": [str(self.second.pk), str(self.first.pk)],
            "attempt_limit": "2",
            "pages_required": "optional",
            "due_on": "",
            **overrides,
        }

    def assert_no_issue(self):
        self.assertFalse(Assignment.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_preview_and_issue_two_students_without_deadline(self):
        self.assertContains(self.client.get(self.list_url), self.url)
        response = self.client.get(self.url)
        self.assertContains(response, "Личная работа")
        self.assertContains(response, "Описание состава")
        self.assertContains(response, "Заданий: 4")
        self.assertContains(response, "Направление отличается", count=1)
        self.assertNotContains(response, "Чужой")
        self.assertContains(response, "<strong>5</strong>", html=True)
        self.assertContains(response, "<strong>3</strong>", html=True)
        self.assertContains(response, "подтверждает учитель")
        for secret in ("Закрытый эталон", "7654321", "bank/assets/", "assignment_ids"):
            self.assertNotContains(response, secret)
        self.assert_no_issue()

        payload = self.submission(response, recipient_names="Подставное имя", pages_required="required")
        response = self.client.post(self.url, payload)
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        assignments = list(Assignment.objects.order_by("student_id"))
        self.assertEqual([assignment.student_id for assignment in assignments], [self.first.pk, self.second.pk])
        self.assertTrue(all(assignment.pages_required and assignment.attempt_limit == 2 for assignment in assignments))
        self.assertEqual(list(Deadline.objects.values_list("due_on", flat=True)), [None, None])
        response = self.client.get(self.list_url)
        self.assertContains(response, "Работа выдана: Алёна А., Борис А.")
        self.assertNotContains(response, "Подставное имя")
        self.client.get(self.list_url)
        self.assertEqual(Assignment.objects.count(), 2)

    def test_proof_only_and_empty_student_list(self):
        template_id = self.create_template(self.teacher, self.proof)
        url = reverse("work:issue_template", args=[template_id])
        response = self.client.get(url)
        self.assertContains(response, "Тренировка")
        self.assertContains(response, "без процента")
        self.assertContains(response, "<strong>2</strong>", html=True)

        Student.objects.filter(teacher=self.teacher).delete()
        response = self.client.get(url)
        self.assertContains(response, reverse("accounts:student_create"))
        self.assertNotContains(response, 'id="issue-form"')
        self.assert_no_issue()

    def test_form_errors_keep_current_choices_and_request_id(self):
        payload = self.submission(attempt_limit="3", pages_required="required", due_on="2030-02-31")
        response = self.client.post(self.url, payload)
        self.assertIn("due_on", response.context["form"].errors)
        self.assertEqual(response.context["selected_count"], 2)
        for field in ("attempt_limit", "pages_required", "due_on", "request_id"):
            self.assertEqual(response.context["form"][field].value(), payload[field])
        self.assert_no_issue()

    def test_moscow_date_is_validated_only_for_new_issue(self):
        day = "2026-01-15"
        payload = self.submission(due_on=day)
        before_midnight = datetime(2026, 1, 15, 20, 59, tzinfo=timezone.utc)
        after_midnight = datetime(2026, 1, 15, 21, 0, tzinfo=timezone.utc)
        with patch("work.services.timezone.now", return_value=before_midnight):
            self.assertContains(self.client.get(self.url), 'min="2026-01-15"')
            self.assertRedirects(self.client.post(self.url, payload), self.list_url, fetch_redirect_response=False)

        with patch("work.services.timezone.now", return_value=after_midnight):
            self.assertContains(self.client.get(self.url), 'min="2026-01-16"')
            with patch("work.views.preview_issue", side_effect=AssertionError("Успешный повтор не читает банк")):
                replay = self.client.post(self.url, payload)
            self.assertRedirects(replay, self.list_url, fetch_redirect_response=False)
            fresh = self.submission(due_on=day)
            response = self.client.post(self.url, fresh)
            self.assertContains(response, "Срок не может быть раньше сегодняшней даты по Москве.")
            self.assertContains(response, 'min="2026-01-16"')
            self.assertEqual(response.context["form"]["due_on"].value(), day)
            self.assertEqual(response.context["selected_count"], 2)
        self.assertEqual(list(Deadline.objects.values_list("due_on", flat=True)), [date(2026, 1, 15)] * 2)
        self.assertFalse(Assignment.objects.filter(pages_required=True).exists())
        self.assertEqual(Operation.objects.count(), 1)

    def test_foreign_template_and_mixed_recipient_list_are_denied(self):
        foreign_task = self.create_task(NUMBER_CARD, self.other)
        foreign_template = self.create_template(self.other, foreign_task)
        foreign_url = reverse("work:issue_template", args=[foreign_template])
        payload = self.submission()
        self.assertEqual(self.client.get(foreign_url).status_code, 404)
        self.assertEqual(self.client.post(foreign_url, payload).status_code, 404)

        payload["student_ids"].append(str(self.foreign.pk))
        response = self.client.post(self.url, payload)
        self.assertContains(response, "Один или несколько выбранных учеников недоступны.")
        self.assertEqual(response.context["selected_count"], 2)
        self.assertNotContains(response, "Чужой")
        self.assert_no_issue()

    def test_role_password_change_and_csrf(self):
        self.assertEqual(Client().get(self.url).status_code, 302)
        self.client.force_login(self.first.user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        User.objects.filter(pk=self.teacher.pk).update(must_change=True)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        User.objects.filter(pk=self.teacher.pk).update(must_change=False)

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.teacher)
        page = client.get(self.url)
        payload = self.submission(page)
        self.assertEqual(client.post(self.url, payload).status_code, 403)
        self.assert_no_issue()
        payload["csrfmiddlewaretoken"] = str(page.context["csrf_token"])
        self.assertRedirects(client.post(self.url, payload), self.list_url, fetch_redirect_response=False)

    def test_missing_and_substituted_version_cannot_issue(self):
        payload = self.submission()
        del payload["expected_version"]
        with patch("work.views.issue") as issue_service:
            response = self.client.post(self.url, payload)
        issue_service.assert_not_called()
        self.assertContains(response, "Версия работы отсутствует.")
        self.assert_no_issue()

        other_template = self.create_template(self.teacher, self.proof)
        other_url = reverse("work:issue_template", args=[other_template])
        payload["expected_version"] = self.client.get(other_url).context["preview"]["version"]
        response = self.client.post(self.url, payload)
        self.assertContains(response, "Работа изменилась.", status_code=409)
        self.assert_no_issue()

    def test_solution_only_change_requires_explicit_confirmation(self):
        original = self.client.get(self.url)
        payload = self.submission(original, attempt_limit="1", pages_required="required", due_on="2034-01-22")
        self.change_solution()

        response = self.client.post(self.url, payload)
        self.assertContains(
            response, "Работа изменилась. Проверьте обновлённый состав и подтвердите выдачу заново.",
            status_code=409,
        )
        self.assertContains(response, reverse("bank:template_edit", args=[self.template_id]), status_code=409)
        self.assertNotContains(response, "Обновлённый эталон", status_code=409)
        self.assertEqual(response.context["preview"]["modes"], original.context["preview"]["modes"])
        self.assertEqual(response.context["selected_count"], 2)
        for field in ("request_id", "attempt_limit", "pages_required", "due_on"):
            self.assertEqual(response.context["form"][field].value(), payload[field])
        self.assert_no_issue()

        refreshed = response.context["preview"]["version"]
        self.assertNotEqual(refreshed, payload["expected_version"])
        payload["expected_version"] = refreshed
        self.assertRedirects(self.client.post(self.url, payload), self.list_url, fetch_redirect_response=False)
        self.assertEqual(Assignment.objects.count(), 2)
        self.assertEqual(str(Operation.objects.get().request_id), payload["request_id"])

    def test_replay_with_different_version_and_intentional_new_issue(self):
        payload = self.submission()
        self.assertRedirects(self.client.post(self.url, payload), self.list_url, fetch_redirect_response=False)
        first_ids = set(Assignment.objects.values_list("pk", flat=True))
        self.change_solution()
        new_form = self.submission()
        self.assertNotEqual(new_form["request_id"], payload["request_id"])
        self.assertNotEqual(new_form["expected_version"], payload["expected_version"])

        payload["expected_version"] = new_form["expected_version"]
        with patch("work.views.preview_issue", side_effect=AssertionError("Повтор не должен строить предпросмотр")):
            with patch("work.services.get_issue_snapshot") as snapshot:
                response = self.client.post(self.url, payload)
            snapshot.assert_not_called()
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.assertEqual(set(Assignment.objects.values_list("pk", flat=True)), first_ids)

        response = self.client.post(self.url, {**payload, "pages_required": "required"})
        self.assertContains(response, "Этот запрос уже обработан с другими настройками.", status_code=409)
        self.assertEqual(response.context["form"]["request_id"].value(), payload["request_id"])
        self.assertEqual(Operation.objects.count(), 1)
        self.assertRedirects(self.client.post(self.url, new_form), self.list_url, fetch_redirect_response=False)
        self.assertEqual(Assignment.objects.count(), 4)
        self.assertEqual(Operation.objects.count(), 2)

    def test_conflict_after_template_deletion_preserves_saved_result(self):
        payload = self.submission()
        self.assertRedirects(self.client.post(self.url, payload), self.list_url, fetch_redirect_response=False)
        ids = list(Assignment.objects.order_by("student_id").values_list("pk", flat=True))
        saved = Operation.objects.get()
        self.assertEqual(saved.result, {"assignment_ids": ids})
        Template.objects.get(pk=self.template_id).delete()

        response = self.client.post(self.url, {**payload, "attempt_limit": "3"})
        self.assertContains(response, "Этот запрос уже обработан с другими настройками.", status_code=409)
        self.assertEqual(response.context["form"]["request_id"].value(), payload["request_id"])
        self.assertNotContains(response, "Закрытый эталон", status_code=409)
        self.assertNotContains(response, "Открыть новую форму выдачи", status_code=409)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(list(Assignment.objects.order_by("student_id").values_list("pk", flat=True)), ids)
        self.assertEqual(Operation.objects.count(), 1)
        saved.refresh_from_db()
        self.assertEqual(saved.result, {"assignment_ids": ids})

    def test_unchanged_replay_after_template_deletion_preserves_saved_result(self):
        payload = self.submission()
        self.assertRedirects(self.client.post(self.url, payload), self.list_url, fetch_redirect_response=False)
        ids = list(Assignment.objects.order_by("student_id").values_list("pk", flat=True))
        saved = Operation.objects.get()
        self.assertEqual(saved.result, {"assignment_ids": ids})
        Template.objects.get(pk=self.template_id).delete()

        with patch("work.views.preview_issue", side_effect=AssertionError("Повтор не читает шаблон")):
            response = self.client.post(self.url, payload)
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.assertEqual(list(Assignment.objects.order_by("student_id").values_list("pk", flat=True)), ids)
        self.assertEqual(Operation.objects.count(), 1)
        saved.refresh_from_db()
        self.assertEqual(saved.result, {"assignment_ids": ids})

    def test_changed_version_is_visible_even_with_field_error(self):
        payload = self.submission(attempt_limit="4")
        self.change_solution()

        response = self.client.post(self.url, payload)
        self.assertContains(response, "Работа изменилась.", status_code=409)
        self.assertContains(response, "Подтвердить выдачу", status_code=409)
        self.assertIn("attempt_limit", response.context["form"].errors)
        refreshed = response.context["preview"]["version"]
        self.assertNotEqual(refreshed, payload["expected_version"])
        self.assertContains(response, f'name="expected_version" value="{refreshed}"', status_code=409)
        self.assert_no_issue()

        corrected = {**payload, "attempt_limit": "3"}
        response = self.client.post(self.url, corrected)
        self.assertContains(response, "Работа изменилась.", status_code=409)
        self.assert_no_issue()

        confirmed = {**corrected, "expected_version": refreshed}
        self.assertRedirects(self.client.post(self.url, confirmed), self.list_url, fetch_redirect_response=False)
        self.assertEqual(Assignment.objects.filter(attempt_limit=3).count(), 2)
        self.assertEqual(str(Operation.objects.get().request_id), payload["request_id"])
