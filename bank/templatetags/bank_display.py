from django import template

from bank.display import display_blocks

register = template.Library()


@register.inclusion_tag("bank/display/_blocks.html")
def render_blocks(blocks, image_sources=None, lazy_images=False):
    """Render one block list (for example ``content.statement``)."""
    rendered = display_blocks(blocks)
    if image_sources:
        for block in rendered:
            if block["kind"] == "image":
                block["src"] = image_sources.get(block["slot"])
    return {"blocks": rendered, "lazy_images": lazy_images}


@register.inclusion_tag("bank/display/_blocks.html")
def block_prototypes():
    """Inert markup for rendering unsaved blocks with the same display template."""
    return {"blocks": [
        {"kind": "text"},
        {"kind": "latex", "display": False},
        {"kind": "latex", "display": True},
        {"kind": "image", "src": "about:blank"},
    ]}
