from django import template

from bank.display import display_blocks

register = template.Library()


@register.inclusion_tag("bank/display/_blocks.html")
def render_blocks(blocks, image_sources=None):
    """Render one block list (for example ``content.statement``)."""
    rendered = display_blocks(blocks)
    if image_sources:
        for block in rendered:
            if block["kind"] == "image":
                block["src"] = image_sources.get(block["slot"])
    return {"blocks": rendered}
