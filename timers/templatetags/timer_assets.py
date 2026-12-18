import base64
from functools import lru_cache

from django import template
from django.conf import settings

register = template.Library()


@register.simple_tag
@lru_cache(maxsize=1)
def checkmat_logo():
    """Keep the TV logo in the page even when static image requests fail."""
    asset = settings.BASE_DIR / "crm" / "static" / "crm" / "img" / "checkmat200x200.png"
    return "data:image/png;base64," + base64.b64encode(asset.read_bytes()).decode("ascii")
