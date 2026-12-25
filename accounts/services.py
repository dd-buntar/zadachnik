import secrets
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.views.decorators.debug import sensitive_variables

from . import require_access
from .access import AccessAction, AccessDenied, AccessReason
from .models import Student, User, UserRole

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
def create_student(*, teacher, first_name, initial, grade):
    require_access(teacher, AccessAction.MANAGE_STUDENTS)
    teacher = User.objects.select_for_update().filter(pk=teacher.pk).first()
    require_access(teacher, AccessAction.MANAGE_STUDENTS)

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
