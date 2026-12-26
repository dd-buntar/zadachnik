from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from email.utils import parsedate_to_datetime
from functools import partial
from queue import Queue
from threading import Barrier, Event
from time import monotonic
from unittest.mock import patch

from django.conf import settings
from asgiref.sync import async_to_sync
from django.contrib.auth import SESSION_KEY, aauthenticate, authenticate
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.db import connection, transaction
from django.middleware.security import SecurityMiddleware
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.authentication import PASSWORD_CHANGE_SESSION_KEY
from accounts.middleware import RestrictedPasswordSessionMiddleware
from accounts.models import Student, User
from accounts.services import set_student_password
from accounts.sessions import PASSWORD_ROTATION_PREFIX, finish_rotated_session, remember_password_rotation

TEMPORARY = "Example-Temporary-819!"
PERMANENT = "Longer-Permanent-719!"
NEW_TEMPORARY = "Example-Reset-246!"


class StudentPasswordScenario:
    @staticmethod
    def csrf_header(client):
        return {"HTTP_X_CSRFTOKEN": client.cookies[settings.CSRF_COOKIE_NAME].value}

    def create_profiles(self):
        self.teacher = User.objects.create_user(
            "teacher", "teacher@example.org", role=User.Role.TEACHER,
        )
        self.student = User.objects.create_user(
            "s87654321", password=TEMPORARY, role=User.Role.STUDENT, must_change=True,
        )
        Student.objects.create(user=self.student, teacher=self.teacher, initial="К", grade=9)

    def student_login(self, client, password=TEMPORARY, **headers):
        return client.post(reverse("accounts:login"), {
            "mode": "student", "username": self.student.username, "password": password,
        }, **headers)

    def change_password(self, client, password=PERMANENT, confirmation=None, **headers):
        return client.post(reverse("accounts:change_password"), {
            "new_password1": password,
            "new_password2": password if confirmation is None else confirmation,
        }, **headers)

    def reset_form(self, client):
        url = reverse("accounts:password_reset", args=[self.student.pk])
        token = client.get(url).context["form_token"]
        return url, {"form_token": token}


class StudentPasswordTests(StudentPasswordScenario, TestCase):
    def setUp(self):
        self.create_profiles()

    def test_temporary_login_then_change_and_normal_login(self):
        started = timezone.now()
        with patch("accounts.authentication.timezone.now", return_value=started):
            first = self.student_login(self.client)
        change_url = reverse("accounts:change_password")
        self.assertRedirects(first, change_url)
        self.student.refresh_from_db()
        self.assertTrue(self.student.has_logged_in)
        self.assertTrue(self.student.must_change)
        self.assertFalse(self.student.has_usable_password())
        session = self.client.session
        deadline = started + timedelta(minutes=15)
        self.assertEqual(session.get_expiry_date(), deadline)
        self.assertNotIn(TEMPORARY, str(dict(session)))

        with patch("accounts.authentication.timezone.now", return_value=started + timedelta(minutes=5)):
            self.assertEqual(self.client.get(change_url).status_code, 200)
            for name in ("home", "accounts:register", "accounts:login", "accounts:student_home", "admin:index"):
                with self.subTest(route=name):
                    self.assertRedirects(self.client.get(reverse(name)), change_url)
            self.assertEqual(self.client.post(reverse("accounts:student_create")).status_code, 403)
            self.assertEqual(self.client.session.get_expiry_date(), deadline)

        for password, confirmation in ((TEMPORARY, None), ("123", None), (PERMANENT, PERMANENT + " ")):
            response = self.change_password(self.client, password, confirmation)
            self.assertTrue(response.context["form"].errors)
        self.assertEqual(self.client.session.get_expiry_date(), deadline)

        home_url = reverse("accounts:student_home")
        self.assertRedirects(self.change_password(self.client), home_url)
        self.assertNotIn(PASSWORD_CHANGE_SESSION_KEY, self.client.session)
        self.assertEqual(self.client.session.get_expiry_age(), settings.SESSION_COOKIE_AGE)
        self.assertEqual(self.change_password(self.client).status_code, 403)
        self.client.post(reverse("accounts:logout"))
        self.assertEqual(self.student_login(self.client).status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertRedirects(self.student_login(self.client, PERMANENT), home_url)

    def test_backend_and_admin_cannot_use_temporary_password(self):
        self.assertFalse(self.client.login(username=self.student.username, password=TEMPORARY))
        response = self.client.post(reverse("admin:login"), {
            "username": self.student.username, "password": TEMPORARY,
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.student.refresh_from_db()
        self.assertFalse(self.student.has_logged_in)
        self.assertTrue(self.student.check_password(TEMPORARY))

    def test_logout_loses_grant_but_does_not_restore_temporary_password(self):
        self.student_login(self.client)
        self.client.post(reverse("accounts:logout"))
        self.assertEqual(self.student_login(self.client).status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_session_expires_without_extending_or_reenabling_password(self):
        initial = timezone.now()
        with patch("accounts.authentication.timezone.now", return_value=initial):
            self.student_login(self.client)
        key = self.client.session.session_key
        self.assertEqual(Session.objects.get(pk=key).expire_date, initial + timedelta(minutes=15))
        with patch("accounts.authentication.timezone.now", return_value=initial + timedelta(minutes=15)):
            self.assertEqual(self.change_password(self.client).status_code, 302)
            self.assertEqual(self.student_login(self.client).status_code, 200)
            self.assertNotIn(SESSION_KEY, self.client.session)
        self.student.refresh_from_db()
        self.assertTrue(self.student.must_change)
        self.assertFalse(self.student.has_usable_password())

    def test_reset_requires_confirmation_and_preserves_first_login(self):
        teacher_client = Client()
        teacher_client.force_login(self.teacher)
        url, data = self.reset_form(teacher_client)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(TEMPORARY))

        self.student_login(self.client)
        self.change_password(self.client)
        with patch("accounts.services.generate_temporary_password", return_value=NEW_TEMPORARY):
            success = teacher_client.post(url, data)
        self.assertContains(success, NEW_TEMPORARY)
        self.assertIn("no-store", success["Cache-Control"])
        replay = teacher_client.post(url, data)
        self.assertRedirects(replay, reverse("accounts:student_list"), fetch_redirect_response=False)
        self.assertNotIn(NEW_TEMPORARY, str(dict(teacher_client.session)))
        self.student.refresh_from_db()
        self.assertTrue(self.student.has_logged_in)
        self.assertTrue(self.student.must_change)
        self.assertFalse(self.student.check_password(PERMANENT))
        self.assertTrue(self.student.check_password(NEW_TEMPORARY))
        self.assertEqual(self.client.get(reverse("accounts:student_home")).status_code, 302)
        self.assertRedirects(self.student_login(self.client, NEW_TEMPORARY), reverse("accounts:change_password"))

    def test_only_own_teacher_can_reset_and_unused_first_login_stays_false(self):
        self.client.force_login(self.teacher)
        url, data = self.reset_form(self.client)
        other = User.objects.create_user("other", "other@example.org", role=User.Role.TEACHER)
        stranger = Client()
        stranger.force_login(other)
        self.assertEqual(stranger.get(url).status_code, 404)
        self.assertEqual(stranger.post(url, data).status_code, 404)
        guard = Client(enforce_csrf_checks=True)
        guard.force_login(self.teacher)
        _, guard_data = self.reset_form(guard)
        self.assertEqual(guard.post(url, guard_data).status_code, 403)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(TEMPORARY))
        self.assertTemplateUsed(self.client.post(url, data), "accounts/credentials.html")
        self.student.refresh_from_db()
        self.assertFalse(self.student.has_logged_in)


class StudentBackendTests(StudentPasswordScenario, TestCase):
    def setUp(self):
        self.create_profiles()

    def test_sync_and_async_backends_use_identical_admission_rules(self):
        consumed = User.objects.create_user(
            "consumed", role=User.Role.STUDENT, must_change=True, has_logged_in=True,
        )
        permanent = User.objects.create_user(
            "permanent", password=PERMANENT, role=User.Role.STUDENT, has_logged_in=True,
        )
        inactive = User.objects.create_user(
            "inactive", password=PERMANENT, role=User.Role.STUDENT, is_active=False,
        )
        for user in (consumed, permanent, inactive):
            Student.objects.create(user=user, teacher=self.teacher, initial="К", grade=9)
        self.teacher.set_password(PERMANENT)
        self.teacher.save(update_fields=["password"])
        admin = User.objects.create_superuser("admin", password=PERMANENT)

        outcomes = (
            (self.student, TEMPORARY, False),
            (consumed, TEMPORARY, False),
            (permanent, PERMANENT, True),
            (inactive, PERMANENT, False),
            (self.teacher, PERMANENT, True),
            (admin, PERMANENT, True),
        )
        for user, password, admitted in outcomes:
            for backend in (authenticate, async_to_sync(aauthenticate)):
                with self.subTest(username=user.username, backend=backend):
                    actual = backend(username=user.username, password=password)
                    self.assertEqual(getattr(actual, "pk", None), user.pk if admitted else None)
            original = (user.password, user.must_change, user.has_logged_in)
            user.refresh_from_db()
            self.assertTrue(original == (user.password, user.must_change, user.has_logged_in))
        admin_response = self.client.post(reverse("admin:login"), {
            "username": admin.username, "password": PERMANENT, "next": reverse("admin:index"),
        })
        self.assertRedirects(admin_response, reverse("admin:index"))

    def test_student_without_profile_cannot_log_in_through_http_or_either_backend(self):
        Student.objects.filter(pk=self.student.pk).delete()
        self.student.set_password(PERMANENT)
        self.student.must_change = False
        self.student.save(update_fields=["password", "must_change"])
        http_response = self.student_login(self.client, PERMANENT)
        self.assertContains(http_response, "Неверный логин или пароль.")
        self.assertNotIn(SESSION_KEY, self.client.session)
        credentials = {"username": self.student.username, "password": PERMANENT}
        self.assertTrue(authenticate(**credentials) is None)
        self.assertTrue(async_to_sync(aauthenticate)(**credentials) is None)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(PERMANENT))
        self.assertFalse(self.student.has_logged_in)
        self.assertIsNone(self.student.last_login)


class PasswordRotationLogoutTests(StudentPasswordScenario, TestCase):
    def setUp(self):
        self.create_profiles()
        self.learner = Client(enforce_csrf_checks=True, raise_request_exception=False)
        self.learner.get(reverse("accounts:login"), {"mode": "student"})
        self.assertRedirects(
            self.student_login(self.learner, **self.csrf_header(self.learner)),
            reverse("accounts:change_password"),
        )
        self.old_cookies = self.learner.cookies.copy()
        self.logout_url = reverse("accounts:logout")
        self.home_url = reverse("accounts:student_home")

    def old_client(self):
        client = Client(enforce_csrf_checks=True)
        client.cookies.update(self.old_cookies)
        return client

    @staticmethod
    def rotations():
        return Session.objects.filter(pk__startswith=PASSWORD_ROTATION_PREFIX)

    def rotate(self):
        self.assertRedirects(self.change_password(self.learner, **self.csrf_header(self.learner)), self.home_url)
        return self.rotations().get()

    def assert_late_reply_preserves_cookie(self, reply):
        cookies = self.learner.cookies
        name = settings.SESSION_COOKIE_NAME
        current_key = cookies[name].value
        for key, cookie in reply.cookies.items():
            if cookie["max-age"] != "":
                deleted = int(cookie["max-age"]) <= 0
            else:
                deleted = cookie["expires"] and parsedate_to_datetime(cookie["expires"]) <= timezone.now()
            if deleted:
                cookies.pop(key, None)
            else:
                cookies[key] = cookie
        self.assertTrue(name in cookies, "Запоздалый ответ удалил актуальную cookie сеанса.")
        self.assertTrue(cookies[name].value == current_key, "Запоздалый ответ заменил ключ сеанса.")
        self.assertNotIn(name, reply.cookies)

    def test_only_csrf_protected_post_consumes_rotation_link(self):
        rotation = self.rotate()
        original_expiry = rotation.expire_date
        self.assertEqual(self.old_client().get(self.home_url).status_code, 302)
        old = self.old_client()
        self.assertEqual(old.get(self.logout_url).status_code, 405)
        self.assertEqual(self.old_client().post(self.logout_url).status_code, 403)
        self.assertEqual(
            self.old_client().post(self.logout_url, HTTP_X_CSRFTOKEN="x" * 32).status_code, 403,
        )
        self.assertEqual(self.learner.get(self.home_url).status_code, 200)
        rotation.refresh_from_db()
        self.assertEqual(rotation.expire_date, original_expiry)

        service_cookie = Client(enforce_csrf_checks=True)
        service_cookie.cookies[settings.SESSION_COOKIE_NAME] = rotation.pk
        self.assertEqual(service_cookie.get(self.home_url).status_code, 302)
        self.assertEqual(self.rotations().count(), 1)

        allowed = self.old_client()
        reply = allowed.post(self.logout_url, **self.csrf_header(allowed))
        self.assertRedirects(reply, reverse("accounts:login"))
        self.assert_late_reply_preserves_cookie(reply)
        self.assertFalse(self.rotations().exists())
        self.assertEqual(self.learner.get(self.home_url).status_code, 302)
        self.assertEqual(self.old_client().get(self.home_url).status_code, 302)

        self.assertRedirects(
            self.student_login(self.learner, PERMANENT, **self.csrf_header(self.learner)), self.home_url,
        )
        repeat = self.old_client()
        repeated = repeat.post(self.logout_url, **self.csrf_header(repeat))
        self.assertRedirects(repeated, reverse("accounts:login"))
        self.assert_late_reply_preserves_cookie(repeated)
        self.assertEqual(self.learner.get(self.home_url).status_code, 200)
        self.assertFalse(self.rotations().exists())

    def test_expired_rotation_link_cannot_revoke_session_even_if_still_stored(self):
        rotated_at = timezone.now()
        with patch("accounts.sessions.timezone.now", return_value=rotated_at):
            rotation = self.rotate()
        self.assertEqual(rotation.expire_date, rotated_at + timedelta(minutes=15))

        old = self.old_client()
        with patch("accounts.sessions.timezone.now", return_value=rotation.expire_date):
            self.assertTrue(self.rotations().exists())
            reply = old.post(self.logout_url, **self.csrf_header(old))
            self.assertRedirects(reply, reverse("accounts:login"))
            self.assert_late_reply_preserves_cookie(reply)
            self.assertEqual(self.learner.get(self.home_url).status_code, 200)
        rotation.refresh_from_db()
        self.assertEqual(rotation.expire_date, rotated_at + timedelta(minutes=15))

    def test_active_logout_clears_session_cookie(self):
        self.rotate()
        key = self.learner.session.session_key
        reply = self.learner.post(self.logout_url, **self.csrf_header(self.learner))
        self.assertRedirects(reply, reverse("accounts:login"))
        cookie = reply.cookies[settings.SESSION_COOKIE_NAME]
        self.assertFalse(cookie.value)
        self.assertEqual(int(cookie["max-age"]), 0)
        self.assertFalse(Session.objects.filter(pk=key).exists())
        self.assertRedirects(
            self.learner.get(self.home_url), f"{reverse('accounts:login')}?next={self.home_url}",
            fetch_redirect_response=False,
        )

    def test_logout_consumes_link_when_successor_was_already_deleted(self):
        self.rotate()
        reply = self.learner.post(self.logout_url, **self.csrf_header(self.learner))
        self.assertRedirects(reply, reverse("accounts:login"))
        self.assertTrue(self.rotations().exists())
        old = self.old_client()
        self.assertRedirects(old.post(self.logout_url, **self.csrf_header(old)), reverse("accounts:login"))
        self.assertFalse(self.rotations().exists())
        self.assertEqual(self.learner.get(self.home_url).status_code, 302)

    def test_rollback_removes_rotation_link_and_successor(self):
        self.student.refresh_from_db()
        previous_password = self.student.password
        existing_sessions = set(Session.objects.values_list("pk", flat=True))

        def fail_after_save(request, response):
            finish_rotated_session(request, response)
            raise RuntimeError("Имитация ошибки после сохранения сеанса.")

        with patch("accounts.views.finish_rotated_session", side_effect=fail_after_save):
            failed = self.change_password(self.learner, **self.csrf_header(self.learner))
        self.assertEqual(failed.status_code, 500)
        self.assertTrue(set(Session.objects.values_list("pk", flat=True)) == existing_sessions)
        self.assertFalse(self.rotations().exists())
        self.student.refresh_from_db()
        self.assertTrue(self.student.password == previous_password)
        self.assertTrue(self.student.must_change)
        self.rotate()

    def test_old_logout_does_not_revoke_permanent_reauthentication_in_same_browser(self):
        rotation = self.rotate()
        cookie_name = settings.SESSION_COOKIE_NAME
        initial_successor = self.learner.cookies[cookie_name].value
        self.student.refresh_from_db()
        entered_at = self.student.last_login + timedelta(minutes=1)
        with patch("accounts.authentication.timezone.now", return_value=entered_at):
            renewed = self.student_login(self.learner, PERMANENT, **self.csrf_header(self.learner))
        self.assertRedirects(renewed, self.home_url)
        self.student.refresh_from_db()
        self.assertEqual(self.student.last_login, entered_at)
        self.assertEqual(self.rotations().get().expire_date, rotation.expire_date)

        old = self.old_client()
        reply = old.post(self.logout_url, **self.csrf_header(old))
        self.assertRedirects(reply, reverse("accounts:login"))
        self.assert_late_reply_preserves_cookie(reply)
        self.assertEqual(self.learner.get(self.home_url).status_code, 200)
        self.assertTrue(self.learner.cookies[cookie_name].value != initial_successor)
        self.assertFalse(Session.objects.filter(pk=initial_successor).exists())
        self.assertFalse(self.rotations().exists())
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(PERMANENT))

    def test_password_change_denied_if_grant_expires_during_session_reload(self):
        original_session = Session.objects.get(pk=self.learner.session.session_key)
        self.student.refresh_from_db()
        previous_password = self.student.password

        with patch("accounts.views.timezone.now", return_value=original_session.expire_date - timedelta(seconds=1)) as clock:
            def reload_at_expiry(*args, **kwargs):
                clock.return_value = original_session.expire_date
                return SessionStore(*args, **kwargs)

            with patch("accounts.views.SessionStore", side_effect=reload_at_expiry) as reload:
                refused = self.change_password(self.learner, **self.csrf_header(self.learner))
            reload.assert_called_once()
            self.assertRedirects(
                refused, f"{reverse('accounts:login')}?next={reverse('accounts:change_password')}",
                fetch_redirect_response=False,
            )
            self.assertNotIn(settings.SESSION_COOKIE_NAME, refused.cookies)
            self.assertRedirects(
                self.learner.get(self.home_url), f"{reverse('accounts:login')}?next={self.home_url}",
                fetch_redirect_response=False,
            )
        self.assertFalse(self.rotations().exists())
        self.assertEqual(Session.objects.get(pk=original_session.pk).expire_date, original_session.expire_date)
        self.student.refresh_from_db()
        self.assertTrue(self.student.password == previous_password)
        self.assertTrue(self.student.must_change)


class ConcurrentStudentPasswordsTests(StudentPasswordScenario, TransactionTestCase):
    def setUp(self):
        self.create_profiles()

    @staticmethod
    def run_request(function, *args):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '10s'")
            return function(*args)
        finally:
            connection.close()

    @contextmanager
    def pause_in_middleware(self, route, *, route_args=(), after_response=False):
        reached, release = Event(), Event()
        path = reverse(route, args=route_args)
        if after_response:
            owner, method = SecurityMiddleware, "process_response"
        else:
            owner, method = RestrictedPasswordSessionMiddleware, "process_view"
        original = getattr(owner, method)

        def pause(middleware, request, *args):
            result = original(middleware, request, *args)
            if request.path == path and request.method == "POST":
                reached.set()
                if not release.wait(timeout=15):
                    raise TimeoutError("Не получен сигнал продолжения запроса.")
            return result

        with patch.object(owner, method, pause):
            try:
                yield reached, release
            finally:
                release.set()

    def client_with_key(self, key):
        client = Client()
        client.cookies[settings.SESSION_COOKIE_NAME] = key
        return client

    @staticmethod
    def csrf_client_with_cookies(original):
        client = Client(enforce_csrf_checks=True)
        client.cookies.update(original.cookies)
        return client

    def teacher_logged_in_with_csrf(self):
        self.teacher.set_password(PERMANENT)
        self.teacher.save(update_fields=["password"])
        client = Client(enforce_csrf_checks=True)
        login_url = reverse("accounts:login")
        client.get(login_url)
        self.assertRedirects(
            client.post(login_url, {
                "email": self.teacher.email, "password": PERMANENT,
            }, **self.csrf_header(client)),
            reverse("accounts:student_list"),
        )
        return client

    def start_tracked_request(self, executor, operation, *args):
        worker_pid = Queue()

        def request():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                worker_pid.put(cursor.fetchone()[0])
            return operation(*args)

        return executor.submit(self.run_request, request), worker_pid.get(timeout=5)

    def assert_waiting_for_lock(self, pending, pid, blocker_pid):
        deadline = monotonic() + 5
        pause = Event()
        with connection.cursor() as cursor:
            while True:
                cursor.execute("SELECT %s = ANY(pg_blocking_pids(%s))", [blocker_pid, pid])
                if cursor.fetchone()[0]:
                    return
                if pending.done():
                    pending.result()
                    self.fail("Запрос завершился, не дожидаясь блокировки PostgreSQL.")
                self.assertLess(monotonic(), deadline, "Не обнаружено ожидание блокировки PostgreSQL.")
                pause.wait(0.01)

    @override_settings(SESSION_SAVE_EVERY_REQUEST=True)
    def test_logout_first_prevents_password_change(self):
        learner = Client(enforce_csrf_checks=True)
        learner.get(reverse("accounts:login"), {"mode": "student"})
        self.assertRedirects(
            self.student_login(learner, **self.csrf_header(learner)),
            reverse("accounts:change_password"),
        )
        key = learner.session.session_key
        logout_client = self.csrf_client_with_cookies(learner)
        self.student.refresh_from_db()
        password_before = self.student.password
        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.pause_in_middleware("accounts:change_password") as (received, _):
                learner = self.csrf_client_with_cookies(learner)
                pending = executor.submit(self.run_request, partial(
                    self.change_password, learner, **self.csrf_header(learner),
                ))
                self.assertTrue(received.wait(timeout=10))
                self.assertRedirects(
                    logout_client.post(reverse("accounts:logout"), **self.csrf_header(logout_client)),
                    reverse("accounts:login"),
                )
            response = pending.result(timeout=10)
        self.assertRedirects(
            response, f"{reverse('accounts:login')}?next={reverse('accounts:change_password')}",
            fetch_redirect_response=False,
        )
        self.student.refresh_from_db()
        self.assertTrue(self.student.password == password_before)
        self.assertTrue(self.student.must_change)
        self.assertFalse(Session.objects.filter(pk=key).exists())
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        home_url = reverse("accounts:student_home")
        self.assertRedirects(
            learner.get(home_url), f"{reverse('accounts:login')}?next={home_url}",
            fetch_redirect_response=False,
        )

    def test_teacher_logout_first_prevents_reset_and_token_use(self):
        teacher_client = self.teacher_logged_in_with_csrf()
        url, data = self.reset_form(teacher_client)
        key = teacher_client.session.session_key
        logout_client = self.csrf_client_with_cookies(teacher_client)
        stale = self.csrf_client_with_cookies(teacher_client)
        sessions_before = set(Session.objects.values_list("pk", "session_data"))
        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.pause_in_middleware(
                "accounts:password_reset", route_args=(self.student.pk,),
            ) as (received, _):
                pending = executor.submit(self.run_request, partial(stale.post, url, data, **self.csrf_header(stale)))
                self.assertTrue(received.wait(timeout=10))
                self.assertRedirects(
                    logout_client.post(reverse("accounts:logout"), **self.csrf_header(logout_client)),
                    reverse("accounts:login"),
                )
            response = pending.result(timeout=10)
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={url}", fetch_redirect_response=False)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(TEMPORARY))
        self.assertFalse(self.student.has_logged_in)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assertFalse(any(t.name == "accounts/credentials.html" for t in response.templates))
        sessions_after = set(Session.objects.values_list("pk", "session_data"))
        self.assertTrue(sessions_after == {row for row in sessions_before if row[0] != key})
        students_url = reverse("accounts:student_list")
        self.assertRedirects(
            stale.get(students_url), f"{reverse('accounts:login')}?next={students_url}",
            fetch_redirect_response=False,
        )

    def test_teacher_logout_first_prevents_student_creation_and_token_use(self):
        teacher_client = self.teacher_logged_in_with_csrf()
        url = reverse("accounts:student_create")
        token = teacher_client.get(url).context["form_token"]
        data = {"first_name": "Анна", "initial": "Б", "grade": 9, "form_token": token}
        key = teacher_client.session.session_key
        logout_client = self.csrf_client_with_cookies(teacher_client)
        stale = self.csrf_client_with_cookies(teacher_client)
        profiles_before = set(Student.objects.values_list("pk", flat=True))
        users_before = set(User.objects.values_list("pk", flat=True))
        sessions_before = set(Session.objects.values_list("pk", "session_data"))

        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.pause_in_middleware("accounts:student_create") as (received, _):
                pending = executor.submit(self.run_request, partial(stale.post, url, data, **self.csrf_header(stale)))
                self.assertTrue(received.wait(timeout=10))
                self.assertRedirects(
                    logout_client.post(reverse("accounts:logout"), **self.csrf_header(logout_client)),
                    reverse("accounts:login"),
                )
            response = pending.result(timeout=10)

        self.assertEqual(set(User.objects.values_list("pk", flat=True)), users_before)
        self.assertEqual(set(Student.objects.values_list("pk", flat=True)), profiles_before)
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={url}", fetch_redirect_response=False)
        self.assertFalse(any(t.name == "accounts/credentials.html" for t in response.templates))
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        sessions_after = set(Session.objects.values_list("pk", "session_data"))
        self.assertTrue(sessions_after == {row for row in sessions_before if row[0] != key})
        students_url = reverse("accounts:student_list")
        self.assertRedirects(
            stale.get(students_url), f"{reverse('accounts:login')}?next={students_url}",
            fetch_redirect_response=False,
        )

    def test_change_first_then_logout_retires_rotated_session(self):
        learner = Client()
        self.student_login(learner)
        cookie_name = settings.SESSION_COOKIE_NAME
        old_key = learner.cookies[cookie_name].value
        logout_client = Client(enforce_csrf_checks=True)
        logout_client.cookies.update(learner.cookies)
        logout_url = reverse("accounts:logout")
        logout_request = partial(
            logout_client.post, logout_url,
            HTTP_X_CSRFTOKEN=learner.cookies[settings.CSRF_COOKIE_NAME].value,
        )
        change_url = reverse("accounts:change_password")
        home_url = reverse("accounts:student_home")
        logout_received = Event()
        allow_logout = Event()
        change_committed = Event()
        allow_change_reply = Event()
        process_view = RestrictedPasswordSessionMiddleware.process_view
        process_response = SecurityMiddleware.process_response

        def pause_logout(middleware, request, view, args, kwargs):
            result = process_view(middleware, request, view, args, kwargs)
            if request.path == logout_url:
                logout_received.set()
                if not allow_logout.wait(timeout=15):
                    raise TimeoutError("Смена не завершилась.")
            return result

        def delay_change_reply(middleware, request, response):
            response = process_response(middleware, request, response)
            if request.path == change_url:
                change_committed.set()
                if not allow_change_reply.wait(timeout=15):
                    raise TimeoutError("Выход не завершился.")
            return response

        with (
            patch.object(RestrictedPasswordSessionMiddleware, "process_view", pause_logout),
            patch.object(SecurityMiddleware, "process_response", delay_change_reply),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            ending = executor.submit(self.run_request, logout_request)
            try:
                self.assertTrue(logout_received.wait(timeout=10))
                change = executor.submit(self.run_request, self.change_password, learner)
                self.assertTrue(change_committed.wait(timeout=10))
                independent = Client()
                self.assertRedirects(self.student_login(independent, PERMANENT), home_url)
                allow_logout.set()
                logout_reply = ending.result(timeout=10)
                self.assertEqual(logout_reply.status_code, 302)
                self.assertNotIn(cookie_name, logout_reply.cookies)
            finally:
                allow_logout.set()
                allow_change_reply.set()
            reply = change.result(timeout=10)

        rotated_client = Client()
        rotated_key = reply.cookies[cookie_name].value
        self.assertTrue(old_key != rotated_key, "Ожидался ротированный ключ.")
        rotated_client.cookies[cookie_name] = rotated_key
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(PERMANENT))
        self.assertEqual(independent.get(home_url).status_code, 200)
        self.assertEqual(self.client_with_key(old_key).get(home_url).status_code, 302)
        self.assertEqual(rotated_client.get(home_url).status_code, 302)

    def test_logout_waiting_on_old_session_uses_committed_rotation(self):
        learner = Client()
        self.student_login(learner)
        logout_client = Client(enforce_csrf_checks=True)
        logout_client.cookies.update(learner.cookies)
        submit_logout = partial(
            logout_client.post, reverse("accounts:logout"),
            **self.csrf_header(logout_client),
        )
        rotation_started, finish_rotation = Event(), Event()

        def pause_before_link(old_key, new_key):
            rotation_started.set()
            if not finish_rotation.wait(timeout=15):
                raise TimeoutError("Не получен сигнал завершения ротации.")
            remember_password_rotation(old_key, new_key)

        with (
            patch("accounts.views.remember_password_rotation", side_effect=pause_before_link),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            change, change_pid = self.start_tracked_request(executor, self.change_password, learner)
            try:
                self.assertTrue(rotation_started.wait(timeout=10))
                ending, logout_pid = self.start_tracked_request(executor, submit_logout)
                self.assert_waiting_for_lock(ending, logout_pid, change_pid)
            finally:
                finish_rotation.set()
            logout_reply = ending.result(timeout=12)
            self.assertEqual(logout_reply.status_code, 302)
            self.assertNotIn(settings.SESSION_COOKIE_NAME, logout_reply.cookies)
            reply = change.result(timeout=12)

        successor = self.client_with_key(reply.cookies[settings.SESSION_COOKIE_NAME].value)
        self.assertEqual(successor.get(reverse("accounts:student_home")).status_code, 302)

    def test_one_of_two_concurrent_temporary_logins_is_granted(self):
        barrier = Barrier(2)

        def enter():
            barrier.wait(timeout=10)
            return self.student_login(Client()).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(self.run_request, enter)
            second = executor.submit(self.run_request, enter)
            self.assertEqual(sorted([first.result(timeout=15), second.result(timeout=15)]), [200, 302])
        self.student.refresh_from_db()
        self.assertFalse(self.student.has_usable_password())
        self.assertTrue(self.student.has_logged_in)

    def test_reset_wins_over_in_flight_change_from_old_session(self):
        learner = Client()
        self.student_login(learner)
        teacher_client = Client()
        teacher_client.force_login(self.teacher)
        url, data = self.reset_form(teacher_client)
        change_inside_view = Event()
        proceed = Event()

        def continue_after_reset(*args):
            change_inside_view.set()
            if not proceed.wait(timeout=15):
                raise TimeoutError("Сброс не завершился.")
            return set_student_password(*args)

        with (
            patch("accounts.views.set_student_password", side_effect=continue_after_reset),
            patch("accounts.services.generate_temporary_password", return_value=NEW_TEMPORARY),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            change = executor.submit(self.run_request, self.change_password, learner)
            try:
                self.assertTrue(change_inside_view.wait(timeout=10))
                self.assertEqual(teacher_client.post(url, data).status_code, 200)
            finally:
                proceed.set()
            self.assertEqual(change.result(timeout=15).status_code, 403)
        self.student.refresh_from_db()
        self.assertTrue(self.student.must_change)
        self.assertTrue(self.student.check_password(NEW_TEMPORARY))
        self.assertFalse(self.student.check_password(PERMANENT))
        self.assertRedirects(
            self.student_login(Client(), NEW_TEMPORARY), reverse("accounts:change_password"),
        )

    def test_concurrent_reset_replay_only_issues_one_password(self):
        teacher_client = Client()
        teacher_client.force_login(self.teacher)
        url, data = self.reset_form(teacher_client)
        cookie_name = settings.SESSION_COOKIE_NAME
        cookie_value = teacher_client.cookies[cookie_name].value
        barrier = Barrier(2)

        def submit():
            client = Client()
            client.cookies[cookie_name] = cookie_value
            barrier.wait(timeout=10)
            return client.post(url, data)

        with (
            patch("accounts.services.generate_temporary_password", return_value=NEW_TEMPORARY) as generate,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            first = executor.submit(self.run_request, submit)
            second = executor.submit(self.run_request, submit)
            responses = [first.result(timeout=15), second.result(timeout=15)]
            generate.assert_called_once_with()
        self.assertEqual(sorted(response.status_code for response in responses), [200, 302])
        self.assertEqual(sum(NEW_TEMPORARY.encode() in response.content for response in responses), 1)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(NEW_TEMPORARY))

    def test_two_password_changes_serialize_and_only_first_password_works(self):
        learner = Client()
        self.student_login(learner)
        second_client = self.client_with_key(learner.session.session_key)
        first_written, release = Event(), Event()
        save_user = User.save
        student_id = self.student.pk
        rejected_password = "Other-Permanent-847!"

        def pause_first(user, *args, **kwargs):
            save_user(user, *args, **kwargs)
            if user.pk == student_id and "password" in (kwargs.get("update_fields") or ()):
                first_written.set()
                if not release.wait(timeout=15):
                    raise TimeoutError("Не получен сигнал завершения смены.")

        with patch.object(User, "save", pause_first), ThreadPoolExecutor(max_workers=2) as executor:
            first, first_pid = self.start_tracked_request(executor, self.change_password, learner)
            try:
                self.assertTrue(first_written.wait(timeout=10))
                second, second_pid = self.start_tracked_request(
                    executor, self.change_password, second_client, rejected_password,
                )
                self.assert_waiting_for_lock(second, second_pid, first_pid)
            finally:
                release.set()
            self.assertRedirects(
                first.result(timeout=12), reverse("accounts:student_home"), fetch_redirect_response=False,
            )
            self.assertIn(second.result(timeout=12).status_code, {302, 403})

        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(PERMANENT))
        self.assertFalse(self.student.check_password(rejected_password))

    @override_settings(SESSION_SAVE_EVERY_REQUEST=True)
    def test_late_change_reply_cannot_reopen_session_after_reset(self):
        learner = Client()
        self.student_login(learner)
        teacher_client = Client()
        teacher_client.force_login(self.teacher)
        url, data = self.reset_form(teacher_client)
        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.pause_in_middleware("accounts:change_password", after_response=True) as (ready, _):
                reply = executor.submit(self.run_request, self.change_password, learner)
                self.assertTrue(ready.wait(timeout=10))
                with patch("accounts.services.generate_temporary_password", return_value=NEW_TEMPORARY):
                    self.assertEqual(teacher_client.post(url, data).status_code, 200)
            response = reply.result(timeout=12)

        stale = self.client_with_key(response.cookies[settings.SESSION_COOKIE_NAME].value)
        self.assertEqual(stale.get(reverse("accounts:student_home")).status_code, 302)
        self.student.refresh_from_db()
        self.assertTrue(self.student.must_change)
        self.assertTrue(self.student.check_password(NEW_TEMPORARY))
        self.assertFalse(self.student.check_password(PERMANENT))

    def test_password_writes_wait_for_profile_and_deny_after_its_deletion(self):
        teacher_client = Client()
        teacher_client.force_login(self.teacher)
        for operation, status in (("login", 200), ("change", 403), ("reset", 404)):
            with self.subTest(operation=operation):
                learner = Client()
                if operation == "login":
                    request = (self.student_login, learner)
                elif operation == "change":
                    self.student_login(learner)
                    request = (self.change_password, learner)
                else:
                    url, data = self.reset_form(teacher_client)
                    request = (teacher_client.post, url, data)
                self.student.refresh_from_db()
                before = (self.student.password, self.student.must_change, self.student.has_logged_in)
                with ThreadPoolExecutor(max_workers=1) as executor:
                    with transaction.atomic(), connection.cursor() as cursor:
                        Student.objects.select_for_update().get(pk=self.student.pk)
                        cursor.execute("SELECT pg_backend_pid()")
                        holder = cursor.fetchone()[0]
                        pending, worker = self.start_tracked_request(executor, *request)
                        self.assert_waiting_for_lock(pending, worker, holder)
                        Student.objects.filter(pk=self.student.pk).delete()
                    result = pending.result(timeout=12)
                self.assertEqual(result.status_code, status)
                self.assertFalse(any(t.name == "accounts/credentials.html" for t in result.templates))
                if operation == "login":
                    self.assertNotIn(SESSION_KEY, learner.session)
                self.student.refresh_from_db()
                self.assertTrue(before == (self.student.password, self.student.must_change, self.student.has_logged_in))
                Student.objects.create(user=self.student, teacher=self.teacher, initial="К", grade=9)
