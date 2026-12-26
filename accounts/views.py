from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.views import redirect_to_login
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_POST, require_http_methods, require_safe

from .access import AccessAction, AccessDenied, AccessReason, require_access
from .authentication import PASSWORD_CHANGE_SESSION_KEY, start_student_session
from .forms import StudentCreateForm, StudentLoginForm, TeacherLoginForm, TeacherRegistrationForm
from .idempotency import FormTokenResult, consume_form_token, issue_form_token
from .models import UserRole
from .services import (
    EmailAlreadyRegistered,
    create_student,
    list_teacher_students,
    register_teacher,
    require_password_change_session,
    reset_student_password,
    set_student_password,
)
from .sessions import (
    finish_rotated_session,
    keep_session_cookie_unchanged,
    lock_incoming_session,
    logout_browser_session,
    remember_password_rotation,
)


@require_safe
def home(request):
    if request.user.is_authenticated:
        if request.user.role == UserRole.TEACHER:
            return redirect("accounts:student_list")
        if request.user.role == UserRole.STUDENT:
            return redirect("accounts:student_home")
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
@sensitive_variables()
def login_view(request):
    next_url = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if not next_url.startswith(("/", "http://", "https://")) or not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        next_url = ""
    data = request.POST if request.method == "POST" else None
    student_mode = (request.POST.get("mode") or request.GET.get("mode")) == "student"
    if student_mode:
        form = StudentLoginForm(data)
        if form.is_valid():
            user = start_student_session(request, **form.cleaned_data)
            if user is not None:
                if user.must_change:
                    return redirect("accounts:change_password")
                return redirect("accounts:student_home")
            form.add_error(None, "Неверный логин или пароль.")
    else:
        form = TeacherLoginForm(request, data=data)
        if form.is_valid():
            user = form.user
            user.has_logged_in = True
            user.save(update_fields=["has_logged_in"])
            login(request, user)
            if next_url:
                return HttpResponseRedirect(next_url)
            return redirect("accounts:student_list")
    return render(request, "accounts/login.html", {
        "form": form, "next": next_url, "student_mode": student_mode,
    })


@require_POST
def logout_view(request):
    return logout_browser_session(request, redirect("accounts:login"))


def _access_denied_response(request, exc):
    if exc.reason is AccessReason.SESSION_ENDED:
        return keep_session_cookie_unchanged(redirect_to_login(request.get_full_path(), settings.LOGIN_URL))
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
            session_record = lock_incoming_session(request)
            result = consume_form_token(request, "student_create", token, payload=payload)
            if result is FormTokenResult.CONSUMED:
                credentials = create_student(teacher=access.user, session_record=session_record, **payload)
                if session_record.expire_date <= timezone.now():
                    raise AccessDenied(AccessReason.SESSION_ENDED)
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


@require_safe
def student_home_view(request):
    access, denied = _require_http_access(request, AccessAction.STUDENT_CABINET)
    if denied:
        return denied
    return render(request, "accounts/student_home.html", {"student": access.student})


@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_post_parameters()
@sensitive_variables()
def change_password_view(request):
    try:
        if request.method == "POST":
            with transaction.atomic():
                record = lock_incoming_session(request)
                form, user = set_student_password(request.user, record.get_decoded(), request.POST)
                if user is not None:
                    session = SessionStore(session_key=record.pk)
                    grant = session.get(PASSWORD_CHANGE_SESSION_KEY)
                    now = timezone.now()
                    if not grant or record.expire_date <= now or now.timestamp() >= grant["deadline"]:
                        raise AccessDenied(AccessReason.SESSION_ENDED)
                    session.pop(PASSWORD_CHANGE_SESSION_KEY)
                    session.set_expiry(None)
                    request.session = session
                    update_session_auth_hash(request, user)
                    remember_password_rotation(record.pk, request.session.session_key)
                    return finish_rotated_session(request, redirect("accounts:student_home"))
        else:
            require_password_change_session(request.user, request.session)
            form = SetPasswordForm(request.user)
    except AccessDenied as exc:
        return _access_denied_response(request, exc)
    return _private_response(render(request, "accounts/password_change.html", {"form": form}))


@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
@sensitive_variables()
def reset_password_view(request, student_id):
    access, denied = _require_http_access(request, AccessAction.MANAGE_STUDENTS, student_id)
    if denied:
        return denied
    purpose = f"student_password_reset:{student_id}"
    if request.method == "POST":
        try:
            with transaction.atomic():
                session_record = lock_incoming_session(request)
                result = consume_form_token(request, purpose, request.POST.get("form_token", ""), payload={})
                if result is FormTokenResult.CONSUMED:
                    credentials = reset_student_password(access.user, student_id, session_record)
                    return _private_response(render(request, "accounts/credentials.html", {
                        "credentials": credentials, "password_reset": True,
                    }))
        except AccessDenied as exc:
            return _access_denied_response(request, exc)
        if result is FormTokenResult.ALREADY_USED:
            messages.info(request, "Эта форма сброса уже была обработана.")
            return redirect("accounts:student_list")
        messages.error(request, "Форма устарела. Подтвердите сброс ещё раз.")

    return _private_response(render(request, "accounts/password_reset_confirm.html", {
        "student": access.student, "form_token": issue_form_token(request, purpose),
    }))
