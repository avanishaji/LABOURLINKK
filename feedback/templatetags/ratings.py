from django import template
from django.utils.html import format_html
from django.utils.translation import gettext as _

from ..services import rating_summary

register = template.Library()


@register.simple_tag
def rating_line(person, from_role, label):
    average, count = rating_summary(person, from_role)
    if not count:
        return format_html('<span class="small text-muted">{}: {}</span>', label, _("no ratings"))
    return format_html(
        '<span class="small">{}: <strong>{} ★</strong> ({})</span>',
        label, f"{average:.1f}", count)
