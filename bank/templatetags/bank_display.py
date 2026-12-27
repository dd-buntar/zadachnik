from django import template

from bank.display import display_blocks

register = template.Library()


@register.inclusion_tag("bank/display/_blocks.html")
def render_blocks(blocks):
    """Render one block list (for example ``content.statement``)."""
    return {"blocks": display_blocks(blocks)}
