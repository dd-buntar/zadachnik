from django import forms
from django.core.exceptions import ValidationError

from .images import validate_image
from .models import Task, Template, Topic
from .validators import TEST_KINDS, validate_task_metadata


class TaskFilterForm(forms.Form):
    grade = forms.ChoiceField(label="Класс", required=False,
                              choices=[("", "Все классы"), ("9", "9"), ("11", "11")])
    topic = forms.ModelChoiceField(label="Тема", required=False, empty_label="Все темы",
                                   queryset=Topic.objects.order_by("name", "pk"))
    kind = forms.ChoiceField(label="Тип задания", required=False,
                             choices=[("", "Все типы"), *Task.Kind.choices])

    def selected_filters(self):
        if not self.is_valid():
            return {}
        return {
            field: value.pk if field == "topic" else value
            for field, value in self.cleaned_data.items() if value
        }


class TemplateForm(forms.Form):
    title = forms.CharField(label="Название")
    description = forms.CharField(label="Описание", required=False, strip=False, widget=forms.Textarea(attrs={"rows": 3}))
    direction = forms.ChoiceField(label="Направление", choices=Task.Exam.choices)
    kind = forms.ChoiceField(label="Вид работы", choices=Template.Kind.choices)


class TaskMetadataForm(forms.Form):
    topic = forms.ModelChoiceField(label="Тема", queryset=Topic.objects.order_by("name"))
    grade = forms.IntegerField(label="Класс")
    kind = forms.ChoiceField(label="Тип задания", choices=Task.Kind.choices)
    source = forms.CharField(label="Источник", widget=forms.Textarea(attrs={"rows": 2}))
    difficulty = forms.IntegerField(label="Сложность")
    max_points = forms.IntegerField(label="Максимум баллов", required=False)

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        if data["max_points"] is None and data["kind"] in TEST_KINDS:
            data["max_points"] = 1
        try:
            metadata = validate_task_metadata(
                kind=data["kind"], grade=data["grade"], source=data["source"],
                difficulty=data["difficulty"], max_points=data["max_points"],
            )
        except ValidationError as exc:
            self.add_error(None, exc)
        else:
            data["source"] = metadata.source
        return data


class AnswerModeForm(forms.Form):
    has_final_answer = forms.TypedChoiceField(
        label="Есть конечный ответ?",
        choices=(("yes", "Да"), ("no", "Нет")),
        coerce=lambda value: value == "yes",
    )


class AnswerForm(forms.Form):
    answer = forms.CharField(label="Правильный ответ", required=False, strip=False)


class ChoiceAnswerForm(forms.Form):
    answer = forms.ChoiceField(label="Правильный вариант", required=False)

    def __init__(self, *args, options=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["answer"].choices = options


class ContentBlockForm(forms.Form):
    type = forms.ChoiceField(
        label="Вид блока",
        choices=(("text", "Текст"), ("latex", "Формула"), ("image", "Рисунок")),
    )
    value = forms.CharField(label="Текст или исходный LaTeX", required=False, strip=False)
    display = forms.BooleanField(label="Отдельной строкой", required=False)
    alt = forms.CharField(label="Описание рисунка", required=False, strip=False)
    slot = forms.CharField(required=False, widget=forms.HiddenInput, strip=False)
    upload = forms.FileField(label="Рисунок", required=False, widget=forms.FileInput)

    def clean_alt(self):
        alt = self.cleaned_data["alt"]
        return alt if alt.strip() else ""

    def clean_upload(self):
        upload = self.cleaned_data["upload"]
        if upload is not None:
            validate_image(upload)
        return upload


class OptionForm(forms.Form):
    # Ссылка связывает строку редактора с полями выбора; новые ID создаёт сервер.
    ref = forms.CharField(widget=forms.HiddenInput, strip=False)


class MatchingElementForm(OptionForm):
    allowed = forms.MultipleChoiceField(label="Допустимые варианты", required=False)
    answer = forms.ChoiceField(label="Правильный ответ", required=False)

    def __init__(self, *args, options=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["allowed"].choices = options
        self.fields["answer"].choices = options
