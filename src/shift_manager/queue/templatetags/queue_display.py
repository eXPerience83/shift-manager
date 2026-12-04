"""Presentation helpers for elapsed times in the queue and reports."""

from datetime import timedelta

from django import template
from django.utils.translation import gettext as _

register = template.Library()


@register.filter
def prolonged_wait(arrival, captured_at):
    return captured_at - arrival >= timedelta(minutes=15)


@register.filter
def elapsed_time(duration):
    if duration is None:
        return "—"
    hours, remainder = divmod(max(0, int(duration.total_seconds())), 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return _("%(hours)d h %(minutes)d min %(seconds)d s") % {
            "hours": hours,
            "minutes": minutes,
            "seconds": seconds,
        }
    if minutes:
        return _("%(minutes)d min %(seconds)d s") % {"minutes": minutes, "seconds": seconds}
    return _("%(seconds)d s") % {"seconds": seconds}
