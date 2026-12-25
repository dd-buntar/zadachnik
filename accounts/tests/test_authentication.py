from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import SESSION_KEY
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from accounts.models import Student, User, UserRole

STRONG_PASSWORD = "Fictional-Teacher-Pass-2026!"


class TeacherRegistrationTests(TestCase):
    url = reverse("accounts:register")

    def test_registration_form_is_available(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Регистрация учителя")

    def test_teacher_registration_creates_only_teacher_account(self):
        response = self.client.post(
            self.url,
            {
                "first_name": "  Анна  ",
                "email": "  Teacher@EXAMPLE.ORG  ",
                "password1": STRONG_PASSWORD,
                "password2": STRONG_PASSWORD,
                "role": "admin",
                "is_staff": "1",
                "is_superuser": "1",
                "must_change": "1",
            },
        )
        self.assertRedirects(response, reverse("accounts:login"))
        teacher = User.objects.get()
        self.assertEqual(teacher.first_name, "Анна")
        self.assertEqual(teacher.email, "teacher@example.org")
        self.assertEqual(teacher.role, UserRole.TEACHER)
        self.assertTrue(teacher.username.startswith("t"))
        self.assertFalse(teacher.is_staff)
        self.assertFalse(teacher.is_superuser)
        self.assertFalse(teacher.must_change)
        self.assertNotEqual(teacher.password, STRONG_PASSWORD)
        self.assertTrue(teacher.check_password(STRONG_PASSWORD))

    def test_registration_rejects_duplicate_email_in_any_register(self):
        User.objects.create_user(
            "existing", "teacher@example.org", password=STRONG_PASSWORD, role=UserRole.TEACHER,
        )
        for email in ("teacher@example.org", " TEACHER@EXAMPLE.ORG "):
            with self.subTest(email=email):
                response = self.client.post(
                    self.url,
                    {
                        "first_name": "Другой",
                        "email": email,
                        "password1": STRONG_PASSWORD,
                        "password2": STRONG_PASSWORD,
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertFormError(
                    response.context["form"],
                    "email",
                    "Учётная запись с такой почтой уже существует.",
                )
        self.assertEqual(User.objects.count(), 1)

    def test_registration_validates_passwords_and_required_fields(self):
        invalid_cases = [
            ({"first_name": "Анна", "email": "a@example.org", "password1": "12345678", "password2": "12345678"}, "password1"),
            ({"first_name": "Анна", "email": "a@example.org", "password1": STRONG_PASSWORD, "password2": "Other-Pass-2026!"}, "password2"),
            ({"first_name": "   ", "email": "a@example.org", "password1": STRONG_PASSWORD, "password2": STRONG_PASSWORD}, "first_name"),
            ({"first_name": "Анна", "email": "not-an-email", "password1": STRONG_PASSWORD, "password2": STRONG_PASSWORD}, "email"),
        ]
        for data, field in invalid_cases:
            with self.subTest(field=field, data=data):
                response = self.client.post(self.url, data)
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["form"].errors)
        self.assertFalse(User.objects.exists())

    def test_registration_rejects_missing_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            self.url,
            {
                "first_name": "Анна",
                "email": "csrf@example.org",
                "password1": STRONG_PASSWORD,
                "password2": STRONG_PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.exists())

    def test_password_spaces_are_preserved_at_registration_and_login(self):
        password = f"  {STRONG_PASSWORD} "
        response = self.client.post(self.url, {
            "first_name": "  Анна  ", "email": "  Teacher@EXAMPLE.ORG ",
            "password1": password, "password2": password,
        })
        login_url = reverse("accounts:login")
        self.assertRedirects(response, login_url)
        teacher = User.objects.get(email="teacher@example.org")
        self.assertEqual(teacher.first_name, "Анна")
        self.assertTrue(teacher.check_password(password))
        self.assertFalse(teacher.check_password(password.strip()))

        rejected = self.client.post(login_url, {
            "email": teacher.email, "password": password.strip(),
        })
        self.assertFormError(rejected.context["form"], None, "Неверная почта или пароль.")
        self.assertNotIn(SESSION_KEY, self.client.session)
        accepted = self.client.post(login_url, {"email": teacher.email, "password": password})
        self.assertRedirects(accepted, reverse("accounts:student_list"))
        self.assertEqual(int(self.client.session[SESSION_KEY]), teacher.pk)

    def test_confirmation_rejects_difference_in_spaces_only(self):
        response = self.client.post(self.url, {
            "first_name": "Анна", "email": "teacher@example.org",
            "password1": f"{STRONG_PASSWORD} ", "password2": STRONG_PASSWORD,
        })
        self.assertFormError(response.context["form"], "password2", "Пароли не совпадают.")
        self.assertFalse(User.objects.exists())

    def test_internal_username_collision_is_retried(self):
        existing = User.objects.create_user(
            "texisting", "existing@example.org", role=UserRole.TEACHER,
        )
        with patch(
            "accounts.services.generate_teacher_username",
            side_effect=[existing.username, "tunique"],
        ):
            response = self.client.post(self.url, {
                "first_name": "Анна", "email": "teacher@example.org",
                "password1": STRONG_PASSWORD, "password2": STRONG_PASSWORD,
            })
        self.assertRedirects(response, reverse("accounts:login"))
        self.assertEqual(User.objects.get(email="teacher@example.org").username, "tunique")
        existing.refresh_from_db()
        self.assertEqual(existing.email, "existing@example.org")


class TeacherLoginTests(TestCase):
    login_url = reverse("accounts:login")
    students_url = reverse("accounts:student_list")

    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create_user(
            "internal-teacher-login",
            "teacher@example.org",
            password=STRONG_PASSWORD,
            first_name="Анна",
            role=UserRole.TEACHER,
        )
        cls.inactive_teacher = User.objects.create_user(
            "inactive-teacher",
            "inactive@example.org",
            password=STRONG_PASSWORD,
            role=UserRole.TEACHER,
            is_active=False,
        )
        cls.admin = User.objects.create_user(
            "admin-login",
            "admin@example.org",
            password=STRONG_PASSWORD,
            role=UserRole.ADMIN,
            is_staff=True,
        )
        cls.student_user = User.objects.create_user(
            "s00000001",
            "student@example.org",
            password=STRONG_PASSWORD,
            role=UserRole.STUDENT,
        )

    def test_login_by_normalized_email_opens_teacher_cabinet(self):
        response = self.client.post(
            self.login_url,
            {"email": "  TEACHER@EXAMPLE.ORG ", "password": STRONG_PASSWORD},
        )
        self.assertRedirects(response, self.students_url)
        self.assertEqual(int(self.client.session[SESSION_KEY]), self.teacher.pk)
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.has_logged_in)
        self.assertIsNotNone(self.teacher.last_login)

    def test_wrong_credentials_do_not_authenticate(self):
        cases = [
            ("teacher@example.org", "wrong-password"),
            ("unknown@example.org", STRONG_PASSWORD),
            ("internal-teacher-login", STRONG_PASSWORD),
            ("inactive@example.org", STRONG_PASSWORD),
            ("admin@example.org", STRONG_PASSWORD),
            ("student@example.org", STRONG_PASSWORD),
        ]
        for email, password in cases:
            with self.subTest(email=email):
                response = self.client.post(
                    self.login_url, {"email": email, "password": password},
                )
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(SESSION_KEY, self.client.session)
                form = response.context["form"]
                self.assertTrue(form.errors)
        self.teacher.refresh_from_db()
        self.assertFalse(self.teacher.has_logged_in)

    def test_login_rejects_missing_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            self.login_url,
            {"email": "teacher@example.org", "password": STRONG_PASSWORD},
        )
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(SESSION_KEY, client.session)

    def test_logout_only_by_post_flushes_session(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(self.students_url).status_code, 200)

        response = self.client.get(reverse("accounts:logout"))
        self.assertEqual(response.status_code, 405)
        self.assertEqual(self.client.get(self.students_url).status_code, 200)

        response = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(response, self.login_url)
        self.assertNotIn(SESSION_KEY, self.client.session)
        protected = self.client.get(self.students_url)
        self.assertRedirects(
            protected,
            f"{self.login_url}?next={self.students_url}",
            fetch_redirect_response=False,
        )

    def test_logout_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.teacher)
        response = client.post(reverse("accounts:logout"))
        self.assertEqual(response.status_code, 403)

    def test_safe_local_next_is_used(self):
        destination = reverse("accounts:student_create")
        response = self.client.post(
            f"{self.login_url}?next={destination}",
            {"email": "teacher@example.org", "password": STRONG_PASSWORD},
        )
        self.assertRedirects(response, destination)

    def test_invalid_next_falls_back_to_students(self):
        for destination in ("unknown-view", "https://external.example/page", "http://[invalid"):
            with self.subTest(destination=destination):
                response = Client().post(self.login_url, {
                    "email": "teacher@example.org",
                    "password": STRONG_PASSWORD,
                    "next": destination,
                })
                self.assertRedirects(response, self.students_url)


class ConcurrentTeacherRegistrationTests(TransactionTestCase):
    def test_only_one_concurrent_registration_succeeds(self):
        barrier = Barrier(2)
        url = reverse("accounts:register")
        data = {
            "first_name": "Анна",
            "email": "race@example.org",
            "password1": STRONG_PASSWORD,
            "password2": STRONG_PASSWORD,
        }

        def register():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                response = Client().post(url, data)
                return response.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = sorted(executor.map(lambda _: register(), range(2)))

        self.assertEqual(statuses, [200, 302])
        self.assertEqual(User.objects.filter(email="race@example.org").count(), 1)
        self.assertEqual(User.objects.filter(email="race@example.org", role=UserRole.TEACHER).count(), 1)
        self.assertFalse(Student.objects.exists())
