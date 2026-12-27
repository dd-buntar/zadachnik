import re
from copy import deepcopy
from dataclasses import dataclass

from django.core.exceptions import ValidationError

SUPPORTED_CONTENT_VERSION = 1
ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
NUMBER_PATTERN = re.compile(r"^[+\-\u2212]?[0-9]+(?:,[0-9]+)?$")
POSTGRES_INTEGER_MAX = 2_147_483_647

KINDS = ("number", "choice", "matching", "extended")
TEST_KINDS = ("number", "choice", "matching")
EXTENDED_KIND = "extended"
BLOCK_TYPES = ("text", "latex", "image")


@dataclass(frozen=True, slots=True)
class ValidatedTask:
    content: dict
    key: object
    image_slots: frozenset


@dataclass(frozen=True, slots=True)
class ValidatedMetadata:
    source: str


class _Errors:
    def __init__(self):
        self.content = []
        self.key = []
        self.metadata = {}

    def add_content(self, path, message):
        self.content.append(f"{path}: {message}")

    def add_key(self, path, message):
        self.key.append(f"{path}: {message}")

    def raise_if_any(self):
        errors = dict(self.metadata)
        if self.content:
            errors["content"] = self.content
        if self.key:
            errors["key"] = self.key
        if errors:
            raise ValidationError(errors)


def _is_integer(value):
    return type(value) is int


def _is_string(value):
    return type(value) is str


def normalize_numeric_key(value):
    """Return the canonical comma-decimal form without rounding."""
    if not _is_string(value):
        raise ValueError("Числовой ключ должен быть строкой.")
    text = value.strip()
    if not text or NUMBER_PATTERN.fullmatch(text) is None:
        raise ValueError(
            "Числовой ключ должен быть записан с десятичной запятой, "
            "например 0,5 или -2."
        )

    negative = text[0] in ("-", "\u2212")
    if text[0] in ("+", "-", "\u2212"):
        text = text[1:]
    whole, _, fraction = text.partition(",")
    whole = whole.lstrip("0") or "0"
    fraction = fraction.rstrip("0")
    if whole == "0" and not fraction:
        return "0"
    sign = "-" if negative else ""
    if fraction:
        return f"{sign}{whole},{fraction}"
    return f"{sign}{whole}"


def validate_task_metadata(*, kind, grade, source, difficulty, max_points):
    errors = _Errors()
    if kind not in KINDS:
        errors.metadata["kind"] = ["Укажите допустимый тип задания."]
    if not _is_integer(grade) or grade not in (9, 11):
        errors.metadata["grade"] = ["Класс должен быть 9 или 11."]
    if not _is_integer(difficulty) or not 1 <= difficulty <= 5:
        errors.metadata["difficulty"] = ["Сложность должна быть от 1 до 5."]
    if not _is_integer(max_points):
        errors.metadata["max_points"] = ["Максимум баллов должен быть целым числом."]
    elif max_points > POSTGRES_INTEGER_MAX:
        errors.metadata["max_points"] = [
            f"Максимум баллов не должен превышать {POSTGRES_INTEGER_MAX}."
        ]
    elif kind == EXTENDED_KIND:
        if max_points <= 0:
            errors.metadata["max_points"] = [
                "Для развёрнутой задачи максимум должен быть положительным."
            ]
    elif kind in TEST_KINDS and max_points != 1:
        errors.metadata["max_points"] = ["Для тестового задания максимум равен 1."]

    if not _is_string(source):
        errors.metadata["source"] = ["Источник должен быть строкой."]
        normalized_source = None
    else:
        normalized_source = source.strip()
        if not normalized_source:
            errors.metadata["source"] = ["Укажите источник задания."]

    errors.raise_if_any()
    return ValidatedMetadata(source=normalized_source)


def validate_task_definition(*, kind, content, key):
    """Validate a card and return a detached copy with a normalized key."""
    errors = _Errors()
    if kind not in KINDS:
        raise ValidationError({"kind": ["Укажите допустимый тип задания."]})
    if type(content) is not dict:
        raise ValidationError({"content": ["Содержимое карточки должно быть объектом."]})

    slots = set()
    option_ids = set()
    element_allowed = {}
    has_final_answer = None

    base_allowed = {"version", "statement", "hint", "solution"}
    required = {"version", "statement"}
    if kind == "choice":
        allowed = base_allowed | {"options"}
        required.add("options")
    elif kind == "matching":
        allowed = base_allowed | {"options", "elements"}
        required.update({"options", "elements"})
    elif kind == EXTENDED_KIND:
        flag = content.get("has_final_answer")
        required.update({"has_final_answer", "criteria"})
        if type(flag) is bool:
            has_final_answer = flag
            allowed = base_allowed | {"has_final_answer", "criteria"}
            if flag:
                allowed.add("options")
                required.add("options")
        else:
            allowed = base_allowed | {"has_final_answer", "criteria"}
            errors.add_content(
                "content.has_final_answer",
                "Признак наличия конечного ответа должен быть логическим.",
            )
    else:
        allowed = base_allowed

    unknown = sorted(str(name) for name in content if name not in allowed)
    for name in unknown:
        errors.add_content(f"content.{name}", "Неизвестное поле.")
    for name in sorted(required - set(content)):
        errors.add_content(f"content.{name}", "Обязательное поле отсутствует.")

    version = content.get("version")
    if "version" in content and not (
        _is_integer(version) and version == SUPPORTED_CONTENT_VERSION
    ):
        errors.add_content(
            "content.version",
            "Поддерживается только версия формата 1.",
        )

    if "statement" in content:
        _validate_blocks(content["statement"], "content.statement", errors, slots)

    for name in ("hint", "solution"):
        if name in content:
            _validate_blocks(content[name], f"content.{name}", errors, slots)

    if "options" in content and "options" in allowed:
        option_ids = _validate_options(content["options"], errors, slots)

    if kind == "matching" and "elements" in content:
        element_allowed = _validate_matching(
            content["elements"], option_ids, errors, slots
        )

    if kind == EXTENDED_KIND:
        if "criteria" in content:
            _validate_blocks(content["criteria"], "content.criteria", errors, slots)
        has_final_answer = content.get("has_final_answer")

    normalized_key = key
    if kind == "number":
        try:
            normalized_key = normalize_numeric_key(key)
        except ValueError as exc:
            errors.add_key("key", str(exc))
    elif kind == "choice":
        if not _is_string(key) or key not in option_ids:
            errors.add_key("key", "Укажите идентификатор существующего варианта.")
    elif kind == "matching":
        _validate_matching_key(key, element_allowed, errors)
    elif kind == EXTENDED_KIND:
        if type(has_final_answer) is bool:
            if has_final_answer:
                if not _is_string(key) or key not in option_ids:
                    errors.add_key(
                        "key", "Укажите идентификатор существующего комбинированного варианта."
                    )
            elif key is not None:
                errors.add_key(
                    "key", "Для доказательства без конечного ответа ключ должен отсутствовать."
                )

    errors.raise_if_any()
    return ValidatedTask(
        content=deepcopy(content),
        key=deepcopy(normalized_key),
        image_slots=frozenset(slots),
    )


def _validate_object(value, required, allowed, path, errors):
    if type(value) is not dict:
        errors.add_content(path, "Ожидается объект.")
        return False
    unknown = sorted(str(name) for name in value if name not in allowed)
    for name in unknown:
        errors.add_content(f"{path}.{name}", "Неизвестное поле.")
    for name in sorted(required - set(value)):
        errors.add_content(f"{path}.{name}", "Обязательное поле отсутствует.")
    return True


def _validate_blocks(value, path, errors, slots):
    if type(value) is not list or not value:
        errors.add_content(path, "Ожидается непустой список блоков.")
        return
    for index, block in enumerate(value):
        block_path = f"{path}[{index}]"
        if type(block) is not dict:
            errors.add_content(block_path, "Блок должен быть объектом.")
            continue
        block_type = block.get("type")
        if block_type not in BLOCK_TYPES:
            errors.add_content(
                f"{block_path}.type", "Допустимы только блоки text, latex и image."
            )
            continue
        if block_type == "text":
            _validate_object(
                block, {"type", "value"}, {"type", "value"}, block_path, errors
            )
            text = block.get("value")
            if not _is_string(text) or not text.strip():
                errors.add_content(
                    f"{block_path}.value", "Текстовый блок должен быть непустой строкой."
                )
        elif block_type == "latex":
            _validate_object(
                block,
                {"type", "value", "display"},
                {"type", "value", "display"},
                block_path,
                errors,
            )
            latex = block.get("value")
            if not _is_string(latex) or not latex.strip():
                errors.add_content(
                    f"{block_path}.value", "Формула должна быть непустой строкой."
                )
            if type(block.get("display")) is not bool:
                errors.add_content(
                    f"{block_path}.display", "Признак display должен быть логическим."
                )
        else:
            _validate_object(
                block,
                {"type", "slot", "alt"},
                {"type", "slot", "alt"},
                block_path,
                errors,
            )
            slot = block.get("slot")
            if not _is_string(slot) or ID_PATTERN.fullmatch(slot) is None:
                errors.add_content(
                    f"{block_path}.slot",
                    "Метка изображения должна начинаться со строчной латинской буквы "
                    "и содержать строчные буквы, цифры и _.",
                )
            elif slot in slots:
                errors.add_content(
                    f"{block_path}.slot", f"Метка изображения {slot} уже используется."
                )
            else:
                slots.add(slot)
            alt = block.get("alt")
            if not _is_string(alt) or not alt.strip():
                errors.add_content(
                    f"{block_path}.alt", "Укажите текстовое описание изображения."
                )


def _validate_options(value, errors, slots):
    ids = set()
    if type(value) is not list or len(value) < 2:
        errors.add_content("content.options", "Нужно не менее двух вариантов ответа.")
        return ids
    for index, option in enumerate(value):
        path = f"content.options[{index}]"
        if not _validate_object(
            option, {"id", "blocks"}, {"id", "blocks"}, path, errors
        ):
            continue
        identifier = option.get("id")
        if not _is_string(identifier) or ID_PATTERN.fullmatch(identifier) is None:
            errors.add_content(
                f"{path}.id",
                "Идентификатор должен начинаться со строчной латинской буквы "
                "и содержать строчные буквы, цифры и _.",
            )
        elif identifier in ids:
            errors.add_content(f"{path}.id", "Идентификатор варианта уже используется.")
        else:
            ids.add(identifier)
        if "blocks" in option:
            _validate_blocks(option["blocks"], f"{path}.blocks", errors, slots)
    return ids


def _validate_matching(value, option_ids, errors, slots):
    result = {}
    if type(value) is not list or len(value) < 2:
        errors.add_content(
            "content.elements", "Нужно не менее двух элементов соответствия."
        )
        return result
    element_ids = set()
    for index, element in enumerate(value):
        path = f"content.elements[{index}]"
        if not _validate_object(
            element,
            {"id", "blocks", "allowed"},
            {"id", "blocks", "allowed"},
            path,
            errors,
        ):
            continue
        identifier = element.get("id")
        if not _is_string(identifier) or ID_PATTERN.fullmatch(identifier) is None:
            errors.add_content(
                f"{path}.id",
                "Идентификатор должен начинаться со строчной латинской буквы "
                "и содержать строчные буквы, цифры и _.",
            )
        elif identifier in element_ids:
            errors.add_content(f"{path}.id", "Идентификатор элемента уже используется.")
        else:
            element_ids.add(identifier)
        if "blocks" in element:
            _validate_blocks(element["blocks"], f"{path}.blocks", errors, slots)
        allowed_values = set()
        if "allowed" in element:
            allowed = element["allowed"]
            if type(allowed) is not list or not allowed:
                errors.add_content(
                    f"{path}.allowed", "Ожидается непустой список допустимых значений."
                )
            else:
                for value_index, value_id in enumerate(allowed):
                    value_path = f"{path}.allowed[{value_index}]"
                    if not _is_string(value_id) or value_id not in option_ids:
                        errors.add_content(
                            value_path, "Указан несуществующий вариант ответа."
                        )
                    elif value_id in allowed_values:
                        errors.add_content(value_path, "Значение уже указано.")
                    else:
                        allowed_values.add(value_id)
        if _is_string(identifier) and identifier not in result:
            result[identifier] = allowed_values
    return result


def _validate_matching_key(key, element_allowed, errors):
    if type(key) is not dict:
        errors.add_key("key", "Ключ соответствия должен быть объектом.")
        return
    unknown = sorted(str(name) for name in key if name not in element_allowed)
    for name in unknown:
        errors.add_key(f"key.{name}", "Неизвестный элемент соответствия.")
    for name in sorted(set(element_allowed) - set(key)):
        errors.add_key(f"key.{name}", "Для элемента не указан правильный ответ.")
    for name, allowed in element_allowed.items():
        if name not in key:
            continue
        value = key[name]
        if not _is_string(value) or value not in allowed:
            errors.add_key(
                f"key.{name}", "Ответ не входит в допустимые значения элемента."
            )
