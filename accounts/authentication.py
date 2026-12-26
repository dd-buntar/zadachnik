from datetime import timedelta

from asgiref.sync import sync_to_async
from django.contrib.auth import authenticate, login
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from .access import AccessAction, AccessDenied, require_locked_access
from .models import User, UserRole
from .sessions import lock_session

PASSWORD_CHANGE_SESSION_KEY = "accounts.password_change"
PASSWORD_CHANGE_LIFETIME = timedelta(minutes=15)
BACKEND_PATH = "accounts.authentication.AccountsBackend"


class AccountsBackend(ModelBackend):
    @sensitive_variables()
    @transaction.atomic
    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(User.USERNAME_FIELD)
        if username is None or password is None:
            return None
        user = User.objects.select_for_update().filter(username=username).first()
        if user is None:
            make_password(password)
            return None
        if user.role == UserRole.STUDENT:
            try:
                require_locked_access(user, AccessAction.STUDENT_CABINET)
            except AccessDenied:
                make_password(password)
                return None
        if self.user_can_authenticate(user) and user.check_password(password):
            return user
        return None

    @sensitive_variables()
    async def aauthenticate(self, request, username=None, password=None, **kwargs):
        return await sync_to_async(self.authenticate)(request, username, password, **kwargs)


@sensitive_variables()
@transaction.atomic
def start_student_session(request, username, password):
    # login() может завершить текущий сеанс; берём его строку раньше User.
    lock_session(request.session.session_key)
    user = User.objects.select_for_update().filter(username=username, role=UserRole.STUDENT).first()
    if user is None:
        make_password(password)
        return None
    if not check_password(password, user.password):
        return None
    action = AccessAction.CHANGE_PASSWORD if user.must_change else AccessAction.STUDENT_CABINET
    try:
        require_locked_access(user, action)
    except AccessDenied:
        return None

    if user.must_change:
        temporary_hash = user.password
        deadline = timezone.now() + PASSWORD_CHANGE_LIFETIME
        user.set_unusable_password()
        user.has_logged_in = True
        user.save(update_fields=["password", "has_logged_in"])
        login(request, user, backend=BACKEND_PATH)
        request.session[PASSWORD_CHANGE_SESSION_KEY] = {
            "deadline": deadline.timestamp(),
            "temporary_hash": temporary_hash,
        }
        request.session.set_expiry(deadline)
    else:
        if request.user == user:
            # Новая проверка пароля создаёт сеанс, независимый от прежней связи выхода.
            request.session.cycle_key()
        login(request, user, backend=BACKEND_PATH)
    return user


@sensitive_variables()
def authenticate_teacher(request, email, password):
    """Проверить учителя по нормализованной почте и паролю."""
    email = User.objects.normalize_email(email)
    if not email or password is None:
        return None

    teacher = (
        User.objects.filter(role=UserRole.TEACHER, email=email)
        .only("pk", "username", "role", "is_active")
        .first()
    )
    if teacher is None:
        # Сохраняем сопоставимую стоимость проверки для неизвестной почты.
        make_password(password)
        return None

    user = authenticate(request, username=teacher.username, password=password)
    if user is None or user.pk != teacher.pk or user.role != UserRole.TEACHER:
        return None
    return user
