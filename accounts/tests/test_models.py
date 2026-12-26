import os
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from queue import Queue
from threading import Event
from time import monotonic
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.db import IntegrityError, NotSupportedError, connection, transaction
from django.db.models import ProtectedError
from django.test import RequestFactory, SimpleTestCase, TestCase, TransactionTestCase

from accounts.admin import admin_site
from accounts.models import Student, User


class PrivateStorageTests(SimpleTestCase):
    def test_default_storage_has_no_public_url(self):
        self.assertEqual(default_storage.location, str(settings.PRIVATE_MEDIA_ROOT))
        with self.assertRaises(NotImplementedError):
            default_storage.url("solution.jpg")


class UserTests(TestCase):
    def test_custom_model_is_active(self):
        self.assertIs(get_user_model(), User)

    def test_email_is_normalized_and_unique(self):
        teacher = User.objects.create_user(
            "teacher", "  Teacher@EXAMPLE.ORG  ", role=User.Role.TEACHER,
        )
        self.assertEqual(User.objects.get(pk=teacher.pk).email, "teacher@example.org")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create(username="duplicate", email="TEACHER@example.org", role=User.Role.TEACHER)
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.filter(pk=teacher.pk).update(email=" Mixed@EXAMPLE.org ")

        teacher.email = " New@EXAMPLE.ORG "
        teacher.save(update_fields=["email"])
        teacher.refresh_from_db()
        self.assertEqual(teacher.email, "new@example.org")

    def test_student_email_is_optional_but_teacher_email_is_required(self):
        first = User.objects.create_user("student1", role=User.Role.STUDENT)
        second = User.objects.create(username="student2", email=" \t ", role=User.Role.STUDENT)
        self.assertIsNone(User.objects.get(pk=first.pk).email)
        self.assertIsNone(User.objects.get(pk=second.pk).email)
        for email in (None, "", " \t "):
            with self.subTest(email=email), self.assertRaises(IntegrityError), transaction.atomic():
                User.objects.create(username="teacher", email=email, role=User.Role.TEACHER)

    def test_role_flags_are_enforced_by_database(self):
        invalid_roles_and_flags = [
            (User.Role.TEACHER, True, False),
            (User.Role.TEACHER, False, True),
            (User.Role.STUDENT, True, False),
            (User.Role.STUDENT, False, True),
            (User.Role.ADMIN, False, False),
            (User.Role.ADMIN, False, True),
            ("other", False, False),
        ]
        for role, staff, superuser in invalid_roles_and_flags:
            with self.subTest(role=role, staff=staff, superuser=superuser):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    User.objects.bulk_create([
                        User(
                            username="invalid", email="invalid@example.org", role=role,
                            is_staff=staff, is_superuser=superuser,
                        ),
                    ])

    def test_username_is_unique_and_password_is_hashed(self):
        password = "local-fictional-test-password"
        user = User.objects.create_user("student", password=password, role=User.Role.STUDENT)
        user.refresh_from_db()
        self.assertNotEqual(user.password, password)
        self.assertTrue(user.check_password(password))
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user("student", role=User.Role.STUDENT)

    def test_django_login_can_record_last_login(self):
        teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        user = User.objects.create_user("student", password="fictional-password", role=User.Role.STUDENT)
        Student.objects.create(user=user, teacher=teacher, initial="К", grade=9)
        self.assertTrue(self.client.login(username=user.username, password="fictional-password"))
        user.refresh_from_db()
        self.assertIsNotNone(user.last_login)

    def test_createsuperuser_sets_admin_role(self):
        password = "fictional-superuser-test-password"
        with patch.dict(os.environ, {"DJANGO_SUPERUSER_PASSWORD": password}):
            call_command(
                "createsuperuser", interactive=False, username="setup",
                email="SETUP@example.org", stdout=StringIO(),
            )
        user = User.objects.get(username="setup")
        self.assertEqual(user.role, User.Role.ADMIN)
        self.assertEqual(user.email, "setup@example.org")
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.check_password(password))
        with self.assertRaises(ValueError):
            User.objects.create_superuser("invalid", role=User.Role.STUDENT)

    def test_admin_site_requires_role_staff_and_active_status(self):
        request = RequestFactory().get("/admin/")
        for role, staff, active, expected in (
            (User.Role.ADMIN, True, True, True),
            (User.Role.ADMIN, True, False, False),
            (User.Role.ADMIN, False, True, False),
            (User.Role.TEACHER, True, True, False),
            (User.Role.STUDENT, False, True, False),
        ):
            with self.subTest(role=role, staff=staff, active=active):
                request.user = User(role=role, is_staff=staff, is_active=active)
                self.assertEqual(admin_site.has_permission(request), expected)


class StudentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        cls.student = User.objects.create_user("student", role=User.Role.STUDENT)

    def test_shared_primary_key_and_protected_users(self):
        profile = Student.objects.create(user=self.student, teacher=self.teacher, initial="Я", grade=9)
        self.assertEqual(profile.pk, self.student.pk)
        for user in (self.student, self.teacher):
            with self.subTest(user=user), self.assertRaises(ProtectedError):
                user.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Student.objects.create(user=self.student, teacher=self.teacher, initial="Б", grade=11)

    def test_grade_initial_and_distinct_accounts_are_checked_in_database(self):
        for grade, initial, teacher in (
            (10, "Я", self.teacher),
            (11, "7", self.teacher),
            (11, " ", self.teacher),
            (11, "", self.teacher),
            (11, "Я", self.student),
        ):
            with self.subTest(grade=grade, initial=initial, teacher=teacher):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    # Проверяем ограничения БД отдельно от защит менеджера и save().
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "INSERT INTO accounts_student (user_id, teacher_id, initial, grade) "
                            "VALUES (%s, %s, %s, %s)",
                            [self.student.pk, teacher.pk, initial, grade],
                        )
        Student.objects.create(user=self.student, teacher=self.teacher, initial="Я", grade=11)

    def test_profile_requires_student_and_teacher_roles(self):
        another_student = User.objects.create_user("another", role=User.Role.STUDENT)
        for user, teacher in ((self.teacher, self.teacher), (self.student, another_student)):
            with self.subTest(user=user, teacher=teacher), self.assertRaises(ValidationError):
                Student.objects.create(user=user, teacher=teacher, initial="Я", grade=9)
        self.assertFalse(Student.objects.exists())

    def test_existing_profile_keeps_roles_and_teacher(self):
        profile = Student.objects.create(user=self.student, teacher=self.teacher, initial="Я", grade=9)
        another_teacher = User.objects.create_user("another", "another@example.org", role=User.Role.TEACHER)
        profile.teacher = another_teacher
        with self.assertRaises(ValidationError):
            profile.save(update_fields=["teacher"])
        profile.refresh_from_db()
        self.assertEqual(profile.teacher, self.teacher)

        for user, new_role in ((self.student, User.Role.TEACHER), (self.teacher, User.Role.STUDENT)):
            with self.subTest(user=user), self.assertRaises(ValidationError):
                user.role = new_role
                user.save(update_fields=["role"])
        profile.refresh_from_db()
        self.assertEqual(profile.teacher.role, User.Role.TEACHER)
        self.assertEqual(profile.user.role, User.Role.STUDENT)

    def test_queryset_cannot_change_linked_users_role(self):
        Student.objects.create(user=self.student, teacher=self.teacher, initial="Я", grade=9)
        with self.assertRaises(NotSupportedError):
            User.objects.filter(pk=self.teacher.pk).update(role=User.Role.STUDENT)
        self.teacher.role = User.Role.STUDENT
        with self.assertRaises(NotSupportedError):
            User.objects.bulk_update([self.teacher], ["role"])
        with self.assertRaises(NotSupportedError):
            User.objects.bulk_create(
                [User(username=self.teacher.username, role=User.Role.STUDENT)],
                update_conflicts=True, update_fields=["role"], unique_fields=["username"],
            )
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.role, User.Role.TEACHER)

    def test_queryset_cannot_change_profile_associations(self):
        profile = Student.objects.create(user=self.student, teacher=self.teacher, initial="Я", grade=9)
        another_teacher = User.objects.create_user("another", "another@example.org", role=User.Role.TEACHER)
        queryset = Student.objects.filter(pk=profile.pk)
        for field, value in (
            ("teacher", another_teacher),
            ("teacher_id", another_teacher.pk),
            ("user", another_teacher),
            ("user_id", another_teacher.pk),
            ("pk", another_teacher.pk),
        ):
            with self.subTest(field=field), self.assertRaises(NotSupportedError):
                queryset.update(**{field: value})
        profile.teacher = another_teacher
        with self.assertRaises(NotSupportedError):
            Student.objects.bulk_update([profile], ["teacher"])
        self.assertEqual(queryset.get().teacher_id, self.teacher.pk)

    def test_bulk_create_rejects_batch_with_incompatible_roles(self):
        candidates = [
            Student(user=self.student, teacher=self.teacher, initial="Я", grade=9),
            Student(user=self.teacher, teacher=self.student, initial="Б", grade=11),
        ]
        with self.assertRaises(NotSupportedError):
            Student.objects.bulk_create(candidates)
        self.assertFalse(Student.objects.exists())

    def test_reverse_students_manager_cannot_move_profile(self):
        profile = Student.objects.create(user=self.student, teacher=self.teacher, initial="Я", grade=9)
        another_teacher = User.objects.create_user("another", "another@example.org", role=User.Role.TEACHER)
        with self.assertRaises(NotSupportedError):
            another_teacher.students.add(profile)
        profile.refresh_from_db()
        self.assertEqual(profile.teacher_id, self.teacher.pk)
        with self.assertRaises(ValidationError), transaction.atomic():
            another_teacher.students.add(profile, bulk=False)
        profile.refresh_from_db()
        self.assertEqual(profile.teacher_id, self.teacher.pk)


class AccountConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.student = User.objects.create_user("student", role=User.Role.STUDENT)

    def create_profile(self):
        Student.objects.create(user_id=self.student.pk, teacher_id=self.teacher.pk, initial="Я", grade=9)

    def change_teacher_role(self):
        teacher = User.objects.get(pk=self.teacher.pk)
        teacher.role = User.Role.STUDENT
        teacher.save(update_fields=["role"])

    def test_role_change_loses_when_profile_creation_locks_users_first(self):
        self.assert_conflicting_write(self.create_profile, self.change_teacher_role, "role")
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.role, User.Role.TEACHER)
        self.assertTrue(Student.objects.filter(user=self.student, teacher=self.teacher).exists())

    def test_profile_creation_loses_when_role_change_locks_user_first(self):
        self.assert_conflicting_write(self.change_teacher_role, self.create_profile, "teacher")
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.role, User.Role.STUDENT)
        self.assertFalse(Student.objects.exists())

    def assert_conflicting_write(self, first, second, error_field):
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

                # Подтверждаем реальное ожидание блокировки до фиксации первой записи.
                deadline = monotonic() + 5
                pause = Event()
                while True:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    if cursor.fetchone()[0]:
                        break
                    if future.done():
                        future.result()
                        self.fail("Конкурирующая запись завершилась до снятия блокировки.")
                    self.assertLess(monotonic(), deadline, "Не обнаружено ожидание блокировки.")
                    pause.wait(0.01)

            with self.assertRaises(ValidationError) as error:
                future.result(timeout=12)
            self.assertIn(error_field, error.exception.message_dict)
