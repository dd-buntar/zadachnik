from django.contrib.auth import authenticate
from django.contrib.auth.hashers import make_password
from django.views.decorators.debug import sensitive_variables

from .models import User, UserRole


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
