import json
from copy import deepcopy

from django.core.exceptions import ValidationError
from django.db import IntegrityError, NotSupportedError, connection, transaction
from django.db.models import ProtectedError
from django.test import TestCase

import bank
from accounts.models import User
from bank.models import Asset, Task, TaskAsset, Topic
from bank.tests.card_examples import NUMBER_CARD
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded


def create_teacher(username="teacher", email=None):
    return User.objects.create_user(
        username,
        email or f"{username}@example.org",
        role=User.Role.TEACHER,
    )


def task_data(**overrides):
    data = {
        "grade": 9,
        "kind": "number",
        "source": "Собственное задание",
        "difficulty": 1,
        "max_points": 1,
        "content": deepcopy(NUMBER_CARD["content"]),
        "key": "0,5",
    }
    data.update(overrides)
    return data


def create_task(topic, actor, **overrides):
    return bank.create_task(actor=actor, topic=topic, **task_data(**overrides))


class TopicTests(TestCase):
    def test_name_is_trimmed_unique_and_nonempty(self):
        topic = Topic.objects.create(name="  Линейные уравнения  ")
        self.assertEqual(topic.name, "Линейные уравнения")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Topic.objects.create(name="Линейные уравнения")
        with self.assertRaises(ValidationError):
            Topic.objects.create(name="   ")
        with self.assertRaises(ValidationError):
            Topic.objects.create(name=123)
        with self.assertRaises(IntegrityError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("INSERT INTO bank_topic (name) VALUES (%s)", [" padded "])


class TaskConstraintTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = create_teacher()
        cls.topic = Topic.objects.create(name="Обыкновенные дроби")

    def test_valid_card_and_computed_exam(self):
        task = create_task(self.topic, self.teacher, source="  Собственное задание  ")
        self.assertEqual(task.exam, "oge")
        self.assertEqual(task.source, "Собственное задание")
        bank.update_task(task_id=task.pk, actor=self.teacher, topic=self.topic, **task_data(grade=11))
        self.assertEqual(Task.objects.get(pk=task.pk).exam, "ege")

    def test_key_is_normalized_and_whitespace_is_preserved_in_database(self):
        content = deepcopy(NUMBER_CARD["content"])
        content["statement"][0]["value"] = "  Первый абзац.\n\nВторой абзац.\t"
        task = create_task(
            self.topic,
            self.teacher,
            source="  Источник  ",
            content=content,
            key=" 000,5000 ",
        )
        task.refresh_from_db()
        self.assertEqual(task.key, "0,5")
        self.assertEqual(task.source, "Источник")
        self.assertEqual(
            task.content["statement"][0]["value"],
            "  Первый абзац.\n\nВторой абзац.\t",
        )

    def test_invalid_values_are_rejected_by_application(self):
        bad = [
            {"grade": 10}, {"grade": True},
            {"kind": "unknown"},
            {"difficulty": 0}, {"difficulty": 6}, {"difficulty": True},
            {"max_points": 2}, {"max_points": True},
            {"kind": "extended", "max_points": 0},
            {"source": "   "}, {"source": None},
        ]
        for overrides in bad:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValidationError):
                    create_task(self.topic, self.teacher, **overrides)
        self.assertEqual(Task.objects.count(), 0)

    def test_database_constraints_also_reject_invalid_rows(self):
        rows = [
            (10, "number", "src", 1, 1, "0,5"),
            (9, "other", "src", 1, 1, "0,5"),
            (9, "number", "src", 0, 1, "0,5"),
            (9, "number", "src", 6, 1, "0,5"),
            (9, "number", "src", 1, 2, "0,5"),
            (9, "extended", "src", 1, 0, "0,5"),
            (9, "number", "", 1, 1, "0,5"),
            (9, "number", " src", 1, 1, "0,5"),
            (9, "number", "src", 1, 1, None),
        ]
        for grade, kind, source, difficulty, points, key in rows:
            with self.subTest(grade=grade, kind=kind, source=source, difficulty=difficulty, points=points, key=key):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "INSERT INTO bank_task "
                            "(owner_id, topic_id, grade, kind, source, difficulty, max_points, content, key) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)",
                            [
                                self.teacher.pk, self.topic.pk, grade, kind, source,
                                difficulty, points, json.dumps(NUMBER_CARD["content"]),
                                json.dumps(key) if key is not None else None,
                            ],
                        )

    def test_database_allows_extended_with_null_key(self):
        task = create_task(
            self.topic, self.teacher, kind="extended", max_points=2,
            content={
                "version": 1,
                "has_final_answer": False,
                "statement": [{"type": "text", "value": "Докажите."}],
                "criteria": [{"type": "text", "value": "1 балл."}],
            },
            key=None,
        )
        self.assertIsNone(task.key)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT key IS NULL FROM bank_task WHERE id = %s",
                [task.pk],
            )
            self.assertTrue(cursor.fetchone()[0])

    def test_bulk_task_operations_are_denied(self):
        task = create_task(self.topic, self.teacher)
        with self.assertRaises(NotSupportedError):
            Task.objects.filter(pk=task.pk).update(source="other")
        task.source = "other"
        with self.assertRaises(NotSupportedError):
            Task.objects.bulk_update([task], ["source"])
        with self.assertRaises(NotSupportedError):
            Task.objects.bulk_create([Task(topic=self.topic, **task_data())])

    def test_protected_deletions(self):
        task = create_task(self.topic, self.teacher)
        with self.assertRaises(ProtectedError):
            self.topic.delete()
        with self.assertRaises(ProtectedError):
            self.teacher.delete()
        bank.delete_task(actor=self.teacher, task_id=task.pk)
        self.assertTrue(Topic.objects.filter(pk=self.topic.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.teacher.pk).exists())


class AssetAndTaskAssetTests(TemporaryStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.teacher = create_teacher()
        self.topic = Topic.objects.create(name="Графики")
        content = deepcopy(NUMBER_CARD["content"])
        content["statement"].append({"type": "image", "slot": "diagram_1", "alt": "Диаграмма"})
        self.task = create_task(
            self.topic, self.teacher, content=content, images={"diagram_1": uploaded(make_image())},
        )
        self.link = self.task.asset_links.get(slot="diagram_1")
        self.asset = self.link.asset

    def test_asset_media_and_storage_key_are_checked(self):
        # Прямой SQL: проверяем именно PostgreSQL, минуя запрет ORM.
        bad_rows = [
            ("bank/assets/test/a.png", "image/gif", "23514"),
            ("/tmp/secret.png", "image/png", "23514"),
            ("bank/assets/../secret.png", "image/png", "23514"),
            ("other/a.png", "image/png", "23514"),
            (self.asset.storage_key, self.asset.media_type, "23505"),
        ]
        for key, media_type, sqlstate in bad_rows:
            with self.subTest(key=key, media_type=media_type):
                with self.assertRaises(IntegrityError) as caught, transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "INSERT INTO bank_asset (storage_key, media_type) VALUES (%s, %s)",
                            [key, media_type],
                        )
                self.assertEqual(caught.exception.__cause__.sqlstate, sqlstate)

    def test_asset_is_immutable_and_mass_operations_are_denied(self):
        asset = self.asset
        original_key = asset.storage_key
        asset.storage_key = "bank/assets/test/changed.png"
        with self.assertRaises(NotSupportedError):
            asset.save()
        asset.refresh_from_db()
        self.assertEqual(asset.storage_key, original_key)
        for operation in (
            lambda: Asset.objects.filter(pk=asset.pk).update(media_type="image/jpeg"),
            lambda: Asset.objects.bulk_update([asset], ["media_type"]),
            lambda: Asset.objects.bulk_create([
                Asset(storage_key="bank/assets/test/two.png", media_type="image/png")
            ]),
        ):
            with self.subTest(operation=operation), self.assertRaises(NotSupportedError):
                operation()
        asset.refresh_from_db()
        self.assertEqual(asset.media_type, "image/png")

    def test_task_asset_unique_slot_cascade_and_asset_protection(self):
        asset, link = self.asset, self.link
        for slot, constraint in (
            ("diagram_1", "bank_taskasset_unique_slot"),
            ("Bad-Slot", "bank_taskasset_slot_valid"),
        ):
            with self.subTest(slot=slot):
                with self.assertRaises(IntegrityError) as caught, transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "INSERT INTO bank_taskasset (task_id, asset_id, slot) VALUES (%s, %s, %s)",
                            [self.task.pk, asset.pk, slot],
                        )
                self.assertEqual(caught.exception.__cause__.diag.constraint_name, constraint)
        with self.assertRaises(ProtectedError):
            asset.delete()

        link.slot = "diagram_2"
        with self.assertRaises(NotSupportedError):
            link.save()

        bank.delete_task(actor=self.teacher, task_id=self.task.pk)
        self.assertFalse(Task.objects.filter(pk=self.task.pk).exists())
        self.assertFalse(TaskAsset.objects.filter(pk=link.pk).exists())
        with self.assertRaises(NotSupportedError), transaction.atomic():
            asset.delete()
        with self.assertRaises(NotSupportedError):
            Asset.objects.filter(pk=asset.pk).delete()
        self.assertTrue(Asset.objects.filter(pk=asset.pk).exists())
        self.assertTrue(self.storage.exists(asset.storage_key))

    def test_task_asset_mass_operations_are_denied(self):
        asset, link = self.asset, self.link
        with self.assertRaises(NotSupportedError):
            TaskAsset.objects.bulk_create([
                TaskAsset(task=self.task, asset=asset, slot="diagram_1")
            ])
        with self.assertRaises(NotSupportedError):
            TaskAsset.objects.filter(pk=link.pk).update(slot="diagram_2")
        link.slot = "diagram_2"
        with self.assertRaises(NotSupportedError):
            TaskAsset.objects.bulk_update([link], ["slot"])
