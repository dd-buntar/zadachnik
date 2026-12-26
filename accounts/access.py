from dataclasses import dataclass
from enum import StrEnum

from .models import Student, User, UserRole


class AccessAction(StrEnum):
    MANAGE_STUDENTS = "accounts.students.manage"
    STUDENT_CABINET = "accounts.student.cabinet"
    CHANGE_PASSWORD = "accounts.password.change"
    ADMIN_SITE = "accounts.admin.site"
    MANAGE_PRIVATE_TASKS = "bank.tasks.private.manage"
    MANAGE_SHARED_TASKS = "bank.tasks.shared.manage"


class AccessReason(StrEnum):
    AUTHENTICATION_REQUIRED = "authentication_required"
    SESSION_ENDED = "session_ended"
    ACCOUNT_INACTIVE = "account_inactive"
    UNKNOWN_ACTION = "unknown_action"
    ROLE_DENIED = "role_denied"
    PASSWORD_CHANGE_REQUIRED = "password_change_required"
    PROFILE_REQUIRED = "profile_required"
    OBJECT_NOT_FOUND = "object_not_found"


class AccessDenied(Exception):
    def __init__(self, reason, message=""):
        self.reason = reason
        super().__init__(message or reason)


@dataclass(frozen=True, slots=True)
class AccessContext:
    user: User
    role: str
    action: AccessAction
    student: Student | None = None


_ACTION_ROLES = {
    AccessAction.MANAGE_STUDENTS: frozenset({UserRole.TEACHER}),
    AccessAction.STUDENT_CABINET: frozenset({UserRole.STUDENT}),
    AccessAction.CHANGE_PASSWORD: frozenset({UserRole.STUDENT}),
    AccessAction.ADMIN_SITE: frozenset({UserRole.ADMIN}),
    AccessAction.MANAGE_PRIVATE_TASKS: frozenset({UserRole.TEACHER}),
    AccessAction.MANAGE_SHARED_TASKS: frozenset({UserRole.ADMIN}),
}


def require_access(user, action, student=None):
    """Вернуть подтверждённый контекст доступа либо поднять AccessDenied."""
    return _require_access(user, action, student, lock_profile=False)


def require_locked_access(user, action, student=None):
    """Проверить допуск и заблокировать профиль после блокировки нужных User."""
    return _require_access(user, action, student, lock_profile=True)


def require_access_for_update(user, action, student=None):
    """Заблокировать строку пользователя и проверить актуальный допуск в транзакции."""
    if user is None or not getattr(user, "is_authenticated", False):
        raise AccessDenied(AccessReason.AUTHENTICATION_REQUIRED)
    locked_user = User.objects.select_for_update().filter(pk=user.pk).first()
    if locked_user is None:
        raise AccessDenied(AccessReason.AUTHENTICATION_REQUIRED)
    return _require_access(locked_user, action, student, lock_profile=False)


def _require_access(user, action, student, *, lock_profile):
    if user is None or not getattr(user, "is_authenticated", False):
        raise AccessDenied(AccessReason.AUTHENTICATION_REQUIRED)
    if not getattr(user, "is_active", False):
        raise AccessDenied(AccessReason.ACCOUNT_INACTIVE)

    try:
        action = action if isinstance(action, AccessAction) else AccessAction(action)
    except ValueError:
        raise AccessDenied(AccessReason.UNKNOWN_ACTION) from None

    allowed_roles = _ACTION_ROLES[action]
    role = getattr(user, "role", None)
    if role not in allowed_roles:
        raise AccessDenied(AccessReason.ROLE_DENIED)
    if role in (UserRole.TEACHER, UserRole.STUDENT) and (
        getattr(user, "is_staff", False) or getattr(user, "is_superuser", False)
    ):
        raise AccessDenied(AccessReason.ROLE_DENIED)

    if (
        action in (AccessAction.ADMIN_SITE, AccessAction.MANAGE_SHARED_TASKS)
        and not getattr(user, "is_staff", False)
    ):
        raise AccessDenied(AccessReason.ROLE_DENIED)

    if getattr(user, "must_change", False) and action is not AccessAction.CHANGE_PASSWORD:
        raise AccessDenied(AccessReason.PASSWORD_CHANGE_REQUIRED)

    profiles = Student.objects.select_related("user", "teacher")
    if lock_profile:
        profiles = profiles.select_for_update(of=("self",))
    profile = None
    if role == UserRole.STUDENT:
        profile = profiles.filter(user_id=user.pk).first()
        if profile is None:
            raise AccessDenied(AccessReason.PROFILE_REQUIRED)
        if student is not None and _student_id(student) != profile.pk:
            raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    elif action is AccessAction.MANAGE_STUDENTS and student is not None:
        profile = profiles.filter(pk=_student_id(student), teacher_id=user.pk).first()
        if profile is None:
            raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)

    return AccessContext(user=user, role=role, action=action, student=profile)


def _student_id(student):
    student_id = student.pk if isinstance(student, Student) else student
    if isinstance(student_id, str):
        try:
            student_id = int(student_id)
        except ValueError:
            raise AccessDenied(AccessReason.OBJECT_NOT_FOUND) from None
    if type(student_id) is not int or not 0 < student_id <= 2**63 - 1:
        raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)
    return student_id
