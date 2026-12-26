import re
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import NotSupportedError
from django.test import TestCase

from accounts import AccessDenied, AccessReason
from accounts.models import User
from bank import create_task, update_task
from bank.models import Asset, Task, TaskAsset, Topic
from bank.tests.card_examples import EXTENDED_CARD, NUMBER_CARD, PROOF_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, png_with_truncated_end, png_without_data, uploaded


def card_fields(card):
    return {
        "kind": card["kind"],
        "content": card_copy(card)["content"],
        "key": card["key"],
    }


def proof_uploads():
    return {
        "triangle_abc": uploaded(make_image("PNG"), "triangle.png"),
        "hint_triangles": uploaded(make_image("JPEG"), "hint.jpg"),
    }


class TaskServiceTestCase(TemporaryStorageMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create_user(
            "teacher-a", "teacher-a@example.org", role=User.Role.TEACHER,
        )
        cls.other_teacher = User.objects.create_user(
            "teacher-b", "teacher-b@example.org", role=User.Role.TEACHER,
        )
        cls.admin = User.objects.create_user(
            "admin", "admin@example.org", role=User.Role.ADMIN, is_staff=True,
        )
        cls.student = User.objects.create_user(
            "s00000001", role=User.Role.STUDENT,
        )
        cls.topic = Topic.objects.create(name="Геометрия")

    def create_proof(self, *, actor=None, images=None, assets=None, **overrides):
        fields = card_fields(PROOF_CARD)
        fields.update(overrides)
        return create_task(
            actor=actor or self.teacher,
            topic=self.topic,
            grade=9,
            source="  Собственное задание  ",
            difficulty=2,
            max_points=2,
            images=proof_uploads() if images is None and assets is None else images,
            assets=assets,
            **fields,
        )

    def assert_no_task_storage(self):
        self.assertFalse(Task.objects.exists())
        self.assertFalse(Asset.objects.exists())
        self.assertFalse(TaskAsset.objects.exists())
        self.assertEqual(self.all_files(), [])

    def bank_state(self):
        return (
            *(list(model.objects.order_by("pk").values()) for model in (Task, TaskAsset, Asset)),
            self.all_files(),
        )


class ControlledWriteTests(TaskServiceTestCase):
    def assert_partial_save_denied(self, task, replacement):
        before = self.bank_state()
        for field in ("content", "key"):
            with self.subTest(field=field):
                task.content = replacement["content"]
                task.key = replacement["key"]
                with self.assertRaises(NotSupportedError):
                    task.save(update_fields=[field])
                self.assertEqual(self.bank_state(), before)

    def test_choice_options_and_key_cannot_be_saved_separately(self):
        def choice(first, second):
            return {
                "kind": "choice",
                "content": {
                    "version": 1,
                    "statement": [{"type": "text", "value": "Выберите число."}],
                    "options": [
                        {"id": name, "blocks": [{"type": "text", "value": str(i)}]}
                        for i, name in enumerate((first, second))
                    ],
                },
                "key": first,
            }

        task = create_task(
            actor=self.teacher, topic=self.topic, grade=9, difficulty=1,
            source="Источник", max_points=1, **choice("opt_a", "opt_b"),
        )
        self.assert_partial_save_denied(task, choice("opt_c", "opt_d"))

    def test_extended_and_proof_cannot_be_partially_converted_either_way(self):
        proof = card_copy(EXTENDED_CARD)
        proof["content"].pop("options")
        proof["content"]["has_final_answer"] = False
        proof["key"] = None
        fields = dict(actor=self.teacher, topic=self.topic, grade=9, difficulty=2,
                      source="Источник", max_points=2)
        task = create_task(**fields, **EXTENDED_CARD)
        self.assert_partial_save_denied(task, proof)
        task = update_task(task_id=task.pk, **fields, **proof)
        self.assert_partial_save_denied(task, EXTENDED_CARD)

    def test_no_direct_creation_change_or_deletion(self):
        task = self.create_proof()
        other = self.create_proof(actor=self.other_teacher)
        link = task.asset_links.get(slot="triangle_abc")
        foreign = other.asset_links.get(slot="triangle_abc").asset
        before = self.bank_state()
        fields = dict(topic=self.topic, grade=9, difficulty=1, source="Источник", max_points=1)
        task.source = "Подмена"
        for operation in (
            lambda: Task.objects.create(owner=None, **fields, **NUMBER_CARD),
            lambda: Task.objects.get_or_create(owner=None, **fields, **NUMBER_CARD),
            lambda: Task.objects.create(owner=self.teacher, **fields, **PROOF_CARD),
            lambda: Task.objects.update_or_create(pk=task.pk, defaults={"source": "Подмена"}),
            task.save,
            task.delete,
            lambda: Task.objects.filter(pk=task.pk).delete(),
            lambda: Task.objects.only("source").get(pk=task.pk).save(),
            lambda: task.asset_links.create(slot="extra", asset=link.asset),
            lambda: TaskAsset.objects.create(task=task, asset=foreign, slot="foreign"),
            lambda: TaskAsset.objects.update_or_create(
                task=task, slot=link.slot, defaults={"asset": foreign},
            ),
            link.delete,
            lambda: task.asset_links.all().delete(),
            lambda: TaskAsset.objects.filter(pk=link.pk).delete(),
            lambda: Asset.objects.create(
                storage_key="bank/assets/2026/12/" + "a" * 32 + ".png", media_type="image/png",
            ),
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(NotSupportedError):
                    operation()
                self.assertEqual(self.bank_state(), before)

    def test_same_accessible_asset_can_fill_two_slots(self):
        original = self.create_proof()
        asset = original.asset_links.get(slot="triangle_abc").asset
        task = self.create_proof(assets={"triangle_abc": asset, "hint_triangles": asset})
        self.assertEqual(dict(task.asset_links.values_list("slot", "asset_id")), {
            "triangle_abc": asset.pk, "hint_triangles": asset.pk,
        })
        self.assertEqual(len(self.all_files()), 2)

    def test_deactivated_admin_cannot_create_shared_card_with_stale_session(self):
        type(self.admin).objects.filter(pk=self.admin.pk).update(is_active=False)
        with self.assertRaises(AccessDenied) as caught:
            self.create_proof(actor=self.admin)
        self.assertEqual(caught.exception.reason, AccessReason.ACCOUNT_INACTIVE)
        self.assert_no_task_storage()

    def test_missing_link_at_end_of_write_rolls_back_card_and_files(self):
        with patch.object(TaskAsset, "_insert", return_value=None):
            with self.assertRaises(ValidationError):
                self.create_proof()
        self.assert_no_task_storage()


class CreateTaskTests(TaskServiceTestCase):
    def test_teacher_creates_personal_card_with_images_atomically(self):
        task = create_task(
            actor=self.teacher,
            topic=self.topic,
            grade=11,
            source="  Собственное задание  ",
            difficulty=2,
            max_points=2,
            images=proof_uploads(),
            **card_fields(PROOF_CARD),
        )
        self.assertEqual(task.owner, self.teacher)
        self.assertEqual(task.exam, "ege")
        self.assertEqual(task.source, "Собственное задание")
        self.assertIsNone(task.key)
        self.assertEqual(TaskAsset.objects.filter(task=task).count(), 2)
        links = {
            link.slot: link.asset
            for link in TaskAsset.objects.select_related("asset").filter(task=task)
        }
        self.assertEqual(set(links), {"triangle_abc", "hint_triangles"})
        self.assertEqual(links["triangle_abc"].media_type, "image/png")
        self.assertEqual(links["hint_triangles"].media_type, "image/jpeg")
        key_pattern = re.compile(
            r"^bank/assets/\d{4}/\d{2}/[0-9a-f]{32}\.(png|jpg)$"
        )
        serialized = str(task.content)
        for asset in links.values():
            self.assertRegex(asset.storage_key, key_pattern)
            self.assertTrue(self.storage.exists(asset.storage_key))
            self.assertNotIn(asset.storage_key, serialized)
        self.assertNotIn("base64", serialized.lower())
        self.assertNotIn("http", serialized.lower())
        self.assertEqual(len(self.all_files()), 2)

    def test_admin_creates_shared_card_without_owner(self):
        task = create_task(
            actor=self.admin,
            topic=self.topic,
            grade=9,
            source="Общий банк",
            difficulty=1,
            max_points=1,
            **card_fields(NUMBER_CARD),
        )
        self.assertIsNone(task.owner)
        self.assertEqual(task.key, "0,5")

    def test_validation_failure_writes_no_rows_or_files(self):
        card = card_copy(NUMBER_CARD)
        card["key"] = "0.5"
        with self.assertRaises(ValidationError) as caught:
            create_task(
                actor=self.teacher,
                topic=self.topic,
                grade=9,
                source="Источник",
                difficulty=1,
                max_points=1,
                **card,
            )
        self.assertIn("key", caught.exception.message_dict)
        self.assert_no_task_storage()

        with self.assertRaises(ValidationError):
            create_task(
                actor=self.teacher,
                topic=self.topic,
                grade=10,
                source="Источник",
                difficulty=1,
                max_points=1,
                **card_fields(NUMBER_CARD),
            )
        self.assert_no_task_storage()

    def test_invalid_image_rolls_back_whole_card(self):
        images = {
            "triangle_abc": uploaded(make_image("PNG"), "triangle.png"),
            "hint_triangles": uploaded(b"not an image", "broken.png"),
        }
        with self.assertRaises(ValidationError):
            self.create_proof(images=images)
        self.assert_no_task_storage()

    def test_damaged_png_is_rejected_before_storing_any_image(self):
        for broken in (png_without_data, png_with_truncated_end):
            with self.subTest(png=broken.__name__):
                images = proof_uploads()
                images["triangle_abc"] = uploaded(broken(), "broken.png")
                with self.assertRaises(ValidationError):
                    self.create_proof(images=images)
                self.assert_no_task_storage()

    def test_failure_while_linking_removes_rows_and_new_files(self):
        with patch.object(
            TaskAsset,
            "_insert",
            side_effect=ValidationError("Сбой связи иллюстрации."),
        ):
            with self.assertRaises(ValidationError):
                self.create_proof()
        self.assert_no_task_storage()

    def test_admin_student_and_inactive_access_is_denied(self):
        base = dict(
            topic=self.topic,
            grade=9,
            source="Источник",
            difficulty=1,
            max_points=1,
            **card_fields(NUMBER_CARD),
        )
        with self.assertRaises(AccessDenied) as caught:
            create_task(actor=self.student, **base)
        self.assertEqual(caught.exception.reason, AccessReason.ROLE_DENIED)

        with self.assertRaises(AccessDenied) as caught:
            create_task(actor=None, **base)
        self.assertEqual(caught.exception.reason, AccessReason.AUTHENTICATION_REQUIRED)

        inactive = User.objects.create_user(
            "inactive-teacher", "inactive@example.org",
            role=User.Role.TEACHER, is_active=False,
        )
        with self.assertRaises(AccessDenied) as caught:
            create_task(actor=inactive, **base)
        self.assertEqual(caught.exception.reason, AccessReason.ACCOUNT_INACTIVE)

        pending = User.objects.create_user(
            "pending-teacher", "pending@example.org",
            role=User.Role.TEACHER, must_change=True,
        )
        with self.assertRaises(AccessDenied) as caught:
            create_task(actor=pending, **base)
        self.assertEqual(caught.exception.reason, AccessReason.PASSWORD_CHANGE_REQUIRED)
        self.assertFalse(Task.objects.exists())

    def test_topic_must_be_saved_topic(self):
        for topic in (None, "Геометрия", Topic(name="Без сохранения")):
            with self.subTest(topic=topic), self.assertRaises(ValidationError):
                create_task(
                    actor=self.teacher,
                    topic=topic,
                    grade=9,
                    source="Источник",
                    difficulty=1,
                    max_points=1,
                    **card_fields(NUMBER_CARD),
                )
        self.assertFalse(Task.objects.exists())


class AttachmentTests(TaskServiceTestCase):
    def test_attachment_slots_must_exactly_match_content(self):
        images = proof_uploads()
        good_hint = images.pop("hint_triangles")
        with self.assertRaises(ValidationError) as caught:
            self.create_proof(images=images)
        self.assertIn("assets", caught.exception.message_dict)
        self.assert_no_task_storage()

        extra = proof_uploads()
        extra["unused_slot"] = good_hint
        with self.assertRaises(ValidationError) as caught:
            self.create_proof(images=extra)
        self.assertIn("assets", caught.exception.message_dict)
        self.assert_no_task_storage()

        overlapping = proof_uploads()
        original = self.create_proof()
        existing_asset = original.asset_links.get(slot="hint_triangles").asset
        before = self.bank_state()
        with self.assertRaises(ValidationError) as caught:
            self.create_proof(
                images=overlapping,
                assets={"hint_triangles": existing_asset},
            )
        self.assertIn("assets", caught.exception.message_dict)
        self.assertEqual(self.bank_state(), before)

    def test_bad_mapping_shapes_and_slot_types_are_rejected_safely(self):
        for kwargs in (
            {"images": []},
            {"assets": []},
            {"images": {"triangle_abc": "not-a-file"}},
            {"assets": {"triangle_abc": "not-an-asset"}},
            {"images": {1: uploaded(make_image("PNG")), "hint_triangles": uploaded(make_image("PNG"))}},
        ):
            with self.subTest(kwargs=kwargs.keys()), self.assertRaises(ValidationError):
                fields = card_fields(PROOF_CARD)
                create_task(
                    actor=self.teacher,
                    topic=self.topic,
                    grade=9,
                    source="Источник",
                    difficulty=2,
                    max_points=2,
                    images=kwargs.get("images"),
                    assets=kwargs.get("assets"),
                    **fields,
                )
        self.assert_no_task_storage()

    def test_foreign_personal_assets_cannot_be_attached_even_by_matching_slot(self):
        first = self.create_proof()
        linked = {
            link.slot: link.asset
            for link in TaskAsset.objects.filter(task=first)
        }
        files_before = self.all_files()
        assets_before = Asset.objects.count()

        for actor in (self.other_teacher, self.admin):
            with self.subTest(actor=actor.username):
                with self.assertRaises(AccessDenied) as caught:
                    self.create_proof(actor=actor, assets=linked)
                self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        self.assertEqual(Asset.objects.count(), assets_before)
        self.assertEqual(self.all_files(), files_before)
        self.assertEqual(Task.objects.count(), 1)

    def test_foreign_asset_denial_happens_before_new_files_are_stored(self):
        first = self.create_proof()
        foreign = TaskAsset.objects.get(
            task=first, slot="triangle_abc",
        ).asset
        images = {"hint_triangles": uploaded(make_image("JPEG"), "new.jpg")}
        with self.assertRaises(AccessDenied):
            self.create_proof(
                actor=self.other_teacher,
                images=images,
                assets={"triangle_abc": foreign},
            )
        self.assertEqual(Asset.objects.count(), 2)
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(len(self.all_files()), 2)

    def test_owner_can_reuse_own_immutable_asset_without_duplicating_file(self):
        first = self.create_proof()
        linked = {
            link.slot: link.asset
            for link in TaskAsset.objects.filter(task=first)
        }
        files_before = self.all_files()
        second = create_task(
            actor=self.teacher,
            topic=self.topic,
            grade=11,
            source="Источник",
            difficulty=2,
            max_points=2,
            assets=linked,
            **card_fields(PROOF_CARD),
        )
        self.assertEqual(Asset.objects.count(), 2)
        self.assertEqual(self.all_files(), files_before)
        second_assets = dict(
            TaskAsset.objects.filter(task=second).values_list("slot", "asset_id")
        )
        self.assertEqual(
            second_assets,
            {slot: asset.pk for slot, asset in linked.items()},
        )


class UpdateTaskTests(TaskServiceTestCase):
    def test_owner_replaces_content_links_and_images_atomically(self):
        task = self.create_proof()
        old_assets = set(
            TaskAsset.objects.filter(task=task).values_list("asset_id", flat=True)
        )
        old_files = set(self.all_files())
        new_images = {
            "triangle_abc": uploaded(make_image("JPEG"), "triangle2.jpg"),
            "hint_triangles": uploaded(make_image("PNG"), "hint2.png"),
        }
        new_card = card_copy(PROOF_CARD)
        new_card["content"]["statement"][0]["value"] = "Новое условие."
        update_task(
            actor=self.teacher,
            task_id=task.pk,
            topic=self.topic,
            grade=11,
            source="  Изменённый источник ",
            difficulty=3,
            max_points=3,
            images=new_images,
            **card_fields(new_card),
        )
        task.refresh_from_db()
        self.assertEqual(task.grade, 11)
        self.assertEqual(task.exam, "ege")
        self.assertEqual(task.source, "Изменённый источник")
        self.assertEqual(
            task.content["statement"][0]["value"], "Новое условие."
        )
        new_assets = set(
            TaskAsset.objects.filter(task=task).values_list("asset_id", flat=True)
        )
        self.assertEqual(len(new_assets), 2)
        self.assertTrue(new_assets.isdisjoint(old_assets))
        self.assertEqual(TaskAsset.objects.filter(task=task).count(), 2)
        self.assertTrue(Asset.objects.filter(pk__in=old_assets).count() == 2)
        self.assertTrue(old_files.issubset(set(self.all_files())))
        self.assertEqual(len(self.all_files()), 4)

    def test_update_can_remove_image_slots(self):
        task = self.create_proof()
        old_asset_ids = set(
            TaskAsset.objects.filter(task=task).values_list("asset_id", flat=True)
        )
        update_task(
            actor=self.teacher,
            task_id=task.pk,
            topic=self.topic,
            grade=9,
            source="Источник",
            difficulty=1,
            max_points=1,
            **card_fields(NUMBER_CARD),
        )
        self.assertFalse(TaskAsset.objects.filter(task=task).exists())
        self.assertTrue(Asset.objects.filter(pk__in=old_asset_ids).count() == 2)
        self.assertEqual(len(self.all_files()), 2)

    def test_update_failure_restores_previous_card_and_links(self):
        task = self.create_proof()
        task.refresh_from_db()
        old_content = task.content
        old_source = task.source
        old_links = dict(
            TaskAsset.objects.filter(task=task).values_list("slot", "asset_id")
        )
        old_files = self.all_files()
        new_card = card_copy(PROOF_CARD)
        new_card["content"]["statement"][0]["value"] = "Не должно сохраниться."
        with patch.object(
            TaskAsset,
            "_insert",
            side_effect=ValidationError("Сбой связи иллюстрации."),
        ):
            with self.assertRaises(ValidationError):
                update_task(
                    actor=self.teacher,
                    task_id=task.pk,
                    topic=self.topic,
                    grade=11,
                    source="Новый источник",
                    difficulty=4,
                    max_points=5,
                    images=proof_uploads(),
                    **card_fields(new_card),
                )
        task.refresh_from_db()
        self.assertEqual(task.content, old_content)
        self.assertEqual(task.source, old_source)
        self.assertEqual(task.grade, 9)
        self.assertEqual(
            dict(TaskAsset.objects.filter(task=task).values_list("slot", "asset_id")),
            old_links,
        )
        self.assertEqual(Asset.objects.count(), 2)
        self.assertEqual(sorted(self.all_files()), sorted(old_files))

    def test_foreign_and_unknown_tasks_are_hidden(self):
        personal = self.create_proof()
        shared = create_task(
            actor=self.admin,
            topic=self.topic,
            grade=9,
            source="Общий банк",
            difficulty=1,
            max_points=1,
            **card_fields(NUMBER_CARD),
        )
        base = dict(
            topic=self.topic,
            grade=9,
            source="Источник",
            difficulty=1,
            max_points=1,
            **card_fields(NUMBER_CARD),
        )
        cases = [
            (self.other_teacher, personal.pk),
            (self.admin, personal.pk),
            (self.teacher, shared.pk),
            (self.teacher, 999999),
            (self.teacher, None),
            (self.teacher, True),
            (self.teacher, str(personal.pk)),
            (self.teacher, 0),
            (self.teacher, -1),
        ]
        for actor, task_id in cases:
            with self.subTest(actor=actor.username, task_id=task_id):
                with self.assertRaises(AccessDenied) as caught:
                    update_task(actor=actor, task_id=task_id, **base)
                self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        personal.refresh_from_db()
        shared.refresh_from_db()
        self.assertEqual(personal.grade, 9)
        self.assertEqual(shared.grade, 9)

    def test_admin_can_update_shared_card_and_cannot_attach_foreign_personal_asset(self):
        task = create_task(
            actor=self.admin,
            topic=self.topic,
            grade=9,
            source="Общий банк",
            difficulty=1,
            max_points=1,
            **card_fields(NUMBER_CARD),
        )
        updated = update_task(
            actor=self.admin,
            task_id=task.pk,
            topic=self.topic,
            grade=11,
            source="Общий банк",
            difficulty=2,
            max_points=1,
            **card_fields(NUMBER_CARD),
        )
        self.assertIsNone(updated.owner)
        self.assertEqual(updated.grade, 11)

        personal = self.create_proof()
        foreign = TaskAsset.objects.get(task=personal, slot="triangle_abc").asset
        with self.assertRaises(AccessDenied) as caught:
            update_task(
                actor=self.admin,
                task_id=task.pk,
                topic=self.topic,
                grade=9,
                source="Общий банк",
                difficulty=2,
                max_points=2,
                images={"hint_triangles": uploaded(make_image("PNG"))},
                assets={"triangle_abc": foreign},
                **card_fields(PROOF_CARD),
            )
        self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        self.assertEqual(Asset.objects.count(), 2)
        self.assertEqual(len(self.all_files()), 2)

    def test_teacher_cannot_update_shared_or_attach_foreign_asset_to_own_task(self):
        own = self.create_proof()
        other = create_task(
            actor=self.other_teacher,
            topic=self.topic,
            grade=9,
            source="Источник",
            difficulty=2,
            max_points=2,
            images=proof_uploads(),
            **card_fields(PROOF_CARD),
        )
        shared = create_task(
            actor=self.admin,
            topic=self.topic,
            grade=9,
            source="Общий банк",
            difficulty=1,
            max_points=1,
            **card_fields(NUMBER_CARD),
        )
        with self.assertRaises(AccessDenied) as caught:
            update_task(
                actor=self.teacher,
                task_id=shared.pk,
                topic=self.topic,
                grade=9,
                source="Источник",
                difficulty=1,
                max_points=1,
                **card_fields(NUMBER_CARD),
            )
        self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)

        foreign = TaskAsset.objects.get(task=other, slot="triangle_abc").asset
        with self.assertRaises(AccessDenied) as caught:
            update_task(
                actor=self.teacher,
                task_id=own.pk,
                topic=self.topic,
                grade=9,
                source="Источник",
                difficulty=2,
                max_points=2,
                images={"hint_triangles": uploaded(make_image("PNG"))},
                assets={"triangle_abc": foreign},
                **card_fields(PROOF_CARD),
            )
        self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        self.assertEqual(Task.objects.count(), 3)
        self.assertEqual(Asset.objects.count(), 4)
        self.assertEqual(len(self.all_files()), 4)


class PublicInterfaceTests(TestCase):
    def test_public_functions_are_callable(self):
        self.assertTrue(callable(create_task))
        self.assertTrue(callable(update_task))
