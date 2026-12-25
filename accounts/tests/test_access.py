from django.test import TestCase

import accounts
from accounts import require_access
from accounts.access import (
    AccessAction,
    AccessContext,
    AccessDenied,
    AccessReason,
)
from accounts.models import Student, User, UserRole


class AccessInterfaceTests(TestCase):
    def test_require_access_is_public_and_denies_unknown_action(self):
        teacher = User(username="teacher", role=UserRole.TEACHER, is_active=True)
        context = accounts.require_access(teacher, "accounts.students.manage")
        self.assertEqual(context.user, teacher)
        self.assertEqual(context.role, UserRole.TEACHER)
        self.assertEqual(context.action, AccessAction.MANAGE_STUDENTS)
        with self.assertRaises(AccessDenied) as caught:
            accounts.require_access(teacher, "unknown.action")
        self.assertEqual(caught.exception.reason, AccessReason.UNKNOWN_ACTION)

    def test_anonymous_and_inactive_users_are_denied(self):
        with self.assertRaises(AccessDenied) as caught:
            require_access(None, AccessAction.MANAGE_STUDENTS)
        self.assertEqual(caught.exception.reason, AccessReason.AUTHENTICATION_REQUIRED)

        inactive = User(
            username="teacher", role=UserRole.TEACHER, is_active=False,
        )
        with self.assertRaises(AccessDenied) as caught:
            require_access(inactive, AccessAction.MANAGE_STUDENTS)
        self.assertEqual(caught.exception.reason, AccessReason.ACCOUNT_INACTIVE)

    def test_staff_flags_do_not_escalate_teacher_or_student(self):
        for role in (UserRole.TEACHER, UserRole.STUDENT):
            for flag in ("is_staff", "is_superuser"):
                with self.subTest(role=role, flag=flag):
                    user = User(username="spoof", role=role, is_active=True)
                    setattr(user, flag, True)
                    action = (
                        AccessAction.MANAGE_STUDENTS
                        if role == UserRole.TEACHER
                        else AccessAction.STUDENT_CABINET
                    )
                    with self.assertRaises(AccessDenied) as caught:
                        require_access(user, action)
                    self.assertEqual(caught.exception.reason, AccessReason.ROLE_DENIED)

    def test_admin_site_requires_admin_role_staff_active(self):
        admin = User(
            username="admin", role=UserRole.ADMIN, is_active=True, is_staff=True,
        )
        context = require_access(admin, AccessAction.ADMIN_SITE)
        self.assertIsInstance(context, AccessContext)
        self.assertEqual(context.user, admin)

        nonstaff = User(username="admin2", role=UserRole.ADMIN, is_active=True)
        with self.assertRaises(AccessDenied) as caught:
            require_access(nonstaff, AccessAction.ADMIN_SITE)
        self.assertEqual(caught.exception.reason, AccessReason.ROLE_DENIED)

        inactive = User(
            username="admin3", role=UserRole.ADMIN, is_active=False, is_staff=True,
        )
        with self.assertRaises(AccessDenied) as caught:
            require_access(inactive, AccessAction.ADMIN_SITE)
        self.assertEqual(caught.exception.reason, AccessReason.ACCOUNT_INACTIVE)


class AccessOwnershipTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create_user(
            "teacher-a", "teacher-a@example.org", role=UserRole.TEACHER,
        )
        cls.other_teacher = User.objects.create_user(
            "teacher-b", "teacher-b@example.org", role=UserRole.TEACHER,
        )
        cls.student_user = User.objects.create_user("s00000001", role=UserRole.STUDENT)
        cls.student = Student.objects.create(
            user=cls.student_user, teacher=cls.teacher, initial="К", grade=9,
        )
        cls.other_student_user = User.objects.create_user("s00000002", role=UserRole.STUDENT)
        cls.other_student = Student.objects.create(
            user=cls.other_student_user, teacher=cls.other_teacher, initial="М", grade=11,
        )
        cls.admin = User.objects.create_user(
            "admin", "admin@example.org", role=UserRole.ADMIN, is_staff=True,
        )

    def test_teacher_manages_only_own_students(self):
        for value in (
            self.student,
            self.student.pk,
            str(self.student.pk),
        ):
            with self.subTest(value=value):
                context = require_access(self.teacher, AccessAction.MANAGE_STUDENTS, student=value)
                self.assertEqual(context.student, self.student)

        for value in (
            self.other_student, self.other_student.pk, 999999, "not-a-number", -1, 0,
            float(self.student.pk), True, 2**63,
        ):
            with self.subTest(value=value):
                with self.assertRaises(AccessDenied) as caught:
                    require_access(self.teacher, AccessAction.MANAGE_STUDENTS, student=value)
                self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)

    def test_student_cabinet_requires_own_profile(self):
        context = require_access(self.student_user, AccessAction.STUDENT_CABINET)
        self.assertEqual(context.student, self.student)

        for value in (self.student, self.student.pk, str(self.student.pk)):
            with self.subTest(value=value):
                self.assertEqual(
                    require_access(self.student_user, AccessAction.STUDENT_CABINET, student=value).student,
                    self.student,
                )
        with self.assertRaises(AccessDenied) as caught:
            require_access(
                self.student_user, AccessAction.STUDENT_CABINET, student=self.other_student,
            )
        self.assertEqual(caught.exception.reason, AccessReason.OBJECT_NOT_FOUND)

    def test_student_without_profile_is_denied(self):
        orphan_user = User.objects.create_user("s99999999", role=UserRole.STUDENT)
        for action in (AccessAction.STUDENT_CABINET, AccessAction.CHANGE_PASSWORD):
            with self.subTest(action=action):
                with self.assertRaises(AccessDenied) as caught:
                    require_access(orphan_user, action)
                self.assertEqual(caught.exception.reason, AccessReason.PROFILE_REQUIRED)

    def test_roles_are_strictly_separated(self):
        cases = [
            (self.teacher, AccessAction.STUDENT_CABINET),
            (self.student_user, AccessAction.MANAGE_STUDENTS),
            (self.admin, AccessAction.MANAGE_STUDENTS),
            (self.admin, AccessAction.STUDENT_CABINET),
            (self.teacher, AccessAction.ADMIN_SITE),
            (self.student_user, AccessAction.ADMIN_SITE),
        ]
        for user, action in cases:
            with self.subTest(user=user.username, action=action):
                with self.assertRaises(AccessDenied) as caught:
                    require_access(user, action)
                self.assertEqual(caught.exception.reason, AccessReason.ROLE_DENIED)

    def test_pending_password_change_blocks_cabinet_but_not_change_action(self):
        self.student_user.must_change = True
        self.student_user.save(update_fields=["must_change"])
        with self.assertRaises(AccessDenied) as caught:
            require_access(self.student_user, AccessAction.STUDENT_CABINET)
        self.assertEqual(caught.exception.reason, AccessReason.PASSWORD_CHANGE_REQUIRED)

        context = require_access(self.student_user, AccessAction.CHANGE_PASSWORD)
        self.assertEqual(context.student, self.student)

    def test_teacher_pending_password_change_is_also_limited(self):
        teacher = User.objects.create_user(
            "teacher-c", "teacher-c@example.org", role=UserRole.TEACHER, must_change=True,
        )
        with self.assertRaises(AccessDenied) as caught:
            require_access(teacher, AccessAction.MANAGE_STUDENTS)
        self.assertEqual(caught.exception.reason, AccessReason.PASSWORD_CHANGE_REQUIRED)

    def test_access_context_is_immutable(self):
        context = require_access(self.teacher, AccessAction.MANAGE_STUDENTS)
        with self.assertRaises(Exception):
            context.role = UserRole.ADMIN
