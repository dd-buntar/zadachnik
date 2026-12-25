import json
import secrets
from datetime import timedelta
from enum import StrEnum

from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.debug import sensitive_variables

FORM_TOKEN_LIFETIME = timedelta(days=1)


class FormTokenResult(StrEnum):
    AVAILABLE = "available"
    CONSUMED = "consumed"
    ALREADY_USED = "already_used"
    CONFLICT = "conflict"
    INVALID = "invalid"


@sensitive_variables("binding", "token")
def _record_key(request, purpose, token):
    binding = json.dumps([request.session.session_key, request.user.pk, purpose, token])
    digest = salted_hmac("accounts.form_token", binding, algorithm="sha256").hexdigest()
    # Отдельные записи в таблице сеансов. SessionMiddleware их не сохраняет
    # даже при SESSION_SAVE_EVERY_REQUEST, а clearsessions удаляет по сроку.
    return "form-" + digest[:35]


@sensitive_variables("token")
def issue_form_token(request, purpose):
    """Выдать одноразовый токен, не изменяя сеанс браузера."""
    token = secrets.token_urlsafe(32)
    Session.objects.create(
        session_key=_record_key(request, purpose, token),
        session_data=SessionStore().encode({}),
        expire_date=timezone.now() + FORM_TOKEN_LIFETIME,
    )
    return token


@sensitive_variables("token", "payload", "normalized")
def consume_form_token(request, purpose, token, *, payload):
    """Проверить токен и погасить его для валидных данных в транзакции вызывающего кода."""
    if not token or len(token) != 43 or not request.session.session_key:
        return FormTokenResult.INVALID

    record = Session.objects.select_for_update().filter(
        session_key=_record_key(request, purpose, token),
    ).first()
    if record is None or record.expire_date <= timezone.now():
        return FormTokenResult.INVALID

    fingerprint = None
    if payload is not None:
        normalized = json.dumps(payload, sort_keys=True)
        fingerprint = salted_hmac("accounts.form_payload", normalized, algorithm="sha256").hexdigest()
    previous = record.get_decoded().get("fingerprint")
    if previous is not None:
        if fingerprint == previous:
            return FormTokenResult.ALREADY_USED
        return FormTokenResult.CONFLICT
    if fingerprint is None:
        return FormTokenResult.AVAILABLE

    record.session_data = SessionStore().encode({"fingerprint": fingerprint})
    record.save(update_fields=["session_data"])
    return FormTokenResult.CONSUMED
