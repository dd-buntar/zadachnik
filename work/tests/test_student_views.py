import json
from datetime import date
from uuid import uuid4

from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import Student, User
from bank import create_task
from bank.models import Topic
from bank.services import create_template
from bank.tests.card_examples import CHOICE_CARD, EXTENDED_CARD, MATCHING_CARD, NUMBER_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.validators import validate_task_definition
from work import issue
from work.models import Assignment, Attempt


class StudentViewTests(TemporaryStorageMixin, TestCase):
    def test_draft_replay_recovers_lost_confirmation_but_other_tab_conflicts(self):
        pk = self.make_work("Черновики")
        self.client.post(self.work_url("assignment_open", pk))
        payload = {"value": "1", "request_id": str(uuid4())}
        first = self.action(pk, "draft", **payload)
        self.assertEqual(first.status_code, 200)
        for _ in range(2):
            replay = self.action(pk, "draft", **payload)
            self.assertEqual(replay.status_code, 200)
            self.assertEqual(replay.json(), first.json())
        foreign = self.action(pk, "draft", value="1", request_id=str(uuid4()))
        self.assertEqual(foreign.status_code, 409)
        conflict = self.action(pk, "draft", **(payload | {"value": "12"}))
        self.assertEqual(conflict.json()["code"], "request_conflict")
        new = self.action(pk, "draft", version=first.json()["version"], value="12", request_id=str(uuid4()))
        self.assertEqual(new.status_code, 200)
        self.assertEqual(new.json()["current"]["answers"][0]["value"], "12")
        checked = self.action(pk, "check", version=new.json()["version"], value="12", request_id=str(uuid4()))
        self.assertFalse(checked.json()["correct"])
        replay_after_check = self.action(pk, "draft", **payload).json()
        self.assertGreater(replay_after_check["current"]["answers"][0]["version"], first.json()["version"])
        self.assertIsNone(replay_after_check["current"]["answers"][0]["value"])
        self.assertEqual(Attempt.objects.count(), 1)

    def test_action_and_replay_include_current_states_of_both_numbers(self):
        pk = self.make_work("Две вкладки", NUMBER_CARD, NUMBER_CARD)
        self.client.post(self.work_url("assignment_open", pk))
        first = {"value": "0,5", "request_id": str(uuid4())}
        checked = self.action(pk, "check", **first).json()
        second = self.action(pk, "check", position=2, value="0,5", request_id=str(uuid4())).json()
        replay = self.action(pk, "check", **first).json()
        self.assertEqual(replay["progress"], checked["progress"])
        self.assertEqual(checked["progress"]["correct"], 1)
        for result in (second, replay):
            self.assertEqual(result["current"]["progress"], {"total": 2, "completed": 2, "correct": 2})
            self.assertEqual([a["state"] for a in result["current"]["answers"]], ["correct", "correct"])
        self.assertEqual(Attempt.objects.count(), 2)

    def setUp(self):
        super().setUp()
        self.teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.student = self.make_student("student")
        self.other = self.make_student("other")
        self.topic = Topic.objects.create(name="Алгебра")
        self.client.force_login(self.student.user)

    def make_student(self, username):
        user = User.objects.create_user(username, role=User.Role.STUDENT)
        return Student.objects.create(user=user, teacher=self.teacher, initial="А", grade=9)

    def make_work(self, title, *cards, student=None, due_on=None):
        tasks = [
            create_task(actor=self.teacher, topic=self.topic, grade=9, difficulty=2,
                        max_points=1, source="Источник", **card,
                        images={slot: uploaded(make_image()) for slot in validate_task_definition(**card).image_slots})
            for card in cards or (NUMBER_CARD,)
        ]
        template = create_template(actor=self.teacher, title=title, description="", direction="oge",
                                   kind="mixed", task_ids=[task.pk for task in tasks])
        return issue(actor=self.teacher, template_id=template, student_ids=[(student or self.student).pk],
                     attempt_limit=2, pages_required=False, due_on=due_on,
                     request_id=uuid4())["assignment_ids"][0]

    def work_url(self, name, pk, *args):
        return reverse(f"work:student_{name}", args=[pk, *args])

    def action(self, pk, action, version=0, position=1, **fields):
        return self.client.post(
            self.work_url("answer_action", pk, position),
            json.dumps({"action": action, "version": version, "stage_number": 1, **fields}),
            content_type="application/json",
        )

    def test_list_and_first_open_require_no_get_write_and_post_csrf(self):
        index = reverse("work:student_assignment_list")
        self.assertContains(self.client.get(reverse("accounts:student_home")), index)
        self.assertContains(self.client.get(index), "У вас пока нет выданных работ.")
        pk = self.make_work("Личная работа", due_on=date(2100, 1, 2))
        self.make_work("Чужая работа", student=self.other)
        response = self.client.get(index)
        self.assertContains(response, "Личная работа")
        self.assertContains(response, "02.01.2100")
        self.assertNotContains(response, "Чужая работа")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student.user)
        detail = self.work_url("assignment", pk)
        open_url = self.work_url("assignment_open", pk)
        response = client.get(detail)
        self.assertNotContains(response, "Вычислите значение выражения.")
        self.assertEqual(client.get(open_url).status_code, 405)
        self.assertEqual(client.post(open_url).status_code, 403)
        self.assertEqual(Assignment.objects.get(pk=pk).status, Assignment.Status.ISSUED)
        token = client.cookies["csrftoken"].value
        self.assertRedirects(client.post(open_url, {"csrfmiddlewaretoken": token}), detail)
        self.assertEqual(Assignment.objects.get(pk=pk).status, Assignment.Status.IN_PROGRESS)
        action_url = self.work_url("answer_action", pk, 1)
        self.assertEqual(client.get(action_url).status_code, 405)
        self.assertEqual(client.post(action_url, {}, content_type="application/json").status_code, 403)
        self.assertContains(client.get(index), "Продолжить")

    def test_mixed_work_is_listed_and_blocked_by_all_entry_points(self):
        pk = self.make_work("Смешанная", NUMBER_CARD, EXTENDED_CARD)
        self.assertContains(self.client.get(reverse("work:student_assignment_list")), "пока нельзя решать")
        for response in (self.client.get(self.work_url("assignment", pk)),
                         self.client.post(self.work_url("assignment_open", pk))):
            self.assertContains(response, "пока нельзя решать", status_code=409)
            self.assertNotContains(response, "Вычислите", status_code=409)
        self.assertEqual(self.action(pk, "draft", value="0,5").status_code, 409)
        self.assertEqual(Assignment.objects.get(pk=pk).status, Assignment.Status.ISSUED)

    def test_snapshot_markup_and_images_only_include_student_sections(self):
        choice = card_copy(CHOICE_CARD)
        choice["content"]["solution"].append({"type": "text", "value": "HIDDEN_SOLUTION_MARKER"})
        choice["content"]["hint"].append({"type": "image", "slot": "hint_image", "alt": "Подсказка с рисунком"})
        pk = self.make_work("Три типа", NUMBER_CARD, choice, MATCHING_CARD)
        self.client.post(self.work_url("assignment_open", pk))
        response = self.client.get(self.work_url("assignment", pk))
        self.assertContains(response, "data-task-math")
        self.assertContains(response, "Подсказка с рисунком")
        self.assertContains(response, "Выберите один вариант")
        self.assertContains(response, "Элемент А")
        self.assertNotContains(response, "HIDDEN_SOLUTION_MARKER")
        self.assertNotContains(response, "solution_graph")
        self.assertNotContains(response, "Сдать")
        for slot in ("graph_a", "hint_image"):
            drawing = self.client.get(self.work_url("item_image", pk, 2, slot))
            self.assertEqual(drawing.status_code, 200)
            self.assertEqual(drawing.headers["X-Content-Type-Options"], "nosniff")
            self.assertIn("no-store", drawing.headers["Cache-Control"])
            self.assertEqual(b"".join(drawing.streaming_content), make_image())
        self.assertEqual(self.client.get(self.work_url("item_image", pk, 2, "solution_graph")).status_code, 404)
        self.client.force_login(self.other.user)
        self.assertEqual(self.client.get(self.work_url("assignment", pk)).status_code, 404)
        self.assertEqual(self.client.post(self.work_url("assignment_open", pk)).status_code, 404)
        self.assertEqual(self.client.get(self.work_url("item_image", pk, 2, "graph_a")).status_code, 404)
        self.assertEqual(self.action(pk, "check", value="0,5", request_id=str(uuid4())).status_code, 404)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("work:student_assignment_list")).status_code, 403)

    def test_draft_relogin_replay_conflict_skip_and_completed_work(self):
        pk = self.make_work("Решение")
        self.client.post(self.work_url("assignment_open", pk))
        draft = self.action(pk, "draft", value="0,5").json()
        self.assertEqual(draft["attempts_used"], 0)
        self.client.logout()
        self.client.force_login(self.student.user)
        detail = self.work_url("assignment", pk)
        self.assertContains(self.client.get(detail), 'data-input value="0,5"')
        stale = self.action(pk, "draft", value="9")
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["code"], "answer_conflict")
        skipped = self.action(pk, "skip", version=draft["version"]).json()
        self.assertEqual(skipped["progress"]["completed"], 1)
        unskipped = self.action(pk, "unskip", version=skipped["version"]).json()
        result = self.action(pk, "check", version=unskipped["version"], value="0.5", request_id=str(uuid4()))
        self.assertEqual(result.status_code, 422)
        payload = {"version": unskipped["version"], "value": "0,5", "request_id": str(uuid4())}
        checked = self.action(pk, "check", **payload)
        self.assertEqual(checked.status_code, 200)
        self.assertEqual(self.action(pk, "check", **payload).json(), checked.json())
        self.assertEqual(Attempt.objects.count(), 1)
        self.assertEqual(checked.json()["progress"], {"total": 1, "completed": 1, "correct": 1})
        self.assertNotIn("value", checked.json())
        self.assertContains(self.client.get(detail), "В процессе")
