import json
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from secrets import token_urlsafe
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import DatabaseError, connection, connections
from django.test import Client, RequestFactory, TransactionTestCase, override_settings
from django.urls import reverse

import bank
from accounts.admin import admin_site
from accounts.models import Student, User
from bank.editor_form import BLOCK_LABELS, decode_task_form
from bank.models import Asset, Task, TaskAsset, Topic
from bank.tests.card_examples import ALL_CARDS
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_editor_form import form_post
from bank.tests.test_images import make_image, uploaded
from bank.tests.test_models import create_teacher


class SharedTaskAdminTests(TemporaryStorageMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.password = token_urlsafe(18)
        self.admin = User.objects.create_user(
            "task-editor", password=self.password, role=User.Role.ADMIN, is_staff=True,
        )
        self.permissions = Permission.objects.filter(
            content_type__app_label="bank", content_type__model="task",
        )
        self.admin.user_permissions.set(self.permissions.exclude(codename="delete_task"))
        self.topic = Topic.objects.create(name="Алгебра")
        self.client.force_login(self.admin)
        self.list_url = reverse("admin:bank_task_changelist")
        self.add_url = reverse("admin:bank_task_add")

    def snapshot(self):
        rows = [list(model.objects.order_by("pk").values()) for model in (Task, TaskAsset, Asset)]
        files = {path: Path(self.storage.path(path)).read_bytes() for path in self.all_files()}
        return rows, files

    def number_post(self, *, slot=None, image=None, grade=9):
        post = form_post({
            "topic": self.topic.pk, "kind": "number", "source": "Проверка Admin",
            "grade": grade, "difficulty": 2, "max_points": 1, "answer": "00,500",
            "statement": [{"type": "image", "slot": slot or "", "alt": ""}],
        })
        if image is not None:
            post["content.statement[0]"] = uploaded(image, "test.png")
            if slot is not None:
                post["replacement_slots"] = json.dumps([slot])
        return post

    def image_task(self, actor=None):
        return bank.create_task(
            actor=actor or self.admin, topic=self.topic, grade=9, difficulty=2,
            source="Исходная карточка", kind="number", max_points=1, key="0,5",
            content={"version": 1, "statement": [{"type": "image", "slot": "figure", "alt": ""}]},
            images={"figure": uploaded(make_image())},
        )

    def change_url(self, task):
        return reverse("admin:bank_task_change", args=[task.pk])

    def post_change(self, task, data):
        url = self.change_url(task)
        return self.client.post(url, {
            "edit_token": self.client.get(url).context["edit_token"], **data,
        })

    def image_url(self, task, slot="figure"):
        return reverse("admin:bank_task_image", args=[task.pk, slot])

    def new_card_post(self, example):
        content = deepcopy(example["content"])
        data = {
            "topic": self.topic.pk, "kind": example["kind"], "source": "Пример",
            "grade": 9, "difficulty": 2, "max_points": 2 if example["kind"] == "extended" else 1,
        }
        files = {}

        def form_blocks(blocks, path):
            for index, block in enumerate(blocks):
                if block["type"] == "image":
                    block["slot"] = ""
                    files[f"{path}[{index}]"] = uploaded(make_image())
            return blocks

        for section in BLOCK_LABELS:
            data[section] = form_blocks(content.get(section, []), f"content.{section}")
        if example["kind"] == "extended":
            data["has_final_answer"] = "yes" if content["has_final_answer"] else "no"
        if "options" in content:
            data["options"] = [
                {"ref": option["id"], "blocks": form_blocks(option["blocks"], f"content.options[{i}].blocks")}
                for i, option in enumerate(content["options"])
            ]
        if "elements" in content:
            data["elements"] = [
                {
                    "ref": element["id"], "allowed": element["allowed"],
                    "answer": example["key"][element["id"]],
                    "blocks": form_blocks(element["blocks"], f"content.elements[{i}].blocks"),
                }
                for i, element in enumerate(content["elements"])
            ]
        elif example["key"] is not None:
            data["answer"] = example["key"]
        return {**form_post(data), **files}

    def test_staff_login_and_round_trip_all_card_types(self):
        self.assertFalse(self.admin.is_superuser)
        self.client.logout()
        self.assertRedirects(
            self.client.post(reverse("admin:login"), {
                "username": self.admin.username, "password": self.password,
                "next": reverse("admin:index"),
            }),
            reverse("admin:index"),
        )
        self.assertContains(self.client.get(self.add_url), "/static/bank/task-form.js")

        for count, example in enumerate(ALL_CARDS, start=1):
            with self.subTest(kind=example["kind"], key=example["key"]):
                with patch("bank.create_task", wraps=bank.create_task) as create:
                    response = self.client.post(self.add_url, self.new_card_post(example))
                self.assertEqual(response.status_code, 303)
                create.assert_called_once()
                self.assertIs(create.call_args.kwargs["admin_only"], True)
                task = Task.objects.latest("pk")
                self.assertIsNone(task.owner_id)
                self.assertEqual(task.content["version"], 1)
                self.assertEqual(response["Location"], self.change_url(task))
                self.assertEqual(Task.objects.count(), count)
                options = {
                    old["id"]: new["id"]
                    for old, new in zip(
                        example["content"].get("options", []), task.content.get("options", []), strict=True,
                    )
                }
                original_key = example["key"]
                if task.kind == "matching":
                    expected_key = {
                        new["id"]: options[original_key[old["id"]]]
                        for old, new in zip(
                            example["content"]["elements"], task.content["elements"], strict=True,
                        )
                    }
                else:
                    expected_key = options.get(original_key, original_key)
                self.assertEqual(task.key, expected_key)
                if example["key"] is None:
                    self.assertTrue(Task.objects.filter(pk=task.pk, key__isnull=True).exists())
                    self.assertNotIn("options", task.content)

                opened = self.client.get(response["Location"])
                self.assertContains(opened, "Как задание увидит ученик")
                initial = opened.context["editor"].initial
                author_key = (
                    {element["ref"]: element["answer"] for element in initial["elements"]}
                    if task.kind == "matching" else initial.get("answer")
                )
                self.assertEqual(author_key, expected_key)
                changes = form_post({**initial, "source": "Изменённый источник"})
                changes["edit_token"] = opened.context["edit_token"]
                changes["preview-choice-0"] = "Пробный ответ"
                content_before = task.content
                links_before = list(task.asset_links.order_by("pk").values())
                with patch("bank.update_task", wraps=bank.update_task) as update:
                    updated = self.client.post(self.change_url(task), changes)
                self.assertEqual(updated.status_code, 303)
                update.assert_called_once()
                self.assertIs(update.call_args.kwargs["admin_only"], True)
                self.assertEqual(updated["Location"], self.change_url(task))
                self.assertContains(self.client.get(self.list_url), self.change_url(task))
                self.assertContains(self.client.get(self.change_url(task)), "Изменённый источник")
                task.refresh_from_db()
                self.assertEqual(task.key, expected_key)
                self.assertEqual(task.content, content_before)
                self.assertEqual(list(task.asset_links.order_by("pk").values()), links_before)
                self.assertEqual(Task.objects.count(), count)

    def test_image_only_condition_invalid_retry_retain_and_replace(self):
        original_bytes = make_image()
        new_bytes = make_image("JPEG", size=(13, 23))
        before = self.snapshot()
        response = self.client.post(self.add_url, self.number_post(image=original_bytes, grade=10))
        self.assertContains(response, "Класс должен быть 9 или 11", status_code=422)
        self.assertContains(response, "data-task-errors", status_code=422)
        self.assertEqual(self.snapshot(), before)

        self.assertEqual(self.client.post(self.add_url, self.number_post(image=original_bytes)).status_code, 303)
        task = Task.objects.get()
        self.assertEqual(task.key, "0,5")
        link = task.asset_links.get()
        slot = link.slot
        image_url = self.image_url(task, slot)
        self.assertContains(self.client.get(self.change_url(task)), image_url)
        response = self.client.get(image_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotIn(link.asset.storage_key, str(response.headers))
        self.assertEqual(b"".join(response.streaming_content), original_bytes)
        response.close()

        self.assertEqual(self.post_change(task, self.number_post(slot=slot)).status_code, 303)
        self.assertEqual(task.asset_links.get().asset_id, link.asset_id)
        before = self.snapshot()
        missing = {**self.number_post(slot=slot), "replacement_slots": json.dumps([slot])}
        self.assertContains(
            self.post_change(task, missing),
            "Файл замены рисунка не передан", status_code=422,
        )
        self.assertEqual(self.snapshot(), before)
        invalid = self.number_post(slot=slot, image=b"broken")
        self.assertEqual(self.post_change(task, invalid).status_code, 422)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(
            self.post_change(task, self.number_post(slot=slot, image=new_bytes)).status_code, 303,
        )
        new_asset = task.asset_links.get().asset
        self.assertNotEqual(new_asset.storage_key, link.asset.storage_key)
        self.assertEqual(Path(self.storage.path(link.asset.storage_key)).read_bytes(), original_bytes)
        self.assertContains(self.client.get(self.change_url(task)), image_url)
        response = self.client.get(image_url)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(b"".join(response.streaming_content), new_bytes)
        response.close()
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(TaskAsset.objects.count(), 1)
        self.assertEqual(Asset.objects.count(), 2)

    def test_role_staff_and_activity_gate(self):
        teacher = create_teacher()
        student = User.objects.create_user("test-student", role=User.Role.STUDENT)
        Student.objects.create(user=student, teacher=teacher, initial="А", grade=9)
        inactive = User.objects.create_user(
            "inactive", role=User.Role.ADMIN, is_staff=True, is_active=False,
        )
        task = self.image_task()
        before = self.snapshot()
        for actor in (teacher, student, inactive):
            with self.subTest(role=actor.role, active=actor.is_active):
                actor.user_permissions.set(self.permissions)
                self.client.force_login(actor)
                for response in (
                    self.client.get(self.list_url),
                    self.client.post(self.add_url, self.number_post(image=make_image())),
                    self.client.post(self.change_url(task), self.number_post(slot="figure")),
                    self.client.get(self.image_url(task)),
                ):
                    self.assertEqual(response.status_code, 302)
                    self.assertTrue(response["Location"].startswith(reverse("admin:login")))
        # PostgreSQL запрещает сохранять admin с is_staff=False.
        request = RequestFactory().get(self.add_url)
        request.user = User(role=User.Role.ADMIN, is_active=True, is_staff=False)
        self.assertFalse(admin_site.has_permission(request))
        self.assertEqual(self.snapshot(), before)

    def test_model_permissions_view_only_add_only_and_no_permissions(self):
        task = self.image_task()
        before = self.snapshot()
        self.admin.user_permissions.clear()
        for url in (self.list_url, self.add_url, self.change_url(task), self.image_url(task)):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.admin.user_permissions.add(self.permissions.get(codename="view_task"))
        self.assertContains(self.client.get(self.list_url), self.change_url(task))
        response = self.client.get(self.change_url(task))
        self.assertContains(response, "Только просмотр")
        self.assertContains(response, "Правильный ответ: 0,5")
        self.assertNotContains(response, "data-task-form")
        response = self.client.get(self.image_url(task))
        response.close()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.post(self.change_url(task), self.number_post(slot="figure")).status_code, 403)
        self.assertEqual(self.client.post(self.add_url, self.number_post(image=make_image())).status_code, 403)
        self.assertEqual(self.snapshot(), before)

        self.admin.user_permissions.set(self.permissions.filter(codename="add_task"))
        self.assertEqual(self.client.get(self.add_url).status_code, 200)
        self.assertEqual(self.client.get(self.change_url(task)).status_code, 403)
        response = self.client.post(self.add_url, self.number_post(image=make_image()))
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response["Location"], reverse("admin:index"))
        self.assertEqual(Task.objects.count(), 2)

    def test_revoked_model_permission_is_checked_between_form_and_write(self):
        task = self.image_task()
        before = self.snapshot()
        for codename, url, slot in (
            ("add_task", self.add_url, None),
            ("change_task", self.change_url(task), "figure"),
        ):
            with self.subTest(permission=codename):
                permission = self.permissions.get(codename=codename)

                def revoke(post):
                    self.assertFalse(connection.in_atomic_block)
                    self.admin.user_permissions.remove(permission)
                    return decode_task_form(post)

                with patch("bank.admin.decode_task_form", side_effect=revoke) as decoder:
                    post = self.number_post(slot=slot, image=make_image())
                    response = self.post_change(task, post) if slot else self.client.post(url, post)
                decoder.assert_called_once()
                self.assertEqual(response.status_code, 403)
                self.assertEqual(self.snapshot(), before)
                self.admin.user_permissions.add(permission)

    def test_private_tasks_files_and_service_actions_are_inaccessible(self):
        teacher = create_teacher()
        private = self.image_task(teacher)
        shared = self.image_task()
        before = self.snapshot()
        self.assertNotContains(self.client.get(self.list_url), self.change_url(private))
        for actor in (self.admin, User.objects.create_superuser("setup")):
            with self.subTest(superuser=actor.is_superuser):
                self.client.force_login(actor)
                self.assertEqual(self.client.get(self.change_url(private)).status_code, 404)
                self.assertEqual(
                    self.client.post(self.change_url(private), self.number_post(slot="figure")).status_code, 404,
                )
                self.assertEqual(self.client.get(self.image_url(private)).status_code, 404)
                self.assertEqual(self.client.get(self.image_url(shared, "unknown")).status_code, 404)
                self.assertEqual(self.client.get("/private_media/" + private.asset_links.get().asset.storage_key).status_code, 404)
                for name in ("delete", "history"):
                    url = reverse(f"admin:bank_task_{name}", args=[shared.pk])
                    self.assertEqual(self.client.get(url).status_code, 404)
                    self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 404)
                self.assertEqual(self.client.post(self.list_url, {
                    "action": "delete_selected", "_selected_action": [private.pk, shared.pk], "post": "yes",
                }).status_code, 405)
                self.assertEqual(self.client.get(self.list_url, {"owner__username": teacher.username}).status_code, 400)
                autocomplete = self.client.get(reverse("admin:autocomplete"), {
                    "app_label": "bank", "model_name": "taskasset", "field_name": "task",
                })
                self.assertEqual(autocomplete.status_code, 404)

        with override_settings(DEBUG=True):
            for model, pk in ((Task, private.pk), (Asset, private.asset_links.get().asset_id)):
                content_type = ContentType.objects.get_for_model(model)
                self.assertEqual(self.client.get(f"/admin/r/{content_type.pk}/{pk}/").status_code, 404)
        self.assertEqual(self.snapshot(), before)

    def test_post_cannot_choose_owner_task_or_saved_asset(self):
        private = self.image_task(create_teacher())
        shared = self.image_task()
        before = self.snapshot()
        for payload in (
            {"owner_id": private.owner_id},
            {"task_id": private.pk},
            {"asset_id": private.asset_links.get().asset_id},
            {"_saveasnew": "yes"},
            {"_popup": "1"},
        ):
            with self.subTest(payload=payload):
                response = self.post_change(shared, {**self.number_post(slot="figure"), **payload})
                self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.post(
            self.add_url, self.number_post(slot="figure", image=make_image()),
        ).status_code, 422)
        self.assertEqual(self.snapshot(), before)

    def test_create_and_update_require_csrf(self):
        task = self.image_task()
        before = self.snapshot()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        for url, slot in ((self.add_url, None), (self.change_url(task), "figure")):
            self.assertEqual(client.post(url, self.number_post(slot=slot, image=make_image())).status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_failed_file_or_link_write_rolls_back_create_and_update(self):
        task = self.image_task()
        before = self.snapshot()
        original_save = self.storage.save

        def break_file(name, content):
            original_save(name, BytesIO(b"partial bytes"))
            raise OSError("Имитируем частичную запись файла")

        def break_link(link):
            self.assertTrue(connection.in_atomic_block)
            self.assertEqual(len(self.all_files()), len(before[1]) + 1)
            raise DatabaseError("Имитируем сбой записи связи")

        for url, slot in ((self.add_url, None), (self.change_url(task), "figure")):
            for failure in (
                patch.object(self.storage, "save", side_effect=break_file),
                patch.object(TaskAsset, "_insert", autospec=True, side_effect=break_link),
            ):
                with self.subTest(url=url, failure=failure.attribute), failure, self.assertLogs("bank.admin"):
                    post = self.number_post(slot=slot, image=make_image())
                    response = self.post_change(task, post) if slot else self.client.post(url, post)
                    self.assertEqual(response.status_code, 500)
                    self.assertEqual(self.snapshot(), before)

        response = self.post_change(task, self.number_post(slot="figure", image=make_image()))
        self.assertEqual(response.status_code, 303)
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(TaskAsset.objects.count(), 1)
        self.assertEqual(Asset.objects.count(), 2)

    def test_conflict_for_key_content_and_image_edits(self):
        task = self.image_task()
        url = self.change_url(task)
        for change in ("key", "condition", "replace", "add", "remove"):
            with self.subTest(change=change):
                opened = self.client.get(url).context
                initial = opened["editor"].initial
                stale = {**form_post(initial), "edit_token": opened["edit_token"]}
                edited = deepcopy(initial)
                files = {}
                if change == "key":
                    edited["answer"] = "2"
                elif change == "condition":
                    edited["statement"].append({"type": "text", "value": "Новое условие"})
                elif change == "replace":
                    files["content.statement[0]"] = uploaded(make_image(size=(31, 12)))
                elif change == "add":
                    edited["statement"].append({"type": "image", "slot": "", "alt": "Новый"})
                    files[f"content.statement[{len(edited['statement']) - 1}]"] = uploaded(make_image())
                else:
                    edited["statement"].pop(0)
                self.assertEqual(self.client.post(url, {
                    **form_post(edited), **files, "edit_token": stale["edit_token"],
                }).status_code, 303)
                before = self.snapshot()
                for _ in range(2):
                    response = self.client.post(url, {
                        **stale, "source": "Устаревший источник",
                        "content.statement[0]": uploaded(make_image()),
                    })
                    self.assertContains(response, "Ваши изменения не сохранены", status_code=409)
                    self.assertEqual(response.context["edit_token"], stale["edit_token"])
                    self.assertEqual(self.snapshot(), before)

    def test_token_required_and_validation_keeps_original_token(self):
        task, other = self.image_task(), self.image_task()
        url = self.change_url(task)
        original = self.client.get(url).context["edit_token"]
        foreign = self.client.get(self.change_url(other)).context["edit_token"]
        before = self.snapshot()
        for values in ({}, {"edit_token": original + "x"}, {"edit_token": foreign}):
            self.assertEqual(self.client.post(url, {
                **self.number_post(slot="figure"), **values,
            }).status_code, 409)
        self.assertEqual(self.snapshot(), before)
        invalid = self.client.post(url, {
            **self.number_post(slot="figure", grade=10), "edit_token": original,
        })
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.context["edit_token"], original)
        self.assertEqual(self.post_change(task, {
            **self.number_post(slot="figure"), "numeric_answer": "3",
        }).status_code, 303)
        self.assertEqual(self.client.post(url, {
            **self.number_post(slot="figure"), "edit_token": invalid.context["edit_token"],
        }).status_code, 409)

    def test_competing_requests_compare_again_under_database_lock(self):
        task = self.image_task()
        url = self.change_url(task)
        token = self.client.get(url).context["edit_token"]
        clients = [Client(), Client()]
        for client in clients:
            client.force_login(self.admin)
        barrier = Barrier(2)

        def decode(post):
            barrier.wait(timeout=10)
            return decode_task_form(post)

        def write(client, answer):
            try:
                return client.post(url, {
                    **self.number_post(slot="figure"), "edit_token": token,
                    "numeric_answer": answer,
                }).status_code, answer
            finally:
                connections.close_all()

        with patch("bank.admin.decode_task_form", side_effect=decode), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(write, clients, ("2", "3")))
        self.assertEqual(sorted(status for status, _ in results), [303, 409])
        task.refresh_from_db()
        self.assertIn((303, task.key), results)
        self.assertEqual(Asset.objects.count(), 1)

    def test_acknowledgement_multiline_source_and_change_only_permission(self):
        source = "FIPI\n2026"
        response = self.client.post(self.add_url, {
            **self.number_post(image=make_image()), "source_text": json.dumps(source),
        }, HTTP_ACCEPT="application/json")
        task = Task.objects.get()
        url = self.change_url(task)
        self.assertEqual(response.json(), {"saved": True, "location": url})
        self.admin.user_permissions.set(self.permissions.filter(codename="change_task"))
        self.assertContains(self.client.get(self.list_url), url)
        opened = self.client.get(url)
        self.assertContains(opened, "<textarea")
        self.assertEqual(opened.context["editor"].initial["source"], source)
        changed = form_post({**opened.context["editor"].initial, "grade": 11})
        changed["edit_token"] = opened.context["edit_token"]
        response = self.client.post(url, changed, HTTP_ACCEPT="application/json")
        self.assertEqual(response.json(), {"saved": True, "location": url})
        task.refresh_from_db()
        self.assertEqual((task.source, task.grade, Task.objects.count()), (source, 11, 1))

    def test_expired_session_and_csrf_rotation_do_not_confirm_save(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        task = self.image_task()
        url = self.change_url(task)
        opened = client.get(url)
        old_csrf = client.cookies["csrftoken"].value
        post = {
            **self.number_post(slot="figure"), "edit_token": opened.context["edit_token"],
            "csrfmiddlewaretoken": old_csrf,
        }
        before = self.snapshot()
        client.session.flush()
        response = client.post(url, post, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("admin:login"), response["Location"])
        self.assertEqual(self.snapshot(), before)
        client.post(reverse("admin:login"), {
            "username": self.admin.username, "password": self.password,
            "next": url, "csrfmiddlewaretoken": old_csrf,
        })
        fresh = client.cookies["csrftoken"].value
        self.assertNotEqual(fresh, old_csrf)
        self.assertEqual(client.post(url, post, HTTP_ACCEPT="application/json").status_code, 403)
        self.assertEqual(self.snapshot(), before)
        response = client.post(url, {**post, "csrfmiddlewaretoken": fresh}, HTTP_ACCEPT="application/json")
        self.assertEqual(response.json(), {"saved": True, "location": url})
