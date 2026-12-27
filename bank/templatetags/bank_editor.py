from django import template

from bank.editor_blocks import BlockDataError, encode_block_payload, validate_initial_blocks

register = template.Library()


@register.inclusion_tag("bank/editor/block_editor.html")
def block_editor(blocks, field="blocks", label="Блоки"):
    """Render the reusable visual editor for one ordered v1 block list."""
    context = {"field_name": field, "label": label}
    try:
        prepared = validate_initial_blocks(blocks)
    except BlockDataError as exc:
        context["initial_error"] = str(exc)
    else:
        context.update(blocks=prepared, payload=encode_block_payload(prepared))
    return context
