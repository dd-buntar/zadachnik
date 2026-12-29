import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from queue import Queue
from threading import Event
from time import monotonic

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TransactionTestCase

from accounts import AccessDenied, AccessReason
from accounts.models import User
from bank import create_task, get_issue_snapshot, update_task
from bank.asset_files import reconcile_files
from bank.models import TaskAsset, TemplateItem, Topic
from bank.services import create_template, get_template, update_template
from bank.tests.card_examples import ALL_CARDS, NUMBER_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.validators import validate_task_definition


class IssueSnapshotTests(TemporaryStorageMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = User.objects.create_user(
            "teacher-a", "teacher-a@example.org", role=User.Role.TEACHER,
        )
        self.other_teacher = User.objects.create_user(
            "teacher-b", "teacher-b@example.org", role=User.Role.TEACHER,
        )
        self.admin = User.objects.create_user(
            "bank-admin", "bank-admin@example.org", role=User.Role.ADMIN, is_staff=True,
        )
        self.topic = Topic.objects.create(name="Алгебра")
        self.other_topic = Topic.objects.create(name="Геометрия")

    def make_task(self, card=NUMBER_CARD, **overrides):
        definition = validate_task_definition(**card)
        params = {
            "actor": self.teacher, "topic": self.topic, "grade": 9,
            "source": "Источник", "difficulty": 2,
            "max_points": 2 if card["kind"] == "extended" else 1,
            "images": {slot: uploaded(make_image()) for slot in definition.image_slots},
            **card_copy(card),
        }
        params.update(overrides)
        return create_task(**params)

    def make_template(self, *tasks):
        return create_template(
            actor=self.teacher, title="Шаблон", description="Описание",
            direction="oge", kind="mixed", task_ids=[task.pk for task in tasks],
        )

    def snapshot(self, template_id, *, actor=None):
        return get_issue_snapshot(actor=actor or self.teacher, template_id=template_id)

    def committed_snapshot(self, template_id):
        with transaction.atomic():
            return self.snapshot(template_id)

    def figure_card(self):
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"] = [{"type": "image", "slot": "figure", "alt": "График"}]
        card["content"]["solution"].append(
            {"type": "image", "slot": "solution_figure", "alt": "Рисунок эталона"},
        )
        return card

    def test_builds_detached_mixed_snapshot_in_template_order(self):
        cards = [self.figure_card(), *ALL_CARDS[1:]]
        tasks = [self.make_task(card) for card in cards[:-1]]
        tasks.append(self.make_task(cards[-1], actor=self.admin, topic=self.other_topic, grade=11))
        template_id = self.make_template(*reversed(tasks))
        files_before = self.all_files()
        result = self.committed_snapshot(template_id)

        with self.assertNumQueries(0):
            self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(result["template_id"], template_id)
        self.assertEqual(result["header"], {
            "version": 1, "title": "Шаблон", "description": "Описание",
            "direction": "oge", "kind": "mixed",
            "topics": [
                {"id": self.other_topic.pk, "name": self.other_topic.name},
                {"id": self.topic.pk, "name": self.topic.name},
            ],
        })
        self.assertEqual([item["task_id"] for item in result["items"]], [
            task.pk for task in reversed(tasks)
        ])
        for position, (item, task, card) in enumerate(
            zip(result["items"], reversed(tasks), reversed(cards), strict=True), start=1,
        ):
            self.assertEqual(item, {
                "position": position, "task_id": task.pk, "topic_id": task.topic_id,
                "kind": task.kind, "max_points": task.max_points, "key": card["key"],
                "snapshot": {
                    "content": card["content"], "grade": task.grade,
                    "exam": "oge" if task.grade == 9 else "ege", "source": task.source,
                    "difficulty": task.difficulty, "topic_name": task.topic.name,
                },
                "assets": dict(task.asset_links.values_list("slot", "asset_id")),
            })
        self.assertEqual(self.all_files(), files_before)

    def test_refuses_call_without_caller_transaction(self):
        with self.assertRaisesMessage(RuntimeError, "требуется внешняя транзакция"):
            self.snapshot(self.make_template(self.make_task()))

    def test_rejects_foreign_template_and_checks_current_actor(self):
        template_id = self.make_template(self.make_task())
        with transaction.atomic():
            with self.assertRaises(AccessDenied) as caught:
                self.snapshot(template_id, actor=self.other_teacher)
            self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        User.objects.filter(pk=self.teacher.pk).update(is_active=False)
        with transaction.atomic():
            with self.assertRaises(AccessDenied) as caught:
                self.snapshot(template_id)
            self.assertEqual(caught.exception.reason, AccessReason.ACCOUNT_INACTIVE)

    def test_rejects_foreign_task_in_template(self):
        template_id = self.make_template(self.make_task())
        foreign = self.make_task(actor=self.other_teacher)
        TemplateItem(template_id=template_id, task=foreign, position=2)._insert()
        with self.assertRaises(AccessDenied) as caught:
            self.committed_snapshot(template_id)
        self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)

    def test_rejects_empty_composition(self):
        template_id = self.make_template(self.make_task())
        TemplateItem.objects.get(template_id=template_id)._unlink()
        with self.assertRaisesMessage(ValidationError, "Добавьте хотя бы одно задание"):
            self.committed_snapshot(template_id)

    def test_rejects_invalid_key_with_redacted_error(self):
        task = self.make_task()
        template_id = self.make_template(task)
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE bank_task SET key = %s::jsonb WHERE id = %s",
                [json.dumps("private invalid key"), task.pk],
            )
        with self.assertRaises(ValidationError) as caught:
            self.committed_snapshot(template_id)
        self.assertEqual(caught.exception.message_dict, {
            "task_ids": ["Карточка не прошла проверку перед выдачей."],
        })

    def test_rejects_extra_and_missing_image_links(self):
        task = self.make_task(self.figure_card())
        template_id = self.make_template(task)
        figure = task.asset_links.get(slot="figure")
        extra = TaskAsset(task=task, asset_id=figure.asset_id, slot="extra")
        extra._insert()
        with self.assertRaisesMessage(ValidationError, "Иллюстрации не соответствуют"):
            self.committed_snapshot(template_id)
        extra._unlink()
        task.asset_links.get(slot="solution_figure")._unlink()
        with self.assertRaisesMessage(ValidationError, "Иллюстрации не соответствуют"):
            self.committed_snapshot(template_id)

    def test_rejects_missing_file_with_no_storage_path_in_error(self):
        task = self.make_task(self.figure_card())
        template_id = self.make_template(task)
        key = task.asset_links.get(slot="solution_figure").asset.storage_key
        self.storage.delete(key)
        with self.assertRaises(ValidationError) as caught:
            self.committed_snapshot(template_id)
        self.assertEqual(caught.exception.message_dict, {
            "assets": ["Файл иллюстрации недоступен."],
        })

    def assert_second_waits_for_outer_transaction(self, first, second):
        worker_pid = Queue()

        def run_second():
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '10s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    worker_pid.put(cursor.fetchone()[0])
                    return second()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic(), connection.cursor() as cursor:
                first_result = first()
                future = executor.submit(run_second)
                pid = worker_pid.get(timeout=5)

                deadline = monotonic() + 5
                pause = Event()
                while True:
                    cursor.execute(
                        "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid],
                    )
                    if cursor.fetchone()[0]:
                        break
                    if future.done():
                        future.result()
                        self.fail("Операция завершилась до конца внешней транзакции.")
                    self.assertLess(monotonic(), deadline, "Не обнаружено ожидание блокировки.")
                    pause.wait(0.01)
            return first_result, future.result(timeout=12)

    def check_composition_race(self, *, change_first):
        task = self.make_task()
        replacement = self.make_task(topic=self.other_topic)
        template_id = self.make_template(task)
        edit_token = get_template(
            actor=self.teacher, template_id=template_id, include_edit_token=True,
        )["edit_token"]
        old = self.committed_snapshot(template_id)

        def change():
            update_template(
                actor=self.teacher, template_id=template_id, title="Новый заголовок",
                description="", direction="ege", kind="revision", task_ids=[replacement.pk],
                edit_token=edit_token,
            )

        def snapshot():
            return self.snapshot(template_id)

        if change_first:
            _, result = self.assert_second_waits_for_outer_transaction(change, snapshot)
        else:
            result, _ = self.assert_second_waits_for_outer_transaction(snapshot, change)
        new = self.committed_snapshot(template_id)
        self.assertEqual(new["header"], {
            "version": 1, "title": "Новый заголовок", "description": "",
            "direction": "ege", "kind": "revision",
            "topics": [{"id": self.other_topic.pk, "name": self.other_topic.name}],
        })
        self.assertEqual([item["task_id"] for item in new["items"]], [replacement.pk])
        self.assertEqual(result, new if change_first else old)

    def test_snapshot_then_template_change(self):
        self.check_composition_race(change_first=False)

    def test_template_change_then_snapshot(self):
        self.check_composition_race(change_first=True)

    def check_card_race(self, *, change_first):
        task = self.make_task(self.figure_card(), actor=self.admin)
        template_id = self.make_template(task)
        old = self.committed_snapshot(template_id)
        old_files = self.all_files()
        card = self.figure_card()
        card["key"] = "2"
        card["content"]["statement"][0]["alt"] = "Новый график"
        card["content"]["solution"][0] = {"type": "text", "value": "Новый эталон"}

        def change():
            update_task(
                actor=self.admin, task_id=task.pk, topic=self.other_topic,
                grade=11, source="Новый источник", difficulty=4, max_points=1,
                images={
                    "figure": uploaded(make_image(size=(30, 12))),
                    "solution_figure": uploaded(make_image(size=(31, 12))),
                },
                **card,
            )

        def snapshot():
            return self.snapshot(template_id)

        if change_first:
            _, result = self.assert_second_waits_for_outer_transaction(change, snapshot)
        else:
            result, _ = self.assert_second_waits_for_outer_transaction(snapshot, change)

        new = deepcopy(old)
        new["header"]["topics"] = [{"id": self.other_topic.pk, "name": self.other_topic.name}]
        item = new["items"][0]
        item["topic_id"] = self.other_topic.pk
        item["key"] = card["key"]
        item["snapshot"] = {
            "content": card["content"], "grade": 11, "exam": "ege", "source": "Новый источник",
            "difficulty": 4, "topic_name": self.other_topic.name,
        }
        item["assets"] = dict(task.asset_links.values_list("slot", "asset_id"))
        self.assertEqual(item["assets"].keys(), old["items"][0]["assets"].keys())
        self.assertTrue(set(item["assets"].values()).isdisjoint(old["items"][0]["assets"].values()))
        self.assertEqual(self.committed_snapshot(template_id), new)
        self.assertEqual(result, new if change_first else old)
        self.assertEqual(list(reconcile_files(delete=True)), [])
        self.assertEqual(len(self.all_files()), len(old_files) + 2)
        self.assertTrue(set(old_files).issubset(self.all_files()))

    def test_snapshot_then_shared_card_replacement(self):
        self.check_card_race(change_first=False)

    def test_shared_card_replacement_then_snapshot(self):
        self.check_card_race(change_first=True)
