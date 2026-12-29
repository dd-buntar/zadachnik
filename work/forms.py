from django import forms
from django.utils import timezone

from .services import MOSCOW


class IssueForm(forms.Form):
    student_ids = forms.TypedMultipleChoiceField(
        label="Ученики",
        coerce=int,
        error_messages={
            "required": "Выберите хотя бы одного ученика.",
            "invalid_choice": "Один или несколько выбранных учеников недоступны.",
        },
    )
    attempt_limit = forms.TypedChoiceField(
        label="Число попыток",
        choices=[("1", "1"), ("2", "2"), ("3", "3"), ("unlimited", "Без ограничений")],
        coerce=lambda value: None if value == "unlimited" else int(value),
        initial="unlimited",
    )
    pages_required = forms.TypedChoiceField(
        label="Фото решений для всей работы",
        choices=[("optional", "По желанию"), ("required", "Обязательны")],
        coerce=lambda value: value == "required",
        initial="optional",
    )
    # Only parse the date here. Checking whether it is past is part of a new issue,
    # after the service has had a chance to recognize a successful replay.
    due_on = forms.DateField(
        label="Дата окончания",
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        help_text="Оставьте поле пустым для варианта «Без срока». Дата включает весь день по Москве.",
    )
    request_id = forms.UUIDField(
        widget=forms.HiddenInput,
        error_messages={
            "required": "Идентификатор запроса отсутствует. Откройте новую форму.",
            "invalid": "Идентификатор запроса недействителен. Откройте новую форму.",
        },
    )
    expected_version = forms.CharField(
        widget=forms.HiddenInput,
        strip=False,
        error_messages={"required": "Версия работы отсутствует. Проверьте предпросмотр перед выдачей."},
    )

    def __init__(self, *args, students, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student_ids"].choices = list(students.items())
        self.fields["due_on"].widget.attrs["min"] = timezone.now().astimezone(MOSCOW).date().isoformat()


class DeadlineForm(forms.Form):
    due_on = forms.DateField(
        label="Дата окончания",
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        help_text="Дата включает весь день по Москве. Пустое поле снимает срок.",
    )
    stage_number = forms.IntegerField(min_value=1, max_value=2**31 - 1, widget=forms.HiddenInput)
    expected_revision = forms.IntegerField(min_value=0, max_value=2**31 - 1, widget=forms.HiddenInput)
    request_id = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, data=None, **kwargs):
        if data is not None and data.get("remove") == "1":
            data = data.copy()
            data["due_on"] = ""
        super().__init__(data, **kwargs)
        self.fields["due_on"].widget.attrs["min"] = timezone.now().astimezone(MOSCOW).date().isoformat()
