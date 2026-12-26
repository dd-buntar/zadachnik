from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
from pathlib import Path
from threading import Event
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection, transaction
from django.test import TransactionTestCase

from bank import create_task, update_task
from bank.asset_files import _try_lock
from bank.models import Asset, Task, TaskAsset, Topic
from bank.tests.card_examples import PROOF_CARD
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_models import create_teacher
from bank.tests.test_services import proof_uploads


class BankStorageTests(TemporaryStorageMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = create_teacher()
        self.topic = Topic.objects.create(name="Геометрия")
        self.original = self.write()
        self.original_files = self.files()
        self.original_rows = self.rows()

    def write(self, task=None):
        fields = dict(
            actor=self.teacher, topic=self.topic, grade=9, difficulty=2, max_points=2,
            source="Замена" if task else "Источник", images=proof_uploads(), **PROOF_CARD,
        )
        if task:
            return update_task(task_id=task.pk, **fields)
        return create_task(**fields)

    def rows(self):
        return [list(model.objects.order_by("pk").values()) for model in (Task, TaskAsset, Asset)]

    def files(self):
        return {key: Path(self.storage.path(key)).read_bytes() for key in self.all_files()}

    def reconcile(self, *args):
        output = StringIO()
        call_command("reconcile_bank_assets", *args, stdout=output)
        return output.getvalue()

    def test_partial_second_file_is_removed_on_create_and_update(self):
        save = self.storage.save
        for task in (None, self.original):
            written = []

            def failing_save(name, content):
                if written:
                    written.append(save(name, BytesIO(b"partial")))
                    raise OSError("Имитируем сбой диска")
                written.append(save(name, content))
                return written[-1]

            with self.subTest(task=task), patch.object(self.storage, "save", failing_save):
                with self.assertRaisesRegex(OSError, "сбой диска"):
                    self.write(task)
                self.assertEqual(len(written), 2)
                self.assertEqual(self.files(), self.original_files)
                self.assertEqual(self.rows(), self.original_rows)

    def test_existing_file_is_not_marked_for_cleanup_on_key_collision(self):
        key = "bank/assets/2026/12/" + "a" * 32 + ".jpg"
        self.storage.save(key, BytesIO(b"existing"))
        before = self.files()
        with patch("bank.asset_files.build_storage_key", return_value=key):
            with self.assertRaises(OSError):
                self.write()
        self.assertEqual(self.files(), before)
        self.assertEqual(self.rows(), self.original_rows)

    def test_external_rollback_then_preview_and_cleanup_on_create_and_update(self):
        for task in (None, self.original):
            with self.subTest(task=task):
                with transaction.atomic():
                    self.write(task)
                    new_keys = self.files().keys() - self.original_files.keys()
                    self.assertEqual(len(new_keys), 2)
                    transaction.set_rollback(True)
                self.assertEqual(self.rows(), self.original_rows)
                before = self.files()
                preview = self.reconcile()
                for key in new_keys:
                    self.assertIn(key, preview)
                self.assertEqual(self.files(), before)
                self.reconcile("--delete")
                self.assertEqual(self.files(), self.original_files)
                self.assertEqual(self.rows(), self.original_rows)

    def cleanup_on_other_connection(self):
        try:
            return self.reconcile("--delete")
        finally:
            connection.close()

    def test_reconciliation_skips_uncommitted_files_on_another_connection(self):
        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                self.write()
                pending = self.files()
                report = executor.submit(self.cleanup_on_other_connection).result(timeout=5)
                self.assertEqual(self.files(), pending)
                for key in pending.keys() - self.original_files.keys():
                    self.assertNotIn(key, report)
        self.assertEqual(set(self.all_files()), set(Asset.objects.values_list("storage_key", flat=True)))

    def test_recheck_keeps_asset_committed_after_candidate_was_found(self):
        found, committed = Event(), Event()

        def lock_after_commit(key):
            found.set()
            self.assertTrue(committed.wait(5))
            return _try_lock(key)

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                self.write()
                before = self.files()
                with patch("bank.asset_files._try_lock", lock_after_commit):
                    future = executor.submit(self.cleanup_on_other_connection)
                    self.assertTrue(found.wait(5))
            committed.set()
            future.result(timeout=5)
        self.assertEqual(self.files(), before)

    def test_old_assets_without_links_and_unrelated_paths_survive_cleanup(self):
        self.write(self.original)
        self.assertEqual(Asset.objects.filter(task_links__isnull=True).count(), 2)
        for key in ("other/2026/12/" + "a" * 32 + ".png", "bank/assets/2026/12/other.png"):
            self.storage.save(key, BytesIO(b"unrelated"))
        before = self.files()
        self.reconcile("--delete")
        self.assertEqual(self.files(), before)

    def test_exception_after_commit_does_not_remove_confirmed_assets(self):
        def fail():
            raise RuntimeError("После фиксации")

        save = self.storage.save

        def register_failure(name, content):
            transaction.on_commit(fail)
            return save(name, content)

        with patch.object(self.storage, "save", register_failure):
            with self.assertRaisesRegex(RuntimeError, "После фиксации"):
                self.write()
        self.assertEqual(Asset.objects.count(), 4)
        self.assertEqual(set(self.all_files()), set(Asset.objects.values_list("storage_key", flat=True)))
