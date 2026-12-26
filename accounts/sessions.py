from datetime import timedelta

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, logout
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from .access import AccessDenied, AccessReason

PASSWORD_ROTATION_PREFIX = "rotate-"
PASSWORD_ROTATION_LIFETIME = timedelta(minutes=15)


@sensitive_variables()
def lock_session(key):
    """Блокирует конкретный сеанс в транзакции вызывающего кода."""
    if key and not key.startswith(PASSWORD_ROTATION_PREFIX):
        return Session.objects.select_for_update().filter(pk=key).first()
    return None


@sensitive_variables()
def _password_rotation_id(old_key):
    digest = salted_hmac("accounts.password_rotation", old_key, algorithm="sha256").hexdigest()
    return PASSWORD_ROTATION_PREFIX + digest[:40 - len(PASSWORD_ROTATION_PREFIX)]


@sensitive_variables()
def remember_password_rotation(old_key, new_key):
    """Записывает связь только для выхода, в транзакции обязательной смены пароля."""
    Session.objects.create(
        session_key=_password_rotation_id(old_key),
        session_data=SessionStore().encode({"successor": new_key}),
        expire_date=timezone.now() + PASSWORD_ROTATION_LIFETIME,
    )


@sensitive_variables()
@transaction.atomic
def logout_browser_session(request, response):
    """Отзывает исходный сеанс или его прямого преемника после смены пароля."""
    key = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
    if key and not key.startswith(PASSWORD_ROTATION_PREFIX) and lock_session(key) is None:
        # Отдельный запрос видит связь, если блокировка исходного сеанса
        # ожидала транзакцию ротации, которая удалила старую строку.
        rotation = Session.objects.select_for_update().filter(pk=_password_rotation_id(key)).first()
        if rotation is not None and rotation.expire_date > timezone.now():
            successor = rotation.get_decoded().get("successor")
            if successor:
                Session.objects.filter(pk=successor).delete()
            rotation.delete()
        # Пока выход ждал ротацию, браузер мог получить cookie повторного входа.
        keep_session_cookie_unchanged(response)
    logout(request)
    return response


@sensitive_variables()
def lock_incoming_session(request):
    record = lock_session(request.COOKIES.get(settings.SESSION_COOKIE_NAME))
    if record is None or record.expire_date <= timezone.now():
        raise AccessDenied(AccessReason.SESSION_ENDED)
    return record


@sensitive_variables()
def require_session_owner(user, session):
    if (
        session.get(SESSION_KEY) != str(user.pk)
        or session.get(BACKEND_SESSION_KEY) not in settings.AUTHENTICATION_BACKENDS
        or not constant_time_compare(session.get(HASH_SESSION_KEY, ""), user.get_session_auth_hash())
    ):
        raise AccessDenied(AccessReason.ROLE_DENIED)


class AccountsSessionMiddleware(SessionMiddleware):
    def process_request(self, request):
        super().process_request(request)
        key = request.session.session_key
        if key and key.startswith(PASSWORD_ROTATION_PREFIX):
            request.session = self.SessionStore()

    def process_response(self, request, response):
        if getattr(response, "accounts_session_finalized", False):
            return response
        return super().process_response(request, response)


def keep_session_cookie_unchanged(response):
    # Запоздалый отказ не должен пересохранить удалённый сеанс или стереть новую cookie.
    response.accounts_session_finalized = True
    patch_vary_headers(response, ("Cookie",))
    return response


@sensitive_variables()
def finish_rotated_session(request, response):
    """Сохранить сеанс и выставить cookie в той же транзакции, что и смена пароля."""
    SessionMiddleware(lambda _: response).process_response(request, response)
    response.accounts_session_finalized = True
    return response
