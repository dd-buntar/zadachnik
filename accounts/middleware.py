from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from .models import UserRole


class SensitivePasswordPostMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            request.sensitive_post_parameters = (
                "password", "password1", "password2", "new_password1", "new_password2",
            )
        return self.get_response(request)


class RestrictedPasswordSessionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if not (user.is_authenticated and user.role == UserRole.STUDENT and user.must_change):
            return None
        if request.resolver_match.view_name in {"accounts:change_password", "accounts:logout"}:
            return None
        if request.method in {"GET", "HEAD"}:
            return redirect("accounts:change_password")
        raise PermissionDenied("Сначала установите постоянный пароль.")
