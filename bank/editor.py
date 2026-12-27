from collections.abc import Mapping
from functools import cached_property
from uuid import uuid4

from django.core.exceptions import ValidationError

from accounts import AccessAction, AccessDenied, AccessReason, require_access

from .forms import (
    AnswerForm,
    AnswerModeForm,
    ChoiceAnswerForm,
    ContentBlockForm,
    MatchingElementForm,
    OptionForm,
    TaskMetadataForm,
)
from .validators import EXTENDED_KIND, SUPPORTED_CONTENT_VERSION, validate_task_definition


_METADATA_FIELDS = ("topic", "grade", "kind", "source", "difficulty", "max_points")
_COMMON_SECTIONS = ("statement", "hint", "solution")


def _initial_data(task):
    """Restore editor data on the server, including the answer. Not a browser payload."""
    data = {field: getattr(task, field) for field in _METADATA_FIELDS}
    data["topic"] = task.topic_id
    content = task.content
    for section in (*_COMMON_SECTIONS, "criteria"):
        if section in content:
            data[section] = [dict(block) for block in content[section]]
    if "has_final_answer" in content:
        data["has_final_answer"] = "yes" if content["has_final_answer"] else "no"
    if "options" in content:
        data["options"] = [
            {"ref": option["id"], "blocks": [dict(block) for block in option["blocks"]]}
            for option in content["options"]
        ]
    if task.kind == "matching":
        data["elements"] = [
            {
                "ref": element["id"],
                "blocks": [dict(block) for block in element["blocks"]],
                "allowed": list(element["allowed"]),
                "answer": task.key[element["id"]],
            }
            for element in content["elements"]
        ]
    elif task.key is not None:
        data["answer"] = task.key
    return data


class TaskEditor:
    """Bind ordered row data to forms and produce kwargs for the bank write services.

    The adapter supplies a mapping of metadata and ordered sections. Options and
    elements have a machine-assigned editor `ref`; choices refer to that value.
    New refs are translated to server-generated v1 IDs. Uploads are passed separately
    by block path (for example `content.statement[2]`).

    `initial` and `payload` are server-only. Omitted answers can carry over from
    the authorized task in the same mode; an explicitly empty answer cannot.
    """

    def __init__(self, data=None, *, files=None, task=None, actor=None):
        if task is not None:
            self._require_edit_access(actor, task)
        self.task = task
        self.initial = {} if task is None else _initial_data(task)
        self.data = self.initial if data is None else data
        self.is_bound = data is not None
        self.files = {} if files is None else files
        self.forms = {}
        self._section_errors = {}
        self.metadata = self._form("", TaskMetadataForm, self.data)
        kind = self.data.get("kind")
        self.mode = None
        if kind == EXTENDED_KIND:
            self.mode = self._form("content", AnswerModeForm, self.data)
        has_final = kind == EXTENDED_KIND and self.data.get("has_final_answer") == "yes"
        self.sections = {
            section: self._blocks(f"content.{section}", self.data.get(section, []))
            for section in _COMMON_SECTIONS
        }
        if self.mode is not None:
            self.sections["criteria"] = self._blocks("content.criteria", self.data.get("criteria", []))
        self.options = []
        if kind in ("choice", "matching") or has_final:
            self.options = self._rows("options", OptionForm)
        choices = [
            (form["ref"].value(), f"Вариант {index}")
            for index, (form, _) in enumerate(self.options, start=1)
            if form["ref"].value()
        ]
        self.elements = []
        if kind == "matching":
            self.elements = self._rows("elements", MatchingElementForm, options=choices)
        self.answer = None
        if kind == "number":
            self.answer = self._form("key", AnswerForm, self.data)
        elif kind == "choice" or has_final:
            self.answer = self._form("key", ChoiceAnswerForm, self.data, options=choices)

    @staticmethod
    def _require_edit_access(actor, task):
        if task.owner_id is None:
            require_access(actor, AccessAction.MANAGE_SHARED_TASKS)
        else:
            context = require_access(actor, AccessAction.MANAGE_PRIVATE_TASKS)
            if task.owner_id != context.user.pk:
                raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)

    def _form(self, path, form_class, row, **kwargs):
        form = form_class(row if self.is_bound else None, initial=row, **kwargs)
        self.forms[path] = form
        return form

    def _list(self, path, rows):
        if not isinstance(rows, (list, tuple)):
            self._section_errors[path] = ["Ожидается список."]
            return []
        result = []
        for index, row in enumerate(rows):
            row_path = f"{path}[{index}]"
            if not isinstance(row, Mapping):
                self._section_errors[row_path] = ["Ожидаются поля строки редактора."]
                continue
            result.append((row_path, row))
        return result

    def _blocks(self, path, rows):
        return [
            self._form(
                row_path, ContentBlockForm, row,
                files={"upload": self.files[row_path]} if row_path in self.files else None,
            )
            for row_path, row in self._list(path, rows)
        ]

    def _rows(self, section, form_class, **kwargs):
        return [
            (self._form(path, form_class, row, **kwargs),
             self._blocks(f"{path}.blocks", row.get("blocks", [])))
            for path, row in self._list(f"content.{section}", self.data.get(section, []))
        ]

    @property
    def errors(self):
        self.payload  # Проверка заполняет ошибки полей и разделов.
        errors = {path: list(messages) for path, messages in self._section_errors.items()}
        for path, form in self.forms.items():
            for field, messages in form.errors.items():
                error_path = path if field == "__all__" else ".".join(filter(None, (path, field)))
                errors.setdefault(error_path, []).extend(messages)
        return errors

    def is_valid(self):
        return self.payload is not None

    @cached_property
    def payload(self):
        if not self.is_bound:
            return None
        valid = [form.is_valid() for form in self.forms.values()]
        if self._section_errors or not all(valid):
            return None

        metadata = self.metadata.cleaned_data
        original = {} if self.task is None else self.task.content
        old_slots = {} if self.task is None else {
            link.slot: link.asset for link in self.task.asset_links.select_related("asset")
        }
        images, assets = {}, {}

        def pack_blocks(forms):
            return [self._pack_block(form, old_slots, images, assets) for form in forms]

        content = {"version": SUPPORTED_CONTENT_VERSION}
        for section, forms in self.sections.items():
            if forms or section in ("statement", "criteria"):
                content[section] = pack_blocks(forms)
        if self.mode is not None:
            content["has_final_answer"] = self.mode.cleaned_data["has_final_answer"]

        kind = metadata["kind"]
        option_ids = self._row_ids(self.options, original.get("options", ()), "opt")
        if kind in ("choice", "matching") or content.get("has_final_answer"):
            content["options"] = [
                {"id": option_ids[form.cleaned_data["ref"]], "blocks": pack_blocks(blocks)}
                for form, blocks in self.options
            ]

        element_forms = {}
        if kind == "matching":
            key, element_forms = self._pack_matching(content, original, option_ids, pack_blocks)
        else:
            key = self._single_key(content, option_ids)

        try:
            card = validate_task_definition(kind=kind, content=content, key=key)
        except ValidationError as exc:
            self._definition_errors(exc, element_forms)
            return None
        if any(form.errors for form in self.forms.values()):
            return None
        return {**metadata, "content": card.content, "key": card.key, "assets": assets, "images": images}

    @staticmethod
    def _pack_block(form, old_slots, images, assets):
        row = form.cleaned_data
        kind = row["type"]
        if kind == "text":
            return {"type": kind, "value": row["value"]}
        if kind == "latex":
            return {"type": kind, "value": row["value"], "display": row["display"]}

        slot = row["slot"] or f"img_{uuid4().hex}"
        if row["slot"] and slot not in old_slots:
            form.add_error("upload", "Сохранённый рисунок недоступен. Выберите файл.")
        elif row["upload"] is not None:
            images[slot] = row["upload"]
        elif slot in old_slots:
            assets[slot] = old_slots[slot]
        else:
            form.add_error("upload", "Выберите файл рисунка.")
        return {"type": kind, "slot": slot, "alt": row["alt"]}

    @staticmethod
    def _row_ids(rows, originals, prefix):
        existing = {row["id"] for row in originals}
        result = {}
        for form, _ in rows:
            ref = form.cleaned_data["ref"]
            if ref in result:
                # Сохраняем очищенные поля до проверки формата всей карточки.
                form.add_error(None, "Строка редактора указана повторно.")
                continue
            result[ref] = ref if ref in existing else f"{prefix}_{uuid4().hex}"
        return result

    def _single_key(self, content, option_ids):
        if self.answer is None:
            return None
        if "answer" in self.data:
            answer = self.answer.cleaned_data["answer"]
        else:
            answer = ""
            if self.metadata.cleaned_data["kind"] == self.initial.get("kind"):
                answer = self.initial.get("answer", "")
        if self.metadata.cleaned_data["kind"] == "number":
            return answer
        return option_ids.get(answer, "")

    def _pack_matching(self, content, original, option_ids, pack_blocks):
        element_ids = self._row_ids(self.elements, original.get("elements", ()), "elem")
        old_answers = self.task.key if self.initial.get("kind") == "matching" else {}
        content["elements"] = []
        key, element_forms = {}, {}
        for form, blocks in self.elements:
            row = form.cleaned_data
            identifier = element_ids[row["ref"]]
            content["elements"].append({
                "id": identifier,
                "blocks": pack_blocks(blocks),
                "allowed": [option_ids[value] for value in row["allowed"]],
            })
            answer = row["answer"] if "answer" in form.data else old_answers.get(identifier)
            if answer:
                key[identifier] = option_ids.get(answer, "")
            element_forms[identifier] = form
        return key, element_forms

    def _definition_errors(self, exc, element_forms):
        for message in exc.message_dict.get("content", []):
            path, _, detail = message.partition(": ")
            row_path, _, field = path.rpartition(".")
            form = self.forms.get(row_path)
            field = field.partition("[")[0]
            if form is not None and field in form.fields:
                form.add_error(field, detail)
            elif form is not None and field == "id":
                form.add_error(None, detail)
            else:
                self._section_errors.setdefault(path, []).append(detail)
        for message in exc.message_dict.get("key", []):
            path, _, detail = message.partition(": ")
            form = element_forms.get(path.removeprefix("key."), self.answer)
            if form is not None:
                if self.metadata.cleaned_data["kind"] != "number":
                    detail = "Укажите правильный ответ из допустимых вариантов."
                form.add_error("answer", detail)
            else:
                self._section_errors.setdefault(path, []).append(detail)
