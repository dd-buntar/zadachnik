"""Helpers for the reusable visual block editor.

The editor works with one ordered list of task format v1 blocks, for example
``content.statement``.  It receives only that list, never the whole card, and
keeps the source LaTeX and exact text whitespace untouched.

The browser mirrors the editable v1 sequence into a hidden field as JSON.  The
functions below prepare the initial data for Django Templates and decode that
field for :class:`bank.editor.TaskEditor`.  Card validation remains in
:mod:`bank.validators` and is not repeated or relaxed here.
"""

import json


class BlockDataError(ValueError):
    """Initial editor data is damaged or contains an unsupported block."""


def _decode_error(message):
    return ValueError(message)


def _contains_surrogate(text):
    for char in text:
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            return True
    return False


def _check_json_values(item, depth=0):
    # v1 itself uses only a list, a block object and scalar fields.
    if depth > 16:
        raise _decode_error("Поле блоков содержит слишком глубоко вложенный JSON.")
    if type(item) is str and _contains_surrogate(item):
        raise _decode_error("Поле блоков содержит недопустимые символы Unicode.")
    if type(item) is dict:
        for key, value in item.items():
            _check_json_values(key, depth + 1)
            _check_json_values(value, depth + 1)
    elif type(item) is list:
        for value in item:
            _check_json_values(value, depth + 1)


def editor_blocks(blocks):
    """Return a detached list of v1 blocks accepted by the editor.

    Only fields defined by card format v1 are copied.  An empty text fragment
    is an editor service placeholder and is not part of a v1 block list, so it
    is omitted.  Non-empty whitespace-only text is kept as user input and is
    left for the user and the server validator to handle.
    """
    if not isinstance(blocks, (list, tuple)):
        return []

    result = []
    for block in blocks:
        if type(block) is not dict:
            continue
        block_type = block.get("type")
        if block_type == "text":
            value = block.get("value")
            if type(value) is str and value != "":
                result.append({"type": "text", "value": value})
        elif block_type == "latex":
            value = block.get("value")
            display = block.get("display")
            if type(value) is str and type(display) is bool:
                result.append(
                    {"type": "latex", "value": value, "display": display}
                )
        elif block_type == "image":
            slot = block.get("slot")
            alt = block.get("alt")
            if type(slot) is str and type(alt) is str:
                result.append({"type": "image", "slot": slot, "alt": alt})
    return result


def validate_initial_blocks(blocks):
    """Validate the initial block list before rendering the editor.

    Unlike :func:`editor_blocks`, damaged data is never silently replaced by an
    empty list or partly dropped: the caller renders a locked error state and
    blocks submission until the data is restored. An empty list is a
    valid initial state for a new card. Unknown extra fields on known v1 block
    types are still stripped, as required by the v1 format.
    """
    if not isinstance(blocks, (list, tuple)):
        raise BlockDataError(
            "Начальные данные условия повреждены: ожидается список блоков."
        )

    result = []
    for index, block in enumerate(blocks, 1):
        if type(block) is not dict:
            raise BlockDataError(
                "Начальные данные условия повреждены: блок №"
                + str(index)
                + " не является объектом."
            )
        block_type = block.get("type")
        if block_type == "text":
            value = block.get("value")
            if type(value) is not str or _contains_surrogate(value):
                raise BlockDataError(
                    "Начальные данные условия повреждены: текстовый блок №"
                    + str(index)
                    + " имеет недопустимое значение."
                )
            if value != "":
                result.append({"type": "text", "value": value})
        elif block_type == "latex":
            value = block.get("value")
            display = block.get("display")
            if (
                type(value) is not str
                or _contains_surrogate(value)
                or type(display) is not bool
            ):
                raise BlockDataError(
                    "Начальные данные условия повреждены: блок формулы №"
                    + str(index)
                    + " имеет недопустимые поля."
                )
            result.append(
                {"type": "latex", "value": value, "display": display}
            )
        elif block_type == "image":
            slot = block.get("slot")
            alt = block.get("alt")
            if (
                type(slot) is not str
                or type(alt) is not str
                or _contains_surrogate(slot)
                or _contains_surrogate(alt)
            ):
                raise BlockDataError(
                    "Начальные данные условия повреждены: блок рисунка №"
                    + str(index)
                    + " имеет недопустимые поля."
                )
            result.append({"type": "image", "slot": slot, "alt": alt})
        else:
            raise BlockDataError(
                "Начальные данные условия повреждены: неподдерживаемый блок №"
                + str(index)
                + "."
            )
    return result


def encode_block_payload(blocks):
    """Serialize editable v1 blocks for the component hidden field."""
    return json.dumps(
        editor_blocks(blocks),
        ensure_ascii=False,
        separators=(",", ":"),
    )


def decode_block_payload(raw):
    """Parse the hidden field value into rows for ``TaskEditor``.

    Malformed payloads are rejected with ``ValueError`` instead of being
    silently repaired.  Malformed Unicode (lone surrogates) and excessive JSON
    nesting are rejected in the same controlled way.  Semantic rules
    (non-empty text or LaTeX, image slots, uniqueness and so on) stay with
    ``validate_task_definition``.
    """
    if type(raw) is not str:
        raise _decode_error("Поле блоков должно быть строкой JSON.")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise _decode_error("Поле блоков содержит некорректный JSON.") from exc
    except RecursionError as exc:
        raise _decode_error(
            "Поле блоков содержит слишком глубоко вложенный JSON."
        ) from exc
    _check_json_values(data)
    if type(data) is not list:
        raise _decode_error("Поле блоков должно содержать список.")

    result = []
    for item in data:
        if type(item) is not dict:
            raise _decode_error("Каждый блок должен быть объектом.")
        block_type = item.get("type")
        if block_type == "text":
            if set(item) != {"type", "value"}:
                raise _decode_error("Текстовый блок содержит недопустимый набор полей.")
            value = item.get("value")
            if type(value) is not str:
                raise _decode_error("Текст блока должен быть строкой.")
            if value != "":
                result.append({"type": "text", "value": value})
        elif block_type == "latex":
            if set(item) != {"type", "value", "display"}:
                raise _decode_error("Блок формулы содержит недопустимый набор полей.")
            value = item.get("value")
            display = item.get("display")
            if type(value) is not str or type(display) is not bool:
                raise _decode_error(
                    "Формула должна содержать строку LaTeX и логический признак display."
                )
            result.append({"type": "latex", "value": value, "display": display})
        elif block_type == "image":
            if set(item) != {"type", "slot", "alt"}:
                raise _decode_error("Блок рисунка содержит недопустимый набор полей.")
            slot = item.get("slot")
            alt = item.get("alt")
            if type(slot) is not str or type(alt) is not str:
                raise _decode_error("У рисунка должны быть строковые поля slot и alt.")
            result.append({"type": "image", "slot": slot, "alt": alt})
        else:
            raise _decode_error("Неизвестный тип блока.")
    return result
