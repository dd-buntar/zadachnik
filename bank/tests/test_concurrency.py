from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
from time import monotonic

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TransactionTestCase

from accounts import AccessDenied, AccessReason
from accounts.models import User
from bank import create_task
from bank.models import Asset, Task, TaskAsset, Topic
from bank.tests.card_examples import NUMBER_CARD, card_copy


class TaskOwnerConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            "teacher-race", "teacher-race@example.org", role=User.Role.TEACHER,
        )
        self.topic = Topic.objects.create(name="Тема гонки")

    def create_number_task(self):
        actor = User.objects.get(pk=self.teacher.pk)
        return create_task(
            actor=actor,
            topic=self.topic,
            grade=9,
            kind="number",
            source="Источник",
            difficulty=1,
            max_points=1,
            content=card_copy(NUMBER_CARD)["content"],
            key=NUMBER_CARD["key"],
        )

    def change_teacher_role(self):
        teacher = User.objects.get(pk=self.teacher.pk)
        teacher.role = User.Role.STUDENT
        teacher.save(update_fields=["role"])

    def test_role_change_waits_and_fails_when_task_creation_locks_teacher_first(self):
        error = self.assert_conflicting_write(
            self.create_number_task,
            self.change_teacher_role,
            ValidationError,
        )
        self.assertIn("role", error.message_dict)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.role, User.Role.TEACHER)
        self.assertTrue(Task.objects.filter(owner=self.teacher).exists())

    def test_task_creation_waits_and_is_denied_when_role_change_locks_teacher_first(self):
        error = self.assert_conflicting_write(
            self.change_teacher_role,
            self.create_number_task,
            AccessDenied,
        )
        self.assertEqual(error.reason, AccessReason.ROLE_DENIED)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.role, User.Role.STUDENT)
        self.assertFalse(Task.objects.exists())
        self.assertFalse(Asset.objects.exists())
        self.assertFalse(TaskAsset.objects.exists())

    def assert_conflicting_write(self, first, second, error_type):
        worker_pid = Queue()

        def run_second():
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '10s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    worker_pid.put(cursor.fetchone()[0])
                    second()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic(), connection.cursor() as cursor:
                first()
                future = executor.submit(run_second)
                pid = worker_pid.get(timeout=5)

                deadline = monotonic() + 5
                pause = Event()
                while True:
                    cursor.execute(
                        "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",
                        [pid],
                    )
                    if cursor.fetchone()[0]:
                        break
                    if future.done():
                        exception = future.exception()
                        if exception is not None:
                            raise exception
                        self.fail("Конкурирующая запись завершилась до снятия блокировки.")
                    self.assertLess(
                        monotonic(), deadline, "Не обнаружено ожидание блокировки."
                    )
                    pause.wait(0.01)

            with self.assertRaises(error_type) as caught:
                future.result(timeout=12)
            return caught.exception
