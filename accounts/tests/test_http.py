from secrets import token_urlsafe
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.http import HttpResponse
from django.http.response import HttpResponseBase
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.views.debug import ExceptionReporter

from accounts.models import Student, User


class AccountHttpMethodTests(TestCase):
    def test_unsupported_methods_return_405_without_changing_state(self):
        teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.client.force_login(teacher)
        session_before = dict(self.client.session)
        session_count = Session.objects.count()

        cases = [
            ("home", "POST", {"GET", "HEAD"}),
            ("accounts:register", "PUT", {"GET", "HEAD", "POST"}),
            ("accounts:login", "PATCH", {"GET", "HEAD", "POST"}),
            ("accounts:logout", "GET", {"POST"}),
            ("accounts:student_list", "POST", {"GET", "HEAD"}),
            ("accounts:student_create", "DELETE", {"GET", "POST"}),
            ("accounts:student_create", "HEAD", {"GET", "POST"}),
        ]
        for route, method, allowed in cases:
            with self.subTest(route=route, method=method):
                response = self.client.generic(method, reverse(route))
                self.assertEqual(response.status_code, 405)
                self.assertEqual(set(response["Allow"].split(", ")), allowed)

        self.assertEqual(Session.objects.count(), session_count)
        self.assertEqual(dict(self.client.session), session_before)
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(Student.objects.exists())


@override_settings(DEBUG=False)
class AccountErrorReportingTests(TestCase):
    failure = "Проверка сокрытия данных в отчёте"

    def setUp(self):
        self.client = Client(raise_request_exception=False)

    def assert_error_report_omits(self, response, *values):
        self.assertEqual(response.status_code, 500)
        reporter = ExceptionReporter(response.wsgi_request, *response.exc_info)
        for report_format, make_report in (
            ("text", reporter.get_traceback_text),
            ("html", reporter.get_traceback_html),
        ):
            with self.subTest(report_format=report_format):
                report = make_report()
                self.assertTrue(self.failure in report, "Отчёт не содержит ожидаемого исключения.")
                for value_index, value in enumerate(values, start=1):
                    with self.subTest(value_index=value_index):
                        self.assertFalse(value in report, "Отчёт содержит конфиденциальные данные.")

    def test_passwords_are_hidden_when_middleware_cannot_load_user(self):
        routes = (
            ("accounts:login", ("password",)),
            ("accounts:register", ("password1", "password2")),
            ("accounts:change_password", ("new_password1", "new_password2")),
        )
        for route, fields in routes:
            with self.subTest(route=route):
                data = {field: token_urlsafe(16) for field in fields}
                with patch("django.contrib.auth.middleware.get_user", side_effect=RuntimeError(self.failure)):
                    response = self.client.post(reverse(route), data)
                self.assert_error_report_omits(response, *data.values())

    def test_registration_passwords_are_hidden_in_error_reports(self):
        password = "Fictional-Registration-Report-731!"
        with patch.object(User, "save", side_effect=RuntimeError(self.failure)):
            response = self.client.post(reverse("accounts:register"), {
                "first_name": "Анна", "email": "report@example.org",
                "password1": password, "password2": password,
            })
        self.assert_error_report_omits(response, password)

    def test_login_password_is_hidden_in_error_reports(self):
        password = "Fictional-Login-Report-593!"
        with patch("accounts.authentication.make_password", side_effect=RuntimeError(self.failure)):
            response = self.client.post(reverse("accounts:login"), {
                "email": "unknown@example.org", "password": password,
            })
        self.assert_error_report_omits(response, password)

    def test_generated_password_is_hidden_in_error_reports(self):
        teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.client.force_login(teacher)
        url = reverse("accounts:student_create")
        token = self.client.get(url).context["form_token"]
        temporary_password = "FictionalTemp593"
        with (
            patch("accounts.services.generate_temporary_password", return_value=temporary_password),
            patch.object(Student, "save", side_effect=RuntimeError(self.failure)),
        ):
            response = self.client.post(url, {
                "first_name": "Иван", "initial": "К", "grade": 9, "form_token": token,
            })
        self.assert_error_report_omits(response, temporary_password, token)
        self.assertFalse(User.objects.filter(role=User.Role.STUDENT).exists())

    def test_credentials_are_hidden_if_reply_fails_after_rendering(self):
        teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.client.force_login(teacher)
        url = reverse("accounts:student_create")
        token = self.client.get(url).context["form_token"]
        temporary_password = "FictionalReply482"
        data = {"first_name": "Иван", "initial": "К", "grade": 9, "form_token": token}
        with (
            patch("accounts.services.generate_temporary_password", return_value=temporary_password),
            patch("accounts.views._private_response", side_effect=RuntimeError(self.failure)),
        ):
            response = self.client.post(url, data)
        self.assert_error_report_omits(response, temporary_password, token)
        self.assertFalse(Student.objects.exists())
        self.assertTemplateUsed(self.client.post(url, data), "accounts/credentials.html")

    def test_credentials_are_hidden_if_response_constructor_fails(self):
        teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.client.force_login(teacher)
        url = reverse("accounts:student_create")
        token = self.client.get(url).context["form_token"]
        temporary_password = token_urlsafe(9)
        data = {"first_name": "Иван", "initial": "К", "grade": 9, "form_token": token}
        base_init = HttpResponseBase.__init__
        failure = self.failure

        def fail_in_constructor(response, *args, **kwargs):
            # render() передал готовый HTML в HttpResponse.__init__.
            # Создание ответа HTTP 500 при этом должно сработать штатно.
            if type(response) is HttpResponse:
                raise RuntimeError(failure)
            base_init(response, *args, **kwargs)

        with patch("accounts.services.generate_temporary_password", return_value=temporary_password):
            with patch.object(HttpResponseBase, "__init__", new=fail_in_constructor):
                response = self.client.post(url, data)
            self.assert_error_report_omits(response, temporary_password, token)
            self.assertFalse(User.objects.filter(role=User.Role.STUDENT).exists())
            self.assertFalse(Student.objects.exists())

            retry = self.client.post(url, data)

        self.assertTemplateUsed(retry, "accounts/credentials.html")
        self.assertTrue(temporary_password.encode() in retry.content, "Реквизиты не показаны.")
        duplicate = self.client.post(url, data)
        self.assertRedirects(duplicate, reverse("accounts:student_list"), fetch_redirect_response=False)
        self.assertFalse(temporary_password.encode() in duplicate.content, "Реквизиты показаны повторно.")
        self.assertEqual(User.objects.filter(role=User.Role.STUDENT).count(), 1)
        self.assertEqual(Student.objects.count(), 1)

    def test_reset_credentials_are_hidden_if_response_constructor_fails(self):
        teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        student = User.objects.create_user("s12345678", role=User.Role.STUDENT)
        Student.objects.create(user=student, teacher=teacher, initial="К", grade=9)
        self.client.force_login(teacher)
        url = reverse("accounts:password_reset", args=[student.pk])
        token = self.client.get(url).context["form_token"]
        temporary_password = token_urlsafe(9)
        base_init = HttpResponseBase.__init__
        failure = self.failure

        def fail_in_constructor(response, *args, **kwargs):
            if type(response) is HttpResponse:
                raise RuntimeError(failure)
            base_init(response, *args, **kwargs)

        with patch("accounts.services.generate_temporary_password", return_value=temporary_password):
            with patch.object(HttpResponseBase, "__init__", new=fail_in_constructor):
                response = self.client.post(url, {"form_token": token})
            self.assert_error_report_omits(response, temporary_password, token)
            student.refresh_from_db()
            self.assertFalse(student.must_change)
            self.assertFalse(student.has_usable_password())
            retry = self.client.post(url, {"form_token": token})
        self.assertTemplateUsed(retry, "accounts/credentials.html")
