import base64
from functools import lru_cache

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()


@register.simple_tag
@lru_cache(maxsize=1)
def checkmat_logo():
    """Keep the TV logo in the page even when static image requests fail."""
    name = "crm/img/checkmat200x200.png"
    asset = finders.find(name)
    if asset:
        try:
            with open(asset, "rb") as image:
                return "data:image/png;base64," + base64.b64encode(image.read()).decode("ascii")
        except OSError:
            pass
    # Deployments may serve collected files separately from the Django app.
    return static(name)
