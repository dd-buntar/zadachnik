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
from .validators import (
    EXTENDED_KIND,
    SUPPORTED_CONTENT_VERSION,
    normalize_numeric_key,
    validate_task_definition,
)


_METADATA_FIELDS = ("grade", "kind", "source", "difficulty", "max_points")
_COMMON_SECTIONS = ("statement", "hint", "solution")


def _initial_data(task):
    """Restore the editing state, including the answer, for the authorized author."""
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

    Pass only the fields needed by the author form to the browser. Omitted
    answers can carry over from the authorized task in the same mode; an
    explicitly empty answer cannot.
    """

    def __init__(
        self, data=None, *, files=None, task=None, actor=None, expected_replacements=(),
        asset_links=None,
    ):
        if task is not None:
            self._require_edit_access(actor, task)
        self.task = task
        self.asset_links = asset_links
        self.initial = {} if task is None else _initial_data(task)
        self.data = self.initial if data is None else data
        self.is_bound = data is not None
        self.files = {} if files is None else files
        self.expected_replacements = frozenset(expected_replacements)
        self.forms = {}
        self._section_errors = {}
        self._block_types = {}
        self._image_block_paths = set()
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
        option_refs = {value for value, _ in choices if isinstance(value, str)}
        self.elements = []
        if kind == "matching":
            old_answers = self._old_matching_key()

            def prepare_element(row):
                if not self.is_bound or "answer" in row:
                    return row
                old_answer = self._restored_matching_answer(old_answers, row, option_refs)
                return row if old_answer is None else {**row, "answer": old_answer}

            self.elements = self._rows(
                "elements", MatchingElementForm, prepare=prepare_element, options=choices
            )
        self.answer = None
        if kind in ("number", "choice") or has_final:
            answer_row = self.data
            if self.is_bound and "answer" not in self.data:
                restored = self._restored_single_answer(kind, has_final, option_refs)
                if restored is not None:
                    answer_row = {**self.data, "answer": restored}
            if kind == "number":
                self.answer = self._form("key", AnswerForm, answer_row)
            else:
                self.answer = self._form("key", ChoiceAnswerForm, answer_row, options=choices)

    @staticmethod
    def _require_edit_access(actor, task):
        if task.owner_id is None:
            require_access(actor, AccessAction.MANAGE_SHARED_TASKS)
        else:
            context = require_access(actor, AccessAction.MANAGE_PRIVATE_TASKS)
            if task.owner_id != context.user.pk:
                raise AccessDenied(AccessReason.OBJECT_NOT_FOUND)

    def _old_matching_key(self):
        if self.task is None or self.task.kind != "matching":
            return {}
        return self.task.key if isinstance(self.task.key, dict) else {}

    def _restored_single_answer(self, kind, has_final, option_refs):
        if self.task is None or self.task.kind != kind:
            return None
        if kind == "number":
            try:
                return normalize_numeric_key(self.task.key)
            except ValueError:
                return None
        if kind == "choice":
            old_key = self.task.key
            if isinstance(old_key, str) and old_key in option_refs:
                return old_key
        elif kind == EXTENDED_KIND and has_final:
            if self.task.content.get("has_final_answer") is not True:
                return None
            old_key = self.task.key
            if isinstance(old_key, str) and old_key in option_refs:
                return old_key
        return None

    @staticmethod
    def _restored_matching_answer(old_answers, row, option_refs):
        ref = row.get("ref")
        allowed = row.get("allowed")
        if not isinstance(ref, str) or ref not in old_answers:
            return None
        old_answer = old_answers.get(ref)
        if not isinstance(old_answer, str) or old_answer not in option_refs:
            return None
        if not isinstance(allowed, (list, tuple)) or old_answer not in allowed:
            return None
        return old_answer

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
        result = []
        for row_path, row in self._list(path, rows):
            block_type = row.get("type")
            self._block_types[row_path] = block_type
            if block_type == "image":
                self._image_block_paths.add(row_path)
            file_map = None
            if block_type == "image" and row_path in self.files:
                file_map = {"upload": self.files[row_path]}
            result.append(
                self._form(row_path, ContentBlockForm, row, files=file_map)
            )
        return result

    def _rows(self, section, form_class, *, prepare=None, **kwargs):
        result = []
        for path, row in self._list(f"content.{section}", self.data.get(section, [])):
            form_row = row if prepare is None else prepare(row)
            result.append((
                self._form(path, form_class, form_row, **kwargs),
                self._blocks(f"{path}.blocks", row.get("blocks", [])),
            ))
        return result

    def _check_file_paths(self):
        for path in self.files:
            if path in self._image_block_paths:
                continue
            if isinstance(path, str) and path in self._block_types:
                message = "Файл можно передать только для блока изображения."
            else:
                message = "Файл передан для отсутствующего блока изображения."
            form = self.forms.get(path) if isinstance(path, str) else None
            if form is not None and "upload" in form.fields:
                form.add_error("upload", message)
            else:
                key = path if isinstance(path, str) else str(path)
                self._section_errors.setdefault(key, []).append(message)

    def _mark_duplicate_refs(self):
        for rows in (self.options, self.elements):
            seen = set()
            for form, _ in rows:
                ref = form.data.get("ref") if isinstance(form.data, Mapping) else None
                if not isinstance(ref, str) or not ref:
                    continue
                if ref in seen:
                    form.add_error(None, "Строка редактора указана повторно.")
                else:
                    seen.add(ref)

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
        self._check_file_paths()
        self._mark_duplicate_refs()
        if (
            self._section_errors
            or not all(valid)
            or any(form.errors for form in self.forms.values())
        ):
            return None

        metadata = self.metadata.cleaned_data
        original = {} if self.task is None else self.task.content
        links = self.asset_links
        if links is None:
            links = () if self.task is None else self.task.asset_links.select_related("asset")
        old_slots = {link.slot: link.asset for link in links}
        images, assets = {}, {}
        pending_replacements = set(self.expected_replacements)

        def pack_blocks(forms):
            return [
                self._pack_block(form, old_slots, images, assets, pending_replacements)
                for form in forms
            ]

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
            key = self._single_key(option_ids)

        if pending_replacements:
            self._section_errors.setdefault("content", []).append(
                "Ожидаемая замена рисунка не относится к редактируемой карточке."
            )

        try:
            card = validate_task_definition(kind=kind, content=content, key=key)
        except ValidationError as exc:
            self._definition_errors(exc, element_forms)
            return None
        if self._section_errors or any(form.errors for form in self.forms.values()):
            return None
        return {**metadata, "content": card.content, "key": card.key, "assets": assets, "images": images}

    @staticmethod
    def _pack_block(form, old_slots, images, assets, pending_replacements):
        row = form.cleaned_data
        kind = row["type"]
        if kind == "text":
            return {"type": kind, "value": row["value"]}
        if kind == "latex":
            return {"type": kind, "value": row["value"], "display": row["display"]}

        slot = row["slot"] or f"img_{uuid4().hex}"
        expects_replacement = row["slot"] in pending_replacements
        pending_replacements.discard(row["slot"])
        if row["slot"] and slot not in old_slots:
            form.add_error(
                "upload",
                "Указанная метка рисунка не относится к редактируемой карточке.",
            )
        elif row["upload"] is not None:
            images[slot] = row["upload"]
        elif expects_replacement:
            form.add_error(
                "upload", "Файл замены рисунка не передан. Выберите файл повторно."
            )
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

    def _single_key(self, option_ids):
        if self.answer is None:
            return None
        answer = self.answer.cleaned_data["answer"]
        if self.metadata.cleaned_data["kind"] == "number":
            return answer
        return option_ids.get(answer, "")

    def _pack_matching(self, content, original, option_ids, pack_blocks):
        element_ids = self._row_ids(self.elements, original.get("elements", ()), "elem")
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
            answer = row["answer"]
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
