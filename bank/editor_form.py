"""Transport between the author form and TaskEditor."""

import re

from .editor_blocks import decode_block_payload, decode_block_rows, decode_editor_json


SCENARIOS = (
    ("number", "Числовой ответ"),
    ("choice", "Один правильный вариант"),
    ("matching", "Установление соответствия"),
    ("extended", "Развёрнутая задача с конечным ответом"),
    ("proof", "Доказательство без конечного ответа"),
)
BLOCK_LABELS = {
    "statement": "Условие",
    "hint": "Подсказка",
    "solution": "Эталонное решение",
    "criteria": "Критерии оценивания",
}
METADATA_LABELS = {
    "topic": "Тема",
    "grade": "Класс",
    "source": "Источник",
    "difficulty": "Сложность",
    "max_points": "Максимум баллов",
}
_OPTION_SCENARIOS = ("choice", "matching", "extended")


def _decode_rows(state, section):
    rows = state.get(section)
    if type(rows) is not list:
        raise ValueError
    result = []
    for row in rows:
        if type(row) is not dict or type(row.get("ref")) is not str:
            raise ValueError
        decoded = {"ref": row["ref"], "blocks": decode_block_rows(row.get("blocks"))}
        if section == "elements":
            allowed = row.get("allowed")
            if type(allowed) is not list or any(type(ref) is not str for ref in allowed):
                raise ValueError
            answer = row.get("answer", "")
            if type(answer) is not str:
                raise ValueError
            decoded.update(allowed=allowed, answer=answer)
        result.append(decoded)
    return result


def decode_task_form(post):
    """Decode active fields only, including an explicit empty answer."""
    scenario = post.get("task_type")
    if scenario not in dict(SCENARIOS):
        raise ValueError("Выберите тип задания.")
    data = {field: post.get(field, "") for field in METADATA_LABELS}
    if "source_text" in post:
        source = decode_editor_json(post["source_text"])
        if type(source) is not str:
            raise ValueError("Не удалось прочитать источник задания.")
        data["source"] = source
    data["kind"] = "extended" if scenario == "proof" else scenario
    if data["kind"] == "extended":
        data["has_final_answer"] = "no" if scenario == "proof" else "yes"

    try:
        for section in BLOCK_LABELS:
            if section != "criteria" or data["kind"] == "extended":
                data[section] = decode_block_payload(post.get(section))
        if scenario in _OPTION_SCENARIOS:
            state = decode_editor_json(post.get("answer_rows"))
            if type(state) is not dict:
                raise ValueError
            data["options"] = _decode_rows(state, "options")
            if scenario == "matching":
                data["elements"] = _decode_rows(state, "elements")
            else:
                data["answer"] = state.get("answer", "")
                if type(data["answer"]) is not str:
                    raise ValueError
        elif scenario == "number":
            data["answer"] = post.get("numeric_answer", "")
    except ValueError as exc:
        raise ValueError("Не удалось прочитать содержимое формы задания.") from exc
    return data


def decode_task_files(files):
    """Map uploaded multipart fields by block path, never by file name."""
    if files is None:
        return {}
    result = {}
    for name in files:
        if type(name) is not str or not name:
            raise ValueError("Не удалось прочитать файлы формы задания.")
        values = files.getlist(name) if hasattr(files, "getlist") else [files[name]]
        if len(values) != 1:
            raise ValueError("Файл передан для блока повторно.")
        result[name] = values[0]
    return result


def decode_replacement_slots(post):
    """Read the slot labels whose saved illustration is expected to be replaced."""
    raw = post.get("replacement_slots", "")
    if raw == "":
        return set()
    try:
        slots = decode_editor_json(raw)
    except ValueError as exc:
        raise ValueError("Не удалось прочитать ожидаемые замены рисунков.") from exc
    if type(slots) is not list or any(type(slot) is not str for slot in slots):
        raise ValueError("Не удалось прочитать ожидаемые замены рисунков.")
    return set(slots)


def author_form_context(editor, image_sources=None):
    """Render only an already opened/bound author editor, including its answer."""
    data = editor.data
    scenario = data.get("kind", "number")
    if scenario == "extended" and data.get("has_final_answer") == "no":
        scenario = "proof"
    fields = [editor.metadata[field] for field in METADATA_LABELS if field != "max_points"]
    sections = {
        section: {"field": section, "label": label, "blocks": data.get(section, [])}
        for section, label in BLOCK_LABELS.items()
    }
    errors = editor.errors if editor.is_bound else {}
    return {
        "scenario": scenario,
        "scenarios": SCENARIOS,
        "metadata_fields": fields,
        "max_points": editor.metadata["max_points"],
        "empty_blocks": [],
        "statement": sections["statement"],
        "criteria": sections["criteria"],
        "optional_sections": [sections["hint"], sections["solution"]],
        "numeric_answer": data.get("answer", "") if scenario == "number" else "",
        "answer_rows": (
            {field: data[field] for field in ("options", "elements", "answer") if field in data}
            if scenario in _OPTION_SCENARIOS else {}
        ),
        "errors": list(_author_errors(errors)),
        "image_sources": dict(image_sources or {}),
    }


def _author_errors(errors):
    for path, messages in errors.items():
        section = path.removeprefix("content.").split(".")[0].split("[")[0]
        label = BLOCK_LABELS.get(section) or METADATA_LABELS.get(section)
        if section in ("options", "elements"):
            row = re.search(r"\[(\d+)\]", path)
            label = {"options": "Вариант", "elements": "Элемент"}[section]
            label = f"{label} {int(row[1]) + 1}" if row else (
                "Варианты ответа" if section == "options" else "Элементы соответствия"
            )
        elif section == "key":
            label = "Правильный ответ"
        for message in messages:
            if section in ("options", "elements") and path.endswith((".allowed", ".answer")):
                # Invalid submitted choices can contain internal references in Django's error.
                message = (
                    "Проверьте допустимые варианты."
                    if path.endswith(".allowed") else "Укажите правильный ответ из допустимых вариантов."
                )
            elif path.endswith((".slot", ".ref")):
                message = "Проверьте блок рисунка." if path.endswith(".slot") else "Проверьте строку."
            yield f"{label}: {message}" if label else message
