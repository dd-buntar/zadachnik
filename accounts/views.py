from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_POST, require_http_methods, require_safe

from .access import AccessAction, AccessDenied, AccessReason, require_access
from .forms import StudentCreateForm, TeacherLoginForm, TeacherRegistrationForm
from .idempotency import FormTokenResult, consume_form_token, issue_form_token
from .models import UserRole
from .services import (
    EmailAlreadyRegistered,
    create_student,
    list_teacher_students,
    register_teacher,
)


@require_safe
def home(request):
    if request.user.is_authenticated:
        if request.user.role == UserRole.TEACHER:
            return redirect("accounts:student_list")
        if request.user.role == UserRole.ADMIN and request.user.is_staff:
            return redirect("admin:index")
    return redirect("accounts:login")


@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_post_parameters("password1", "password2")
@sensitive_variables("form")
def register_view(request):
    if request.method == "POST":
        form = TeacherRegistrationForm(request.POST)
        if form.is_valid():
            try:
                register_teacher(
                    first_name=form.cleaned_data["first_name"],
                    email=form.cleaned_data["email"],
                    password=form.cleaned_data["password1"],
                )
            except EmailAlreadyRegistered:
                form.add_error("email", "Учётная запись с такой почтой уже существует.")
            else:
                messages.success(request, "Регистрация завершена. Войдите в систему.")
                return redirect("accounts:login")
    else:
        form = TeacherRegistrationForm()
    return render(request, "accounts/register.html", {"form": form})


@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_post_parameters("password")
@sensitive_variables("form")
def login_view(request):
    next_url = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if not next_url.startswith(("/", "http://", "https://")) or not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        next_url = ""
    if request.method == "POST":
        form = TeacherLoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.user
            user.has_logged_in = True
            user.save(update_fields=["has_logged_in"])
            login(request, user)
            if next_url:
                return HttpResponseRedirect(next_url)
            return redirect("accounts:student_list")
    else:
        form = TeacherLoginForm(request)
    return render(request, "accounts/login.html", {"form": form, "next": next_url})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("accounts:login")


def _access_denied_response(request, exc):
    if exc.reason is AccessReason.AUTHENTICATION_REQUIRED:
        return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
    if exc.reason is AccessReason.OBJECT_NOT_FOUND:
        raise Http404("Объект не найден.")
    if exc.reason is AccessReason.PASSWORD_CHANGE_REQUIRED:
        raise PermissionDenied("Доступ открывается после смены временного пароля.")
    raise PermissionDenied("Доступ запрещён.")


def _require_http_access(request, action, student=None):
    try:
        return require_access(request.user, action, student=student), None
    except AccessDenied as exc:
        return None, _access_denied_response(request, exc)


def _private_response(response):
    response["Cache-Control"] = "no-store, private"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


@require_safe
def student_list_view(request):
    access, denied = _require_http_access(request, AccessAction.MANAGE_STUDENTS)
    if denied:
        return denied
    students = list_teacher_students(access.user)
    return render(request, "accounts/student_list.html", {"students": students})


@sensitive_variables("form", "token")
def _render_student_create(request, form, token, *, status=200):
    return render(
        request,
        "accounts/student_create.html",
        {"form": form, "form_token": token},
        status=status,
    )


@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
@sensitive_variables()  # Готовый HTML с паролем попадает и в локальные переменные Django.
def student_create_view(request):
    access, denied = _require_http_access(request, AccessAction.MANAGE_STUDENTS)
    if denied:
        return denied

    if request.method == "GET":
        token = issue_form_token(request, "student_create")
        return _render_student_create(request, StudentCreateForm(), token)

    form = StudentCreateForm(request.POST)
    token = request.POST.get("form_token", "")
    payload = form.cleaned_data if form.is_valid() else None

    try:
        with transaction.atomic():
            result = consume_form_token(request, "student_create", token, payload=payload)
            if result is FormTokenResult.CONSUMED:
                credentials = create_student(teacher=access.user, **payload)
                return _private_response(
                    render(request, "accounts/credentials.html", {"credentials": credentials}),
                )
    except AccessDenied as exc:
        return _access_denied_response(request, exc)

    if result is FormTokenResult.ALREADY_USED:
        messages.info(request, "Форма уже была обработана. Ученик не создан повторно.")
        return redirect("accounts:student_list")

    if result is FormTokenResult.AVAILABLE:
        return _render_student_create(request, form, token)

    new_token = issue_form_token(request, "student_create")
    if result is FormTokenResult.CONFLICT:
        form.add_error(
            None,
            "Эта форма уже была отправлена с другими данными. "
            "Проверьте список учеников и отправьте новую форму, если хотите создать ещё одного.",
        )
        return _render_student_create(request, form, new_token, status=409)

    form.add_error(None, "Форма недействительна или устарела. Проверьте данные и отправьте её снова.")
    return _render_student_create(request, form, new_token)
