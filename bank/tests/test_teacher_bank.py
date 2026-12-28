from copy import deepcopy
from unittest.mock import patch
from urllib.parse import urlencode

from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import bank
from accounts.models import Student, User
from bank.models import Topic
from bank.tests.card_examples import ALL_CARDS
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.tests.test_models import create_teacher
from bank.validators import validate_task_definition
from bank.views import _display_slots


class TeacherBankTests(TemporaryStorageMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = create_teacher("teacher-a")
        self.other = create_teacher("teacher-b")
        self.admin = User.objects.create_user("editor", role=User.Role.ADMIN, is_staff=True)
        self.student = User.objects.create_user("student", role=User.Role.STUDENT)
        Student.objects.create(user=self.student, teacher=self.teacher, initial="А", grade=9)
        self.algebra = Topic.objects.create(name="Алгебра")
        self.geometry = Topic.objects.create(name="Геометрия")
        self.client.force_login(self.teacher)
        self.list_url = reverse("bank:task_list")

    def card(self, index, actor=None, topic=None, grade=9, image_width=20):
        example = deepcopy(ALL_CARDS[index])
        if index == 0:
            example["content"]["statement"] = [
                {"type": "image", "slot": "figure", "alt": ""},
            ]
            example["content"]["solution"].append({"type": "image", "slot": "secret", "alt": ""})
        slots = validate_task_definition(**example).image_slots
        return bank.create_task(
            actor=actor or self.admin, grade=grade, topic=topic or self.algebra, difficulty=2,
            source="FIPI\n2026", max_points=2 if example["kind"] == "extended" else 1,
            images={slot: uploaded(make_image(size=(image_width, 10))) for slot in slots},
            **example,
        )

    def ids(self, client=None, **filters):
        response = (client or self.client).get(self.list_url, filters)
        self.assertEqual(response.status_code, 200)
        return [row["pk"] for row in response.context["rows"]]

    def test_exact_scope_filters_reset_and_back_link(self):
        common = self.card(0)
        mine = self.card(2, self.teacher, self.geometry)
        other = self.card(0, self.other)
        grade11 = self.card(1, grade=11)
        second = Client()
        second.force_login(self.other)
        self.assertEqual(self.ids(), [common.pk, mine.pk, grade11.pk])
        self.assertEqual(self.ids(second), [common.pk, other.pk, grade11.pk])
        self.assertEqual(self.ids(grade=9), [common.pk, mine.pk])
        self.assertEqual(self.ids(topic=self.algebra.pk), [common.pk, grade11.pk])
        self.assertEqual(self.ids(kind="matching"), [mine.pk])
        filters = {"grade": 9, "topic": self.geometry.pk, "kind": "matching"}
        self.assertEqual(self.ids(**filters), [mine.pk])
        query = urlencode(filters)
        response = self.client.get(self.list_url, filters)
        detail = reverse("bank:task_detail", args=[mine.pk])
        self.assertContains(response, f"{detail}?{query}".replace("&", "&amp;"))
        detail_response = self.client.get(detail, {**filters, "next": "https://example.invalid/"})
        self.assertContains(detail_response, f"{self.list_url}?{query}".replace("&", "&amp;"))
        self.assertNotContains(detail_response, "example.invalid")
        self.assertContains(response, f'href="{self.list_url}">Сбросить фильтры')
        self.assertEqual(self.ids(), [common.pk, mine.pk, grade11.pk])
        self.assertContains(self.client.get(reverse("accounts:student_list")), self.list_url)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_empty_bank_and_no_results_are_distinct(self):
        self.card(0, self.other)
        self.assertContains(self.client.get(self.list_url), "Пока нет доступных заданий")
        self.card(0)
        self.assertContains(self.client.get(self.list_url, {"grade": 11}), "По выбранным фильтрам заданий нет")
        for filters in ({"grade": 10}, {"topic": "bad"}, {"kind": "proof"}, {"topic": "9" * 100}):
            with self.subTest(filters=filters):
                response = self.client.get(self.list_url, filters)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["filters"].errors)
                self.assertEqual(response.context["rows"], [])
        response = self.client.get(self.list_url)
        self.assertContains(response, 'loading="lazy"')
        self.assertNotContains(response, "Условие из рисунка")

    def test_display_all_five_cards_with_only_approved_sections(self):
        tasks = [self.card(index) for index in range(len(ALL_CARDS))]
        listing = self.client.get(self.list_url)
        for index, example in enumerate(ALL_CARDS):
            with self.subTest(kind=example["kind"], key=example["key"]):
                task = tasks[index]
                response = self.client.get(reverse("bank:task_detail", args=[task.pk]))
                self.assertContains(response, task.get_kind_display())
                self.assertContains(response, "FIPI\n2026")
                self.assertNotContains(response, "Правильный ответ")
                self.assertNotContains(response, "Эталонное решение")
                self.assertNotContains(response, "Критерии")
                self.assertNotContains(response, "data-task-form")
                detail_card = response.context["card"]
                list_card = listing.context["rows"][index]
                self.assertEqual(detail_card, list_card)
                self.assertEqual(bool(detail_card["options"]), "options" in example["content"])
                self.assertEqual(bool(detail_card["elements"]), example["kind"] == "matching")
                self.assertEqual(detail_card["proof"], example["content"].get("has_final_answer") is False)
                self.assertNotContains(response, 'loading="lazy"')
                if index == 0:
                    self.assertContains(response, self.image_url(task))
                    self.assertContains(listing, self.image_url(task))
                    for page in (response, listing):
                        self.assertNotContains(page, self.image_url(task, "secret"))
                        self.assertNotContains(page, "У дробей уже одинаковые знаменатели")
                if example["kind"] == "matching":
                    self.assertEqual([row["marker"] for row in list_card["elements"]], ["А", "Б", "В"])
                    self.assertNotContains(listing, "val_1")
        self.assertContains(listing, 'data-latex="y=x^2"')
        self.assertContains(listing, "Выберите одну комбинацию")
        self.assertContains(listing, "Конечный ответ не требуется.")
        self.assertNotContains(listing, "data-task-form")
        self.assertNotContains(listing, "1 балл —")

    def test_pagination_filters_back_link_and_batched_images(self):
        self.card(0, self.other)
        self.card(1, grade=11)
        tasks = [self.card(0) for _ in range(11)]
        filters = {"grade": 9, "topic": self.algebra.pk, "kind": "number"}
        query = urlencode(filters).replace("&", "&amp;")
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.list_url, filters)
        self.assertEqual([row["pk"] for row in response.context["rows"]], [task.pk for task in tasks[:10]])
        self.assertContains(response, f'href="?{query}&amp;page=2"')
        self.assertNotContains(response, self.image_url(tasks[-1]))
        self.assertEqual(sum('FROM "bank_taskasset"' in item["sql"] for item in queries), 1)
        self.assertTrue(any("LIMIT 10" in item["sql"] for item in queries))
        self.assertEqual(self.ids(**filters, page=2), [tasks[-1].pk])
        self.assertEqual(self.ids(**filters, page=999), [tasks[-1].pk])
        for invalid in ("wrong", "-1", "9" * 100):
            self.assertEqual(self.ids(**filters, page=invalid), [task.pk for task in tasks[:10]])
        detail = reverse("bank:task_detail", args=[tasks[-1].pk])
        response = self.client.get(detail, {**filters, "page": 2})
        self.assertContains(response, f"{self.list_url}?{query}&amp;page=2#task-{tasks[-1].pk}")

    def image_url(self, task, slot="figure"):
        return reverse("bank:task_image", args=[task.pk, slot])

    def test_image_scope_by_card_and_slot_with_account_switch(self):
        common = self.card(0)
        mine = self.card(0, self.teacher, image_width=23)
        other = self.card(0, self.other, image_width=31)
        for task, width in ((common, 20), (mine, 23)):
            self.assertEqual(self.client.get(reverse("bank:task_detail", args=[task.pk])).status_code, 200)
            response = self.client.get(self.image_url(task))
            self.addCleanup(response.close)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "image/png")
            self.assertIn("no-store", response["Cache-Control"])
            self.assertIn("private", response["Cache-Control"])
            self.assertEqual(b"".join(response.streaming_content), make_image(size=(width, 10)))
        for path in (self.image_url(other), self.image_url(mine, "missing"), self.image_url(mine, "secret"),
                     reverse("bank:task_detail", args=[other.pk])):
            self.assertEqual(self.client.get(path).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.image_url(mine)).status_code, 404)
        response = self.client.get(self.image_url(other))
        self.addCleanup(response.close)
        self.assertEqual(b"".join(response.streaming_content), make_image(size=(31, 10)))

    def test_image_uses_the_link_from_the_same_snapshot_as_the_statement(self):
        task = self.card(0)
        url = self.image_url(task)
        public = make_image()
        solution = make_image(size=(31, 10))
        revised = deepcopy(task.content)
        revised["statement"] = [{"type": "text", "value": "Вычислите выражение."}]
        revised["solution"][-1]["slot"] = "figure"

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url)
        reads = [
            item["sql"] for item in queries
            if any(f'"{table}"' in item["sql"] for table in ("bank_task", "bank_taskasset", "bank_asset"))
        ]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), public)
        response.close()

        def display_slots_and_update(content):
            visible = _display_slots(content)
            # Commit the revision before the view can do any further reads.
            bank.update_task(
                actor=self.admin, task_id=task.pk, topic=self.algebra, grade=task.grade,
                kind=task.kind, source=task.source, difficulty=task.difficulty,
                max_points=task.max_points, content=revised, key=task.key,
                images={"figure": uploaded(solution)},
            )
            return visible

        with patch("bank.views._display_slots", side_effect=display_slots_and_update) as slots:
            response = self.client.get(url)
        self.addCleanup(response.close)
        slots.assert_called_once()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), public)
        self.assertIn("private", response["Cache-Control"])
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.get(url).status_code, 404)

        self.assertEqual(len(reads), 1, reads)
        for table in ("bank_task", "bank_taskasset", "bank_asset"):
            self.assertIn(f'"{table}"', reads[0])

    def test_denied_roles_and_sessions_for_all_endpoints(self):
        task = self.card(0)
        urls = (self.list_url, reverse("bank:task_detail", args=[task.pk]), self.image_url(task))
        for actor, status in ((None, 302), (self.student, 403), (self.admin, 403)):
            client = Client()
            if actor:
                client.force_login(actor)
            for url in urls:
                self.assertEqual(client.get(url).status_code, status)
        self.teacher.must_change = True
        self.teacher.save(update_fields=["must_change"])
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403)
        self.teacher.is_active = False
        self.teacher.save(update_fields=["is_active"])
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 302)

    def test_admin_still_has_its_own_image_and_task_routes(self):
        task = self.card(0)
        self.admin.user_permissions.add(Permission.objects.get(
            content_type__app_label="bank", codename="view_task",
        ))
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin:bank_task_changelist")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:bank_task_change", args=[task.pk])).status_code, 200)
        response = self.client.get(reverse("admin:bank_task_image", args=[task.pk, "figure"]))
        self.addCleanup(response.close)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), make_image())
