from copy import deepcopy
from unittest.mock import patch

from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse

import bank
from accounts import AccessDenied, AccessReason
from accounts.models import User
from bank.models import Task, Template, TemplateItem, Topic
from bank.services import create_template, get_template, list_templates, update_template
from bank.tests.card_examples import ALL_CARDS
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.tests.test_models import create_task, create_teacher


class TemplateBuilderTests(TemporaryStorageMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = create_teacher("builder-owner")
        cls.other = create_teacher("builder-other")
        cls.admin = User.objects.create_user("builder-admin", role=User.Role.ADMIN, is_staff=True)
        cls.algebra = Topic.objects.create(name="Алгебра")
        cls.geometry = Topic.objects.create(name="Геометрия")
        cls.first = create_task(cls.algebra, cls.admin)
        cls.second = create_task(cls.geometry, cls.teacher, grade=11)
        cls.third = create_task(cls.algebra, cls.admin)
        cls.foreign = create_task(cls.algebra, cls.other)

    def setUp(self):
        super().setUp()
        self.client.force_login(self.teacher)
        self.new = reverse("bank:template_create")
        self.list_url = reverse("bank:template_list")

    def create(self, actor=None, title="Личная работа"):
        return create_template(
            actor=actor or self.teacher, title=title, description="Описание", direction="oge",
            kind="mixed", task_ids=[self.first.pk, self.second.pk] if actor is None else [self.first.pk],
        )

    def post(self, url=None, action="save", task_ids=None, **fields):
        if task_ids is None:
            task_ids = [self.second.pk, self.first.pk]
        return self.client.post(url or self.new, {
            "action": action, "title": "Смешанная работа", "description": "Для повторения",
            "kind": "mixed", "direction": "ege", "task_ids": ",".join(map(str, task_ids)),
            **fields,
        })

    def test_list_only_own_templates_and_empty_state(self):
        self.assertContains(self.client.get(reverse("accounts:student_list")), self.list_url)
        self.assertContains(self.client.get(self.list_url), "У вас пока нет шаблонов работ.")
        own = self.create()
        foreign = self.create(actor=self.other, title="Чужой шаблон")
        response = self.client.get(self.list_url)
        self.assertContains(response, reverse("bank:template_edit", args=[own]))
        self.assertNotContains(response, reverse("bank:template_edit", args=[foreign]))
        self.assertNotContains(response, "Чужой шаблон")
        self.assertEqual(response.context["templates"][0].task_count, 2)

    def test_list_denies_stale_actor_after_deactivation(self):
        template_id = self.create()
        actor = User.objects.get(pk=self.teacher.pk)
        self.assertEqual([template.pk for template in list_templates(actor=actor)], [template_id])
        User.objects.filter(pk=actor.pk).update(is_active=False)

        with self.assertRaises(AccessDenied) as caught:
            list_templates(actor=actor)
        self.assertEqual(caught.exception.reason, AccessReason.ACCOUNT_INACTIVE)

    def test_list_denies_stale_actor_after_password_change_required(self):
        template_id = self.create()
        actor = User.objects.get(pk=self.teacher.pk)
        self.assertEqual([template.pk for template in list_templates(actor=actor)], [template_id])
        User.objects.filter(pk=actor.pk).update(must_change=True)

        with self.assertRaises(AccessDenied) as caught:
            list_templates(actor=actor)
        self.assertEqual(caught.exception.reason, AccessReason.PASSWORD_CHANGE_REQUIRED)

    def test_create_open_edit_and_keep_id(self):
        response = self.post(owner=self.other.pk)
        template = Template.objects.get()
        url = reverse("bank:template_edit", args=[template.pk])
        self.assertRedirects(response, url)
        self.assertEqual(template.owner_id, self.teacher.pk)
        opened = self.client.get(url)
        self.assertEqual(opened.context["task_ids"], [self.second.pk, self.first.pk])
        self.assertContains(opened, "Геометрия, Алгебра")
        moved = self.post(url, "up:2", opened.context["task_ids"], edit_token=opened.context["edit_token"])
        self.assertEqual(moved.context["task_ids"], [self.first.pk, self.second.pk])
        reordered = self.post(url, task_ids=moved.context["task_ids"], edit_token=moved.context["edit_token"])
        self.assertRedirects(reordered, url)
        opened = self.client.get(url)
        self.assertEqual(opened.context["task_ids"], [self.first.pk, self.second.pk])

        removed = self.post(url, "remove:1", opened.context["task_ids"], edit_token=opened.context["edit_token"])
        self.assertEqual(removed.context["task_ids"], [self.second.pk])
        added = self.post(url, f"add:{self.third.pk}", removed.context["task_ids"], edit_token=removed.context["edit_token"])
        saved = self.post(
            url, task_ids=added.context["task_ids"], edit_token=added.context["edit_token"],
            title="Новое название", description="Новое описание", direction="oge", kind="revision",
        )
        self.assertRedirects(saved, url)
        self.assertEqual(Template.objects.count(), 1)
        current = get_template(actor=self.teacher, template_id=template.pk)
        self.assertEqual(
            [current[name] for name in ("title", "description", "direction", "kind")],
            ["Новое название", "Новое описание", "oge", "revision"],
        )
        self.assertEqual(current["items"], [
            {"position": 1, "task_id": self.second.pk}, {"position": 2, "task_id": self.third.pk},
        ])
        self.assertTrue(Task.objects.filter(pk=self.first.pk).exists())

    def test_picker_carries_form_through_filters_pages_detail_and_back(self):
        for _ in range(9):
            create_task(self.algebra, self.admin)
        fields = {"title": "Ещё не сохранено", "description": "Мой текст", "bank-grade": "9",
                  "bank-topic": self.algebra.pk}
        ids = [self.second.pk, self.first.pk]
        for action, page in (("filter", 1), ("page:2", 2)):
            response = self.post(action=action, task_ids=ids, **fields)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context["page"].number, page)
            self.assertEqual(response.context["task_ids"], ids)
            self.assertContains(response, 'value="Ещё не сохранено"')
            self.assertContains(response, "Мой текст")
            self.assertContains(response, f'name="task_ids" value="{self.second.pk},{self.first.pk}"')
            if page == 1:
                self.assertContains(response, "В составе работы")
        picked = response.context["rows"][0]["pk"]
        detail = self.post(action=f"detail:{picked}", task_ids=ids, page=2, **fields)
        self.assertEqual(detail.context["detail_card"]["pk"], picked)
        self.assertContains(detail, 'name="bank-grade" value="9"')
        added = self.post(action=f"add:{picked}", task_ids=detail.context["task_ids"], page=2, **fields)
        self.assertEqual(added.context["page"].number, 2)
        self.assertEqual(added.context["task_ids"], [*ids, picked])
        duplicate = self.post(action=f"add:{picked}", task_ids=added.context["task_ids"], page=2, **fields)
        self.assertEqual(duplicate.context["task_ids"], [*ids, picked])
        composition = self.post(action="compose", task_ids=duplicate.context["task_ids"], page=2, **fields)
        self.assertEqual([row["pk"] for row in composition.context["composition"]], [*ids, picked])
        self.assertContains(composition, "Геометрия, Алгебра")
        self.assertFalse(Template.objects.exists())

    def test_reject_invalid_compositions_on_create_and_edit(self):
        template_id = self.create()
        url = reverse("bank:template_edit", args=[template_id])
        before = get_template(actor=self.teacher, template_id=template_id, include_edit_token=True)
        for ids in ([], [self.first.pk, self.first.pk], [self.foreign.pk], [self.foreign.pk + 100]):
            with self.subTest(ids=ids):
                self.assertEqual(self.post(task_ids=ids).status_code, 400)
                response = self.post(url, task_ids=ids, edit_token=before["edit_token"], title="Мои правки")
                self.assertContains(response, "Мои правки", status_code=400)
                self.assertEqual(response.context["task_ids"], ids)
        self.assertEqual(Template.objects.count(), 1)
        self.assertEqual(get_template(actor=self.teacher, template_id=template_id, include_edit_token=True), before)
        self.assertEqual(self.post(action=f"detail:{self.foreign.pk}").status_code, 404)
        self.assertEqual(self.post(action=f"add:{self.foreign.pk}").status_code, 404)

    def test_foreign_template_and_csrf(self):
        url = reverse("bank:template_edit", args=[self.create(actor=self.other)])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.post(url).status_code, 404)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.teacher)
        self.assertEqual(strict.post(self.new, {"action": "save"}).status_code, 403)

    def test_stale_edit_keeps_local_input_and_requires_explicit_overwrite(self):
        template_id = self.create()
        url = reverse("bank:template_edit", args=[template_id])
        token = self.client.get(url).context["edit_token"]
        latest = [self.third.pk, self.first.pk]
        self.assertRedirects(self.post(url, task_ids=latest, edit_token=token, title="Актуальная версия"), url)
        pending = [self.second.pk, self.third.pk]
        conflict = self.post(url, task_ids=pending, edit_token=token, title="Правки из второй вкладки")
        self.assertContains(conflict, "Правки из второй вкладки", status_code=409)
        self.assertEqual(conflict.context["task_ids"], pending)
        self.assertEqual(self.client.get(url).context["task_ids"], latest)
        self.assertRedirects(self.post(
            url, action="overwrite", task_ids=pending, edit_token=token,
            conflict_token=conflict.context["conflict_token"], title="Правки из второй вкладки",
        ), url)
        self.assertEqual(self.client.get(url).context["task_ids"], pending)

    def test_update_failure_rolls_back_metadata_and_replacement(self):
        template_id = self.create()
        before = get_template(actor=self.teacher, template_id=template_id, include_edit_token=True)
        insert = TemplateItem._insert

        def fail_on_second(item):
            if item.position == 2:
                raise IntegrityError("Ошибка записи второго задания")
            insert(item)

        with patch.object(TemplateItem, "_insert", autospec=True, side_effect=fail_on_second):
            with self.assertRaises(IntegrityError):
                update_template(
                    actor=self.teacher, template_id=template_id, title="Замена", description="",
                    direction="ege", kind="thematic", task_ids=[self.third.pk, self.second.pk],
                    edit_token=before["edit_token"],
                )
        self.assertEqual(get_template(actor=self.teacher, template_id=template_id, include_edit_token=True), before)

    def test_image_only_and_closed_sections_in_picker_detail_and_composition(self):
        definition = deepcopy(ALL_CARDS[0])
        definition["content"]["statement"] = [{"type": "image", "slot": "figure", "alt": "График"}]
        definition["content"]["solution"] = [
            {"type": "text", "value": "Закрытый эталон"},
            {"type": "image", "slot": "secret", "alt": ""},
        ]
        task = bank.create_task(
            actor=self.admin, topic=self.algebra, grade=9, source="Источник", difficulty=1,
            max_points=1, images={slot: uploaded(make_image()) for slot in ("figure", "secret")},
            **definition,
        )
        visible = reverse("bank:task_image", args=[task.pk, "figure"])
        secret = reverse("bank:task_image", args=[task.pk, "secret"])
        for action in ("pick", f"detail:{task.pk}", "compose"):
            response = self.post(action=action, task_ids=[task.pk])
            self.assertContains(response, visible)
            self.assertNotContains(response, secret)
            self.assertNotContains(response, "Закрытый эталон")
            self.assertNotContains(response, "Правильный ответ")
        self.assertEqual(self.client.get(secret).status_code, 404)
        asset = self.client.get(visible)
        self.assertEqual(asset.status_code, 200)
        self.assertTrue(b"".join(asset.streaming_content))
