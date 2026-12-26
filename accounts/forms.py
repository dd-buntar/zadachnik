from django import forms
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.views.decorators.debug import sensitive_variables

from .authentication import authenticate_teacher
from .models import User


class TeacherRegistrationForm(forms.Form):
    first_name = forms.CharField(
        label="Имя",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "given-name"}),
    )
    email = forms.EmailField(
        label="Электронная почта",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    password1 = forms.CharField(
        label="Пароль",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Повторите пароль",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean_first_name(self):
        value = self.cleaned_data["first_name"].strip()
        if not value:
            raise ValidationError("Укажите имя.")
        return value

    def clean_email(self):
        email = User.objects.normalize_email(self.cleaned_data["email"])
        if not email:
            raise ValidationError("Укажите электронную почту.")
        if User.objects.filter(email=email).exists():
            raise ValidationError("Учётная запись с такой почтой уже существует.")
        return email

    @sensitive_variables()
    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "Пароли не совпадают.")
        if password1:
            candidate = User(
                first_name=cleaned_data.get("first_name", ""),
                email=cleaned_data.get("email") or None,
            )
            try:
                password_validation.validate_password(password1, user=candidate)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned_data


class TeacherLoginForm(forms.Form):
    email = forms.EmailField(
        label="Электронная почта",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "username"}),
    )
    password = forms.CharField(
        label="Пароль",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def __init__(self, request, *args, **kwargs):
        self.request = request
        self.user = None
        super().__init__(*args, **kwargs)

    def clean_email(self):
        return User.objects.normalize_email(self.cleaned_data["email"])

    @sensitive_variables()
    def clean(self):
        cleaned_data = super().clean()
        email = cleaned_data.get("email")
        password = cleaned_data.get("password")
        if email and password:
            self.user = authenticate_teacher(self.request, email, password)
            if self.user is None:
                raise ValidationError("Неверная почта или пароль.")
        return cleaned_data


class StudentLoginForm(forms.Form):
    username = forms.CharField(
        label="Логин", max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "username"}),
    )
    password = forms.CharField(
        label="Пароль", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class StudentCreateForm(forms.Form):
    first_name = forms.CharField(
        label="Имя",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    initial = forms.CharField(
        label="Первая буква фамилии",
        max_length=1,
        widget=forms.TextInput(attrs={"maxlength": 1, "autocomplete": "off"}),
    )
    grade = forms.TypedChoiceField(
        label="Класс",
        choices=[(9, "9 класс"), (11, "11 класс")],
        coerce=int,
        empty_value=None,
    )

    def clean_first_name(self):
        value = self.cleaned_data["first_name"].strip()
        if not value:
            raise ValidationError("Укажите имя ученика.")
        return value

    def clean_initial(self):
        value = self.cleaned_data["initial"].strip().upper()
        if len(value) != 1 or not value.isalpha():
            raise ValidationError("Укажите одну букву фамилии.")
        return value
