"""Presentation-only conversion of card v1 blocks.

The renderer receives one list of blocks, for example ``content.statement``.
It never receives the whole card, its key, criteria, solution, form state or
asset storage data.  Only fields needed for display are copied to the
template.
"""

from .models import Task


def _matching_letter(index):
    # Keep the Cyrillic preview numbering, including labels beyond one letter.
    alphabet = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
    quotient, remainder = divmod(index, len(alphabet))
    prefix = _matching_letter(quotient - 1) if quotient else ""
    return prefix + alphabet[remainder]


def task_display_content(row):
    """Select read-only sections; do not pass through option IDs or allowed pairs."""
    elements = [
        {"marker": _matching_letter(index), "blocks": element["blocks"]}
        for index, element in enumerate(row["elements"] or ())
    ]
    options = [
        {"marker": index, "blocks": option["blocks"]}
        for index, option in enumerate(row["options"] or (), start=1)
    ]
    graph_options = bool(options) and all(
        sum(block["type"] == "image" for block in option["blocks"]) == 1
        and all(
            block["type"] == "image"
            or (block["type"] == "text" and len(block["value"]) <= 40 and "\n" not in block["value"])
            for block in option["blocks"]
        )
        for option in options
    )
    extended = row["kind"] == Task.Kind.EXTENDED
    compact_options = bool(options) and not extended and all(
        len(option["blocks"]) == 1
        and option["blocks"][0]["type"] in ("text", "latex")
        and not option["blocks"][0].get("display")
        and len(option["blocks"][0]["value"]) <= 18
        and "\n" not in option["blocks"][0]["value"]
        for option in options
    )
    return {
        "statement": row["statement"], "elements": elements, "options": options,
        "graph_options": graph_options and row["kind"] == Task.Kind.CHOICE,
        "compact_options": compact_options,
        "combinations": extended and row["has_final_answer"],
        "proof": extended and not row["has_final_answer"],
    }


def display_blocks(blocks):
    """Return sanitized display blocks in their original order."""
    if not isinstance(blocks, (list, tuple)):
        return []

    result = []
    for block in blocks:
        if type(block) is not dict:
            continue

        block_type = block.get("type")
        if block_type == "text":
            value = block.get("value")
            if type(value) is str:
                result.append({"kind": "text", "text": value})
        elif block_type == "latex":
            value = block.get("value")
            display = block.get("display")
            if type(value) is str and type(display) is bool:
                result.append(
                    {
                        "kind": "latex",
                        "latex": value,
                        "display": display,
                    }
                )
        elif block_type == "image":
            slot = block.get("slot")
            alt = block.get("alt")
            if type(slot) is str and type(alt) is str:
                result.append({"kind": "image", "slot": slot, "alt": alt})

    return result
