from contextlib import contextmanager

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from accounts.models import User
from bank.models import Task, Topic
from bank.tests.test_models import create_task, create_teacher


class OwnerRoleGuardMigrationTests(TransactionTestCase):
    tables = {"bank_topic", "bank_task", "bank_asset", "bank_taskasset"}
    trigger_name = "bank_task_owner_role_guard_trg"
    function_name = "bank_task_owner_role_guard"

    def trigger_count(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_trigger "
                "WHERE tgname = %s AND tgrelid = 'accounts_user'::regclass AND NOT tgisinternal",
                [self.trigger_name],
            )
            return cursor.fetchone()[0]

    def function_exists(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regprocedure(%s) IS NOT NULL",
                [f"{self.function_name}()"],
            )
            return cursor.fetchone()[0]

    @contextmanager
    def without_bank(self):
        executor = MigrationExecutor(connection)
        targets = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate([("bank", None)])
            yield
        finally:
            # После отката нужен новый снимок реально применённых миграций.
            MigrationExecutor(connection).migrate(targets)

    def assert_bank_restored(self):
        self.assertTrue(self.tables.issubset(connection.introspection.table_names()))
        self.assertEqual(self.trigger_count(), 1)
        self.assertTrue(self.function_exists())

    def test_schema_restored_after_failed_intermediate_assertion(self):
        with self.assertRaisesRegex(AssertionError, "Контрольный отказ"):
            with self.without_bank():
                self.assertTrue(self.tables.isdisjoint(connection.introspection.table_names()))
                self.fail("Контрольный отказ")
        self.assert_bank_restored()

    def test_owner_guard_is_created_and_reversed_with_migration(self):
        self.assert_bank_restored()
        with self.without_bank():
            self.assertTrue(self.tables.isdisjoint(connection.introspection.table_names()))
            self.assertEqual(self.trigger_count(), 0)
            self.assertFalse(self.function_exists())
        self.assert_bank_restored()

        teacher = create_teacher("migration-teacher")
        topic = Topic.objects.create(name="Тема миграции")
        task = create_task(topic, teacher)
        with self.assertRaises(IntegrityError) as caught:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE accounts_user SET role = %s WHERE id = %s",
                        [User.Role.STUDENT, teacher.pk],
                    )
        self.assertEqual(
            caught.exception.__cause__.diag.constraint_name,
            "bank_task_owner_role_guard",
        )
        teacher.refresh_from_db()
        self.assertEqual(teacher.role, User.Role.TEACHER)
        self.assertTrue(Task.objects.filter(pk=task.pk).exists())
