"""Presentation-only conversion of card v1 blocks.

The renderer receives one list of blocks, for example ``content.statement``.
It never receives the whole card, its key, criteria, solution, form state or
asset storage data.  Only fields needed for display are copied to the
template.
"""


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
