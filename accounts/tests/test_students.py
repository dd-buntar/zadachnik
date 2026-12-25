import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch

from django.contrib.sessions.middleware import SessionMiddleware
from django.core.exceptions import ValidationError
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.access import AccessDenied, AccessReason
from accounts.idempotency import FORM_TOKEN_LIFETIME
from accounts.models import Student, User, UserRole
from accounts.services import create_student, list_teacher_students

TEACHER_PASSWORD = "Fictional-Teacher-Pass-2026!"
TOKEN_RE = re.compile(r'name="form_token" value="([^"]+)"')
PASSWORD_RE = re.compile(r"Временный пароль</dt><dd><code>([^<]+)</code>")
LOGIN_RE = re.compile(r"Логин</dt><dd><code>([^<]+)</code>")


class StudentCreationTests(TestCase):
    create_url = reverse("accounts:student_create")
    list_url = reverse("accounts:student_list")

    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create_user(
            "teacher-a", "teacher-a@example.org", password=TEACHER_PASSWORD,
            first_name="Анна", role=UserRole.TEACHER,
        )
        cls.other_teacher = User.objects.create_user(
            "teacher-b", "teacher-b@example.org", password=TEACHER_PASSWORD,
            first_name="Борис", role=UserRole.TEACHER,
        )
        cls.admin = User.objects.create_user(
            "admin", "admin@example.org", password=TEACHER_PASSWORD,
            role=UserRole.ADMIN, is_staff=True,
        )

    def setUp(self):
        self.client.force_login(self.teacher)

    def get_token(self, client=None):
        client = client or self.client
        response = client.get(self.create_url)
        self.assertEqual(response.status_code, 200)
        match = TOKEN_RE.search(response.content.decode())
        self.assertIsNotNone(match, "В форме отсутствует одноразовый токен.")
        return match.group(1)

    def post_student(self, token, *, client=None, follow=False, **overrides):
        client = client or self.client
        data = {
            "first_name": "Иван",
            "initial": "к",
            "grade": "9",
            "form_token": token,
        }
        data.update(overrides)
        return client.post(self.create_url, data, follow=follow)

    def test_teacher_creates_student_and_receives_one_time_credentials(self):
        token = self.get_token()
        response = self.post_student(token)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Pragma"], "no-cache")

        student = Student.objects.select_related("user", "teacher").get()
        user = student.user
        password = PASSWORD_RE.search(response.content.decode()).group(1)
        login = LOGIN_RE.search(response.content.decode()).group(1)

        self.assertEqual(student.teacher, self.teacher)
        self.assertEqual(student.initial, "К")
        self.assertEqual(student.grade, 9)
        self.assertEqual(student.direction, "ОГЭ")
        self.assertEqual(user.first_name, "Иван")
        self.assertEqual(user.username, login)
        self.assertEqual(user.role, UserRole.STUDENT)
        self.assertIsNone(user.email)
        self.assertTrue(user.must_change)
        self.assertFalse(user.has_logged_in)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertRegex(login, r"^s\d{8}$")
        self.assertEqual(len(password), 12)
        self.assertNotEqual(user.password, password)
        self.assertTrue(user.check_password(password))
        self.assertNotIn(password, str(dict(self.client.session)))

    def test_list_shows_only_login_and_first_login_flag_not_password(self):
        token = self.get_token()
        response = self.post_student(token)
        password = PASSWORD_RE.search(response.content.decode()).group(1)
        user = User.objects.get(role=UserRole.STUDENT)

        listing = self.client.get(self.list_url)
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "Иван К.")
        self.assertContains(listing, user.username)
        self.assertContains(listing, "Нет")
        self.assertNotContains(listing, password)

    def test_grade_eleven_gets_ege_direction(self):
        token = self.get_token()
        response = self.post_student(token, first_name="Мария", initial="В", grade="11")
        self.assertEqual(response.status_code, 200)
        student = Student.objects.select_related("user").get()
        self.assertEqual(student.grade, 11)
        self.assertEqual(student.direction, "ЕГЭ")

    def test_invalid_input_does_not_create_accounts(self):
        cases = [
            ({"first_name": "   "}, "first_name"),
            ({"initial": "7"}, "initial"),
            ({"initial": "АБ"}, "initial"),
            ({"initial": " "}, "initial"),
            ({"grade": "10"}, "grade"),
            ({"grade": "eight"}, "grade"),
        ]
        for overrides, field in cases:
            with self.subTest(field=field, overrides=overrides):
                token = self.get_token()
                response = self.post_student(token, **overrides)
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["form"].errors)
        self.assertFalse(User.objects.filter(role=UserRole.STUDENT).exists())
        self.assertFalse(Student.objects.exists())

    def test_validation_error_does_not_consume_form_token(self):
        token = self.get_token()
        invalid = self.post_student(token, grade="10")
        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(TOKEN_RE.search(invalid.content.decode()).group(1), token)

        valid = self.post_student(token)
        self.assertEqual(valid.status_code, 200)
        self.assertTrue(Student.objects.filter(teacher=self.teacher).exists())

    def test_same_token_cannot_create_student_twice(self):
        token = self.get_token()
        first = self.post_student(token)
        self.assertEqual(first.status_code, 200)
        password = PASSWORD_RE.search(first.content.decode()).group(1)

        second = self.post_student(token, follow=True, first_name=" Иван ", initial="К")
        self.assertEqual(second.redirect_chain, [(self.list_url, 302)])
        self.assertNotContains(second, password)
        self.assertContains(second, "Форма уже была обработана")
        self.assertEqual(Student.objects.filter(teacher=self.teacher).count(), 1)

    def test_creation_rollback_keeps_token_available_for_retry(self):
        token = self.get_token()

        def create_then_deny(**kwargs):
            create_student(**kwargs)
            raise AccessDenied(AccessReason.ROLE_DENIED)

        with patch("accounts.views.create_student", side_effect=create_then_deny):
            self.assertEqual(self.post_student(token).status_code, 403)

        self.assertFalse(Student.objects.exists())
        self.assertFalse(User.objects.filter(role=UserRole.STUDENT).exists())
        self.assertTemplateUsed(self.post_student(token), "accounts/credentials.html")
        self.assertEqual(Student.objects.count(), 1)

    def test_used_token_with_changed_data_requires_an_explicit_resubmission(self):
        token = self.get_token()
        first = self.post_student(token)
        password = PASSWORD_RE.search(first.content.decode()).group(1)

        for grade in ("11", "10"):
            with self.subTest(grade=grade):
                conflict = self.post_student(token, grade=grade)
                self.assertContains(conflict, "форма уже была отправлена с другими данными", status_code=409)
                self.assertNotContains(conflict, password, status_code=409)
                self.assertEqual(conflict.context["form"]["grade"].value(), grade)
                self.assertNotEqual(conflict.context["form_token"], token)
                self.assertEqual(Student.objects.count(), 1)

    def test_token_cannot_be_used_in_another_session_of_same_teacher(self):
        token = self.get_token()
        other_client = Client()
        other_client.force_login(self.teacher)

        response = self.post_student(token, client=other_client)
        self.assertTrue(response.context["form"].non_field_errors())
        self.assertFalse(Student.objects.exists())
        self.assertTemplateUsed(self.post_student(token), "accounts/credentials.html")

    def test_token_expires_at_its_deadline(self):
        issued_at = timezone.now()
        with patch("accounts.idempotency.timezone.now", return_value=issued_at):
            token = self.get_token()
        with patch(
            "accounts.idempotency.timezone.now", return_value=issued_at + FORM_TOKEN_LIFETIME,
        ):
            response = self.post_student(token)
        self.assertContains(response, "Форма недействительна или устарела")
        self.assertFalse(Student.objects.exists())
        self.assertNotEqual(response.context["form_token"], token)

    def test_creation_requires_csrf_even_with_valid_form_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.teacher)
        token = self.get_token(client)

        self.assertEqual(self.post_student(token, client=client).status_code, 403)
        self.assertFalse(Student.objects.exists())
        accepted = self.post_student(
            token, client=client, csrfmiddlewaretoken=client.cookies["csrftoken"].value,
        )
        self.assertTemplateUsed(accepted, "accounts/credentials.html")

    def test_new_form_token_allows_intentional_student_with_same_display_data(self):
        first = self.post_student(self.get_token())
        second = self.post_student(self.get_token())
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        students = list(
            Student.objects.filter(teacher=self.teacher).select_related("user").order_by("user__username")
        )
        self.assertEqual(len(students), 2)
        self.assertEqual([student.user.first_name for student in students], ["Иван", "Иван"])
        self.assertEqual([student.initial for student in students], ["К", "К"])
        self.assertNotEqual(students[0].user.username, students[1].user.username)

    def test_forged_or_missing_token_does_not_create_student(self):
        for token in ("forged-token", ""):
            with self.subTest(token=token):
                before = User.objects.count()
                response = self.post_student(token)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(User.objects.count(), before)
                self.assertTrue(response.context["form"].non_field_errors())
                fresh_token = TOKEN_RE.search(response.content.decode()).group(1)
                self.assertNotEqual(fresh_token, token)

    def test_token_can_be_replaced_after_invalid_submission(self):
        response = self.post_student("forged-token")
        fresh_token = TOKEN_RE.search(response.content.decode()).group(1)
        result = self.post_student(fresh_token)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(Student.objects.filter(teacher=self.teacher).exists())

    def test_teacher_cannot_assign_another_teacher_through_form_fields(self):
        token = self.get_token()
        response = self.post_student(
            token,
            teacher=str(self.other_teacher.pk),
            teacher_id=str(self.other_teacher.pk),
            role="admin",
            must_change="0",
            email="student@example.org",
        )
        self.assertEqual(response.status_code, 200)
        student = Student.objects.select_related("user").get()
        self.assertEqual(student.teacher, self.teacher)
        self.assertEqual(student.user.role, UserRole.STUDENT)
        self.assertIsNone(student.user.email)
        self.assertTrue(student.user.must_change)

    def test_teacher_list_and_creation_are_isolated(self):
        other_student = create_student(
            teacher=self.other_teacher, first_name="Чужой", initial="Ч", grade=11,
        ).student
        own_student = create_student(
            teacher=self.teacher, first_name="Свой", initial="С", grade=9,
        ).student

        listing = self.client.get(self.list_url)
        self.assertContains(listing, own_student.user.username)
        self.assertNotContains(listing, other_student.user.username)

        token = self.get_token()
        self.post_student(token, first_name="Новый")
        self.assertFalse(
            Student.objects.filter(teacher=self.other_teacher, user__first_name="Новый").exists()
        )

    def test_non_teachers_and_anonymous_cannot_open_student_pages(self):
        anonymous = Client()
        for url in (self.list_url, self.create_url):
            with self.subTest(url=url):
                response = anonymous.get(url)
                self.assertRedirects(
                    response,
                    f"{reverse('accounts:login')}?next={url}",
                    fetch_redirect_response=False,
                )

        student_user = User.objects.create_user("s12345678", role=UserRole.STUDENT)
        Student.objects.create(user=student_user, teacher=self.teacher, initial="У", grade=9)
        for user in (student_user, self.admin):
            client = Client()
            client.force_login(user)
            for url in (self.list_url, self.create_url):
                with self.subTest(user=user.role, url=url):
                    response = client.get(url)
                    self.assertEqual(response.status_code, 403)
            with self.subTest(user=user.role, method="POST"):
                response = client.post(self.create_url, {"first_name": "Нельзя"})
                self.assertEqual(response.status_code, 403)

        self.assertFalse(Student.objects.filter(user__first_name="Нельзя").exists())

    def test_teacher_requiring_password_change_cannot_manage_students(self):
        limited = User.objects.create_user(
            "limited-teacher", "limited@example.org", password=TEACHER_PASSWORD,
            role=UserRole.TEACHER, must_change=True,
        )
        client = Client()
        client.force_login(limited)
        self.assertEqual(client.get(self.list_url).status_code, 403)
        self.assertEqual(client.get(self.create_url).status_code, 403)


class StudentCreationServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create_user(
            "teacher", "teacher@example.org", role=UserRole.TEACHER,
        )

    def test_username_collision_is_retried_and_profile_is_created(self):
        User.objects.create_user("s00000001", role=UserRole.STUDENT)
        with patch(
            "accounts.services.generate_student_login",
            side_effect=["s00000001", "s00000002"],
        ):
            credentials = create_student(
                teacher=self.teacher, first_name="Иван", initial="к", grade=9,
            )
        self.assertEqual(credentials.login, "s00000002")
        self.assertEqual(credentials.student.user.username, "s00000002")
        self.assertEqual(credentials.student.initial, "К")
        self.assertEqual(Student.objects.filter(teacher=self.teacher).count(), 1)

    def test_profile_failure_rolls_back_created_user(self):
        before = User.objects.count()
        with patch.object(
            Student.objects,
            "create",
            side_effect=ValidationError({"teacher": ["Недопустимый учитель."]}),
        ):
            with self.assertRaises(AccessDenied) as caught:
                create_student(teacher=self.teacher, first_name="Иван", initial="К", grade=9)
        self.assertEqual(caught.exception.reason, AccessReason.ROLE_DENIED)
        self.assertEqual(User.objects.count(), before)
        self.assertFalse(Student.objects.exists())

    def test_non_teacher_cannot_create_student(self):
        student_user = User.objects.create_user("s00000001", role=UserRole.STUDENT)
        with self.assertRaises(AccessDenied) as caught:
            create_student(teacher=student_user, first_name="Иван", initial="К", grade=9)
        self.assertEqual(caught.exception.reason, AccessReason.ROLE_DENIED)

    def test_creation_rechecks_current_authority_instead_of_trusting_stale_user(self):
        cases = [
            ({"is_active": False}, AccessReason.ACCOUNT_INACTIVE),
            ({"must_change": True}, AccessReason.PASSWORD_CHANGE_REQUIRED),
            ({"role": UserRole.ADMIN, "is_staff": True}, AccessReason.ROLE_DENIED),
        ]
        for changes, reason in cases:
            with self.subTest(changes=changes):
                teacher = User.objects.create_user(
                    f"teacher-{reason}", f"{reason}@example.org", role=UserRole.TEACHER,
                )
                current = User.objects.get(pk=teacher.pk)
                for field, value in changes.items():
                    setattr(current, field, value)
                current.save(update_fields=changes)
                with self.assertRaises(AccessDenied) as caught:
                    create_student(teacher=teacher, first_name="Иван", initial="К", grade=9)
                self.assertEqual(caught.exception.reason, reason)
        self.assertFalse(User.objects.filter(role=UserRole.STUDENT).exists())
        self.assertFalse(Student.objects.exists())

    def test_service_list_checks_the_same_password_gate(self):
        self.teacher.must_change = True
        with self.assertRaises(AccessDenied) as caught:
            list_teacher_students(self.teacher)
        self.assertEqual(caught.exception.reason, AccessReason.PASSWORD_CHANGE_REQUIRED)


class ConcurrentStudentCreationTests(TransactionTestCase):
    create_url = reverse("accounts:student_create")
    list_url = reverse("accounts:student_list")

    def setUp(self):
        self.teacher = User.objects.create_user(
            "teacher", "teacher@example.org", password=TEACHER_PASSWORD,
            role=UserRole.TEACHER,
        )
        self.session_client = Client()
        self.session_client.force_login(self.teacher)
        self.session_cookie = self.session_client.cookies["sessionid"].value

    def get_token(self):
        response = self.session_client.get(self.create_url)
        self.assertEqual(response.status_code, 200)
        return TOKEN_RE.search(response.content.decode()).group(1)

    def post_in_thread(self, client, token, barrier):
        close_old_connections()
        try:
            if barrier is not None:
                barrier.wait(timeout=10)
            return client.post(
                self.create_url,
                {
                    "first_name": "Иван",
                    "initial": "К",
                    "grade": "9",
                    "form_token": token,
                },
            )
        finally:
            close_old_connections()

    def make_client(self):
        client = Client()
        client.cookies["sessionid"] = self.session_cookie
        return client

    def test_simultaneous_submission_of_one_form_creates_single_student(self):
        token = self.get_token()
        barrier = Barrier(2)
        clients = [self.make_client(), self.make_client()]
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(
                executor.map(lambda c: self.post_in_thread(c, token, barrier), clients)
            )
        statuses = sorted(response.status_code for response in responses)
        self.assertEqual(statuses, [200, 302])
        self.assertEqual(Student.objects.filter(teacher=self.teacher).count(), 1)
        self.assertEqual(User.objects.filter(role=UserRole.STUDENT).count(), 1)
        winner = next(response for response in responses if response.status_code == 200)
        password = PASSWORD_RE.search(winner.content.decode()).group(1)
        self.assertTrue(User.objects.get(role=UserRole.STUDENT).check_password(password))

    def test_two_distinct_forms_can_create_duplicate_display_names_concurrently(self):
        tokens = [self.get_token(), self.get_token()]
        self.assertNotEqual(tokens[0], tokens[1])
        barrier = Barrier(2)
        clients = [self.make_client(), self.make_client()]
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(
                executor.map(
                    lambda args: self.post_in_thread(args[0], args[1], barrier),
                    zip(clients, tokens),
                )
            )
        self.assertEqual([response.status_code for response in responses], [200, 200])
        self.assertEqual(Student.objects.filter(teacher=self.teacher).count(), 2)
        usernames = set(User.objects.filter(role=UserRole.STUDENT).values_list("username", flat=True))
        self.assertEqual(len(usernames), 2)

    @override_settings(SESSION_SAVE_EVERY_REQUEST=True)
    def test_delayed_response_cannot_restore_either_token(self):
        first_token, second_token = self.get_token(), self.get_token()
        first_ready = Event()
        finish_first = Event()
        process_response = SessionMiddleware.process_response

        def delay_first_response(middleware, request, response):
            if request.method == "POST" and request.POST.get("form_token") == first_token:
                request.session["test_preference"] = "retained"
                first_ready.set()
                if not finish_first.wait(timeout=15):
                    raise TimeoutError("Не получен ответ второй формы.")
            return process_response(middleware, request, response)

        with (
            patch.object(SessionMiddleware, "process_response", delay_first_response),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            first = executor.submit(self.post_in_thread, self.make_client(), first_token, None)
            try:
                self.assertTrue(first_ready.wait(timeout=10), "Первый ответ не дошёл до middleware.")
                second = self.post_in_thread(self.make_client(), second_token, None)
                self.assertEqual(second.status_code, 200)
            finally:
                finish_first.set()
            self.assertEqual(first.result(timeout=10).status_code, 200)

        self.assertEqual(self.session_client.session["test_preference"], "retained")
        for token in (first_token, second_token):
            with self.subTest(token=token):
                response = self.post_in_thread(self.make_client(), token, None)
                self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.assertEqual(Student.objects.filter(teacher=self.teacher).count(), 2)
