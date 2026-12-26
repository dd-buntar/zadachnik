import secrets
from dataclasses import dataclass, field

from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.hashers import check_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from . import require_access
from .access import AccessAction, AccessDenied, AccessReason, require_locked_access
from .authentication import PASSWORD_CHANGE_SESSION_KEY
from .models import Student, User, UserRole
from .sessions import require_session_owner

STUDENT_LOGIN_DIGITS = 8
TEMPORARY_PASSWORD_LENGTH = 12
_PASSWORD_UPPER = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_PASSWORD_LOWER = "abcdefghijkmnopqrstuvwxyz"
_PASSWORD_DIGITS = "23456789"
_PASSWORD_ALPHABET = _PASSWORD_UPPER + _PASSWORD_LOWER + _PASSWORD_DIGITS


class EmailAlreadyRegistered(Exception):
    pass


@dataclass(frozen=True, slots=True)
class StudentCredentials:
    student: Student
    login: str
    temporary_password: str = field(repr=False)


@sensitive_variables()
def register_teacher(*, first_name, email, password):
    first_name = (first_name or "").strip()
    email = User.objects.normalize_email(email)
    if not first_name or not email:
        raise ValueError("Для регистрации учителя нужны имя и почта.")
    if User.objects.filter(email=email).exists():
        raise EmailAlreadyRegistered

    for _ in range(10):
        username = generate_teacher_username()
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                    first_name=first_name,
                    role=UserRole.TEACHER,
                )
            return user
        except IntegrityError:
            if User.objects.filter(email=email).exists():
                raise EmailAlreadyRegistered from None
            if User.objects.filter(username=username).exists():
                continue
            raise
    raise RuntimeError("Не удалось подобрать уникальный внутренний логин учителя.")


def generate_teacher_username():
    return "t" + secrets.token_hex(12)


def generate_student_login():
    digits = "".join(secrets.choice("0123456789") for _ in range(STUDENT_LOGIN_DIGITS))
    return "s" + digits


@sensitive_variables("chars")
def generate_temporary_password():
    random = secrets.SystemRandom()
    chars = [
        secrets.choice(_PASSWORD_UPPER),
        secrets.choice(_PASSWORD_LOWER),
        secrets.choice(_PASSWORD_DIGITS),
    ]
    chars.extend(secrets.choice(_PASSWORD_ALPHABET) for _ in range(TEMPORARY_PASSWORD_LENGTH - len(chars)))
    random.shuffle(chars)
    return "".join(chars)


def _normalize_student_input(first_name, initial, grade):
    first_name = (first_name or "").strip()
    initial = (initial or "").strip().upper()
    if not first_name:
        raise ValueError("Укажите имя ученика.")
    if len(initial) != 1 or not initial.isalpha():
        raise ValueError("Укажите одну букву фамилии.")
    if grade not in (9, 11):
        raise ValueError("Класс должен быть 9 или 11.")
    return first_name, initial, grade


@sensitive_variables()
@transaction.atomic
def create_student(*, teacher, first_name, initial, grade, session_record=None):
    require_access(teacher, AccessAction.MANAGE_STUDENTS)
    teacher = User.objects.select_for_update().filter(pk=teacher.pk).first()
    require_access(teacher, AccessAction.MANAGE_STUDENTS)
    if session_record is not None:
        require_session_owner(teacher, session_record.get_decoded())

    first_name, initial, grade = _normalize_student_input(first_name, initial, grade)
    temporary_password = generate_temporary_password()

    for _ in range(20):
        login = generate_student_login()
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=login,
                    password=temporary_password,
                    first_name=first_name,
                    role=UserRole.STUDENT,
                    must_change=True,
                    has_logged_in=False,
                )
                student = Student.objects.create(
                    user=user,
                    teacher=teacher,
                    initial=initial,
                    grade=grade,
                )
            return StudentCredentials(student=student, login=login, temporary_password=temporary_password)
        except IntegrityError:
            if User.objects.filter(username=login).exists():
                continue
            raise
        except ValidationError as exc:
            if {"user", "teacher"}.intersection(getattr(exc, "error_dict", {})):
                raise AccessDenied(AccessReason.ROLE_DENIED) from None
            raise
    raise RuntimeError("Не удалось подобрать уникальный логин ученика.")


def list_teacher_students(teacher):
    require_access(teacher, AccessAction.MANAGE_STUDENTS)
    return (
        Student.objects.filter(teacher_id=teacher.pk)
        .select_related("user")
        .order_by("user__first_name", "user__username", "pk")
    )


@sensitive_variables()
def require_password_change_session(user, session, *, lock_profile=False):
    check_access = require_locked_access if lock_profile else require_access
    check_access(user, AccessAction.CHANGE_PASSWORD)
    require_session_owner(user, session)
    grant = session.get(PASSWORD_CHANGE_SESSION_KEY)
    if (
        not user.must_change or user.has_usable_password() or not grant
        or timezone.now().timestamp() >= grant["deadline"]
    ):
        raise AccessDenied(AccessReason.ROLE_DENIED)
    return grant


@sensitive_variables()
@transaction.atomic
def set_student_password(user, session, data):
    current = User.objects.select_for_update().filter(pk=user.pk).first()
    grant = require_password_change_session(current, session, lock_profile=True)
    form = SetPasswordForm(current, data)
    if not form.is_valid():
        return form, None
    if check_password(form.cleaned_data["new_password1"], grant["temporary_hash"]):
        form.add_error("new_password1", "Постоянный пароль должен отличаться от временного.")
        return form, None

    form.save(commit=False)
    if timezone.now().timestamp() >= grant["deadline"]:
        raise AccessDenied(AccessReason.ROLE_DENIED)
    current.must_change = False
    current.save(update_fields=["password", "must_change"])
    return form, current


@sensitive_variables()
@transaction.atomic
def reset_student_password(teacher, student_id, session_record):
    require_access(teacher, AccessAction.MANAGE_STUDENTS)
    locked_users = User.objects.select_for_update().filter(pk__in=(teacher.pk, student_id)).order_by("pk")
    users = {user.pk: user for user in locked_users}
    current_teacher = users.get(teacher.pk)
    student = require_locked_access(current_teacher, AccessAction.MANAGE_STUDENTS, student_id).student
    require_session_owner(current_teacher, session_record.get_decoded())
    user = users.get(student.pk)
    if user is None or user.role != UserRole.STUDENT:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)

    for _ in range(10):
        temporary_password = generate_temporary_password()
        if not check_password(temporary_password, user.password):
            user.set_password(temporary_password)
            if session_record.expire_date <= timezone.now():
                raise AccessDenied(AccessReason.SESSION_ENDED)
            user.must_change = True
            user.save(update_fields=["password", "must_change"])
            return StudentCredentials(student, user.username, temporary_password)
    raise RuntimeError("Не удалось сгенерировать новый временный пароль.")
