from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager as DjangoUserManager
from django.core.exceptions import ValidationError
from django.db import IntegrityError, NotSupportedError, models, router, transaction
from django.db.models.functions import Lower


class UserRole(models.TextChoices):
    TEACHER = "teacher", "Учитель"
    STUDENT = "student", "Ученик"
    ADMIN = "admin", "Администратор"


class UserQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if "role" in kwargs:
            raise NotSupportedError("Меняйте роль через User.save().")
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        fields = tuple(fields)
        if "role" in fields:
            raise NotSupportedError("Меняйте роль через User.save().")
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(
        self, objs, batch_size=None, ignore_conflicts=False, update_conflicts=False,
        update_fields=None, unique_fields=None,
    ):
        if update_conflicts and update_fields is not None:
            update_fields = tuple(update_fields)
            if "role" in update_fields:
                raise NotSupportedError("Меняйте роль через User.save().")
        return super().bulk_create(
            objs, batch_size=batch_size, ignore_conflicts=ignore_conflicts,
            update_conflicts=update_conflicts, update_fields=update_fields, unique_fields=unique_fields,
        )


class UserManager(DjangoUserManager.from_queryset(UserQuerySet)):
    @classmethod
    def normalize_email(cls, email):
        return (email or "").strip().lower() or None

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        self._set_admin_role(extra_fields)
        return super().create_superuser(username, email, password, **extra_fields)

    async def acreate_superuser(self, username, email=None, password=None, **extra_fields):
        self._set_admin_role(extra_fields)
        return await super().acreate_superuser(username, email, password, **extra_fields)

    @staticmethod
    def _set_admin_role(extra_fields):
        extra_fields.setdefault("role", UserRole.ADMIN)
        if extra_fields["role"] != UserRole.ADMIN:
            raise ValueError("Суперпользователь должен иметь роль admin.")


class User(AbstractUser):
    Role = UserRole

    email = models.EmailField("адрес электронной почты", null=True, blank=True, unique=True)
    role = models.CharField("роль", max_length=7, choices=Role.choices)
    must_change = models.BooleanField("требуется смена пароля", default=False)
    has_logged_in = models.BooleanField("вход уже был", default=False)

    objects = UserManager()

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(email__isnull=True)
                    | (
                        models.Q(email=Lower("email"))
                        & ~models.Q(email="")
                        & ~models.Q(email__regex=r"^\s|\s$")
                    )
                ),
                name="accounts_user_email_normalized",
            ),
            models.CheckConstraint(
                condition=~models.Q(role=UserRole.TEACHER) | models.Q(email__isnull=False),
                name="accounts_user_teacher_email",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(role=UserRole.ADMIN, is_staff=True)
                    | models.Q(
                        role__in=[UserRole.TEACHER, UserRole.STUDENT],
                        is_staff=False,
                        is_superuser=False,
                    )
                ),
                name="accounts_user_role_permissions",
            ),
        ]

    def save(self, *, force_insert=False, force_update=False, using=None, update_fields=None):
        using = using or router.db_for_write(type(self), instance=self)
        if update_fields is not None:
            update_fields = frozenset(update_fields)
        if update_fields is None or "email" in update_fields:
            self.email = type(self).objects.normalize_email(self.email)
        if self.pk is None or (update_fields is not None and "role" not in update_fields):
            return super().save(
                force_insert=force_insert, force_update=force_update, using=using,
                update_fields=update_fields,
            )

        try:
            with transaction.atomic(using=using):
                previous_role = (
                    User.objects.using(using).select_for_update()
                    .filter(pk=self.pk).values_list("role", flat=True).first()
                )
                if previous_role is not None and previous_role != self.role:
                    profiles = Student.objects.using(using)
                    if profiles.filter(models.Q(user_id=self.pk) | models.Q(teacher_id=self.pk)).exists():
                        raise ValidationError({"role": "Нельзя менять роль пользователя, связанного с учеником."})
                if previous_role is None and not force_update and update_fields is None and not force_insert:
                    # Отсутствующую строку нельзя заблокировать: не перезаписываем
                    # пользователя, которого параллельно создали с тем же PK.
                    force_insert = True
                return super().save(
                    force_insert=force_insert, force_update=force_update, using=using,
                    update_fields=update_fields,
                )
        except IntegrityError as exc:
            if _constraint_name(exc) == "bank_task_owner_role_guard":
                raise ValidationError(
                    {"role": "Нельзя менять роль пользователя, имеющего учебные материалы."}
                ) from None
            raise


def _constraint_name(exc):
    cause = exc.__cause__
    diagnostics = getattr(cause, "diag", None)
    return getattr(diagnostics, "constraint_name", None)


class StudentQuerySet(models.QuerySet):
    association_fields = {"pk", "user", "user_id", "teacher", "teacher_id"}

    def update(self, **kwargs):
        if self.association_fields.intersection(kwargs):
            raise NotSupportedError("Связи профиля проверяются при Student.save().")
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        fields = tuple(fields)
        if self.association_fields.intersection(fields):
            raise NotSupportedError("Связи профиля проверяются при Student.save().")
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, *args, **kwargs):
        raise NotSupportedError("Создавайте профили через Student.objects.create().")


class Student(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, primary_key=True, related_name="student_profile",
    )
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="students",
    )
    initial = models.CharField("первая буква фамилии", max_length=1)
    grade = models.IntegerField("класс")

    objects = StudentQuerySet.as_manager()

    @property
    def direction(self):
        return {9: "ОГЭ", 11: "ЕГЭ"}.get(self.grade, "")

    class Meta:
        # Django использует базовый менеджер, в частности, в students.add(bulk=True).
        base_manager_name = "objects"
        constraints = [
            models.CheckConstraint(condition=models.Q(grade__in=[9, 11]), name="accounts_student_grade"),
            models.CheckConstraint(
                condition=models.Q(initial__regex="^[[:alpha:]]$"),
                name="accounts_student_initial_letter",
            ),
            models.CheckConstraint(
                condition=~models.Q(user=models.F("teacher")),
                name="accounts_student_distinct_teacher",
            ),
        ]

    def save(self, *, force_insert=False, force_update=False, using=None, update_fields=None):
        if update_fields is not None and not update_fields:
            return
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            # Смена роли и запись профиля блокируют одни и те же учётные записи.
            roles = dict(
                User.objects.using(using).select_for_update()
                .filter(pk__in=[self.user_id, self.teacher_id]).order_by("pk")
                .values_list("pk", "role")
            )
            if roles.get(self.user_id) != User.Role.STUDENT:
                raise ValidationError({"user": "Профиль можно создать только для ученика."})
            if roles.get(self.teacher_id) != User.Role.TEACHER:
                raise ValidationError({"teacher": "Профиль должен быть связан с учителем."})
            existing_teacher = (
                Student.objects.using(using).filter(pk=self.user_id)
                .values_list("teacher_id", flat=True).first()
            )
            if existing_teacher is not None and existing_teacher != self.teacher_id:
                raise ValidationError({"teacher": "Перенос ученика к другому учителю не предусмотрен."})
            return super().save(
                force_insert=force_insert, force_update=force_update, using=using,
                update_fields=update_fields,
            )
